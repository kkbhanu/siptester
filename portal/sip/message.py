"""A dependency-free SIP message model: parse, build, inspect, redact."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from typing import Any

COMPACT = {
    "v": "Via",
    "f": "From",
    "t": "To",
    "i": "Call-ID",
    "m": "Contact",
    "l": "Content-Length",
    "c": "Content-Type",
    "e": "Content-Encoding",
    "s": "Subject",
    "k": "Supported",
    "o": "Event",
    "r": "Refer-To",
    "b": "Referred-By",
    "x": "Session-Expires",
    "u": "Allow-Events",
}

SECRET_HEADERS = {"authorization", "proxy-authorization", "www-authenticate",
                  "proxy-authenticate"}

CRLF = "\r\n"


def canon(name: str) -> str:
    low = name.strip().lower()
    return COMPACT.get(low, name.strip())


def token(n: int = 10) -> str:
    return secrets.token_hex(n)


def branch() -> str:
    return "z9hG4bK" + token(8)


def tag() -> str:
    return token(6)


def call_id(host: str = "portal") -> str:
    return f"{token(12)}@{host or 'portal'}"


def parse_uri(uri: str) -> dict[str, Any]:
    """Small SIP URI parser sufficient for testing."""
    original = (uri or "").strip().strip("<>")
    scheme = "sip"
    if original.lower().startswith("sips:"):
        scheme = "sips"
        rest = original[5:]
    elif original.lower().startswith("sip:"):
        rest = original[4:]
    else:
        rest = original
    params: dict[str, str] = {}
    if ";" in rest:
        rest, _, raw_params = rest.partition(";")
        for part in raw_params.split(";"):
            if not part:
                continue
            key, _, value = part.partition("=")
            params[key.lower()] = value
    headers: dict[str, str] = {}
    if "?" in rest:
        rest, _, raw_headers = rest.partition("?")
        for part in raw_headers.split("&"):
            key, _, value = part.partition("=")
            headers[key.lower()] = value
    user = ""
    hostport = rest
    if "@" in rest:
        user, _, hostport = rest.rpartition("@")
    port = None
    if hostport.startswith("["):
        host, _, tail = hostport[1:].partition("]")
        if tail.startswith(":"):
            port = int(tail[1:]) if tail[1:].isdigit() else None
    elif ":" in hostport:
        host, _, port_text = hostport.rpartition(":")
        port = int(port_text) if port_text.isdigit() else None
    else:
        host = hostport
    return {"scheme": scheme, "user": user, "host": host, "port": port,
            "params": params, "headers": headers, "original": original}


def uri_user(uri: str) -> str:
    try:
        return parse_uri(uri)["user"]
    except Exception:
        return ""


def uri_host(uri: str) -> str:
    try:
        return parse_uri(uri)["host"]
    except Exception:
        return ""


def parse_challenge(value: str) -> dict[str, str]:
    """Parse a WWW-Authenticate/Proxy-Authenticate or Authorization header."""
    params: dict[str, str] = {}
    for match in re.finditer(r'([\w-]+)\s*=\s*(?:"([^"]*)"|([^,\s]+))', value or ""):
        params[match.group(1).lower()] = (
            match.group(2) if match.group(2) is not None else match.group(3))
    return params


def extract_uri(header_value: str) -> str:
    """Return the URI inside a From/To/Contact/Route header value."""
    match = re.search(r"<([^>]+)>", header_value or "")
    if match:
        return match.group(1).strip()
    return (header_value or "").split(";")[0].strip()


@dataclass
class SipMessage:
    start_line: str = ""
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""

    # ------------------------------------------------------------------
    @classmethod
    def parse(cls, data: bytes | str) -> "SipMessage":
        if isinstance(data, str):
            raw = data.encode("utf-8", "replace")
        else:
            raw = data
        if b"\r\n\r\n" in raw:
            head, _, body = raw.partition(b"\r\n\r\n")
        elif b"\n\n" in raw:
            head, _, body = raw.partition(b"\n\n")
        else:
            head, body = raw, b""
        text = head.decode("utf-8", "replace").replace("\r\n", "\n")
        lines = text.split("\n")
        start = lines[0].strip() if lines else ""
        headers: list[tuple[str, str]] = []
        for line in lines[1:]:
            if not line:
                continue
            if line[:1] in {" ", "\t"} and headers:
                name, value = headers[-1]
                headers[-1] = (name, value + " " + line.strip())
                continue
            if ":" not in line:
                continue
            name, _, value = line.partition(":")
            headers.append((canon(name), value.strip()))
        # Honor Content-Length when extra bytes are present.
        length = None
        for name, value in headers:
            if name.lower() == "content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    pass
        if length is not None and length >= 0:
            body = body[:length]
        return cls(start_line=start, headers=headers, body=body)

    # ------------------------------------------------------------------
    @property
    def is_request(self) -> bool:
        return not self.start_line.upper().startswith("SIP/2.0")

    @property
    def is_response(self) -> bool:
        return self.start_line.upper().startswith("SIP/2.0")

    @property
    def method(self) -> str:
        if self.is_request:
            return self.start_line.split(" ", 1)[0].upper()
        return self.cseq.split(" ")[-1].upper() if self.cseq else ""

    @property
    def status(self) -> int | None:
        parts = self.start_line.split(" ", 2)
        if len(parts) >= 2 and parts[1].isdigit():
            return int(parts[1])
        return None

    @property
    def reason(self) -> str:
        parts = self.start_line.split(" ", 2)
        return parts[2] if len(parts) > 2 else ""

    def get(self, name: str, default: str = "") -> str:
        low = name.lower()
        for hname, value in self.headers:
            if hname.lower() == low:
                return value
        return default

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [value for hname, value in self.headers if hname.lower() == low]

    def set(self, name: str, value: str) -> None:
        low = name.lower()
        for i, (hname, _) in enumerate(self.headers):
            if hname.lower() == low:
                self.headers[i] = (canon(name), value)
                return
        self.headers.append((canon(name), value))

    def add(self, name: str, value: str) -> None:
        self.headers.append((canon(name), value))

    def remove(self, name: str) -> None:
        low = name.lower()
        self.headers = [(h, v) for h, v in self.headers if h.lower() != low]

    def header_param(self, name: str, param: str, default: str = "") -> str:
        value = self.get(name)
        if not value:
            return default
        # Ignore parameters inside quoted strings / angle brackets.
        match = re.search(rf";\s*{re.escape(param)}\s*=\s*([^;,\s]+)", value, re.I)
        if match:
            return match.group(1).strip('"')
        if re.search(rf";\s*{re.escape(param)}(?:\s*[;,=]|$)", value, re.I):
            return "true"
        return default

    @property
    def cseq(self) -> str:
        return self.get("CSeq")

    @property
    def cseq_number(self) -> int:
        try:
            return int(self.cseq.split(" ")[0])
        except Exception:
            return 0

    @property
    def cseq_method(self) -> str:
        parts = self.cseq.split(" ")
        return parts[-1].upper() if len(parts) > 1 else ""

    @property
    def call_id(self) -> str:
        return self.get("Call-ID")

    @property
    def from_header(self) -> str:
        return self.get("From")

    @property
    def to_header(self) -> str:
        return self.get("To")

    @property
    def from_tag(self) -> str:
        return self.header_param("From", "tag")

    @property
    def to_tag(self) -> str:
        return self.header_param("To", "tag")

    @property
    def body_text(self) -> str:
        ctype = self.get("Content-Type").lower()
        if not self.body:
            return ""
        if any(x in ctype for x in ("text", "xml", "json", "sdp", "application/sdp",
                                    "pidf", "simple-message-summary", "sipfrag")):
            return self.body.decode("utf-8", "replace")
        return self.body.decode("latin-1", "replace")

    # ------------------------------------------------------------------
    def to_bytes(self) -> bytes:
        body = self.body or b""
        has_length = any(name.lower() == "content-length" for name, _ in self.headers)
        headers = list(self.headers)
        if not has_length:
            headers.append(("Content-Length", str(len(body))))
        elif any(name.lower() == "content-length" and value.strip() != str(len(body))
                 for name, value in headers):
            headers = [(name, str(len(body)) if name.lower() == "content-length" else value)
                       for name, value in headers]
        head = self.start_line + CRLF + "".join(f"{n}: {v}{CRLF}" for n, v in headers)
        return head.encode("utf-8", "replace") + CRLF.encode() + body

    def to_text(self) -> str:
        return self.to_bytes().decode("utf-8", "replace")

    # ------------------------------------------------------------------
    def redacted_headers(self) -> list[list[str]]:
        out: list[list[str]] = []
        for name, value in self.headers:
            if name.lower() in SECRET_HEADERS:
                out.append([name, "*** redacted ***"])
            else:
                out.append([name, value])
        return out

    def summary(self, max_body: int = 12000) -> dict[str, Any]:
        body = self.body_text
        if len(body) > max_body:
            body = body[:max_body] + "\n… truncated …"
        raw = self.to_text()
        # Redact credentials in the raw copy shown in the UI.
        for name, value in self.headers:
            if name.lower() in SECRET_HEADERS:
                raw = raw.replace(f"{name}: {value}", f"{name}: *** redacted ***")
        if len(raw) > max_body:
            raw = raw[:max_body] + "\n… truncated …"
        return {
            "kind": "request" if self.is_request else "response",
            "method": self.method if self.is_request else None,
            "status": self.status if self.is_response else None,
            "reason": self.reason if self.is_response else "",
            "start_line": self.start_line,
            "call_id": self.call_id,
            "cseq": self.cseq,
            "from": self.from_header,
            "to": self.to_header,
            "via": self.get("Via"),
            "contact": self.get("Contact"),
            "content_type": self.get("Content-Type"),
            "body": body,
            "headers": self.redacted_headers(),
            "raw": raw,
            "size": len(self.to_bytes()),
        }


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

ALLOW = "INVITE, ACK, CANCEL, BYE, OPTIONS, REGISTER, SUBSCRIBE, NOTIFY, PUBLISH, MESSAGE, REFER, INFO, UPDATE, PRACK"


def build_request(method: str, uri: str, *, from_uri: str, to_uri: str,
                  call_id_value: str, cseq: int, from_tag: str,
                  via_host: str, via_port: int, transport: str = "udp",
                  branch_value: str | None = None, contact: str = "",
                  to_tag_value: str | None = None,
                  extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
                  body: bytes | str = b"", content_type: str = "",
                  max_forwards: int = 70, user_agent: str = "VoIPPortal/1.0",
                  route_set: list[str] | None = None) -> SipMessage:
    transport_token = {"udp": "UDP", "tcp": "TCP", "tls": "TLS"}.get(
        (transport or "udp").lower(), "UDP")
    b = branch_value or branch()
    to_value = f"<{to_uri}>"
    if to_tag_value:
        to_value += f";tag={to_tag_value}"
    via = f"SIP/2.0/{transport_token} {via_host}:{via_port};branch={b};rport"
    headers: list[tuple[str, str]] = [
        ("Via", via),
        ("Max-Forwards", str(max_forwards)),
        ("From", f"<{from_uri}>;tag={from_tag}"),
        ("To", to_value),
        ("Call-ID", call_id_value),
        ("CSeq", f"{cseq} {method.upper()}"),
    ]
    if contact:
        headers.append(("Contact", f"<{contact}>"))
    headers.extend([("User-Agent", user_agent), ("Allow", ALLOW),
                    ("Supported", "path, replaces, outbound")])
    for route in route_set or []:
        headers.append(("Route", f"<{route}>"))
    if content_type:
        headers.append(("Content-Type", content_type))
    if isinstance(body, str):
        body = body.encode("utf-8")
    headers.append(("Content-Length", str(len(body))))
    if extra_headers:
        items = extra_headers.items() if isinstance(extra_headers, dict) else extra_headers
        for name, value in items:
            if value is None:
                continue
            # Replace an existing header of the same name (except multi-value ones).
            low = name.lower()
            if low in {"route", "record-route", "via", "contact"}:
                headers.append((name, value))
            else:
                headers = [(n, v) for n, v in headers if n.lower() != low]
                headers.append((name, value))
    return SipMessage(start_line=f"{method.upper()} {uri} SIP/2.0",
                      headers=headers, body=body)


def build_response(request: SipMessage, status: int, reason: str, *,
                   to_tag_value: str | None = None, body: bytes | str = b"",
                   content_type: str = "", extra_headers: dict[str, str] | None = None,
                   contact: str = "") -> SipMessage:
    if isinstance(body, str):
        body = body.encode("utf-8")
    headers: list[tuple[str, str]] = []
    for name in ("Via", "From", "To", "Call-ID", "CSeq"):
        value = request.get(name)
        if not value:
            continue
        if name == "To" and to_tag_value and "tag=" not in value:
            value += f";tag={to_tag_value}"
        headers.append((name, value))
    if contact:
        headers.append(("Contact", contact))
    headers.append(("Server", "VoIPPortal-Lab/1.0"))
    headers.append(("Allow", ALLOW))
    if content_type:
        headers.append(("Content-Type", content_type))
    for name, value in (extra_headers or {}).items():
        headers.append((name, value))
    headers.append(("Content-Length", str(len(body))))
    return SipMessage(start_line=f"SIP/2.0 {status} {reason}", headers=headers, body=body)


def build_ack(invite: SipMessage, response: SipMessage, *, target_uri: str,
              via_host: str, via_port: int, transport: str,
              branch_value: str | None = None, route_set: list[str] | None = None,
              from_tag: str | None = None, to_tag: str | None = None) -> SipMessage:
    """ACK for a 2xx (new branch, target = Contact) or non-2xx (same branch)."""
    from_header = invite.from_header
    if from_tag and "tag=" not in from_header:
        from_header += f";tag={from_tag}"
    to_header = response.to_header
    if to_tag and "tag=" not in to_header:
        to_header += f";tag={to_tag}"
    headers: list[tuple[str, str]] = [
        ("Via", f"SIP/2.0/{transport.upper()} {via_host}:{via_port};branch="
                f"{branch_value or branch()};rport"),
        ("Max-Forwards", "70"),
        ("From", from_header),
        ("To", to_header),
        ("Call-ID", invite.call_id),
        ("CSeq", f"{invite.cseq_number} ACK"),
    ]
    for route in route_set or []:
        headers.append(("Route", f"<{route}>"))
    headers.append(("Content-Length", "0"))
    return SipMessage(start_line=f"ACK {target_uri} SIP/2.0", headers=headers)


def sdp_body(local_ip: str, rtp_port: int, session_id: int | None = None,
             codecs: list[str] | None = None, direction: str = "sendrecv") -> str:
    codecs = codecs or ["0", "8", "101"]
    sid = session_id or secrets.randbelow(2**31)
    lines = [
        "v=0",
        f"o=- {sid} {sid} IN IP4 {local_ip}",
        "s=VoIP Operations Portal",
        f"c=IN IP4 {local_ip}",
        "t=0 0",
        f"m=audio {rtp_port} RTP/AVP {' '.join(codecs)}",
    ]
    mapping = {"0": "PCMU/8000", "8": "PCMA/8000", "9": "G722/8000",
               "18": "G729/8000", "101": "telephone-event/8000",
               "111": "opus/48000/2"}
    for code in codecs:
        if code in mapping:
            lines.append(f"a=rtpmap:{code} {mapping[code]}")
    if "101" in codecs:
        lines.append("a=fmtp:101 0-16")
    lines.append(f"a={direction}")
    return CRLF.join(lines) + CRLF


def parse_sdp(body: str) -> dict[str, Any]:
    out: dict[str, Any] = {"connection": None, "media": [], "attributes": []}
    current: dict[str, Any] | None = None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if line.startswith("c="):
            parts = line[2:].split()
            if len(parts) >= 3:
                out["connection"] = parts[2]
        elif line.startswith("m="):
            parts = line[2:].split()
            if len(parts) >= 2 and parts[1].isdigit():
                current = {"type": parts[0], "port": int(parts[1]),
                           "protocol": parts[2] if len(parts) > 2 else "",
                           "formats": parts[3:]}
                out["media"].append(current)
        elif line.startswith("a="):
            out["attributes"].append(line[2:])
    return out
