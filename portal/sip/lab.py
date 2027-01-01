"""Built-in SIP registrar/UAS + RTP echo used for demos, flows and load tests."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import socket
import threading
import time
from collections import Counter, deque
from typing import Any, Callable

from . import message as sip
from .message import SipMessage, extract_uri, parse_challenge, parse_sdp, sdp_body

SAFE_METHODS = {"OPTIONS", "ACK", "CANCEL", "BYE", "NOTIFY"}


def _md5(algorithm: str, text: str) -> str:
    if (algorithm or "MD5").upper().startswith("SHA-256"):
        return hashlib.sha256(text.encode()).hexdigest()
    return hashlib.md5(text.encode()).hexdigest()


class SipLabServer:
    def __init__(self, *, udp_port: int = 5060, tcp_port: int = 5060,
                 rtp_port: int = 40000, realm: str = "voip.lab",
                 users: dict[str, str] | None = None, auth: bool = True,
                 advertised_host: str = "127.0.0.1",
                 allow_unknown_users: bool = True,
                 answer_delay: float = 0.35) -> None:
        self.udp_port = int(udp_port)
        self.tcp_port = int(tcp_port)
        self.rtp_port = int(rtp_port)
        self.realm = realm
        self.users = dict(users or {"alice": "secret", "bob": "secret"})
        self.auth_required = bool(auth)
        self.advertised_host = advertised_host
        self.allow_unknown_users = bool(allow_unknown_users)
        self.wildcard_password = self.users.get("*") or "secret"
        # Small answer delay so CANCEL/487 flows are demonstrable; 0 answers immediately.
        self.answer_delay = max(0.0, float(answer_delay))

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()
        self._stop_event = threading.Event()
        self.error: str | None = None
        self._udp_transport: asyncio.DatagramTransport | None = None
        self._rtp_transport: asyncio.DatagramTransport | None = None
        self._tcp_server: asyncio.AbstractServer | None = None
        self._lock = threading.RLock()

        self.stats: Counter[str] = Counter()
        self.methods: Counter[str] = Counter()
        self.registrations: dict[str, dict[str, Any]] = {}
        self.calls: dict[str, dict[str, Any]] = {}
        self.nonces: dict[str, float] = {}
        self.recent: deque[dict[str, Any]] = deque(maxlen=200)
        self.started_at: float | None = None
        self.rtp_packets = 0

    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self.error)

    def start(self) -> None:
        if self.running:
            return
        self._started.clear()
        self._stop_event.clear()
        self.error = None
        self._thread = threading.Thread(target=self._thread_main, name="sip-lab", daemon=True)
        self._thread.start()
        self._started.wait(timeout=5)
        if self.error:
            raise RuntimeError(f"lab failed to start: {self.error}")
        if not self.running:
            raise RuntimeError("lab did not start")

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._start_servers())
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            self._started.set()
            try:
                loop.close()
            except Exception:
                pass
            return
        self._started.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self._stop_servers())
            except Exception:
                pass
            loop.close()

    async def _start_servers(self) -> None:
        udp = _UdpSipProtocol(self)
        self._udp_transport, _ = await self._loop.create_datagram_endpoint(  # type: ignore[union-attr]
            lambda: udp, local_addr=("0.0.0.0", self.udp_port))
        rtp = _RtpEchoProtocol(self)
        self._rtp_transport, _ = await self._loop.create_datagram_endpoint(  # type: ignore[union-attr]
            lambda: rtp, local_addr=("0.0.0.0", self.rtp_port))
        sockname = self._rtp_transport.get_extra_info("sockname")
        self.rtp_port = int(sockname[1])
        self._tcp_server = await asyncio.start_server(  # type: ignore[union-attr]
            self._handle_tcp_client, "0.0.0.0", self.tcp_port)
        self.started_at = time.time()

    async def _stop_servers(self) -> None:
        for item in (self._udp_transport, self._rtp_transport, self._tcp_server):
            if item is not None:
                try:
                    item.close()
                except Exception:
                    pass

    def stop(self) -> None:
        if not self._thread:
            return
        self._stop_event.set()
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=4)
        self._thread = None
        self._loop = None

    def reset(self) -> None:
        with self._lock:
            self.stats.clear()
            self.methods.clear()
            self.registrations.clear()
            self.calls.clear()
            self.nonces.clear()
            self.recent.clear()
            self.rtp_packets = 0

    # ------------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "error": self.error,
                "udp_port": self.udp_port,
                "tcp_port": self.tcp_port,
                "rtp_port": self.rtp_port,
                "realm": self.realm,
                "advertised_host": self.advertised_host,
                "auth_required": self.auth_required,
                "allow_unknown_users": self.allow_unknown_users,
                "users": sorted(u for u in self.users.keys() if u != "*"),
                "started_at": self.started_at,
                "stats": dict(self.stats),
                "methods": dict(self.methods),
                "registrations": list(self.registrations.values())[:50],
                "active_calls": len(self.calls),
                "rtp_packets": self.rtp_packets,
                "recent": list(self.recent)[-30:],
            }

    def _count(self, key: str, n: int = 1) -> None:
        self.stats[key] += n

    # ------------------------------------------------------------------
    def _new_nonce(self) -> str:
        nonce = secrets.token_hex(12)
        self.nonces[nonce] = time.time()
        # Keep the nonce set bounded.
        if len(self.nonces) > 5000:
            cutoff = time.time() - 600
            self.nonces = {k: v for k, v in self.nonces.items() if v > cutoff}
        return nonce

    def _challenge(self, request: SipMessage, send: Callable[[bytes], None]) -> None:
        nonce = self._new_nonce()
        header = (f'Digest realm="{self.realm}", nonce="{nonce}", '
                  f'algorithm=MD5, qop="auth"')
        response = sip.build_response(
            request, 401, "Unauthorized",
            extra_headers={"WWW-Authenticate": header})
        self._count("auth_challenges")
        send(response.to_bytes())

    def _verify_digest(self, request: SipMessage) -> tuple[bool, str]:
        header = request.get("Authorization") or request.get("Proxy-Authorization")
        if not header:
            return False, "missing credentials"
        params = parse_challenge(header)
        username = params.get("username", "")
        password = self.users.get(username)
        if password is None:
            if self.allow_unknown_users:
                password = self.wildcard_password
            else:
                return False, f"unknown user {username!r}"
        nonce = params.get("nonce", "")
        if nonce not in self.nonces:
            return False, "unknown or stale nonce"
        if time.time() - self.nonces[nonce] > 600:
            return False, "expired nonce"
        realm = params.get("realm", self.realm)
        if realm != self.realm:
            return False, "wrong realm"
        algorithm = params.get("algorithm", "MD5")
        ha1 = _md5(algorithm, f"{username}:{realm}:{password}")
        uri = params.get("uri", "")
        qop = params.get("qop", "")
        if qop == "auth-int":
            body_hash = hashlib.md5(request.body or b"").hexdigest()
            ha2 = _md5(algorithm, f"{request.method}:{uri}:{body_hash}")
        else:
            ha2 = _md5(algorithm, f"{request.method}:{uri}")
        if qop in {"auth", "auth-int"}:
            expected = _md5(algorithm, f"{ha1}:{nonce}:{params.get('nc','')}:"
                                       f"{params.get('cnonce','')}:{qop}:{ha2}")
        else:
            expected = _md5(algorithm, f"{ha1}:{nonce}:{ha2}")
        if not hmac.compare_digest(expected, params.get("response", "").lower()):
            return False, "digest mismatch"
        return True, "ok"

    # ------------------------------------------------------------------
    def _contact(self, transport: str = "udp") -> str:
        port = self.tcp_port if transport in {"tcp", "tls"} else self.udp_port
        tp = "" if transport == "udp" else f";transport={transport}"
        return f"sip:lab@{self.advertised_host}:{port}{tp}"

    def _party(self, header: str) -> str:
        return extract_uri(header)

    def handle(self, msg: SipMessage, addr: tuple[str, int], send: Callable[[bytes], None],
               transport: str = "udp", writer: Any = None) -> None:
        """Handle one SIP message. Runs on the asyncio loop thread."""
        method = msg.method
        if not method:
            return
        self.methods[method] += 1
        self._count("requests")
        with self._lock:
            self.recent.append({
                "t": time.time(), "method": method, "from": msg.from_header,
                "to": msg.to_header, "call_id": msg.call_id,
                "source": f"{addr[0]}:{addr[1]}",
            })
        try:
            self._dispatch(msg, addr, send, transport, writer)
        except Exception as exc:  # noqa: BLE001 - never crash the lab
            self._count("errors")
            try:
                resp = sip.build_response(msg, 500, "Server Internal Error",
                                          extra_headers={"X-Lab-Error": str(exc)[:120]})
                send(resp.to_bytes())
            except Exception:
                pass

    def _dispatch(self, msg: SipMessage, addr: tuple[str, int],
                  send: Callable[[bytes], None], transport: str, writer: Any) -> None:
        method = msg.method
        if method == "OPTIONS":
            self._count("options")
            allow = sip.ALLOW
            send(sip.build_response(msg, 200, "OK", contact=self._contact(transport),
                                    extra_headers={"Allow": allow,
                                                   "Accept": "application/sdp"}).to_bytes())
            return
        if method == "ACK":
            return
        if method == "BYE":
            self._count("bye")
            with self._lock:
                self.calls.pop(msg.call_id, None)
            send(sip.build_response(msg, 200, "OK").to_bytes())
            return
        if method == "CANCEL":
            self._count("cancel")
            send(sip.build_response(msg, 200, "OK").to_bytes())
            with self._lock:
                call = self.calls.get(msg.call_id)
            if call:
                invite = call["invite"]
                resp = sip.build_response(invite, 487, "Request Terminated",
                                          to_tag_value=call["to_tag"])
                send(resp.to_bytes())
                with self._lock:
                    self.calls.pop(msg.call_id, None)
            return

        if method in {"REGISTER", "INVITE", "SUBSCRIBE", "PUBLISH", "MESSAGE"} and self.auth_required:
            ok, reason = self._verify_digest(msg)
            if not ok:
                if msg.get("Authorization") or msg.get("Proxy-Authorization"):
                    self._count("auth_failures")
                    self.recent.append({"t": time.time(), "method": method,
                                        "note": f"auth failure: {reason}"})
                self._challenge(msg, send)
                return
            self._count("auth_ok")

        if method == "REGISTER":
            self._handle_register(msg, send, transport)
        elif method == "INVITE":
            self._handle_invite(msg, addr, send, transport)
        elif method == "SUBSCRIBE":
            self._handle_subscribe(msg, addr, send, transport, writer)
        elif method == "PUBLISH":
            etag = f'"lab-{secrets.token_hex(6)}"'
            self._count("publish")
            send(sip.build_response(msg, 200, "OK", to_tag_value=sip.tag(),
                                    extra_headers={"SIP-ETag": etag,
                                                   "Expires": msg.get("Expires", "3600")}).to_bytes())
        elif method == "MESSAGE":
            self._count("message")
            send(sip.build_response(msg, 200, "OK", to_tag_value=sip.tag()).to_bytes())
        elif method in {"REFER", "INFO", "UPDATE", "PRACK"}:
            self._count(method.lower())
            status = 202 if method == "REFER" else 200
            reason = "Accepted" if method == "REFER" else "OK"
            send(sip.build_response(msg, status, reason).to_bytes())
        elif method == "NOTIFY":
            self._count("notify")
            send(sip.build_response(msg, 200, "OK").to_bytes())
        else:
            self._count("unsupported")
            send(sip.build_response(msg, 501, "Not Implemented").to_bytes())

    # ------------------------------------------------------------------
    def _handle_register(self, msg: SipMessage, send: Callable[[bytes], None],
                         transport: str) -> None:
        aor = extract_uri(msg.to_header or msg.from_header)
        contact = msg.get("Contact")
        expires_raw = msg.get("Expires") or msg.header_param("Contact", "expires") or "300"
        try:
            expires = int(expires_raw)
        except ValueError:
            expires = 300
        with self._lock:
            if expires <= 0:
                self.registrations.pop(aor, None)
                self._count("unregister")
            else:
                self.registrations[aor] = {
                    "aor": aor,
                    "contact": contact,
                    "expires": expires,
                    "expires_at": time.time() + expires,
                    "source": str(msg.from_header),
                    "user_agent": msg.get("User-Agent"),
                }
                self._count("register")
        contact_value = contact or f"<{self._contact(transport)}>;expires={expires}"
        send(sip.build_response(msg, 200, "OK", to_tag_value=sip.tag(),
                                contact=contact_value,
                                extra_headers={"Expires": str(expires)}).to_bytes())

    def _handle_invite(self, msg: SipMessage, addr: tuple[str, int],
                       send: Callable[[bytes], None], transport: str) -> None:
        self._count("invite")
        to_tag = sip.tag()
        send(sip.build_response(msg, 100, "Trying").to_bytes())
        send(sip.build_response(msg, 180, "Ringing", to_tag_value=to_tag).to_bytes())
        body = sdp_body(self.advertised_host, self.rtp_port)
        with self._lock:
            self.calls[msg.call_id] = {
                "call_id": msg.call_id,
                "invite": msg,
                "to_tag": to_tag,
                "from": msg.from_header,
                "to": msg.to_header,
                "source": f"{addr[0]}:{addr[1]}",
                "started": time.time(),
                "answered": False,
            }

        def answer() -> None:
            with self._lock:
                call = self.calls.get(msg.call_id)
                if not call or call.get("answered"):
                    return
                call["answered"] = True
            send(sip.build_response(
                msg, 200, "OK", to_tag_value=to_tag, body=body,
                content_type="application/sdp", contact=self._contact(transport),
            ).to_bytes())
            self._count("call_answered")

        if self.answer_delay > 0 and self._loop:
            self._loop.call_later(self.answer_delay, answer)
        else:
            answer()

    def _handle_subscribe(self, msg: SipMessage, addr: tuple[str, int],
                          send: Callable[[bytes], None], transport: str,
                          writer: Any) -> None:
        self._count("subscribe")
        server_tag = sip.tag()
        send(sip.build_response(msg, 200, "OK", to_tag_value=server_tag,
                                contact=self._contact(transport),
                                extra_headers={"Expires": msg.get("Expires", "300")}).to_bytes())
        event = msg.get("Event") or "presence"
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<presence xmlns="urn:ietf:params:xml:ns:pidf" entity="'
            f'presence:lab@{self.realm}"><tuple id="lab"><status><basic>open</basic>'
            '</status><note>VoIP Portal lab</note><contact priority="0.8">'
            f'{self._contact(transport)}</contact></tuple></presence>'
        )
        contact_uri = extract_uri(msg.get("Contact")) or f"sip:portal@{addr[0]}:{addr[1]}"
        if contact_uri.lower().startswith("sips") or "transport=tls" in contact_uri.lower():
            # We do not terminate TLS in the lab; still notify over the same TCP writer
            # when available, otherwise fall back to UDP.
            pass
        notify = sip.build_request(
            "NOTIFY", contact_uri,
            from_uri=extract_uri(msg.to_header) or f"sip:lab@{self.realm}",
            to_uri=extract_uri(msg.from_header) or f"sip:portal@{addr[0]}",
            call_id_value=msg.call_id,
            cseq=1,
            from_tag=server_tag,
            via_host=self.advertised_host,
            via_port=self.tcp_port if transport in {"tcp", "tls"} else self.udp_port,
            transport=transport,
            contact=self._contact(transport),
            to_tag_value=msg.from_tag or None,
            extra_headers={
                "Event": event,
                "Subscription-State": f"active;expires={msg.get('Expires', '300')}",
            },
            body=body,
            content_type="application/pidf+xml",
        )
        payload = notify.to_bytes()

        def send_notify() -> None:
            try:
                if writer is not None and transport in {"tcp", "tls"}:
                    writer.write(payload)
                else:
                    parsed = sip.parse_uri(contact_uri)
                    host = parsed.get("host") or addr[0]
                    port = parsed.get("port") or addr[1]
                    if self._udp_transport:
                        self._udp_transport.sendto(payload, (host, int(port)))
                self._count("notify_sent")
            except Exception:
                self._count("notify_failed")

        if self._loop:
            self._loop.call_later(0.15, send_notify)
        else:
            send_notify()

    # ------------------------------------------------------------------
    async def _handle_tcp_client(self, reader: asyncio.StreamReader,
                                 writer: asyncio.StreamWriter) -> None:
        addr = writer.get_extra_info("peername") or ("127.0.0.1", 0)
        self._count("tcp_connections")
        try:
            while True:
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except asyncio.IncompleteReadError:
                    break
                except asyncio.LimitOverrunError:
                    self._count("tcp_oversize")
                    break
                if not head.strip():
                    continue
                length = 0
                text = head.decode("utf-8", "replace")
                for line in text.replace("\r\n", "\n").split("\n"):
                    if ":" in line:
                        name, _, value = line.partition(":")
                        if name.strip().lower() in {"content-length", "l"}:
                            try:
                                length = int(value.strip())
                            except ValueError:
                                length = 0
                body = await reader.readexactly(length) if length else b""
                msg = SipMessage.parse(head + body)
                self.handle(msg, (addr[0], int(addr[1])),
                            lambda data: writer.write(data),
                            transport="tcp", writer=writer)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        except Exception:
            self._count("tcp_errors")
        finally:
            try:
                writer.close()
            except Exception:
                pass


class _UdpSipProtocol(asyncio.DatagramProtocol):
    def __init__(self, server: SipLabServer) -> None:
        self.server = server
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not data or data.strip() in {b"", b"\r\n", b"\n"}:
            return
        try:
            msg = SipMessage.parse(data)
        except Exception:
            self.server._count("parse_errors")
            return
        if not msg.start_line:
            return
        transport = self.server._udp_transport
        if transport:
            self.server.handle(msg, addr, lambda payload: transport.sendto(payload, addr),
                               transport="udp")

    def error_received(self, exc: Exception) -> None:
        self.server._count("udp_errors")


class _RtpEchoProtocol(asyncio.DatagramProtocol):
    def __init__(self, server: SipLabServer) -> None:
        self.server = server
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.server.rtp_packets += 1
        if self.transport and data:
            try:
                self.transport.sendto(data, addr)
            except Exception:
                pass
