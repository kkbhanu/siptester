# Troubleshooting and debugging toolkit

## The workflow that works

1. **Reproduce with a fixed identifier** — use a unique Call-ID or `X-Test-ID` header.
2. **Capture at every hop** — endpoint, proxy, B2BUA, carrier. Clocks must be NTP-synced.
3. **Label the legs** — caller leg, proxy leg, carrier leg. Never mix them in one timeline.
4. **Follow Call-ID + CSeq + Via branch** — this tells you transaction vs dialog.
5. **Check SDP separately from signalling** — a 200 OK can be perfect while media is broken.
6. **Verify media path with counters** — RTP seq gaps, RTCP RR loss, jitter, MOS.
7. **Change one thing at a time** and re-test.

## Tool map

| Tool | Use | Quick example |
|---|---|---|
| `sngrep` | Read SIP flows interactively from live capture or pcap | `sngrep -I call.pcap` |
| `tcpdump` | Capture packets | `tcpdump -ni any -s0 -w call.pcap port 5060 or udp 5000-65000` |
| Wireshark | Deep protocol dissection, RTP analysis, SIP/SDP tree | Follow UDP Stream, Telephony → RTP → Stream Analysis |
| `sipp` | Generate SIP traffic and scenarios | `sipp -sn uac 10.0.0.1 -s 1001 -trace_msg` |
| `pjsua` / `pjsip` | Real softphone endpoint for registration/media tests | `pjsua --id sip:1001@example.com --registrar sip:example.com` |
| `sipsak` | OPTIONS probe, registration check, message sender | `sipsak -s sip:10.0.0.1` |
| `ngrep` | Quick text match in packets | `ngrep -W byline -d any 'INVITE\|REGISTER' port 5060` |
| Homer / HEP | Central SIP search and call flow UI | `heplify` agent sends HEP to Homer |
| `heplify` | Capture and forward SIP/RTP to Homer | `heplify -i eth0 -hs 10.0.0.5:9060` |
| `rtpbreak`, `rtpsnoop` | RTP payload inspection | used for codec/DTMF debugging |
| `ffmpeg` / `sox` | Convert and inspect recorded audio | `ffmpeg -i call.wav -filter:a astats -f null -` |
| `openssl s_client` | TLS certificate/cipher checks | `openssl s_client -connect sip.example.com:5061 -servername sip.example.com` |
| `dig` / `nslookup` | DNS NAPTR/SRV/A checks | `dig +short NAPTR example.com` |
| `fs_cli` | FreeSWITCH runtime | `show channels`, `sofia status`, `uuid_debug_media` |
| `kamctl` / `kamcmd` | Kamailio runtime | `kamctl stats`, `kamcmd dispatcher.list` |
| `redis-cli` | Registration/presence cache | `redis-cli GET reg:alice@example.com` |
| `curl` / `grpcurl` | API/webhook testing | `curl -v https://api.example.com/health` |

## Capture cheat sheet

```powershell
# SIP only
tcpdump -ni any -s0 -w sip.pcap 'port 5060 or port 5061'

# SIP + RTP typical range
tcpdump -ni any -s0 -w call.pcap '(port 5060 or port 5061) or (udp portrange 10000-20000)'

# Read a pcap with sngrep, showing messages
sngrep -I call.pcap

# Follow a single Call-ID in Wireshark display filter
sip.Call-ID == "call-1001@example.com"

# RTP stream analysis in tshark
tshark -r call.pcap -q -z rtp,streams
```

On Windows, use Npcap with Wireshark; `sngrep` can be run under WSL with a shared pcap file.

## Symptom → first checks

### Registration fails

| Observation | Likely cause |
|---|---|
| No REGISTER leaves phone | wrong proxy address/DNS, local firewall |
| 401 loop | wrong credentials, realm mismatch, missing qop/algorithm support |
| 403 | ACL, blocked user, failed auth after retries |
| 200 OK but calls 404 | Contact rewritten incorrectly, domain mismatch, expiry too short |
| Registration disappears after ~60s | NAT binding expired, no keepalive, `Expires` too low |

Check: `show registrations` (FS), `kamctl ul show`, Redis TTL.

### INVITE fails immediately

| Code | Check |
|---|---|
| 404 | registrar/location data, Request-URI domain, ENUM |
| 407 | proxy auth credentials/realm |
| 480 | endpoint DND/offline, no registered contact |
| 486 | busy, call-waiting disabled, `limit` module |
| 488 | codec mismatch; compare `a=rtpmap` lines |
| 500/503 | proxy error logs, DB down, dispatcher group empty |
| 481 | stale dialog/tags after restart or transfer |

### One-way or no audio

1. Is there an SDP answer with non-zero port? (`port 0` = refused).
2. Do RTP packets arrive at the destination host? (`tcpdump`).
3. Is the destination behind NAT with correct external `rtp-ip`?
4. Are firewall rules allowing the RTP/RTCP range both ways?
5. Is there media encryption mismatch (SRTP expected, RTP sent)?
6. Is there a codec mismatch (`PCMU` vs `Opus` with no transcoding)?
7. Is the media server sending to the SDP c= address or the ICE-selected candidate?

### DTMF not working

- Verify `a=rtpmap:101 telephone-event/8000` and `a=fmtp:101 0-16` in both offer and answer.
- Check payload type number matches on both sides; B2BUA may renumber it.
- If using INFO DTMF, confirm the peer actually supports it (`Allow: INFO`) and that you are not mixing legacy and RFC 6086 packages.
- In FreeSWITCH: `uuid_debug_media <uuid> both on`, `dtmf-type`, `start_dtmf`.

### Calls drop at a fixed time

- Session-Expires/Min-SE mismatch (RFC 4028) — common at 30s, 60s or 1800s.
- SIP profile / TCP / NAT keepalive timeout.
- Registration expiry with mid-call re-INVITE routed to a dead contact.
- Load balancer idle timeout killing long-lived TCP/TLS SIP connections.

### Transfer / REFER problems

- Was the REFER answered with 202?
- Did NOTIFY arrive with `Event: refer` and correct Subscription-State?
- Does the new INVITE contain correct `Replaces` to-tags/from-tags?
- Did a B2BUA rewrite the Call-ID so the original leg cannot be matched?

## Reading a call flow like a pro

Given a pcap, write a one-line summary per message:

```text
10:00:01.100 A->P  INVITE   cseq=1  call=abc  offer:PCMU,OPUS
10:00:01.102 P->A  100      cseq=1  Trying
10:00:01.105 P->B  INVITE   cseq=1  call=abc  (Record-Route added)
10:00:01.310 B->P  180      cseq=1  tag=b1   early dialog
10:00:03.900 B->P  200      cseq=1  tag=b1   answer:PCMU port=5004
10:00:03.902 P->A  200      cseq=1  tag=b1
10:00:03.910 A->B  ACK      cseq=1  branch=new
...
```

If you cannot produce that summary, you do not yet understand the call. That is fine — it is the exercise.

## Building a home lab for debugging

```text
[softphone A] --+
                +-- [Kamailio VM] -- [FreeSWITCH VM] -- [sipp "carrier"]
[softphone B] --+          |
                       [Homer/HEP]
```

- Use host-only networking plus a NAT network for "external" traffic.
- Set NTP on all nodes before capturing.
- Keep a `pcap` library of good calls and broken calls for comparison.

## Escalation template

When asking a vendor or colleague for help, include:

- Call-ID, time range (with timezone), IPs and ports.
- Sanitized SIP trace (pcap + sngrep screenshot).
- SDP offer/answer snippets.
- Exact error codes and headers.
- Platform versions.
- What changed before it broke.
