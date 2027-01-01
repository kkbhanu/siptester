"""Live SIP/RTP capture: HEP v3 listener and plain UDP mirror."""

from __future__ import annotations

import ipaddress
import socket
import struct
import threading
import time
from collections import Counter, deque
from typing import Any

from .sip.message import SipMessage


def _parse_hep(data: bytes) -> dict[str, Any] | None:
    if len(data) < 54 or data[:4] != b"HEP3":
        return None
    total = struct.unpack("!H", data[4:6])[0]
    if total > len(data):
        return None
    family = data[6]
    ip_proto = data[7]
    if family == 2:
        src = str(ipaddress.IPv4Address(data[8:12]))
        dst = str(ipaddress.IPv4Address(data[24:28]))
    elif family == 10:
        src = str(ipaddress.IPv6Address(data[8:24]))
        dst = str(ipaddress.IPv6Address(data[24:40]))
    else:
        src, dst = "", ""
    sport, dport = struct.unpack("!HH", data[40:44])
    ts_sec, ts_usec = struct.unpack("!II", data[44:52])
    proto_type = data[52]
    payload_type = data[53]
    transport = {0: "udp", 1: "tcp", 2: "tls", 3: "sctp"}.get(proto_type, "udp")
    offset = 54
    payload = b""
    while offset + 6 <= min(total, len(data)):
        vendor, ctype, clen = struct.unpack("!HHH", data[offset:offset + 6])
        if clen < 6:
            break
        chunk = data[offset + 6:offset + clen]
        if ctype == 0x0001:
            payload = chunk
            break
        offset += (clen + 3) & ~3
    if not payload:
        return None
    return {
        "src": src, "dst": dst, "sport": sport, "dport": dport,
        "ts": ts_sec + ts_usec / 1_000_000,
        "transport": transport, "ip_proto": "udp" if ip_proto == 17 else "tcp",
        "payload_type": payload_type, "payload": payload,
    }


def _looks_sip(data: bytes) -> bool:
    head = data[:96].upper()
    if head.startswith(b"SIP/2.0"):
        return True
    for method in (b"INVITE", b"ACK", b"BYE", b"CANCEL", b"OPTIONS", b"REGISTER",
                   b"SUBSCRIBE", b"NOTIFY", b"PUBLISH", b"MESSAGE", b"REFER",
                   b"INFO", b"UPDATE"):
        if head.startswith(method + b" "):
            return True
    return False


def _rtp_info(payload: bytes) -> dict[str, Any] | None:
    if len(payload) < 12 or payload[0] >> 6 != 2:
        return None
    seq, ts, ssrc = struct.unpack("!HII", payload[2:12])
    pt = payload[1] & 0x7F
    return {"seq": seq, "rtp_ts": ts, "ssrc": f"0x{ssrc:08x}", "pt": pt,
            "size": len(payload)}


class CaptureManager:
    def __init__(self) -> None:
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self.mode = "hep"
        self.port = 9060
        self.running = False
        self.error: str | None = None
        self.started_at: float | None = None
        self.counts: Counter[str] = Counter()
        self.messages: deque[dict[str, Any]] = deque(maxlen=8000)
        self._next_id = 1

    # ------------------------------------------------------------------
    def start(self, mode: str = "hep", port: int | None = None, bind: str = "0.0.0.0") -> dict[str, Any]:
        self.stop()
        mode = "mirror" if str(mode).lower() in {"mirror", "udp", "plain"} else "hep"
        self.mode = mode
        self.port = int(port or (9060 if mode == "hep" else 9062))
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((bind, self.port))
        except OSError as exc:
            sock.close()
            raise RuntimeError(f"cannot bind {bind}:{self.port}: {exc}") from exc
        sock.settimeout(0.4)
        self._sock = sock
        self._stop.clear()
        self.running = True
        self.error = None
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._loop, name="sip-capture", daemon=True)
        self._thread.start()
        return self.state(include_messages=False)

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None
        self.running = False
        return self.state(include_messages=False)

    def reset(self) -> None:
        with self._lock:
            self.messages.clear()
            self.counts.clear()
            self._next_id = 1

    # ------------------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if not sock:
                break
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self._handle(data, addr)
            except Exception:
                self.counts["errors"] += 1

    def _handle(self, data: bytes, addr: tuple[str, int]) -> None:
        with self._lock:
            self.counts["datagrams"] += 1
            self.counts["bytes"] += len(data)
        if self.mode == "hep":
            parsed = _parse_hep(data)
            if not parsed:
                self.counts["bad_hep"] += 1
                return
            self.counts["hep"] += 1
            payload = parsed["payload"]
            src, dst = parsed["src"], parsed["dst"]
            sport, dport = parsed["sport"], parsed["dport"]
            ts = parsed["ts"] or time.time()
            transport = parsed["transport"]
            payload_type = parsed["payload_type"]
        else:
            payload = data
            src, sport = addr
            dst, dport = "", 0
            ts = time.time()
            transport = "udp"
            payload_type = 0

        if _looks_sip(payload):
            try:
                msg = SipMessage.parse(payload)
            except Exception:
                self.counts["parse_errors"] += 1
                return
            entry = {
                "id": self._next_id,
                "ts": ts,
                "src": src, "sport": sport, "dst": dst, "dport": dport,
                "transport": transport, "kind": "sip",
                "call_id": msg.call_id,
                "cseq": msg.cseq,
                "method": msg.method if msg.is_request else None,
                "status": msg.status if msg.is_response else None,
                "reason": msg.reason,
                "from": msg.from_header,
                "to": msg.to_header,
                "summary": msg.summary(max_body=6000),
            }
            self._next_id += 1
            with self._lock:
                self.messages.append(entry)
                self.counts["sip"] += 1
        else:
            info = _rtp_info(payload)
            if not info:
                self.counts["unknown"] += 1
                return
            entry = {
                "id": self._next_id,
                "ts": ts,
                "src": src, "sport": sport, "dst": dst, "dport": dport,
                "transport": transport, "kind": "rtp",
                "rtp": info,
            }
            self._next_id += 1
            with self._lock:
                self.messages.append(entry)
                self.counts["rtp"] += 1

    # ------------------------------------------------------------------
    def state(self, include_messages: bool = False, since: int = 0) -> dict[str, Any]:
        with self._lock:
            messages = [m for m in self.messages if m["id"] > int(since or 0)]
            calls: dict[str, dict[str, Any]] = {}
            for msg in messages:
                if msg["kind"] != "sip" or not msg.get("call_id"):
                    continue
                call = calls.setdefault(msg["call_id"], {
                    "call_id": msg["call_id"], "messages": 0,
                    "first": msg["ts"], "last": msg["ts"],
                    "method": None, "status": None,
                })
                call["messages"] += 1
                call["last"] = msg["ts"]
                if msg.get("method"):
                    call["method"] = call["method"] or msg["method"]
                if msg.get("status") and msg["status"] >= 200:
                    call["status"] = msg["status"]
            out = {
                "running": self.running,
                "mode": self.mode,
                "port": self.port,
                "started_at": self.started_at,
                "counts": dict(self.counts),
                "buffered": len(self.messages),
                "next_id": self._next_id,
                "calls": list(calls.values())[-50:],
            }
            if include_messages:
                out["messages"] = messages[-2000:]
            return out


HEP_CONFIG_SNIPPETS = {
    "kamailio": (
        "# kamailio.cfg — HEP capture to VoIP Portal\n"
        "loadmodule \"siptrace.so\"\n"
        "modparam(\"siptrace\", \"hep_uri\", \"udp:PORTAL_HOST:9060\")\n"
        "modparam(\"siptrace\", \"trace_flag\", 22)\n"
        "# inside request_route, after basic sanity checks:\n"
        "#   setflag(22);\n"
        "#   sip_trace();\n"
        "# For RTP: load rtpengine with hep or use heplify on the media node.\n"
    ),
    "freeswitch": (
        "# FreeSWITCH HEP (mod_hep) or heplify\n"
        "# heplify -i any -s PORTAL_HOST:9060 -hs PORTAL_HOST:9060 -m SIP -dd\n"
        "# Or run heplify on the FreeSWITCH host to capture SIP + RTP locally.\n"
    ),
    "mirror": (
        "# Plain UDP mirror mode listens on 9062. Examples:\n"
        "#   socat -u UDP4-RECVFROM:5060,reuseaddr,fork UDP4-SENDTO:PORTAL_HOST:9062\n"
        "#   iptables TEE / switch port mirroring toward the portal host\n"
        "# Any packet that is not SIP is treated as RTP and summarized.\n"
    ),
}
