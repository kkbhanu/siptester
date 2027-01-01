# RTP and real-time media

SIP sets up, changes and tears down sessions. **RTP carries the actual audio/video**, and **RTCP reports how well it is arriving**. Most VoIP quality problems live here, not in the SIP signalling.

Core RFCs in this bundle: RFC 3550 (RTP/RTCP), RFC 3551 (audio/video profiles), RFC 3711 (SRTP), RFC 4733 (DTMF), RFC 4585/3611 (feedback/XR), RFC 7587 (Opus), RFC 6184 (H.264), RFC 2198 (redundant audio) and RFC 3389 (comfort noise).

## The mental model

```text
   SIP signalling (usually UDP/TCP/TLS 5060/5061)
   ────────────────────────────────────────────────
   INVITE carries SDP: "I can send PCMU on port 5004, PT=0"
   200 OK carries SDP answer: "Send PCMU to port 6006"

   RTP media (usually UDP, even/odd port pairs)
   ────────────────────────────────────────────────
   Alice:5004 ────── RTP audio ─────▶ Bob:6006
   Alice:5005 ◀───── RTCP RR ─────── Bob:6007
   Bob:6006 ─────── RTP audio ──────▶ Alice:5004
```

Key facts:

- RTP normally uses **even** UDP ports for data and the next **odd** port for RTCP.
- RTP is normally **UDP** — it prefers timely delivery over retransmission. Lost speech is concealed; late speech is useless.
- RTP does **not** guarantee QoS. It gives timestamps and sequence numbers so the receiver can reorder, detect loss and play out smoothly.
- SRTP encrypts and authenticates RTP/RTCP. SIP itself may still be plaintext unless you use TLS/SIPS.

## RTP fixed header (RFC 3550)

```text
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|V=2|P|X|  CC   |M|     PT      |       sequence number           |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                           timestamp                            |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|           synchronization source (SSRC) identifier             |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|            contributing source (CSRC) identifiers (0..15)       |
|                               ....                              |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

| Field | Bits | Practical meaning |
|---|---:|---|
| Version (`V`) | 2 | Always `2` for RTP/RTCP v2. |
| Padding (`P`) | 1 | Last byte counts padding; common with encryption/block ciphers. |
| Extension (`X`) | 1 | Header extension present; WebRTC uses this often. |
| CSRC count (`CC`) | 4 | Number of mixer contributions; usually 0. |
| Marker (`M`) | 1 | Frame boundary / beginning of talkspurt; codec-dependent. |
| Payload type (`PT`) | 7 | Identifies codec or telephone-event. Dynamic PTs need SDP mapping. |
| Sequence number | 16 | Detect loss/reordering; wraps at 65536. |
| Timestamp | 32 | Sampling clock, **not wall-clock**. Starts random. |
| SSRC | 32 | Unique source of the stream; random, collision-detected. |
| CSRC | 32 each | Sources mixed into this packet. |

### Payload types

| PT | Name | Clock | Notes |
|---:|---|---:|---|
| 0 | PCMU / G.711 µ-law | 8000 | 64 kb/s, mandatory in the old RTP audio profile |
| 8 | PCMA / G.711 A-law | 8000 | 64 kb/s, common in Europe/carriers |
| 4 | G.723.1 | 8000 | Legacy low bitrate |
| 9 | G.722 | 16000 | Wideband, 48/56/64 kb/s |
| 18 | G.729 | 8000 | 8 kb/s, historically licensed |
| 96–127 | Dynamic | varies | Defined by `a=rtpmap`; Opus, H.264, telephone-event usually live here |
| 101 | Typically telephone-event | 8000 | Common convention, **not guaranteed** — always read `a=rtpmap` |

Dynamic payload types are per call. Never hard-code `101 = DTMF` in a parser; read SDP:

```text
a=rtpmap:0 PCMU/8000
a=rtpmap:101 telephone-event/8000
a=fmtp:101 0-16
a=rtpmap:111 opus/48000/2
a=fmtp:111 minptime=10;useinbandfec=1;stereo=0
```

### Timestamps and sequence numbers

For a 20 ms packet:

| Codec | Clock | Samples per packet | Timestamp increment |
|---|---:|---:|---:|
| PCMU / PCMA | 8000 | 160 | 160 |
| G.722 | 16000 | 320 | 320 |
| Opus | 48000 | 960 | 960 |

Rules:

- **Sequence number** increments by 1 for every RTP packet, including comfort noise and DTMF packets if they are separate PTs.
- **Timestamp** increments by the number of sampled media periods. Silence still advances it.
- Different payload types on the same SSRC can have different timestamp rates? In normal audio they share the stream clock; DTMF telephone-event conventionally uses 8000.
- The first timestamp is random, so compare **deltas**, not absolute values.

Example PCMU call at 20 ms:

```text
packet 1: seq=42100 ts=0x1a2b3c4d pt=0
packet 2: seq=42101 ts=0x1a2b3c4d+160 pt=0
packet 3: seq=42102 ts=...+320 pt=0   (lost in network)
packet 4: seq=42103 ts=...+480 pt=0   -> receiver sees one gap
```

## RTCP (RFC 3550, RFC 3611)

RTCP is the control companion to RTP. It does not carry media; it reports reception quality and identifies participants.

| Packet | Name | What it tells you |
|---|---|---|
| SR | Sender Report | Wall-clock NTP time, RTP timestamp, packets/bytes sent |
| RR | Receiver Report | Fraction lost, cumulative lost, highest sequence seen, jitter, last SR delay |
| SDES | Source Description | CNAME, name, email; CNAME ties multiple streams from one participant |
| BYE | Goodbye | Source leaving |
| APP | Application-specific | Vendor extensions |
| XR | Extended Report (RFC 3611) | Detailed loss, jitter, burst/discard metrics, VOIP metrics/MOS |

An RR is what turns "audio sounds bad" into evidence:

```text
fraction lost        = 0.02          -> ~2% loss since last report
cumulative lost      = 37 packets
extended highest seq = 42187         -> compare to sender SR to find gap
interarrival jitter  = 1234 ticks
LSR / DLSR           -> round-trip estimate between the two endpoints
```

RTCP bandwidth is normally a small percentage of session bandwidth and is **scaled up with participants**. In very small calls it is sent every few seconds; in large conferences it becomes more frequent but is rate-limited.

### Jitter, loss and MOS

- **Jitter** = variation in packet arrival delay. Receivers hide it with a jitter buffer.
- **Loss** = missing sequence numbers. Audio uses PLC (packet-loss concealment), Opus can use in-band FEC.
- **Latency** = capture + packetization + jitter buffer + network + decode + playout. SIP people often measure one-way mouth-to-ear.
- **MOS** = Mean Opinion Score, 1–5. Can be predicted from R/RLS or measured with tools; treat it as a trend, not an absolute truth.

Practical thresholds for narrowband voice (rough guidance, not law):

| Metric | Good | Borderline | Bad |
|---|---:|---:|---:|
| Packet loss | <1% | 1–3% | >3% |
| Jitter | <20 ms | 20–50 ms | >50 ms |
| One-way latency | <150 ms | 150–300 ms | >300 ms |
| MOS (narrowband) | >4.0 | 3.5–4.0 | <3.5 |

Jitter buffer trade-off: larger buffer hides jitter but adds latency. WebRTC and modern SIP stacks use adaptive buffers.

## DTMF: RFC 4733 telephone-event

Do **not** send DTMF as in-band audio tones if you can avoid it. Use telephone-event:

```text
m=audio 5004 RTP/AVP 0 101
a=rtpmap:0 PCMU/8000
a=rtpmap:101 telephone-event/8000
a=fmtp:101 0-16
```

Each DTMF digit is sent as several RTP packets with the same timestamp:

```text
event=5, duration=160  (beginning)
event=5, duration=320
event=5, duration=480
event=5, duration=640, E=1 (end)
```

Troubleshooting:

- Both SDP offer and answer must include the telephone-event PT.
- The PT number must match on both sides; B2BUA can renumber it.
- `a=fmtp:101 0-16` allows digits 0–9, `*`, `#`, A–D.
- If DTMF arrives as audio only, check `dtmf-type` on FreeSWITCH and whether the provider expects RFC 2833/4733 or INFO.

INFO-based DTMF (RFC 6086) is legacy/interop fallback. It is a SIP message, not RTP.

## Codecs you will actually meet

| Codec | RFC / PT | Clock | Bit rate | Notes |
|---|---|---:|---:|---|
| PCMU / PCMA | RFC 3551, PT 0/8 | 8000 | 64 kb/s | No transcoding cost, but high bandwidth |
| G.722 | RFC 3551, PT 9 | 16000 | 48–64 kb/s | Wideband, common on SIP phones |
| Opus | RFC 7587, dynamic | 48000 | ~6–40 kb/s | WebRTC default; scalable, FEC, stereo, low latency |
| G.729 | PT 18 | 8000 | 8 kb/s | Low bandwidth, licensing history, worse MOS |
| AMR / AMR-WB | dynamic | 8000/16000 | 4.75–23.85 kb/s | Mobile/VoLTE ecosystems |
| iLBC | dynamic | 8000 | 13.3/15.2 kb/s | Packet-loss tolerant legacy |
| Comfort noise | RFC 3389, dynamic | 8000 | tiny | Stops "dead silence" during VAD |
| Redundant audio | RFC 2198, dynamic | same as primary | variable | Sends previous frame(s) to repair loss |

Bandwidth planning example for G.711 at 20 ms over IPv4/UDP:

```text
payload:    160 bytes (20 ms of 64 kb/s)
RTP:        +12 bytes
UDP:        +8 bytes
IPv4:       +20 bytes
Ethernet:   +18 bytes (on the wire)
------------------------------------
per packet: 218 bytes -> ~87 kb/s on Ethernet one way
```

Opus at 24 kb/s with 20 ms packets is roughly 60 bytes payload + 40 bytes headers, so about 40 kb/s on the wire one way. Always include RTCP, SIP and retransmitted/IP overhead in capacity plans.

## Encryption: SRTP (RFC 3711)

SRTP provides confidentiality, message authentication and replay protection for RTP/RTCP.

- A **master key + master salt** derive per-packet encryption and authentication keys.
- Each packet uses an index = rollover counter (ROC) + sequence number.
- Replay protection rejects old/duplicate sequence numbers inside a window.
- SRTCP has its own keys and index.

Key exchange methods:

| Method | RFC | Where you see it |
|---|---|---|
| SDES | 4568 | `a=crypto:` in SDP; legacy SIP, key in signalling |
| DTLS-SRTP | 5763 / 5764 | WebRTC; `a=fingerprint`, keys from DTLS handshake |
| MIKEY | 3830 | Older IMS/3GPP systems |

Important: a SIP-to-WebRTC bridge terminates encryption on both sides. It is **not end-to-end encrypted** across the bridge. Never describe it that way to users.

## NAT, ICE and media anchoring

Signalling NAT fixes do not fix media automatically. `Contact` and `Via` rewrites only affect SIP; RTP needs its own path.

```text
Private client 10.0.0.5
   | STUN -> learns public IP:port (srflx)
   | TURN -> relay candidate if direct path fails
   v
NAT/firewall 203.0.113.5:50000
   |  RTP/SRTP
   v
RTPengine / SBC / media server
```

Checklist:

- Firewall allows the whole RTP/RTCP range both directions (e.g. UDP 10000–20000).
- SDP `c=` address and `a=candidate` lines are consistent with what the relay expects.
- `rtpengine_manage()` is called on INVITE, reliable provisional responses, 200 OK, re-INVITE and UPDATE — both directions.
- WebRTC uses ICE + DTLS-SRTP; legacy SIP often uses symmetric RTP. A bridge must reconcile these.
- If audio is one-way, capture at both endpoints. It is almost always a NAT/port/SDP mismatch, not a codec problem.
- Keep `rport` enabled for SIP responses; it does not by itself rewrite SDP.

## Platform-specific RTP commands

### FreeSWITCH

```text
show channels
uuid_debug_media <uuid> both on
uuid_debug_media <uuid> both off
sofia profile internal siptrace on
sofia status profile internal
```

In `conf/sip_profiles/internal.xml`:

```xml
<param name="rtp-ip" value="$${local_ip_v4}"/>
<param name="ext-rtp-ip" value="$${external_rtp_ip}"/>
<param name="rtp-start-port" value="10000"/>
<param name="rtp-end-port" value="20000"/>
<param name="dtmf-type" value="rfc2833"/>
<param name="inbound-codec-prefs" value="OPUS,G722,PCMU,PCMA"/>
<param name="outbound-codec-prefs" value="OPUS,G722,PCMU,PCMA"/>
```

### Kamailio + RTPengine

```text
if (has_body("application/sdp")) {
    rtpengine_manage("replace-origin replace-session-connection ICE=force RTP/SAVPF");
}
```

Also call it in `onreply_route` for the answer and for mid-call SDP changes. Watch `rtpengine` logs for "no compatible codecs", "ICE failed" and "DTLS fingerprint mismatch".

### LiveKit

- Clients publish tracks over WebRTC; the SFU forwards RTP without transcoding by default.
- `nack`, `pli`, `fir` and `remb`/TWCC feedback in RTCP are normal and useful — not errors by themselves.
- `livekit-cli load-test` and Prometheus metrics expose packet loss, RTT and track quality.
- SIP participants join through `livekit-sip`; expect Opus↔G.711 transcoding at that boundary.

## Capturing and analysing media

```powershell
# SIP + RTP for one call
tcpdump -ni any -s0 -w call.pcap 'port 5060 or port 5061 or (udp portrange 10000-20000)'

# RTP/RTCP only
tcpdump -ni any -s0 -w media.pcap 'udp portrange 10000-20001'

# Stream summary with tshark
tshark -r call.pcap -q -z rtp,streams

# Follow one call in Wireshark
sip.Call-ID == "call-1001@example.com"

# RTCP-only display filter
rtcp
```

In Wireshark: **Telephony → RTP → RTP Stream Analysis** shows loss, jitter, sequence gaps and can export audio. **Telephony → RTP → Stream Relay** helps with playback. Player: **Telephony → RTP → RTP Player**.

A good analysis note per stream looks like:

```text
SSRC 0x1234abcd, PCMU/8000, src 10.0.0.5:5004 -> dst 10.0.0.9:6006
packets=1432, expected=1435, lost=3 (0.21%), max jitter=18 ms
marker bit seen on each talkspurt, DTMF PT=101 sent as separate events
```

## Symptom table

| Symptom | Most likely RTP cause | What to check |
|---|---|---|
| One-way audio | NAT/firewall, wrong external `rtp-ip`, asymmetric path | Capture at both ends; compare SDP c=/candidate to actual src IP |
| No audio but call connected | `port 0` in SDP, codec mismatch, media relay failed | Offer/answer PTs, `a=rtpmap`, RTPengine/FS logs |
| Choppy audio | Loss, jitter buffer too small, CPU/transcoding load | RR fraction lost, jitter, `show channels`, packet capture |
| Clipped first words | Late media / no early media, jitter buffer ramp-up | 183 with SDP, `pre_answer`, `ring_ready` |
| DTMF not recognised | PT mismatch, missing `a=fmtp`, INFO vs RFC4733 | Both SDPs, `uuid_debug_media`, provider expectation |
| Call drops at fixed time | Session timer or NAT binding expiry | `Session-Expires`, keepalive, UDP timeout |
| Robotic voice | Severe loss + PLC, wrong clock rate, transcoding | Sequence gaps, PT/clock mapping, codec configuration |
| SRTP failure | Key/fingerprint mismatch, ROC/replay issue, SDES vs DTLS | `a=crypto`/`a=fingerprint`, DTLS logs, SRTP auth failures |
| Video freezes | RTCP feedback path blocked, keyframe missing | FIR/PLI/NACK in capture, `a=rtcp-fb`, bandwidth |

## Media debugging workflow

1. Identify the exact RTP stream: SSRC, src/dst IP:port, PT.
2. Confirm SDP offer and answer agree on codec, clock and PT.
3. Check that RTP packets arrive at the receiver's IP/port.
4. Check sequence gaps and jitter from RTCP RR / Wireshark analysis.
5. Check encryption: SRTP expected vs RTP received, fingerprint/keys.
6. Check DTMF separately from voice.
7. Change one variable (codec, jitter buffer, firewall rule, relay) and re-test.

## Quick reference

- RTP = media, RTCP = measurements, SRTP = encrypted media.
- Even port RTP, odd port RTCP.
- Sequence detects **loss/order**; timestamp describes **media time**.
- SDP maps dynamic PT to codec; never guess PT numbers.
- WebRTC = ICE + DTLS-SRTP + Opus/VP8/H.264 + RTCP feedback.
- Legacy SIP = UDP RTP + G.711 + RFC4733 DTMF, often behind NAT via a relay.
