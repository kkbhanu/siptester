# Learning roadmap

This is a practical order to study the material. Each stage has a deliverable you should be able to produce before moving on.

## Stage 0 — Set up a lab (1–2 days)

- Install `sipp`, `sngrep`, `tcpdump`, `wireshark`, `pjsua` (PJSIP) and Docker.
- Run two SIP endpoints locally and place a call between them. Capture it.
- **Deliverable:** a `pcap` you can explain line by line.

## Stage 1 — Read SIP with your eyes (1 week)

1. RFC 3261 sections 4, 6–12, 17, 20.
2. RFC 3263 (DNS), RFC 3264 (SDP offer/answer), RFC 3581 (rport).
3. The message examples in [SIP flows](02-sip-flows.md).
4. Status codes and header cheat sheet in [SIP methods and messages](03-sip-methods-messages.md).

**Deliverable:** draw REGISTER, INVITE/200/ACK, BYE and CANCEL flows from memory and annotate every header that changes.

## Stage 2 — Methods beyond the basic call (1 week)

- PRACK/100rel (RFC 3262), UPDATE (RFC 3311), session timers (RFC 4028).
- SUBSCRIBE/NOTIFY and event packages (RFC 6665, RFC 3856, MWI).
- REFER for transfers (RFC 3515), INFO (RFC 6086), MESSAGE (RFC 3428), PUBLISH (RFC 3903-style presence publication).
- Media: RTP/RTCP (RFC 3550/3551), DTMF (RFC 4733), codecs (Opus RFC 6716/7587, H.264 RFC 6184).

**Deliverable:** generate each flow with `sipp` and identify it in `sngrep` without looking at notes.

## Stage 3 — FreeSWITCH (1–2 weeks)

- Install, understand `conf/` layout, profiles, dialplans, endpoints.
- Learn the XML dialplan and the `originate`/`bridge`/`answer`/`playback` applications.
- Connect to ESL and write a small Python script that originates a call.
- Read `mod_sofia`, `mod_dptools`, `mod_conference`, `mod_callcenter`, `mod_verto`.

**Deliverable:** build an IVR that answers, plays a prompt, collects DTMF, and bridges to another extension, plus an ESL script that lists active channels.

## Stage 4 — Kamailio (2 weeks)

- Understand cfg blocks, routing blocks, `route`, `branch_route`, `failure_route`, `onreply_route`, `event_route`.
- Registrar with authentication, location lookups, record-routing and dispatcher-based load balancing.
- Add Path/rport handling, TLS, and basic anti-flood (pike / fail2ban).
- Read `dispatcher`, `usrloc`, `registrar`, `auth_db`, `rr`, `tm`, `dialog`, `nathelper`, `rtpengine`, `topos`.

**Deliverable:** a cfg that registers two clients, balances INVITEs across two FreeSWITCH nodes, and fails over when one is down.

## Stage 5 — Real-time media and WebRTC / LiveKit (1–2 weeks)

- ICE/STUN/TURN (RFC 7064), DTLS-SRTP (RFC 5763/5764), WebSocket (RFC 6455).
- LiveKit concepts: room, participant, track, SFU, tokens, SIP ingress/trunk.
- Bridge a SIP call into a LiveKit room with `livekit-sip` or a FreeSWITCH/Kamailio trunk.

**Deliverable:** a SIP phone joins a LiveKit room and audio flows both ways; document the SDP differences you saw.

## Stage 6 — Queues, databases and observability (2 weeks)

- Model registrations, users, routing rules, CDRs and presence.
- Publish CDRs to RabbitMQ/Kafka/SQS and consume them into analytics.
- Choose a queue strategy for call events, voicemail notifications and webhook fan-out.
- Set up `sngrep` + `homer`/`hep` for signalling search and RTCP XR reporting.

**Deliverable:** a call ends and a CDR row plus a queue message appear within 2 seconds; you can find the call by Call-ID in your search UI.

## Stage 7 — HA and operations (ongoing)

- VRRP with keepalived for SIP VIPs; health checks that check SIP, not just ping.
- Active/standby vs active/active registrar, media and database layers.
- Runbooks for 401 loops, one-way audio, registration storms, and RTP loss.

**Deliverable:** kill the primary node during a call and show either seamless continuation or a documented, acceptable failover time.

## Suggested reading rhythm

- 30 minutes: read one RFC card in the HTML bundle.
- 30 minutes: read the matching markdown chapter.
- 60 minutes: run a lab or trace from `12-labs.md`.
- 15 minutes: write what surprised you into your own notes.

Repeat until the trace stops looking like noise.
