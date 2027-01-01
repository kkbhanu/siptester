"""PCAP / PCAPNG reader and SIP + RTP traffic analyzer (standard library only)."""

from __future__ import annotations

import ipaddress
import math
import struct
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

from .sip.message import SipMessage

SIP_METHODS = {b"INVITE", b"ACK", b"BYE", b"CANCEL", b"OPTIONS", b"REGISTER",
               b"SUBSCRIBE", b"NOTIFY", b"PUBLISH", b"MESSAGE", b"REFER", b"INFO",
               b"UPDATE", b"PRACK"}
SIP_PORTS = {5060, 5061, 5070, 5080, 5081, 5090, 8060, 9060}

CLOCK_RATES = {0: 8000, 3: 8000, 4: 8000, 8: 8000, 9: 8000, 18: 8000,
               101: 8000, 102: 8000, 111: 48000, 112: 48000, 113: 48000,
               114: 90000, 115: 90000, 116: 90000, 117: 90000, 118: 90000}
PAYLOAD_NAMES = {0: "PCMU", 3: "GSM", 4: "G723", 8: "PCMA", 9: "G722",
                 18: "G729", 101: "telephone-event", 111: "opus",
                 114: "MPV", 115: "MP2T", 116: "MP4V"}


# ---------------------------------------------------------------------------
# Packet reading
# ---------------------------------------------------------------------------

def _looks_sip(data: bytes) -> bool:
    if len(data) < 8:
        return False
    head = data[:96].upper()
    if head.startswith(b"SIP/2.0"):
        return True
    for method in SIP_METHODS:
        if head.startswith(method + b" "):
            return True
    return b"SIP/2.0" in head[:24]


def _parse_ipv4(data: bytes) -> dict[str, Any] | None:
    if len(data) < 20:
        return None
    version = data[0] >> 4
    if version != 4:
        return None
    ihl = (data[0] & 0x0F) * 4
    if ihl < 20 or len(data) < ihl:
        return None
    total = struct.unpack("!H", data[2:4])[0]
    proto = data[9]
    src = str(ipaddress.IPv4Address(data[12:16]))
    dst = str(ipaddress.IPv4Address(data[16:20]))
    frag = struct.unpack("!H", data[6:8])[0]
    offset = (frag & 0x1FFF) * 8
    more = bool(frag & 0x2000)
    if offset != 0:
        return {"skip": True, "reason": "ip-fragment"}
    payload = data[ihl:total] if total >= ihl else data[ihl:]
    return {"src": src, "dst": dst, "proto": proto, "payload": payload,
            "fragmented": more}


def _parse_ipv6(data: bytes) -> dict[str, Any] | None:
    if len(data) < 40:
        return None
    if data[0] >> 4 != 6:
        return None
    payload_len = struct.unpack("!H", data[4:6])[0]
    next_header = data[6]
    src = str(ipaddress.IPv6Address(data[8:24]))
    dst = str(ipaddress.IPv6Address(data[24:40]))
    offset = 40
    end = min(len(data), 40 + payload_len)
    # Walk extension headers (bounded).
    for _ in range(8):
        if next_header in {0, 43, 60}:
            if offset + 2 > end:
                return None
            hdr_len = (data[offset + 1] + 1) * 8
            next_header = data[offset]
            offset += hdr_len
        elif next_header == 44:
            if offset + 8 > end:
                return None
            frag = struct.unpack("!H", data[offset + 2:offset + 4])[0]
            if (frag & 0xFFF8) != 0:
                return {"skip": True, "reason": "ipv6-fragment"}
            next_header = data[offset]
            offset += 8
        elif next_header == 51:
            if offset + 2 > end:
                return None
            hdr_len = (data[offset + 1] + 2) * 4
            next_header = data[offset]
            offset += hdr_len
        else:
            break
    return {"src": src, "dst": dst, "proto": next_header,
            "payload": data[offset:end], "fragmented": False}


def _parse_transport(ip: dict[str, Any]) -> dict[str, Any] | None:
    proto = ip["proto"]
    data = ip["payload"]
    if proto == 17 and len(data) >= 8:
        sport, dport, length = struct.unpack("!HHH", data[:6])
        payload = data[8:length] if length >= 8 else data[8:]
        return {"ip_proto": "udp", "sport": sport, "dport": dport, "payload": payload}
    if proto == 6 and len(data) >= 20:
        sport, dport = struct.unpack("!HH", data[:4])
        seq = struct.unpack("!I", data[4:8])[0]
        offset = (data[12] >> 4) * 4
        flags = data[13]
        payload = data[offset:]
        return {"ip_proto": "tcp", "sport": sport, "dport": dport,
                "seq": seq, "flags": flags, "payload": payload}
    return None


def _parse_link(linktype: int, data: bytes) -> dict[str, Any] | None:
    if linktype == 1:  # Ethernet
        if len(data) < 14:
            return None
        ethertype = struct.unpack("!H", data[12:14])[0]
        offset = 14
        while ethertype in {0x8100, 0x88A8, 0x9100}:
            if len(data) < offset + 4:
                return None
            ethertype = struct.unpack("!H", data[offset + 2:offset + 4])[0]
            offset += 4
        if ethertype == 0x0800:
            return _parse_ipv4(data[offset:])
        if ethertype == 0x86DD:
            return _parse_ipv6(data[offset:])
        return None
    if linktype == 113:  # Linux SLL
        if len(data) < 16:
            return None
        proto = struct.unpack("!H", data[14:16])[0]
        if proto == 0x0800:
            return _parse_ipv4(data[16:])
        if proto == 0x86DD:
            return _parse_ipv6(data[16:])
        return None
    if linktype == 276:  # Linux SLL2
        if len(data) < 20:
            return None
        proto = struct.unpack("!H", data[0:2])[0]
        if proto == 0x0800:
            return _parse_ipv4(data[20:])
        if proto == 0x86DD:
            return _parse_ipv6(data[20:])
        return None
    if linktype in {0, 108}:  # NULL / LOOP
        if len(data) < 4:
            return None
        family_le = struct.unpack("<I", data[:4])[0]
        family = family_le if family_le < 100 else struct.unpack(">I", data[:4])[0]
        if family == 2:
            return _parse_ipv4(data[4:])
        if family in {10, 24, 28, 30}:
            return _parse_ipv6(data[4:])
        return None
    if linktype in {12, 101}:  # RAW
        if not data:
            return None
        if data[0] >> 4 == 4:
            return _parse_ipv4(data)
        if data[0] >> 4 == 6:
            return _parse_ipv6(data)
        return None
    if linktype == 228:
        return _parse_ipv4(data)
    if linktype == 229:
        return _parse_ipv6(data)
    return None


def iter_packets(path: str | Path) -> Iterator[dict[str, Any]]:
    """Yield decoded packets from PCAP or PCAPNG files."""
    with open(path, "rb") as fh:
        magic = fh.read(4)
        if not magic:
            return
        if magic == b"\x0a\x0d\x0d\x0a":
            yield from _iter_pcapng(fh)
        elif magic in {b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4",
                       b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"}:
            yield from _iter_pcap(fh, magic)
        else:
            raise ValueError("not a PCAP or PCAPNG file (bad magic)")


def _iter_pcap(fh, magic: bytes) -> Iterator[dict[str, Any]]:
    little = magic in {b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"}
    nano = magic in {b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"}
    endian = "<" if little else ">"
    rest = fh.read(20)
    if len(rest) < 20:
        return
    linktype = struct.unpack(endian + "I", rest[16:20])[0]
    while True:
        header = fh.read(16)
        if len(header) < 16:
            break
        ts_sec, ts_frac, incl, orig = struct.unpack(endian + "IIII", header)
        data = fh.read(incl)
        if len(data) < incl:
            break
        ts = ts_sec + ts_frac / (1e9 if nano else 1e6)
        packet = _decode(linktype, data, ts, orig)
        if packet is not None:
            yield packet


def _read_options(data: bytes, endian: str) -> list[tuple[int, bytes]]:
    options: list[tuple[int, bytes]] = []
    offset = 0
    while offset + 4 <= len(data):
        code, length = struct.unpack(endian + "HH", data[offset:offset + 4])
        offset += 4
        if code == 0 or length == 0:
            if code == 0:
                break
            continue
        value = data[offset:offset + length]
        offset += (length + 3) & ~3
        options.append((code, value))
    return options


def _iter_pcapng(fh) -> Iterator[dict[str, Any]]:
    fh.seek(0)
    endian = "<"
    interfaces: list[dict[str, Any]] = []
    while True:
        raw = fh.read(8)
        if len(raw) < 8:
            break
        block_type = struct.unpack("<I", raw[:4])[0]
        if block_type == 0x0A0D0D0A:
            bom = fh.read(4)
            if len(bom) < 4:
                break
            endian = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            length = struct.unpack(endian + "I", raw[4:8])[0]
            if length < 12:
                break
            rest = fh.read(length - 12)
            interfaces = []
            continue
        length = struct.unpack(endian + "I", raw[4:8])[0]
        if length < 12 or length > 64 * 1024 * 1024:
            break
        body = fh.read(length - 8)
        if len(body) < length - 8:
            break
        body = body[:-4]  # trailing length
        btype = block_type
        if btype == 1 and len(body) >= 8:  # Interface Description Block
            linktype, _reserved, _snaplen = struct.unpack(endian + "HHI", body[:8])
            tsresol = 1_000_000.0
            for code, value in _read_options(body[8:], endian):
                if code == 9 and value:
                    raw_res = value[0]
                    tsresol = float(2 ** (raw_res & 0x7F)) if raw_res & 0x80 else float(10 ** raw_res)
            interfaces.append({"linktype": linktype, "tsresol": tsresol})
        elif btype == 6 and len(body) >= 20:  # Enhanced Packet Block
            iface_id, ts_high, ts_low, caplen, origlen = struct.unpack(
                endian + "IIIII", body[:20])
            if iface_id >= len(interfaces):
                continue
            iface = interfaces[iface_id]
            data = body[20:20 + caplen]
            ts_units = (ts_high << 32) | ts_low
            ts = ts_units / iface["tsresol"]
            packet = _decode(iface["linktype"], data, ts, origlen)
            if packet is not None:
                yield packet
        elif btype == 3 and len(body) >= 4:  # Simple Packet Block
            if not interfaces:
                continue
            origlen = struct.unpack(endian + "I", body[:4])[0]
            iface = interfaces[0]
            crc_len = iface.get("snaplen", len(body))
            data = body[4:]
            packet = _decode(iface["linktype"], data, 0.0, origlen)
            if packet is not None:
                yield packet
        elif btype == 2 and len(body) >= 20:  # obsolete Packet Block
            iface_id, _drops, ts_high, ts_low, caplen, origlen = struct.unpack(
                endian + "HHIIII", body[:20])
            if iface_id >= len(interfaces):
                continue
            iface = interfaces[iface_id]
            data = body[20:20 + caplen]
            ts = ((ts_high << 32) | ts_low) / iface["tsresol"]
            packet = _decode(iface["linktype"], data, ts, origlen)
            if packet is not None:
                yield packet
        elif btype == 5:  # Interface Statistics Block: ignore
            continue


def _decode(linktype: int, data: bytes, ts: float, orig_len: int) -> dict[str, Any] | None:
    ip = _parse_link(linktype, data)
    if not ip or ip.get("skip"):
        return None
    transport = _parse_transport(ip)
    if not transport:
        return None
    transport.update({"ts": ts, "src": ip["src"], "dst": ip["dst"],
                      "orig_len": orig_len, "fragmented": bool(ip.get("fragmented"))})
    if not transport["payload"]:
        return None
    return transport


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _clock_rate(payload_type: int) -> int:
    return CLOCK_RATES.get(payload_type, 8000)


def _rtp_header(payload: bytes) -> dict[str, Any] | None:
    if len(payload) < 12:
        return None
    first = payload[0]
    if first >> 6 != 2:
        return None
    version = first >> 6
    padding = bool(first & 0x20)
    extension = bool(first & 0x10)
    csrc_count = first & 0x0F
    second = payload[1]
    marker = bool(second & 0x80)
    payload_type = second & 0x7F
    if payload_type >= 72 and payload_type <= 76:
        return None
    seq, ts_field, ssrc = struct.unpack("!HII", payload[2:12])
    header_len = 12 + csrc_count * 4
    if extension and len(payload) >= header_len + 4:
        ext_len = struct.unpack("!H", payload[header_len + 2:header_len + 4])[0]
        header_len += 4 + ext_len * 4
    if header_len > len(payload):
        return None
    payload_end = len(payload)
    if padding and payload_end > header_len:
        pad = payload[-1]
        if pad <= payload_end - header_len:
            payload_end -= pad
    return {
        "version": version, "payload_type": payload_type,
        "marker": marker, "seq": seq, "timestamp": ts_field,
        "ssrc": ssrc, "header_len": header_len,
        "payload_len": max(0, payload_end - header_len),
        "size": len(payload),
    }


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    index = min(len(values) - 1, max(0, int(round(p / 100 * (len(values) - 1)))))
    return values[index]


def analyze_pcap(path: str | Path, *, max_messages: int = 20000,
                  max_calls: int = 1500, max_rtp_per_stream: int = 200000,
                  ) -> dict[str, Any]:
    started = time.time()
    meta: dict[str, Any] = {"path": str(path), "size": Path(path).stat().st_size}
    counts = Counter()
    messages: list[dict[str, Any]] = []
    parse_errors = 0
    rtp: dict[tuple[str, int, str, int, int], dict[str, Any]] = {}
    tcp_segments: dict[tuple[str, int, str, int], list[tuple[int, float, bytes]]] = defaultdict(list)
    tcp_gaps = 0
    sip_by_flow = Counter()
    top_talkers = Counter()

    def add_sip(data: bytes, ts: float, src: str, sport: int, dst: str, dport: int,
                transport: str, note: str = "") -> None:
        nonlocal parse_errors
        if len(messages) >= max_messages:
            counts["sip_truncated"] += 1
            return
        try:
            msg = SipMessage.parse(data)
        except Exception:
            parse_errors += 1
            return
        if not msg.start_line or not (msg.is_request or msg.is_response):
            parse_errors += 1
            return
        entry = {
            "ts": round(ts, 6),
            "src": src, "sport": sport, "dst": dst, "dport": dport,
            "transport": transport,
            "call_id": msg.call_id,
            "cseq": msg.cseq,
            "method": msg.method if msg.is_request else None,
            "status": msg.status if msg.is_response else None,
            "reason": msg.reason,
            "from": msg.from_header,
            "to": msg.to_header,
            "branch": msg.header_param("Via", "branch"),
            "content_type": msg.get("Content-Type"),
            "body_len": len(msg.body or b""),
            "summary": msg.summary(max_body=6000),
            "note": note,
        }
        messages.append(entry)
        sip_by_flow[(src, sport, dst, dport)] += 1

    try:
        for packet in iter_packets(path):
            counts["packets"] += 1
            ip_proto = packet.get("ip_proto")
            src, dst = packet["src"], packet["dst"]
            sport, dport = packet["sport"], packet["dport"]
            payload = packet["payload"]
            ts = packet["ts"]
            top_talkers[src] += 1
            if ip_proto == "udp":
                counts["udp"] += 1
                if (sport in SIP_PORTS or dport in SIP_PORTS or _looks_sip(payload)):
                    add_sip(payload, ts, src, sport, dst, dport, "udp")
                else:
                    header = _rtp_header(payload)
                    if header is not None:
                        counts["rtp_packets"] += 1
                        key = (src, sport, dst, dport, header["ssrc"])
                        stream = rtp.get(key)
                        if stream is None:
                            stream = {"packets": [], "first": ts, "last": ts}
                            rtp[key] = stream
                        if len(stream["packets"]) < max_rtp_per_stream:
                            stream["packets"].append((
                                ts, header["seq"], header["timestamp"],
                                header["payload_type"], header["size"],
                                header["marker"], header["payload_len"]))
                        else:
                            counts["rtp_truncated"] += 1
                        stream["last"] = ts
            elif ip_proto == "tcp":
                counts["tcp"] += 1
                if sport in SIP_PORTS or dport in SIP_PORTS or _looks_sip(payload):
                    key = (src, sport, dst, dport)
                    segments = tcp_segments[key]
                    if len(segments) < 50000:
                        segments.append((packet.get("seq", 0), ts, payload))
                    else:
                        counts["tcp_truncated"] += 1
            else:
                counts["other"] += 1
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "meta": meta}

    # Reassemble TCP SIP streams (sequence-order, overlapping retransmits trimmed).
    tcp_messages = 0
    for (src, sport, dst, dport), segments in tcp_segments.items():
        segments.sort(key=lambda item: item[0])
        buffer = bytearray()
        offsets: list[tuple[int, float]] = []
        expected: int | None = None
        for seq, ts, data in segments:
            if not data:
                continue
            if expected is None:
                expected = seq
            if seq > expected:
                tcp_gaps += 1
                expected = seq
            if seq < expected:
                trim = expected - seq
                if trim >= len(data):
                    continue
                data = data[trim:]
                seq = expected
            offsets.append((len(buffer), ts))
            buffer.extend(data)
            expected = seq + len(data)
            if len(buffer) > 8 * 1024 * 1024:
                counts["tcp_truncated"] += 1
                break
        data = bytes(buffer)
        offset = 0
        while offset < len(data):
            sep = data.find(b"\r\n\r\n", offset)
            width = 4
            if sep < 0:
                sep = data.find(b"\n\n", offset)
                width = 2
            if sep < 0:
                break
            head = data[offset:sep].decode("utf-8", "replace")
            if not head.upper().startswith(("SIP/2.0",) + tuple(m.decode() for m in SIP_METHODS)):
                next_sep = data.find(b"\r\n\r\n", sep + 1)
                if next_sep < 0:
                    break
                offset = next_sep + 4
                continue
            length = 0
            for line in head.replace("\r\n", "\n").split("\n")[1:]:
                if ":" in line:
                    name, _, value = line.partition(":")
                    if name.strip().lower() in {"content-length", "l"}:
                        try:
                            length = int(value.strip())
                        except ValueError:
                            pass
            total = sep + width + length
            if total > len(data):
                break
            ts = offsets[0][1] if offsets else 0.0
            for pos, seg_ts in offsets:
                if pos <= offset:
                    ts = seg_ts
                else:
                    break
            add_sip(data[offset:total], ts, src, sport, dst, dport, "tcp")
            tcp_messages += 1
            offset = total
    counts["tcp_streams"] = len(tcp_segments)
    counts["tcp_gaps"] = tcp_gaps
    counts["parse_errors"] = parse_errors

    messages.sort(key=lambda item: item["ts"])
    sip_summary = _analyze_sip(messages, counts, max_calls)
    rtp_summary = _analyze_rtp(rtp, counts)
    issues = _issues(sip_summary, rtp_summary, counts)
    meta.update({
        "packets": counts["packets"],
        "udp": counts["udp"],
        "tcp": counts["tcp"],
        "sip_messages": len(messages),
        "rtp_packets": counts["rtp_packets"],
        "duration_sec": round((messages[-1]["ts"] - messages[0]["ts"]), 3)
        if len(messages) > 1 else 0,
        "top_talkers": [{"ip": ip, "packets": n}
                        for ip, n in top_talkers.most_common(10)],
        "truncated": {k: v for k, v in counts.items() if k.endswith("truncated")},
    })
    return {
        "ok": True,
        "kind": "pcap-analysis",
        "meta": meta,
        "sip": sip_summary,
        "rtp": rtp_summary,
        "issues": issues,
        "elapsed_ms": round((time.time() - started) * 1000, 1),
    }


def _analyze_sip(messages: list[dict[str, Any]], counts: Counter,
                 max_calls: int) -> dict[str, Any]:
    response_codes: Counter[int] = Counter()
    methods: Counter[str] = Counter()
    calls: dict[str, dict[str, Any]] = {}
    retransmissions = 0
    seen: dict[tuple, int] = {}
    for msg in messages:
        if msg["status"] is not None:
            response_codes[msg["status"]] += 1
        if msg["method"]:
            methods[msg["method"]] += 1
        key = (msg["call_id"], msg["cseq"], msg["status"], msg["method"],
               msg["branch"], msg["body_len"])
        if key in seen and msg["transport"] == "udp":
            retransmissions += 1
            msg["retransmission"] = True
        seen[key] = seen.get(key, 0) + 1
        call_id = msg["call_id"]
        if not call_id:
            continue
        call = calls.get(call_id)
        if call is None:
            if len(calls) >= max_calls:
                counts["calls_truncated"] += 1
                continue
            call = {
                "call_id": call_id,
                "start": msg["ts"],
                "end": msg["ts"],
                "messages": [],
                "response_codes": [],
                "invite": None,
                "ringing": None,
                "answered": None,
                "ack": None,
                "bye": None,
                "final_status": None,
                "from": msg["from"],
                "to": msg["to"],
                "messages_total": 0,
            }
            calls[call_id] = call
        call["end"] = max(call["end"], msg["ts"])
        call["messages_total"] += 1
        if len(call["messages"]) < 300:
            call["messages"].append({
                "ts": msg["ts"], "src": msg["src"], "sport": msg["sport"],
                "dst": msg["dst"], "dport": msg["dport"],
                "method": msg["method"], "status": msg["status"],
                "reason": msg["reason"], "cseq": msg["cseq"],
                "body_len": msg["body_len"], "transport": msg["transport"],
                "retransmission": msg.get("retransmission", False),
                "raw": msg["summary"].get("raw", ""),
            })
        method = msg["method"]
        status = msg["status"]
        if method == "INVITE" and call["invite"] is None:
            call["invite"] = msg
            call["from"] = msg["from"]
            call["to"] = msg["to"]
        elif status in (180, 183) and call["ringing"] is None and msg["cseq"].endswith("INVITE"):
            call["ringing"] = msg
        elif status is not None and status >= 200 and msg["cseq"].endswith("INVITE"):
            if call["answered"] is None or status >= 300:
                call["final_status"] = status
                if 200 <= status < 300:
                    call["answered"] = msg
                call["response_codes"].append(status)
        elif method == "ACK":
            call["ack"] = msg
        elif method == "BYE":
            call["bye"] = msg
    call_list = []
    answered = failed = no_answer = 0
    for call in calls.values():
        if not call["invite"]:
            continue
        if call["answered"]:
            answered += 1
            state = "answered"
        elif call["final_status"] and call["final_status"] >= 300:
            failed += 1
            state = "failed"
        elif call["bye"]:
            state = "cancelled"
        else:
            no_answer += 1
            state = "no-answer"
        setup_ms = None
        pdd_ms = None
        duration_ms = None
        if call["ringing"]:
            pdd_ms = round((call["ringing"]["ts"] - call["invite"]["ts"]) * 1000, 1)
        if call["answered"]:
            setup_ms = round((call["answered"]["ts"] - call["invite"]["ts"]) * 1000, 1)
            if call["bye"]:
                duration_ms = round((call["bye"]["ts"] - call["answered"]["ts"]) * 1000, 1)
        flags = []
        if call["answered"] and not call["ack"]:
            flags.append("no ACK captured after 200 OK")
        if call["answered"] and not call["bye"]:
            flags.append("no BYE captured (call still up or capture truncated)")
        if sum(1 for m in call["messages"] if m["status"] in (401, 407)) >= 3:
            flags.append("repeated authentication challenge")
        if call["messages_total"] > len(call["messages"]):
            flags.append(f"ladder truncated ({call['messages_total']} messages)")
        call_list.append({
            "call_id": call["call_id"],
            "state": state,
            "final_status": call["final_status"],
            "from": call["from"],
            "to": call["to"],
            "start": call["start"],
            "end": call["end"],
            "pdd_ms": pdd_ms,
            "setup_ms": setup_ms,
            "duration_ms": duration_ms,
            "messages_total": call["messages_total"],
            "flags": flags,
            "messages": call["messages"],
            "response_codes": call["response_codes"],
        })
    call_list.sort(key=lambda item: item["start"])
    setup_values = [c["setup_ms"] for c in call_list if c["setup_ms"] is not None]
    pdd_values = [c["pdd_ms"] for c in call_list if c["pdd_ms"] is not None]
    counts["calls"] = len(call_list)
    return {
        "messages": len(messages),
        "methods": dict(methods),
        "response_codes": {str(k): v for k, v in sorted(response_codes.items())},
        "calls": call_list,
        "stats": {
            "total": len(call_list),
            "answered": answered,
            "failed": failed,
            "no_answer": no_answer,
            "answer_ratio_pct": round(answered / len(call_list) * 100, 1) if call_list else None,
            "retransmissions": retransmissions,
            "setup_ms": {"avg": round(sum(setup_values) / len(setup_values), 1)
                         if setup_values else None,
                         "p95": _percentile(setup_values, 95)},
            "pdd_ms": {"avg": round(sum(pdd_values) / len(pdd_values), 1)
                       if pdd_values else None,
                       "p95": _percentile(pdd_values, 95)},
        },
        "registrations": methods.get("REGISTER", 0),
        "subscriptions": methods.get("SUBSCRIBE", 0),
        "options": methods.get("OPTIONS", 0),
        "messages_method": methods.get("MESSAGE", 0),
    }


def _analyze_rtp(rtp: dict, counts: Counter) -> dict[str, Any]:
    streams = []
    endpoints = set()
    for (src, sport, dst, dport, ssrc), stream in rtp.items():
        packets = stream["packets"]
        if not packets:
            continue
        payload_type = packets[0][3]
        clock = _clock_rate(payload_type)
        seqs = [p[1] for p in packets]
        unique = set(seqs)
        base = seqs[0]
        rel = [((s - base) & 0xFFFF) for s in unique]
        # Follow the largest contiguous window to tolerate a late join.
        span = max(rel) + 1 if rel else 0
        expected = min(span, len(unique) + 20000)
        lost = max(0, expected - len(unique))
        duplicates = len(seqs) - len(unique)
        out_of_order = sum(1 for a, b in zip(seqs, seqs[1:]) if ((b - a) & 0xFFFF) > 100)
        jitter = 0.0
        prev_transit = None
        for ts, seq, rtp_ts, _pt, _size, _marker, _plen in packets:
            transit = ts * clock - rtp_ts
            if prev_transit is not None:
                delta = abs(transit - prev_transit)
                jitter += (delta - jitter) / 16.0
            prev_transit = transit
        jitter_ms = jitter / clock * 1000 if clock else 0
        duration = max(0.0, stream["last"] - stream["first"])
        bitrate = (sum(p[4] for p in packets) * 8 / duration / 1000) if duration > 0 else 0
        loss_pct = (lost / expected * 100) if expected else 0.0
        mos = max(1.0, min(4.5, 4.5 - 0.08 * loss_pct - 0.004 * jitter_ms))
        endpoints.add((src, sport, dst, dport))
        streams.append({
            "src": src, "sport": sport, "dst": dst, "dport": dport,
            "ssrc": f"0x{ssrc:08x}",
            "payload_type": payload_type,
            "codec": PAYLOAD_NAMES.get(payload_type, f"PT-{payload_type}"),
            "clock_rate": clock,
            "packets": len(packets),
            "expected": expected,
            "lost": lost,
            "loss_pct": round(loss_pct, 2),
            "duplicates": duplicates,
            "out_of_order": out_of_order,
            "jitter_ms": round(jitter_ms, 2),
            "bitrate_kbps": round(bitrate, 1),
            "duration_sec": round(duration, 2),
            "mos_estimate": round(mos, 2),
            "first": stream["first"], "last": stream["last"],
        })
    one_way = []
    for stream in streams:
        if stream["packets"] < 20:
            continue
        reverse = (stream["dst"], stream["dport"], stream["src"], stream["sport"])
        if reverse not in endpoints:
            one_way.append(stream)
    streams.sort(key=lambda s: s["packets"], reverse=True)
    counts["rtp_streams"] = len(streams)
    total_loss = sum(s["lost"] for s in streams)
    total_expected = sum(s["expected"] for s in streams)
    return {
        "streams": streams[:200],
        "total_streams": len(streams),
        "one_way_streams": len(one_way),
        "aggregate": {
            "loss_pct": round(total_loss / total_expected * 100, 2) if total_expected else 0,
            "avg_jitter_ms": round(sum(s["jitter_ms"] for s in streams) / len(streams), 2)
            if streams else 0,
        },
    }


def _issues(sip: dict[str, Any], rtp: dict[str, Any], counts: Counter) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    stats = sip.get("stats", {})
    if stats.get("failed"):
        codes = Counter()
        for call in sip.get("calls", []):
            if call["state"] == "failed" and call["final_status"]:
                codes[call["final_status"]] += 1
        issues.append({
            "severity": "high" if stats["failed"] > max(1, stats["total"] * 0.2) else "medium",
            "title": f"{stats['failed']} call(s) failed",
            "detail": "Final response codes: " + ", ".join(f"{k}×{v}" for k, v in codes.items()),
            "evidence": {"failed_calls": [c["call_id"] for c in sip.get("calls", [])
                                          if c["state"] == "failed"][:20]},
        })
    if stats.get("retransmissions", 0) > 10:
        issues.append({
            "severity": "medium",
            "title": "SIP retransmissions detected",
            "detail": f"{stats['retransmissions']} duplicate UDP requests/responses. "
                      "Could be packet loss, slow responses or a timer problem.",
            "evidence": {"retransmissions": stats["retransmissions"]},
        })
    unanswered = [c for c in sip.get("calls", []) if "no ACK captured" in " ".join(c["flags"])]
    if unanswered:
        issues.append({
            "severity": "medium",
            "title": "Answered INVITEs without ACK",
            "detail": f"{len(unanswered)} call(s) have a 2xx but no ACK in the capture.",
            "evidence": {"calls": [c["call_id"] for c in unanswered][:20]},
        })
    no_bye = [c for c in sip.get("calls", []) if "no BYE captured" in " ".join(c["flags"])]
    if no_bye:
        issues.append({
            "severity": "low",
            "title": "Answered calls without BYE",
            "detail": f"{len(no_bye)} call(s) never show a BYE (still active or capture cut).",
            "evidence": {"calls": [c["call_id"] for c in no_bye][:20]},
        })
    bad_rtp = [s for s in rtp.get("streams", []) if s["loss_pct"] > 5 or s["jitter_ms"] > 50]
    if bad_rtp:
        issues.append({
            "severity": "high",
            "title": "Poor media quality detected",
            "detail": f"{len(bad_rtp)} stream(s) exceed 5% loss or 50 ms jitter.",
            "evidence": [{"ssrc": s["ssrc"], "loss_pct": s["loss_pct"],
                          "jitter_ms": s["jitter_ms"], "mos": s["mos_estimate"]}
                         for s in bad_rtp[:10]],
        })
    elif rtp.get("aggregate", {}).get("loss_pct", 0) > 1:
        issues.append({
            "severity": "medium",
            "title": "Elevated RTP packet loss",
            "detail": f"Aggregate loss {rtp['aggregate']['loss_pct']}%.",
            "evidence": rtp.get("aggregate"),
        })
    if rtp.get("one_way_streams"):
        issues.append({
            "severity": "medium",
            "title": "Possible one-way media",
            "detail": f"{rtp['one_way_streams']} RTP stream(s) have no reverse counterpart "
                      "in this capture.",
            "evidence": {"one_way_streams": rtp["one_way_streams"]},
        })
    if counts.get("parse_errors"):
        issues.append({
            "severity": "low",
            "title": "Unparsed SIP payloads",
            "detail": f"{counts['parse_errors']} payload(s) looked like SIP but could not be parsed.",
            "evidence": {"parse_errors": counts["parse_errors"]},
        })
    if counts.get("tcp_gaps"):
        issues.append({
            "severity": "low",
            "title": "TCP capture gaps",
            "detail": f"{counts['tcp_gaps']} gap(s) in TCP streams; SIP messages may be missing.",
            "evidence": {"gaps": counts["tcp_gaps"]},
        })
    return issues
