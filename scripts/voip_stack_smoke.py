#!/usr/bin/env python3
"""Smoke test for the Dockerized Kamailio + FreeSWITCH demo stack.

Checks, over real SIP/UDP against the published host ports:

  1. OPTIONS to Kamailio  (host 5080) -> 200
  2. OPTIONS to FreeSWITCH (host 5070) -> 200
  3. Digest REGISTER for alice against Kamailio -> 200 (usrloc/MySQL)
  4. Authenticated INVITE to the conference room -> 200 OK + SDP
  5. ACK, then BYE -> 200

The script only uses the Python standard library.  It is intentionally
self-contained so it works on a clean Windows/Linux host without extra
SIP tooling.

Usage (from the repository root, with the stack up):

    python scripts/voip_stack_smoke.py
    python scripts/voip_stack_smoke.py --user bob --password bobpass
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import socket
import sys
import time
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Minimal SIP message helpers
# ---------------------------------------------------------------------------

@dataclass
class SipResponse:
    status: int
    reason: str
    headers: dict[str, list[str]] = field(default_factory=dict)
    body: str = ""

    def header(self, name: str) -> str:
        values = self.headers.get(name.lower())
        return values[0] if values else ""


def parse_response(data: bytes) -> SipResponse | None:
    text = data.decode("utf-8", "replace")
    head, _, body = text.partition("\r\n\r\n")
    lines = head.split("\r\n")
    if not lines or not lines[0].startswith("SIP/2.0 "):
        return None
    parts = lines[0].split(" ", 2)
    status = int(parts[1])
    reason = parts[2] if len(parts) > 2 else ""
    headers: dict[str, list[str]] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        headers.setdefault(name.strip().lower(), []).append(value.strip())
    return SipResponse(status, reason, headers, body)


def md5(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest()


def parse_digest_challenge(value: str) -> dict[str, str]:
    if value.lower().startswith("digest "):
        value = value[7:]
    out: dict[str, str] = {}
    for match in re.finditer(r'(\w+)=("([^"]*)"|[^,]+)', value):
        out[match.group(1).lower()] = match.group(3) if match.group(3) is not None else match.group(2)
    return out


class SipClient:
    def __init__(self, host: str, port: int, local_port: int, domain: str,
                 user: str, password: str) -> None:
        self.host = host
        self.port = port
        self.domain = domain
        self.user = user
        self.password = password
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", local_port))
        self.sock.settimeout(4.0)
        self.local_port = local_port
        self.call_id = f"voip-smoke-{os.getpid()}-{int(time.time())}@{host}"
        self.cseq = 1
        self.from_tag = f"smoke{os.getpid()}"
        self.branch_seq = 0

    def close(self) -> None:
        self.sock.close()

    def branch(self) -> str:
        self.branch_seq += 1
        return f"z9hG4bK{os.getpid()}{self.branch_seq:03d}"

    def send(self, payload: str) -> None:
        self.sock.sendto(payload.encode("utf-8"), (self.host, self.port))

    def recv_response(self, timeout: float = 4.0) -> SipResponse | None:
        self.sock.settimeout(timeout)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                return None
            response = parse_response(data)
            if response is not None:
                return response
        return None

    def send_request(self, method: str, request_uri: str, to: str,
                     extra_headers: list[str] | None = None,
                     body: str = "", wait: float = 4.0,
                     cseq: int | None = None,
                     routes: list[str] | None = None) -> SipResponse | None:
        if cseq is None:
            self.cseq += 1
            cseq = self.cseq
        else:
            self.cseq = max(self.cseq, cseq)
        self.last_cseq = cseq
        headers = [
            f"{method} {request_uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{self.local_port};branch={self.branch()};rport",
            "Max-Forwards: 70",
            f"From: <sip:{self.user}@{self.domain}>;tag={self.from_tag}",
            f"To: {to}",
            f"Call-ID: {self.call_id}",
            f"CSeq: {cseq} {method}",
            f"Contact: <sip:{self.user}@127.0.0.1:{self.local_port}>",
            "User-Agent: voip-stack-smoke",
        ]
        for route in (routes or []):
            headers.append(f"Route: {route}")
        headers.extend(extra_headers or [])
        if body:
            headers.append("Content-Type: application/sdp")
        headers.append(f"Content-Length: {len(body.encode('utf-8'))}")
        self.send("\r\n".join(headers) + "\r\n\r\n" + body)
        return self.recv_response(wait)

    def authorization(self, challenge: str, method: str, uri: str) -> str:
        params = parse_digest_challenge(challenge)
        realm = params.get("realm", self.domain)
        nonce = params.get("nonce", "")
        opaque = params.get("opaque")
        algorithm = params.get("algorithm", "MD5")
        qop_options = params.get("qop", "")
        qop = "auth" if "auth" in qop_options else ""
        nc = "00000001"
        cnonce = f"{os.getpid():08x}"

        ha1 = md5(f"{self.user}:{realm}:{self.password}")
        ha2 = md5(f"{method}:{uri}")
        if qop:
            response = md5(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")
        else:
            response = md5(f"{ha1}:{nonce}:{ha2}")

        fields = [
            f'username="{self.user}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
            f'response="{response}"',
            f"algorithm={algorithm}",
        ]
        if qop:
            fields += [f"qop={qop}", f"nc={nc}", f'cnonce="{cnonce}"']
        if opaque:
            fields.append(f'opaque="{opaque}"')
        return "Digest " + ", ".join(fields)

    def register(self) -> bool:
        uri = f"sip:{self.domain}"
        to = f"<sip:{self.user}@{self.domain}>"
        response = self.send_request("REGISTER", uri, to, ["Expires: 300"])
        if response is None:
            print("REGISTER: no response")
            return False
        if response.status in (401, 407):
            header = response.header("www-authenticate") or response.header("proxy-authenticate")
            if not header:
                print("REGISTER: challenge without WWW-Authenticate")
                return False
            auth = self.authorization(header, "REGISTER", uri)
            response = self.send_request("REGISTER", uri, to,
                                         ["Expires: 300", f"Authorization: {auth}"])
        if response is None:
            print("REGISTER: no response to authenticated request")
            return False
        print(f"REGISTER: {response.status} {response.reason}")
        return response.status == 200

    def invite_conference(self, room: str) -> dict | None:
        uri = f"sip:{room}@{self.domain}"
        to = f"<sip:{room}@{self.domain}>"
        sdp = (
            "v=0\r\n"
            f"o={self.user} 1 1 IN IP4 127.0.0.1\r\n"
            "s=voip-smoke\r\n"
            "c=IN IP4 127.0.0.1\r\n"
            "t=0 0\r\n"
            "m=audio 40002 RTP/AVP 0 8\r\n"
            "a=rtpmap:0 PCMU/8000\r\n"
            "a=rtpmap:8 PCMA/8000\r\n"
            "a=sendrecv\r\n"
        )
        response = self.send_request("INVITE", uri, to, body=sdp, wait=2.0)
        for _ in range(2):
            if response is not None and response.status in (401, 407):
                header = (response.header("proxy-authenticate")
                          or response.header("www-authenticate"))
                if not header:
                    print("INVITE: challenge without challenge header")
                    return None
                print(f"INVITE challenge: {header}")
                auth = self.authorization(header, "INVITE", uri)
                auth_name = "Proxy-Authorization" if "proxy" in header.lower() else "Authorization"
                response = self.send_request("INVITE", uri, to,
                                             [f"{auth_name}: {auth}"],
                                             body=sdp, wait=6.0)
            else:
                break

        if response is None:
            print("INVITE: no response")
            return None

        # Keep reading provisional responses until a final one arrives.
        for _ in range(8):
            if response.status >= 200:
                break
            nxt = self.recv_response(6.0)
            if nxt is None:
                print("INVITE: timed out waiting for final response")
                return None
            response = nxt

        print(f"INVITE {room}: {response.status} {response.reason}")
        if response.status != 200:
            return None

        to_header = response.header("to")
        match = re.search(r"tag=([^;>\s]+)", to_header)
        to_tag = match.group(1) if match else ""

        contact = response.header("contact")
        contact_match = re.search(r"<(sip:[^>]+)>", contact)
        contact_uri = contact_match.group(1) if contact_match else uri

        routes = [f"<{value}>" if not value.startswith("<") else value
                  for value in response.headers.get("record-route", [])]

        return {
            "to": f"{to};tag={to_tag}" if to_tag else to,
            "contact": contact_uri,
            "routes": routes,
            "cseq": self.last_cseq,
        }

    def ack(self, dialog: dict) -> None:
        self.send_request("ACK", dialog["contact"], dialog["to"],
                          cseq=dialog["cseq"], routes=dialog["routes"])

    def bye(self, dialog: dict) -> bool:
        response = self.send_request("BYE", dialog["contact"], dialog["to"],
                                     cseq=dialog["cseq"] + 1, routes=dialog["routes"])
        if response is None:
            print("BYE: no response")
            return False
        print(f"BYE: {response.status} {response.reason}")
        return response.status == 200


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def options_probe(host: str, port: int, label: str) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(3.0)
    call_id = f"options-{label}-{os.getpid()}@{host}"
    message = (
        f"OPTIONS sip:{host}:{port} SIP/2.0\r\n"
        f"Via: SIP/2.0/UDP 127.0.0.1:5099;branch=z9hG4bK{label}{os.getpid()};rport\r\n"
        "Max-Forwards: 70\r\n"
        f"From: <sip:probe@localhost>;tag={label}{os.getpid()}\r\n"
        f"To: <sip:{host}:{port}>\r\n"
        f"Call-ID: {call_id}\r\n"
        "CSeq: 1 OPTIONS\r\n"
        "Contact: <sip:probe@127.0.0.1:5099>\r\n"
        "Content-Length: 0\r\n\r\n"
    )
    try:
        sock.sendto(message.encode(), (host, port))
        data, _ = sock.recvfrom(65535)
        response = parse_response(data)
        if response is None:
            print(f"OPTIONS {label}: unparseable response")
            return False
        print(f"OPTIONS {label}: {response.status} {response.reason}")
        return response.status == 200
    except socket.timeout:
        print(f"OPTIONS {label}: TIMEOUT")
        return False
    finally:
        sock.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--proxy-port", type=int, default=5080)
    parser.add_argument("--fs-port", type=int, default=5070)
    parser.add_argument("--domain", default="voip.local")
    parser.add_argument("--user", default="alice")
    parser.add_argument("--password", default="alicepass")
    parser.add_argument("--room", default="3000")
    parser.add_argument("--local-port", type=int, default=5098)
    args = parser.parse_args()

    results: list[tuple[str, bool]] = []
    results.append(("kamailio OPTIONS", options_probe(args.host, args.proxy_port, "kamailio")))
    results.append(("freeswitch OPTIONS", options_probe(args.host, args.fs_port, "freeswitch")))

    client = SipClient(args.host, args.proxy_port, args.local_port, args.domain,
                       args.user, args.password)
    try:
        results.append(("digest REGISTER", client.register()))
        dialog = client.invite_conference(args.room)
        results.append(("conference INVITE", dialog is not None))
        if dialog is not None:
            client.ack(dialog)
            time.sleep(1.0)
            results.append(("conference BYE", client.bye(dialog)))
    finally:
        client.close()

    print()
    failed = 0
    for label, ok in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {label}")
        if not ok:
            failed += 1
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
