"""SIP User Agent Client with transactions, digest auth, dialogs, RTP and flows."""

from __future__ import annotations

import hashlib
import ipaddress
import random
import select
import socket
import struct
import time
from typing import Any, Callable

from . import message as sip
from .message import SipMessage, extract_uri, parse_challenge, parse_sdp, sdp_body
from .transport import SipTransport, TransportError, is_ip, resolve

USER_AGENT = "VoIPPortal/1.0"


def _hash(algorithm: str, text: str) -> str:
    alg = (algorithm or "MD5").upper()
    if alg.startswith("SHA-256"):
        return hashlib.sha256(text.encode()).hexdigest()
    if alg.startswith("SHA-512"):
        return hashlib.sha512(text.encode()).hexdigest()
    return hashlib.md5(text.encode()).hexdigest()


def extract_route_set(record_routes: list[str]) -> list[str]:
    routes: list[str] = []
    for header in record_routes:
        for part in header.split(","):
            uri = extract_uri(part)
            if uri:
                routes.append(uri)
    routes.reverse()
    return routes


def _contact_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


class SipClient:
    def __init__(self, host: str, port: int = 5060, *, transport: str = "udp",
                 tls_verify: bool = False, timeout: float = 8.0,
                 local_host: str = "", local_port: int = 0,
                 from_uri: str = "", to_uri: str = "",
                 username: str = "", password: str = "", domain: str = "",
                 display_name: str = "", user_agent: str = USER_AGENT,
                 record: bool = True,
                 on_event: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.target_host = host
        self.target_port = int(port or (5061 if transport == "tls" else 5060))
        self.proto = (transport or "udp").lower()
        self.timeout = float(timeout)
        self.transport = SipTransport(host, self.target_port, self.proto, self.timeout,
                                      tls_verify, local_host, local_port).connect()
        self.record = record
        self.on_event = on_event
        self.user_agent = user_agent

        self.domain = domain or host
        self.username = username or "portal"
        self.password = password or ""
        self.from_uri = from_uri or f"sip:{self.username}@{self.domain}"
        self.to_uri = to_uri or f"sip:{self.domain}"
        self.display_name = display_name or ""
        self.from_uri = self.from_uri.replace("<", "").replace(">", "")

        self.call_id = sip.call_id(self.transport.local_ip)
        self.from_tag = sip.tag()
        self.cseq = random.randint(1000, 9000)
        self.contact_user = sip.uri_user(self.from_uri) or self.username or "portal"
        contact_host = _contact_host(self.transport.local_ip)
        transport_param = "" if self.proto == "udp" else f";transport={self.proto}"
        self.contact = (f"sip:{self.contact_user}@{contact_host}:"
                        f"{self.transport.local_port_actual}{transport_param}")

        self.transcript: list[dict[str, Any]] = []
        self.incoming_requests: list[dict[str, Any]] = []
        self.notify_bodies: list[str] = []
        self.remote_bye = False
        self.dialog: dict[str, Any] | None = None
        self.rtp_sock: socket.socket | None = None
        self.rtp_port = 0
        self.rtp_local_ip = self.transport.local_ip
        self.rtp_remote: tuple[str, int] | None = None
        self._rtp_sent = 0
        self._rtp_received = 0
        self._auth_nc = 0
        self._closed = False
        self.created = time.monotonic()
        self.last_responses: list[SipMessage] = []
        self.last_provisional: list[int] = []

    # ------------------------------------------------------------------
    def event(self, direction: str, msg: SipMessage | None = None, note: str = "",
              raw: str = "", data: Any = None) -> None:
        item: dict[str, Any] = {
            "t": time.time(),
            "dir": direction,
            "note": note,
            "peer": f"{self.target_host}:{self.target_port}/{self.proto}",
        }
        if msg is not None:
            item["message"] = msg.summary()
        elif raw:
            item["raw"] = raw[:12000]
        if data is not None:
            item["data"] = data
        if self.record:
            self.transcript.append(item)
        if self.on_event:
            try:
                self.on_event(item)
            except Exception:
                pass
        return None

    def _send(self, msg: SipMessage) -> None:
        self.transport.send(msg.to_bytes())
        self.event("tx", msg)

    def _recv(self, timeout: float) -> SipMessage:
        data = self.transport.recv(timeout)
        try:
            msg = SipMessage.parse(data)
        except Exception as exc:
            raise TransportError(f"cannot parse SIP message: {exc}") from exc
        if not msg.start_line:
            raise TransportError("empty SIP message")
        self.event("rx", msg)
        return msg

    def _next_cseq(self) -> int:
        self.cseq += 1
        return self.cseq

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.rtp_sock:
            try:
                self.rtp_sock.close()
            except OSError:
                pass
            self.rtp_sock = None
        self.transport.close()

    def __enter__(self) -> "SipClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    def _build(self, method: str, uri: str, *, to_uri: str | None = None,
               to_tag: str | None = None, route_set: list[str] | None = None,
               extra_headers: Any = None, body: bytes | str = b"",
               content_type: str = "", cseq: int | None = None,
               branch_value: str | None = None, contact: str | None = None) -> SipMessage:
        return sip.build_request(
            method, uri,
            from_uri=self.from_uri,
            to_uri=to_uri or self.to_uri,
            call_id_value=self.call_id,
            cseq=cseq if cseq is not None else self._next_cseq(),
            from_tag=self.from_tag,
            via_host=self.transport.local_ip,
            via_port=self.transport.local_port_actual,
            transport=self.proto,
            branch_value=branch_value,
            contact=self.contact if contact is None else contact,
            to_tag_value=to_tag,
            extra_headers=extra_headers,
            body=body,
            content_type=content_type,
            user_agent=self.user_agent,
            route_set=route_set,
        )

    # ------------------------------------------------------------------
    def _handle_incoming_request(self, msg: SipMessage) -> SipMessage | None:
        method = msg.method
        if method == "ACK":
            self.event("info", msg, "ACK from peer")
            return None
        if method == "BYE":
            self.remote_bye = True
            self.event("info", msg, "remote party sent BYE")
            return sip.build_response(msg, 200, "OK")
        if method == "CANCEL":
            return sip.build_response(msg, 200, "OK")
        if method == "NOTIFY":
            self.notify_bodies.append(msg.body_text)
            self.incoming_requests.append({"method": "NOTIFY", "message": msg.summary()})
            self.event("info", msg, "NOTIFY received (event state)")
            return sip.build_response(msg, 200, "OK")
        if method in {"OPTIONS", "INFO", "UPDATE", "MESSAGE"}:
            self.incoming_requests.append({"method": method, "message": msg.summary()})
            self.event("info", msg, f"{method} received in dialog")
            return sip.build_response(msg, 200, "OK")
        return sip.build_response(msg, 501, "Not Implemented")

    def _transact(self, request: SipMessage, *, timeout: float | None = None,
                  retransmit: bool = True) -> tuple[SipMessage | None, list[SipMessage]]:
        """Send a request and collect responses until a final one or timeout."""
        method = request.method
        call_id = request.call_id
        expected_cseq = request.cseq_number
        deadline = time.monotonic() + (self.timeout if timeout is None else max(0.05, timeout))
        self._send(request)
        last_send = time.monotonic()
        responses: list[SipMessage] = []
        seen: set[str] = set()
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            try:
                msg = self._recv(min(0.5, max(0.02, remaining)))
            except TimeoutError:
                if (retransmit and self.proto == "udp" and method.upper() not in {"ACK", "CANCEL"}
                        and time.monotonic() - last_send >= 1.2
                        and time.monotonic() < deadline - 0.2):
                    self._send(request)
                    last_send = time.monotonic()
                continue
            if msg.is_request:
                response = self._handle_incoming_request(msg)
                if response is not None:
                    try:
                        self._send(response)
                    except TransportError:
                        pass
                continue
            if msg.call_id != call_id:
                continue
            if msg.cseq_method != method.upper() or msg.cseq_number != expected_cseq:
                continue
            key = f"{msg.status}|{msg.get('To')}|{msg.get('Via')}"
            if key in seen:
                continue
            seen.add(key)
            responses.append(msg)
            if msg.status is not None and msg.status >= 200:
                self.last_responses = list(responses)
                self.last_provisional = [r.status for r in responses
                                         if r.status and 100 <= r.status < 200]
                return msg, responses
        self.last_responses = list(responses)
        self.last_provisional = [r.status for r in responses
                                 if r.status and 100 <= r.status < 200]
        return None, responses

    # ------------------------------------------------------------------
    @staticmethod
    def _challenge_of(response: SipMessage) -> tuple[str, str] | None:
        if response.status == 407:
            value = response.get("Proxy-Authenticate")
            if value:
                return "Proxy-Authorization", value
        value = response.get("WWW-Authenticate")
        if value:
            return "Authorization", value
        return None

    def _digest_header(self, challenge: str, method: str, uri: str,
                        body: bytes = b"") -> str:
        params = parse_challenge(challenge)
        realm = params.get("realm", self.domain)
        nonce = params.get("nonce", "")
        algorithm = params.get("algorithm", "MD5")
        qop_raw = params.get("qop", "")
        qops = [q.strip() for q in qop_raw.split(",") if q.strip()]
        qop = "auth" if "auth" in qops else ("auth-int" if "auth-int" in qops else "")
        self._auth_nc += 1
        nc = f"{self._auth_nc:08x}"
        cnonce = sip.token(8)
        ha1 = _hash(algorithm, f"{self.username}:{realm}:{self.password}")
        if algorithm.upper().endswith("-SESS"):
            ha1 = _hash(algorithm, f"{ha1}:{nonce}:{cnonce}")
        if qop == "auth-int":
            body_hash = hashlib.md5(body or b"").hexdigest()
            ha2 = _hash(algorithm, f"{method.upper()}:{uri}:{body_hash}")
        else:
            ha2 = _hash(algorithm, f"{method.upper()}:{uri}")
        if qop:
            response = _hash(algorithm, f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")
        else:
            response = _hash(algorithm, f"{ha1}:{nonce}:{ha2}")
        parts = [
            f'username="{self.username}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
            f'response="{response}"',
            f'algorithm={algorithm}',
        ]
        if qop:
            parts.extend([f'qop={qop}', f'nc={nc}', f'cnonce="{cnonce}"'])
        if params.get("opaque"):
            parts.append(f'opaque="{params["opaque"]}"')
        return "Digest " + ", ".join(parts)

    def _ack_non_2xx(self, invite: SipMessage, response: SipMessage) -> None:
        ack = sip.build_ack(
            invite, response,
            target_uri=invite.start_line.split(" ")[1],
            via_host=self.transport.local_ip,
            via_port=self.transport.local_port_actual,
            transport=self.proto,
            branch_value=invite.header_param("Via", "branch"),
        )
        ack.remove("Contact")
        try:
            self._send(ack)
        except TransportError:
            pass

    def _send_ack_2xx(self, invite: SipMessage, response: SipMessage,
                      dialog: dict[str, Any]) -> None:
        ack = sip.build_ack(
            invite, response,
            target_uri=dialog["target_uri"],
            via_host=self.transport.local_ip,
            via_port=self.transport.local_port_actual,
            transport=self.proto,
            route_set=dialog["route_set"],
            from_tag=self.from_tag,
            to_tag=dialog["to_tag"],
        )
        self._send(ack)

    def _transact_auth(self, method: str, uri: str, **kwargs: Any
                       ) -> tuple[SipMessage | None, list[SipMessage], SipMessage | None]:
        """Request + optional digest retry. Returns final, all responses, last request."""
        body = kwargs.get("body") or b""
        request = self._build(method, uri, **kwargs)
        final, responses = self._transact(request)
        if final is None:
            return None, responses, request
        challenge = self._challenge_of(final)
        if challenge and self.password:
            header_name, challenge_value = challenge
            auth_value = self._digest_header(challenge_value, method, uri,
                                             body if isinstance(body, bytes) else str(body).encode())
            if method.upper() == "INVITE":
                self._ack_non_2xx(request, final)
            retry_kwargs = dict(kwargs)
            extra = dict(kwargs.get("extra_headers") or {})
            if not isinstance(kwargs.get("extra_headers"), dict):
                extra = {}
            extra[header_name] = auth_value
            retry_kwargs["extra_headers"] = extra
            retry_kwargs["cseq"] = self._next_cseq()
            retry_kwargs["branch_value"] = sip.branch()
            request2 = self._build(method, uri, **retry_kwargs)
            final2, responses2 = self._transact(request2)
            responses.extend(responses2)
            if method.upper() == "INVITE" and final2 and final2.status and final2.status >= 300:
                self._ack_non_2xx(request2, final2)
            return final2, responses, request2
        if method.upper() == "INVITE" and final.status and final.status >= 300:
            self._ack_non_2xx(request, final)
        return final, responses, request

    # ------------------------------------------------------------------
    def _prepare_rtp(self) -> None:
        if self.rtp_sock:
            return
        local_ip = self.transport.local_ip
        try:
            ip = ipaddress.ip_address(local_ip)
            family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        except ValueError:
            family = socket.AF_INET
            local_ip = "127.0.0.1"
        sock = socket.socket(family, socket.SOCK_DGRAM)
        sock.bind(("::" if family == socket.AF_INET6 else "0.0.0.0", 0))
        sock.setblocking(False)
        self.rtp_sock = sock
        self.rtp_port = int(sock.getsockname()[1])
        self.rtp_local_ip = local_ip

    def _dialog_from(self, final: SipMessage) -> dict[str, Any]:
        contact = extract_uri(final.get("Contact")) or self.to_uri
        return {
            "target_uri": contact,
            "to_tag": final.to_tag,
            "route_set": extract_route_set(final.get_all("Record-Route")),
            "remote_sdp": parse_sdp(final.body_text),
        }

    def _send_rtp(self, duration: float) -> dict[str, Any]:
        if not self.rtp_sock or not self.rtp_remote:
            return {"sent": 0, "received": 0, "loss_pct": None, "duration_sec": 0}
        remote_ip, remote_port = self.rtp_remote
        ssrc = random.randint(1, 2**31 - 1)
        seq = random.randint(0, 65000)
        timestamp = random.randint(0, 2**31 - 1)
        payload = b"\xff" * 160  # PCMU silence
        sent = 0
        received = 0
        started = time.monotonic()
        next_tick = started
        end = started + max(0.0, float(duration))
        while time.monotonic() < end:
            self._rtp_sent += 1
            try:
                packet = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF,
                                     timestamp & 0xFFFFFFFF, ssrc) + payload
                self.rtp_sock.sendto(packet, (remote_ip, remote_port))
                sent += 1
            except OSError:
                pass
            seq = (seq + 1) & 0xFFFF
            timestamp = (timestamp + 160) & 0xFFFFFFFF
            # Drain any media coming back (echo or remote party).
            while True:
                try:
                    ready = select.select([self.rtp_sock], [], [], 0)[0]
                    if not ready:
                        break
                    self.rtp_sock.recvfrom(65535)
                    self._rtp_received += 1
                    received += 1
                except (BlockingIOError, OSError):
                    break
            next_tick += 0.02
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        # Give the peer a moment to finish echoing.
        drain_until = time.monotonic() + 0.15
        while time.monotonic() < drain_until:
            try:
                ready = select.select([self.rtp_sock], [], [], 0.02)[0]
                if not ready:
                    continue
                self.rtp_sock.recvfrom(65535)
                self._rtp_received += 1
                received += 1
            except (BlockingIOError, OSError):
                break
        elapsed = max(0.001, time.monotonic() - started)
        loss = max(0, sent - received)
        return {
            "sent": sent,
            "received": received,
            "loss_pct": round((loss / sent) * 100, 2) if sent else None,
            "duration_sec": round(elapsed, 3),
            "packets_per_sec": round(sent / elapsed, 1) if elapsed else 0,
            "payload_type": 0,
            "remote": f"{remote_ip}:{remote_port}",
        }

    def _establish_dialog(self, *, rtp: bool = True,
                          extra_headers: Any = None) -> tuple[SipMessage | None, dict[str, Any] | None]:
        self._prepare_rtp()
        direction = "sendrecv" if rtp else "inactive"
        body = sdp_body(self.rtp_local_ip, self.rtp_port, direction=direction)
        final, responses, request = self._transact_auth(
            "INVITE", self.to_uri, body=body, content_type="application/sdp",
            extra_headers=extra_headers,
        )
        if not final or not final.status or not (200 <= final.status < 300):
            return final, None
        dialog = self._dialog_from(final)
        self.dialog = dialog
        self._send_ack_2xx(request, final, dialog)
        media = dialog["remote_sdp"].get("media") or []
        conn = dialog["remote_sdp"].get("connection")
        port = int(media[0]["port"]) if media else 0
        if port:
            if not conn or conn in {"0.0.0.0", "::"}:
                conn = self.target_host
            self.rtp_remote = (conn, port)
        return final, dialog

    def _end_dialog(self, dialog: dict[str, Any]) -> SipMessage | None:
        final, _, _ = self._transact_auth(
            "BYE", dialog["target_uri"], to_tag=dialog["to_tag"],
            route_set=dialog["route_set"], contact="",
        )
        return final

    # ------------------------------------------------------------------
    def options(self, extra_headers: Any = None) -> dict[str, Any]:
        final, responses, _ = self._transact_auth(
            "OPTIONS", self.to_uri, extra_headers=extra_headers)
        return self._result("options", final, responses)

    def register(self, expires: int = 300, unregister: bool = False,
                 extra_headers: Any = None) -> dict[str, Any]:
        uri = f"sip:{self.domain}"
        aor = f"sip:{self.username}@{self.domain}"
        headers = {"Expires": str(expires), "Contact": f"<{self.contact}>;expires={expires}"}
        if isinstance(extra_headers, dict):
            headers.update(extra_headers)
        final, responses, _ = self._transact_auth(
            "REGISTER", uri, to_uri=aor, extra_headers=headers, contact="")
        unregister_final = None
        if unregister and final and final.status and 200 <= final.status < 300:
            headers0 = {"Expires": "0", "Contact": f"<{self.contact}>;expires=0"}
            unregister_final, responses2, _ = self._transact_auth(
                "REGISTER", uri, to_uri=aor, extra_headers=headers0, contact="")
            responses.extend(responses2)
        result = self._result("register", final, responses)
        result["summary"]["registered"] = bool(
            final and final.status and 200 <= final.status < 300)
        result["summary"]["unregistered"] = bool(
            unregister_final and unregister_final.status and 200 <= unregister_final.status < 300)
        return result

    def invite(self, duration: float = 2.0, rtp: bool = True,
               extra_headers: Any = None) -> dict[str, Any]:
        started = time.monotonic()
        final, dialog = self._establish_dialog(rtp=rtp, extra_headers=extra_headers)
        setup_ms = round((time.monotonic() - started) * 1000, 1)
        result = self._result("invite", final, [], started=started)
        result["summary"]["setup_ms"] = setup_ms
        media_stats = None
        talk_started = time.monotonic()
        if dialog:
            if rtp and self.rtp_remote:
                media_stats = self._send_rtp(duration)
            bye_final = self._end_dialog(dialog)
            result["summary"]["bye_status"] = bye_final.status if bye_final else None
            result["summary"]["talk_ms"] = round((time.monotonic() - talk_started) * 1000, 1)
            negotiated = dialog.get("remote_sdp", {}).get("attributes", [])
            result["summary"]["remote_media"] = dialog.get("remote_sdp", {}).get("media", [])
            result["summary"]["sdp_attributes"] = negotiated
            result["ok"] = bool(bye_final and bye_final.status and
                                200 <= bye_final.status < 300)
        if media_stats:
            result["summary"]["rtp"] = media_stats
            result["summary"]["rtp"]["sent_total"] = self._rtp_sent
            result["summary"]["rtp"]["received_total"] = self._rtp_received
        return result

    def cancel(self, wait_provisional: float = 2.0, rtp: bool = True) -> dict[str, Any]:
        """
        INVITE, then CANCEL after a provisional response, then collect 487 + ACK.
        Implements its own transaction loop because the INVITE and CANCEL share a branch.
        """
        started = time.monotonic()
        self._prepare_rtp()
        body = sdp_body(self.rtp_local_ip, self.rtp_port, direction="sendrecv" if rtp else "inactive")
        invite = self._build("INVITE", self.to_uri, body=body,
                             content_type="application/sdp")
        branch_value = invite.header_param("Via", "branch")
        self._send(invite)
        deadline = time.monotonic() + self.timeout
        provisional = None
        final = None
        cancel_sent = False
        cancel_status = None
        cancel_deadline = time.monotonic() + wait_provisional
        while time.monotonic() < deadline:
            try:
                msg = self._recv(0.25)
            except TimeoutError:
                if not cancel_sent and time.monotonic() >= cancel_deadline:
                    cancel = self._build(
                        "CANCEL", self.to_uri, cseq=invite.cseq_number,
                        branch_value=branch_value, contact="")
                    self._send(cancel)
                    cancel_sent = True
                continue
            if msg.is_request:
                response = self._handle_incoming_request(msg)
                if response is not None:
                    self._send(response)
                continue
            if msg.call_id != self.call_id:
                continue
            if msg.cseq_method == "CANCEL" and msg.cseq_number == invite.cseq_number:
                cancel_status = msg.status
                continue
            if msg.cseq_method != "INVITE" or msg.cseq_number != invite.cseq_number:
                continue
            if msg.status in {401, 407}:
                challenge = self._challenge_of(msg)
                if challenge and self.password:
                    self._ack_non_2xx(invite, msg)
                    header_name, challenge_value = challenge
                    auth = self._digest_header(challenge_value, "INVITE", self.to_uri, body)
                    invite = self._build("INVITE", self.to_uri, body=body,
                                         content_type="application/sdp",
                                         extra_headers={header_name: auth})
                    branch_value = invite.header_param("Via", "branch")
                    self._send(invite)
                    deadline = time.monotonic() + self.timeout
                    cancel_deadline = time.monotonic() + wait_provisional
                    cancel_sent = False
                    provisional = None
                    continue
                final = msg
                break
            if msg.status and 100 <= msg.status < 200:
                provisional = provisional or msg
                if not cancel_sent and (msg.status in {180, 183} or
                                        time.monotonic() >= cancel_deadline):
                    cancel = self._build(
                        "CANCEL", self.to_uri, cseq=invite.cseq_number,
                        branch_value=branch_value, contact="")
                    self._send(cancel)
                    cancel_sent = True
                continue
            if msg.status and msg.status >= 200:
                final = msg
                break
        if final:
            if 200 <= (final.status or 0) < 300:
                dialog = self._dialog_from(final)
                self._send_ack_2xx(invite, final, dialog)
                self._end_dialog(dialog)
            else:
                self._ack_non_2xx(invite, final)
        result = self._result("cancel", final, [], started=started)
        result["summary"]["cancel_sent"] = cancel_sent
        result["summary"]["cancel_status"] = cancel_status
        result["summary"]["provisional"] = provisional.status if provisional else None
        result["ok"] = bool(final and final.status == 487 and cancel_status == 200)
        if final and final.status == 200:
            result["summary"]["note"] = "call was answered before CANCEL; dialog was torn down with BYE"
        return result

    def subscribe(self, event: str = "presence", expires: int = 300,
                  wait_notify: bool = True, wait_seconds: float = 4.0,
                  extra_headers: Any = None) -> dict[str, Any]:
        headers = {
            "Event": event,
            "Expires": str(expires),
            "Accept": "application/pidf+xml, application/dialog-info+xml",
        }
        if isinstance(extra_headers, dict):
            headers.update(extra_headers)
        final, responses, _ = self._transact_auth(
            "SUBSCRIBE", self.to_uri, extra_headers=headers)
        notify = None
        if wait_notify and final and final.status and 200 <= final.status < 300:
            deadline = time.monotonic() + max(0.2, wait_seconds)
            while time.monotonic() < deadline and not self.notify_bodies:
                try:
                    msg = self._recv(0.25)
                except TimeoutError:
                    continue
                if msg.is_request:
                    response = self._handle_incoming_request(msg)
                    if response is not None:
                        self._send(response)
                # Responses to the SUBSCRIBE itself are already collected.
            if self.notify_bodies:
                notify = self.notify_bodies[-1]
        result = self._result("subscribe", final, responses)
        result["summary"]["event"] = event
        result["summary"]["notify_received"] = notify is not None
        result["summary"]["notify_body"] = notify[:4000] if notify else ""
        return result

    def publish(self, event: str = "presence", body: str | None = None,
                expires: int = 3600, extra_headers: Any = None) -> dict[str, Any]:
        if body is None:
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<presence xmlns="urn:ietf:params:xml:ns:pidf" entity="'
                f'presence:{self.username}@{self.domain}"><tuple id="portal"><status>'
                '<basic>open</basic></status><note>VoIP Portal probe</note>'
                '<contact priority="0.8">' + self.contact + '</contact></tuple></presence>'
            )
        headers = {"Event": event, "Expires": str(expires),
                   "Content-Type": "application/pidf+xml"}
        if isinstance(extra_headers, dict):
            headers.update(extra_headers)
        final, responses, _ = self._transact_auth(
            "PUBLISH", f"sip:{self.domain}", body=body,
            content_type="application/pidf+xml", extra_headers=headers)
        result = self._result("publish", final, responses)
        result["summary"]["etag"] = final.get("SIP-ETag") if final else ""
        return result

    def message(self, text: str = "hello from VoIP portal",
                content_type: str = "text/plain") -> dict[str, Any]:
        final, responses, _ = self._transact_auth(
            "MESSAGE", self.to_uri, body=text, content_type=content_type)
        return self._result("message", final, responses)

    def refer(self, refer_to: str = "sip:destination@example.com",
              duration: float = 0.0) -> dict[str, Any]:
        started = time.monotonic()
        final, dialog = self._establish_dialog(rtp=False)
        result = self._result("refer", final, [], started=started)
        if not dialog:
            return result
        refer_final, responses, _ = self._transact_auth(
            "REFER", dialog["target_uri"], to_tag=dialog["to_tag"],
            route_set=dialog["route_set"],
            extra_headers={"Refer-To": f"<{refer_to}>"})
        bye = self._end_dialog(dialog)
        result["summary"]["refer_status"] = refer_final.status if refer_final else None
        result["summary"]["bye_status"] = bye.status if bye else None
        result["ok"] = bool(refer_final and refer_final.status and
                           200 <= refer_final.status < 300)
        result["response_codes"] = [r.status for r in responses if r.status]
        return result

    def info(self, body: str = "Signal=5\r\nDuration=160", content_type: str = "application/dtmf-relay"
             ) -> dict[str, Any]:
        started = time.monotonic()
        final, dialog = self._establish_dialog(rtp=False)
        result = self._result("info", final, [], started=started)
        if not dialog:
            return result
        info_final, responses, _ = self._transact_auth(
            "INFO", dialog["target_uri"], to_tag=dialog["to_tag"],
            route_set=dialog["route_set"], body=body, content_type=content_type)
        bye = self._end_dialog(dialog)
        result["summary"]["info_status"] = info_final.status if info_final else None
        result["summary"]["bye_status"] = bye.status if bye else None
        result["ok"] = bool(info_final and info_final.status and
                            200 <= info_final.status < 300)
        result["response_codes"] = [r.status for r in responses if r.status]
        return result

    def update(self, rtp: bool = True) -> dict[str, Any]:
        started = time.monotonic()
        final, dialog = self._establish_dialog(rtp=rtp)
        result = self._result("update", final, [], started=started)
        if not dialog:
            return result
        body = sdp_body(self.rtp_local_ip, self.rtp_port,
                        direction="sendrecv" if rtp else "inactive")
        update_final, responses, _ = self._transact_auth(
            "UPDATE", dialog["target_uri"], to_tag=dialog["to_tag"],
            route_set=dialog["route_set"], body=body, content_type="application/sdp")
        bye = self._end_dialog(dialog)
        result["summary"]["update_status"] = update_final.status if update_final else None
        result["summary"]["bye_status"] = bye.status if bye else None
        result["ok"] = bool(update_final and update_final.status and
                            200 <= update_final.status < 300)
        result["response_codes"] = [r.status for r in responses if r.status]
        return result

    def raw(self, text: str, wait: float = 2.0) -> dict[str, Any]:
        started = time.monotonic()
        if "\r\n" not in text:
            text = text.replace("\n", "\r\n")
        self.event("tx", None, "raw request", raw=text)
        self.transport.send(text.encode("utf-8", "replace"))
        responses: list[SipMessage] = []
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                msg = self._recv(min(0.3, deadline - time.monotonic()))
            except TimeoutError:
                continue
            if msg.is_request:
                try:
                    response = self._handle_incoming_request(msg)
                    if response is not None:
                        self._send(response)
                except TransportError:
                    pass
            else:
                responses.append(msg)
        final = next((r for r in reversed(responses)
                      if r.status and r.status >= 200), None)
        result = self._result("raw", final, responses, started=started)
        return result

    # ------------------------------------------------------------------
    def _result(self, flow: str, final: SipMessage | None,
                responses: list[SipMessage], started: float | None = None) -> dict[str, Any]:
        elapsed = round((time.monotonic() - (started or self.created)) * 1000, 1)
        codes = [r.status for r in responses if r.status is not None]
        if final and final.status is not None:
            codes.append(final.status)
        ok = bool(final and final.status is not None and 200 <= final.status < 300)
        summary: dict[str, Any] = {
            "final_status": final.status if final else None,
            "final_reason": final.reason if final else "",
            "response_codes": codes,
            "elapsed_ms": elapsed,
            "local_contact": self.contact,
            "server": final.get("Server") if final else "",
            "allow": final.get("Allow") if final else "",
            "supported": final.get("Supported") if final else "",
            "user_agent": final.get("User-Agent") if final else "",
            "remote_bye": self.remote_bye,
        }
        if final and final.body_text and "application/sdp" in final.get("Content-Type", "").lower():
            summary["remote_sdp"] = final.body_text[:4000]
        return {
            "flow": flow,
            "ok": ok,
            "reachable": final is not None,
            "call_id": self.call_id,
            "target": f"{self.target_host}:{self.target_port}/{self.proto}",
            "from": self.from_uri,
            "to": self.to_uri,
            "final_status": final.status if final else None,
            "final_reason": final.reason if final else "timeout / no final response",
            "summary": summary,
            "response_codes": codes,
            "steps": self.transcript,
        }


def run_flow(spec: dict[str, Any],
             on_event: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Execute one high-level flow from a JSON spec."""
    flow = (spec.get("flow") or "options").lower()
    target = spec.get("target") or {}
    host = target.get("host") or spec.get("host") or "127.0.0.1"
    port = int(target.get("port") or spec.get("port") or 5060)
    proto = (target.get("transport") or spec.get("transport") or "udp").lower()
    auth = spec.get("auth") or {}
    username = auth.get("username") or spec.get("username") or ""
    password = auth.get("password") or spec.get("password") or ""
    domain = auth.get("domain") or spec.get("domain") or host
    from_uri = spec.get("from") or (f"sip:{username or 'portal'}@{domain}")
    to_uri = spec.get("to") or f"sip:{domain}"
    client = SipClient(
        host, port, transport=proto,
        tls_verify=bool(target.get("tls_verify") or spec.get("tls_verify")),
        timeout=float(spec.get("timeout") or 8),
        local_host=spec.get("local_host") or "",
        local_port=int(spec.get("local_port") or 0),
        from_uri=from_uri, to_uri=to_uri,
        username=username, password=password, domain=domain,
        on_event=on_event, record=True,
    )
    try:
        if flow == "options":
            return client.options(spec.get("headers"))
        if flow == "register":
            return client.register(int(spec.get("expires") or 300),
                                   bool(spec.get("unregister")), spec.get("headers"))
        if flow == "invite":
            return client.invite(float(spec.get("duration") or 2),
                                 bool(spec.get("rtp", True)), spec.get("headers"))
        if flow == "cancel":
            return client.cancel(float(spec.get("wait_provisional") or 2),
                                 bool(spec.get("rtp", True)))
        if flow == "subscribe":
            return client.subscribe(spec.get("event") or "presence",
                                    int(spec.get("expires") or 300),
                                    bool(spec.get("wait_notify", True)),
                                    float(spec.get("wait_seconds") or 4),
                                    spec.get("headers"))
        if flow == "publish":
            return client.publish(spec.get("event") or "presence",
                                  spec.get("body"), int(spec.get("expires") or 3600),
                                  spec.get("headers"))
        if flow == "message":
            return client.message(spec.get("body") or "hello from VoIP portal",
                                  spec.get("content_type") or "text/plain")
        if flow == "refer":
            return client.refer(spec.get("refer_to") or "sip:destination@example.com",
                                float(spec.get("duration") or 0))
        if flow == "info":
            return client.info(spec.get("body") or "Signal=5\r\nDuration=160",
                               spec.get("content_type") or "application/dtmf-relay")
        if flow == "update":
            return client.update(bool(spec.get("rtp", True)))
        if flow == "raw":
            return client.raw(spec.get("raw") or
                              f"OPTIONS sip:{domain} SIP/2.0\r\nVia: SIP/2.0/UDP "
                              f"{client.transport.local_ip}:{client.transport.local_port_actual};"
                              f"branch={sip.branch()};rport\r\nMax-Forwards: 70\r\n"
                              f"From: <{from_uri}>;tag={sip.tag()}\r\nTo: <{to_uri}>\r\n"
                              f"Call-ID: {sip.call_id(host)}\r\nCSeq: 1 OPTIONS\r\n"
                              "Content-Length: 0\r\n\r\n",
                              float(spec.get("wait") or 2))
        raise ValueError(f"unknown flow {flow!r}")
    finally:
        client.close()
