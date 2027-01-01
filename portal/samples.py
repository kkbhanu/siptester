"""Deterministic sample PCAP generator for demos and smoke tests."""

from __future__ import annotations

import struct
import time
from pathlib import Path
from typing import Any

from .sip import message as sip
from .sip.message import SipMessage


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while total > 0xFFFF:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def _mac(ip: str) -> bytes:
    parts = [int(p) for p in ip.split(".")]
    return bytes([0x02, 0x00, parts[2], parts[3], parts[1], parts[0]])


def _udp_frame(src: str, dst: str, sport: int, dport: int, payload: bytes) -> bytes:
    eth = _mac(dst) + _mac(src) + struct.pack("!H", 0x0800)
    udp = struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload
    total = 20 + len(udp)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, 0x1234, 0x4000, 64, 17, 0,
                     bytes(int(p) for p in src.split(".")),
                     bytes(int(p) for p in dst.split(".")))
    checksum = _checksum(ip)
    ip = ip[:10] + struct.pack("!H", checksum) + ip[12:]
    return eth + ip + udp


def _rtp(seq: int, timestamp: int, ssrc: int, payload: bytes | None = None) -> bytes:
    return struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF,
                       timestamp & 0xFFFFFFFF, ssrc) + (payload or b"\xff" * 160)


def _request(method: str, uri: str, *, from_uri: str, to_uri: str, call_id: str,
             cseq: int, from_tag: str, via_host: str, via_port: int,
             contact: str = "", to_tag: str | None = None, body: bytes | str = b"",
             content_type: str = "", branch: str | None = None,
             extra: dict[str, str] | None = None) -> SipMessage:
    return sip.build_request(method, uri, from_uri=from_uri, to_uri=to_uri,
                             call_id_value=call_id, cseq=cseq, from_tag=from_tag,
                             via_host=via_host, via_port=via_port,
                             branch_value=branch, contact=contact,
                             to_tag_value=to_tag, body=body,
                             content_type=content_type, extra_headers=extra)


def generate_sample_pcap(path: str | Path, base_ts: float | None = None) -> dict[str, Any]:
    """Create a small but realistic multi-call capture."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = base_ts or (time.time() - 300)
    frames: list[tuple[float, bytes]] = []
    alice, proxy, fs = "10.10.0.10", "10.10.0.20", "10.10.0.30"

    def emit(ts: float, src: str, dst: str, sport: int, dport: int, payload: bytes) -> None:
        frames.append((ts, _udp_frame(src, dst, sport, dport, payload)))

    def send(msg: SipMessage, ts: float, src: str, dst: str, sport: int, dport: int) -> None:
        emit(ts, src, dst, sport, dport, msg.to_bytes())

    # --- Call 1: successful INVITE with two-way RTP -------------------------
    t = now
    cid1 = "sample-call-1@10.10.0.10"
    ftag1 = "a1b2c3"
    stag1 = "srv001"
    branch1 = "z9hG4bK-sample-1"
    invite1 = _request(
        "INVITE", "sip:ivr@10.10.0.20", from_uri="sip:alice@10.10.0.10",
        to_uri="sip:ivr@10.10.0.20", call_id=cid1, cseq=1, from_tag=ftag1,
        via_host=alice, via_port=5060, contact=f"sip:alice@{alice}:5060",
        branch=branch1, body=sip.sdp_body(alice, 40000), content_type="application/sdp",
        extra={"P-Asserted-Identity": "<sip:alice@10.10.0.10>"})
    send(invite1, t, alice, proxy, 5060, 5060)
    send(sip.build_response(invite1, 100, "Trying"), t + 0.02, proxy, alice, 5060, 5060)
    send(sip.build_response(invite1, 180, "Ringing", to_tag_value=stag1),
         t + 0.09, proxy, alice, 5060, 5060)
    ok1 = sip.build_response(invite1, 200, "OK", to_tag_value=stag1,
                             body=sip.sdp_body(fs, 20000), content_type="application/sdp",
                             contact=f"<sip:fs@{fs}:5060>")
    send(ok1, t + 0.24, proxy, alice, 5060, 5060)
    ack1 = sip.build_ack(invite1, ok1, target_uri=f"sip:fs@{fs}:5060", via_host=alice,
                         via_port=5060, transport="udp", from_tag=ftag1, to_tag=stag1)
    send(ack1, t + 0.245, alice, fs, 5060, 5060)
    # RTP: 60 packets each way, two lost from alice, slight jitter.
    for i in range(60):
        seq = 1 + i
        ts = t + 0.3 + i * 0.02
        if seq not in {20, 21}:
            emit(ts, alice, fs, 40000, 20000, _rtp(seq, 160000 + i * 160, 0x11111111))
        emit(ts + 0.001 + (0.0015 if i % 5 == 0 else 0.0),
             fs, alice, 20000, 40000, _rtp(500 + i, 900000 + i * 160, 0x22222222))
    bye1 = _request("BYE", f"sip:fs@{fs}:5060", from_uri="sip:alice@10.10.0.10",
                    to_uri="sip:ivr@10.10.0.20", call_id=cid1, cseq=2, from_tag=ftag1,
                    via_host=alice, via_port=5060, contact="", branch="z9hG4bK-bye-1",
                    to_tag=stag1)
    send(bye1, t + 1.6, alice, fs, 5060, 5060)
    send(sip.build_response(bye1, 200, "OK", to_tag_value=stag1), t + 1.63, fs, alice, 5060, 5060)

    # --- Call 2: 404 not found ---------------------------------------------
    t2 = now + 0.4
    cid2 = "sample-call-2@10.10.0.10"
    ftag2 = "d4e5f6"
    branch2 = "z9hG4bK-sample-2"
    invite2 = _request("INVITE", "sip:missing@10.10.0.20",
                       from_uri="sip:alice@10.10.0.10", to_uri="sip:missing@10.10.0.20",
                       call_id=cid2, cseq=1, from_tag=ftag2, via_host=alice,
                       via_port=5060, contact=f"sip:alice@{alice}:5060",
                       branch=branch2, body=sip.sdp_body(alice, 40000),
                       content_type="application/sdp")
    send(invite2, t2, alice, proxy, 5060, 5060)
    send(sip.build_response(invite2, 100, "Trying"), t2 + 0.02, proxy, alice, 5060, 5060)
    notfound = sip.build_response(invite2, 404, "Not Found", to_tag_value="srv404")
    send(notfound, t2 + 0.15, proxy, alice, 5060, 5060)
    ack2 = sip.build_ack(invite2, notfound, target_uri="sip:missing@10.10.0.20",
                         via_host=alice, via_port=5060, transport="udp",
                         branch_value=branch2)
    send(ack2, t2 + 0.151, alice, proxy, 5060, 5060)

    # --- Call 3: CANCEL before answer --------------------------------------
    t3 = now + 0.8
    cid3 = "sample-call-3@10.10.0.10"
    ftag3 = "0a1b2c"
    branch3 = "z9hG4bK-sample-3"
    invite3 = _request("INVITE", "sip:longring@10.10.0.20",
                       from_uri="sip:alice@10.10.0.10", to_uri="sip:longring@10.10.0.20",
                       call_id=cid3, cseq=1, from_tag=ftag3, via_host=alice,
                       via_port=5060, contact=f"sip:alice@{alice}:5060",
                       branch=branch3, body=sip.sdp_body(alice, 40000),
                       content_type="application/sdp")
    send(invite3, t3, alice, proxy, 5060, 5060)
    send(sip.build_response(invite3, 100, "Trying"), t3 + 0.02, proxy, alice, 5060, 5060)
    send(sip.build_response(invite3, 180, "Ringing", to_tag_value="srv180"),
         t3 + 0.1, proxy, alice, 5060, 5060)
    cancel3 = _request("CANCEL", "sip:longring@10.10.0.20",
                       from_uri="sip:alice@10.10.0.10", to_uri="sip:longring@10.10.0.20",
                       call_id=cid3, cseq=1, from_tag=ftag3, via_host=alice,
                       via_port=5060, branch=branch3)
    send(cancel3, t3 + 0.5, alice, proxy, 5060, 5060)
    send(sip.build_response(cancel3, 200, "OK"), t3 + 0.51, proxy, alice, 5060, 5060)
    terminated = sip.build_response(invite3, 487, "Request Terminated", to_tag_value="srv180")
    send(terminated, t3 + 0.512, proxy, alice, 5060, 5060)
    ack3 = sip.build_ack(invite3, terminated, target_uri="sip:longring@10.10.0.20",
                         via_host=alice, via_port=5060, transport="udp",
                         branch_value=branch3)
    send(ack3, t3 + 0.513, alice, proxy, 5060, 5060)

    # --- REGISTER with digest challenge -------------------------------------
    t4 = now + 0.15
    cid4 = "sample-register-1@10.10.0.10"
    reg1 = _request("REGISTER", "sip:10.10.0.20", from_uri="sip:alice@10.10.0.10",
                    to_uri="sip:alice@10.10.0.10", call_id=cid4, cseq=1,
                    from_tag="regtag", via_host=alice, via_port=5060,
                    branch="z9hG4bK-reg-1",
                    extra={"Contact": f"<sip:alice@{alice}:5060>;expires=300",
                           "Expires": "300"})
    send(reg1, t4, alice, proxy, 5060, 5060)
    challenge = sip.build_response(
        reg1, 401, "Unauthorized",
        extra_headers={"WWW-Authenticate": 'Digest realm="voip.lab", nonce="abc123", '
                                           'algorithm=MD5, qop="auth"'})
    send(challenge, t4 + 0.03, proxy, alice, 5060, 5060)
    reg2 = _request("REGISTER", "sip:10.10.0.20", from_uri="sip:alice@10.10.0.10",
                    to_uri="sip:alice@10.10.0.10", call_id=cid4, cseq=2,
                    from_tag="regtag", via_host=alice, via_port=5060,
                    branch="z9hG4bK-reg-2",
                    extra={"Contact": f"<sip:alice@{alice}:5060>;expires=300",
                           "Expires": "300",
                           "Authorization": 'Digest username="alice", realm="voip.lab", '
                                            'nonce="abc123", uri="sip:10.10.0.20", '
                                            'response="0123456789abcdef0123456789abcdef", '
                                            'qop=auth, nc=00000001, cnonce="deadbeef"'})
    send(reg2, t4 + 0.08, alice, proxy, 5060, 5060)
    send(sip.build_response(reg2, 200, "OK", to_tag_value="regsrv",
                            contact=f"<sip:alice@{alice}:5060>;expires=300",
                            extra_headers={"Expires": "300"}), t4 + 0.11, proxy, alice, 5060, 5060)

    # --- SUBSCRIBE / NOTIFY ------------------------------------------------
    t5 = now + 0.6
    cid5 = "sample-sub-1@10.10.0.10"
    sub = _request("SUBSCRIBE", "sip:ivr@10.10.0.20", from_uri="sip:alice@10.10.0.10",
                   to_uri="sip:ivr@10.10.0.20", call_id=cid5, cseq=1,
                   from_tag="subtag", via_host=alice, via_port=5060,
                   contact=f"sip:alice@{alice}:5060", branch="z9hG4bK-sub-1",
                   extra={"Event": "presence", "Expires": "300",
                          "Accept": "application/pidf+xml"})
    send(sub, t5, alice, proxy, 5060, 5060)
    send(sip.build_response(sub, 200, "OK", to_tag_value="subsrv",
                            contact=f"<sip:proxy@{proxy}:5060>",
                            extra_headers={"Expires": "300"}), t5 + 0.04, proxy, alice, 5060, 5060)
    notify = sip.build_request(
        "NOTIFY", f"sip:alice@{alice}:5060", from_uri="sip:ivr@10.10.0.20",
        to_uri="sip:alice@10.10.0.10", call_id_value=cid5, cseq=1,
        from_tag="subsrv", via_host=proxy, via_port=5060, transport="udp",
        contact=f"sip:proxy@{proxy}:5060", to_tag_value="subtag",
        extra_headers={"Event": "presence", "Subscription-State": "active;expires=300"},
        body='<?xml version="1.0"?><presence xmlns="urn:ietf:params:xml:ns:pidf" '
             'entity="presence:ivr@10.10.0.20"><tuple id="1"><status><basic>open</basic>'
             '</status></tuple></presence>', content_type="application/pidf+xml")
    send(notify, t5 + 0.2, proxy, alice, 5060, 5060)
    send(sip.build_response(notify, 200, "OK"), t5 + 0.24, alice, proxy, 5060, 5060)

    # --- OPTIONS + MESSAGE -------------------------------------------------
    t6 = now + 1.1
    opt = _request("OPTIONS", "sip:10.10.0.20", from_uri="sip:portal@10.10.0.10",
                   to_uri="sip:10.10.0.20", call_id="sample-options-1@10.10.0.10",
                   cseq=1, from_tag="opttag", via_host=alice, via_port=5060,
                   branch="z9hG4bK-opt-1")
    send(opt, t6, alice, proxy, 5060, 5060)
    send(sip.build_response(opt, 200, "OK", contact=f"<sip:proxy@{proxy}:5060>",
                            extra_headers={"Allow": sip.ALLOW}), t6 + 0.02, proxy, alice, 5060, 5060)
    msg = _request("MESSAGE", "sip:ivr@10.10.0.20", from_uri="sip:alice@10.10.0.10",
                   to_uri="sip:ivr@10.10.0.20", call_id="sample-message-1@10.10.0.10",
                   cseq=1, from_tag="msgtag", via_host=alice, via_port=5060,
                   contact=f"sip:alice@{alice}:5060", branch="z9hG4bK-msg-1",
                   body="hello from the sample capture", content_type="text/plain")
    send(msg, t6 + 0.1, alice, proxy, 5060, 5060)
    send(sip.build_response(msg, 200, "OK"), t6 + 0.13, proxy, alice, 5060, 5060)

    frames.sort(key=lambda item: item[0])
    with open(path, "wb") as fh:
        fh.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, 1))
        for ts, frame in frames:
            sec = int(ts)
            usec = int(round((ts - sec) * 1_000_000))
            if usec >= 1_000_000:
                sec += 1
                usec -= 1_000_000
            fh.write(struct.pack("<IIII", sec, usec, len(frame), len(frame)))
            fh.write(frame)
    return {
        "path": str(path),
        "frames": len(frames),
        "size": path.stat().st_size,
        "calls": 3,
        "description": "3 SIP calls (success, 404, CANCEL), REGISTER with digest, "
                       "SUBSCRIBE/NOTIFY, OPTIONS/MESSAGE and two-way RTP with loss/jitter.",
    }
