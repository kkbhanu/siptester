# Glossary

| Term | Meaning |
|---|---|
| AAC | Authentication, Authorization and Accounting |
| ACD | Automatic Call Distribution |
| AoR | Address of Record — logical user identity, e.g. `sip:alice@example.com` |
| AS | Application Server |
| B2BUA | Back-to-Back User Agent — terminates and re-creates dialogs (FreeSWITCH) |
| BFCP | Binary Floor Control Protocol — conference floor control |
| CDR | Call Detail Record |
| CN | Comfort Noise |
| CSeq | Command sequence number in SIP |
| DTMF | Dual-Tone Multi-Frequency — phone keypad tones |
| E.164 | International phone number format, e.g. `+15551234567` |
| ENUM | DNS-based mapping from E.164 numbers to SIP URIs |
| ESRP | Emergency Services Routing Proxy |
| FEC | Forward Error Correction |
| FS | FreeSWITCH |
| HEP | Homer Encapsulation Protocol for shipping SIP/H323 logs to Homer |
| ICE | Interactive Connectivity Establishment — candidate gathering for media |
| IVR | Interactive Voice Response |
| LCR | Least Cost Routing |
| LoST | Location-to-Service Translation protocol for emergency routing |
| MWI | Message Waiting Indication |
| NAT | Network Address Translation |
| NAPTR | DNS Name Authority Pointer record — SIP service discovery |
| OPTIONS | SIP method for capability probing |
| PAI | P-Asserted-Identity |
| PIDF | Presence Information Data Format |
| PLC | Packet Loss Concealment |
| PRACK | Provisional Response ACKnowledgement (RFC 3262) |
| PSTN | Public Switched Telephone Network |
| QoS | Quality of Service |
| RTP | Real-time Transport Protocol |
| RTCP | RTP Control Protocol |
| RTCP XR | RTCP Extended Reports |
| SRTP | Secure RTP |
| SBC | Session Border Controller |
| SDP | Session Description Protocol |
| SFU | Selective Forwarding Unit (LiveKit) |
| SIP | Session Initiation Protocol |
| SIPS | SIP over TLS end-to-end |
| SLA | Service Level Agreement |
| SLT | Session Leg Timer / session timer concept |
| SRV | DNS Service record — host/port discovery |
| SS7 / ISUP | PSTN signalling protocols |
| STUN | Session Traversal Utilities for NAT |
| TDM | Time Division Multiplexing — traditional telephony |
| TURN | Traversal Using Relays around NAT |
| UAC / UAS | SIP User Agent Client / Server |
| URI | Uniform Resource Identifier |
| VRRP | Virtual Router Redundancy Protocol |
| VoLTE | Voice over LTE (IMS-based) |
| WebRTC | Real-Time Communication in browsers |
| WSS | WebSocket over TLS |

## Acronym soup you will see in Kamailio configs

| Symbol | Meaning |
|---|---|
| `AoR` | Address of Record |
| `FL_*` | Conventional flag names in cfg (e.g. `FL_NAT`) |
| `ds_select_dst` | Pick a dispatcher destination |
| `t_relay` | Relay via tm module (stateful) |
| `sl_send_reply` | Send a stateless reply |
| `lookup("location")` | Query usrloc for contacts |
| `fix_nated_contact` | Rewrite Contact with source address |
| `force_rport` | Honour rport for responses |
| `rtpengine_manage` | Rewrite/media-anchor SDP through RTPengine |

## Codec quick reference

| Payload / name | Clock | Notes |
|---|---|---|
| 0 / PCMU (G.711u) | 8000 | 64 kb/s, mandatory in old SIP |
| 8 / PCMA (G.711a) | 8000 | 64 kb/s, common in Europe |
| 4 / G.723.1 | 8000 | Low bitrate, legacy |
| 18 / G.729 | 8000 | 8 kb/s, licensed historically |
| 9 / G.722 | 16000 | Wideband |
| 101 / telephone-event | 8000 | DTMF (RFC 4733) |
| 111 / Opus | 48000/2 | Modern default (RFC 7587) |
| 96 / VP8 | 90000 | WebRTC video |
| 97/98/99 / H.264 | 90000 | SIP/video conference common |
