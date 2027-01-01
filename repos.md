# Full GitHub repositories worth cloning

These are the upstream, full-source repositories — not just documentation pages. Clone the ones relevant to your current lab and read the `README`, `docs/` and config examples.

## SIP proxies and servers

| Repository | Clone | Why |
|---|---|---|
| Kamailio | `git clone https://github.com/kamailio/kamailio.git` | The definitive SIP proxy source, all modules, examples and docs. Read `etc/kamailio.cfg`, `src/modules/dispatcher/doc/`, `src/modules/usrloc/doc/`, `misc/examples/`. |
| FreeSWITCH | `git clone https://github.com/signalwire/freeswitch.git` | Full platform source: `libs/esl`, `src/mod/endpoints/mod_sofia`, `src/mod/applications/mod_dptools`, `src/mod/applications/mod_conference`, `conf/`. |
| Sofia-SIP | `git clone https://github.com/freeswitch/sofia-sip.git` | Underlying SIP stack used by mod_sofia. Useful for deep transaction/NAT debugging. |
| Asterisk | `git clone https://github.com/asterisk/asterisk.git` | Another major open-source telephony engine; good for comparing dialplan/PBX concepts. |
| OpenSIPS | `git clone https://github.com/opensips/opensips.git` | SIP proxy sibling of Kamailio; useful comparison for routing scripts. |
| drachtio | `git clone https://github.com/drachtio/drachtio-server.git` | SIP application server for Node.js; good for rapid SIP apps. |
| jambonz | `git clone https://github.com/jambonz/jambonz.git` | Full cloud telephony platform built on FreeSWITCH — real-world architecture reference. |
| RTPengine | `git clone https://github.com/sipwise/rtpengine.git` | Media proxy/relay used with Kamailio; essential for NAT, SRTP and ICE. |

## Testing, capture and debugging

| Repository | Clone | Why |
|---|---|---|
| sipp | `git clone https://github.com/sipp/sipp.git` | SIP traffic generator; scenarios for almost every flow. |
| sngrep | `git clone https://github.com/irontec/sngrep.git` | Terminal SIP flow viewer; read its source to understand parsing edge cases. |
| PJSIP / PJSUA | `git clone https://github.com/pjsip/pjproject.git` | Full SIP/media stack plus `pjsua` CLI — excellent test endpoint. |
| Wireshark | `git clone https://github.com/wireshark/wireshark.git` | Protocol dissectors; great for learning SIP/SDP/RTP parsing. |
| Homer | `git clone https://github.com/sipcapture/homer.git` | Centralised SIP capture and search UI. |
| heplify | `git clone https://github.com/sipcapture/heplify.git` | HEP agent capturing SIP/RTP into Homer. |

## WebRTC and LiveKit

| Repository | Clone | Why |
|---|---|---|
| LiveKit server | `git clone https://github.com/livekit/livekit.git` | Go SFU: rooms, participants, tracks, WebRTC transport. |
| LiveKit SIP | `git clone https://github.com/livekit/livekit-sip.git` | Official SIP bridge into LiveKit rooms. |
| LiveKit JS SDK | `git clone https://github.com/livekit/client-sdk-js.git` | Browser client; token usage and track handling. |
| LiveKit server SDK (Go) | `git clone https://github.com/livekit/server-sdk-go.git` | Token generation and room APIs from backend. |
| LiveKit protocol | `git clone https://github.com/livekit/protocol.git` | Protobufs defining room/participant/egress APIs. |
| LiveKit Egress | `git clone https://github.com/livekit/egress.git` | Recording/streaming from rooms. |
| LiveKit Ingress | `git clone https://github.com/livekit/ingress.git` | RTMP/WHIP streams into rooms. |
| Pion WebRTC | `git clone https://github.com/pion/webrtc.git` | Pure Go WebRTC implementation; readable ICE/DTLS/SRTP code. |
| mediasoup | `git clone https://github.com/versatica/mediasoup.git` | Another SFU, useful comparison with LiveKit. |
| libwebrtc mirror | `git clone https://github.com/talk/engine` (historical) or use Chromium's `third_party/webrtc` | Reference implementation of browser WebRTC. |

## Queues, databases and infrastructure

| Repository | Clone | Why |
|---|---|---|
| RabbitMQ server | `git clone https://github.com/rabbitmq/rabbitmq-server.git` | Broker internals, exchanges, policies, HA. |
| Kafka | `git clone https://github.com/apache/kafka.git` | Commit log design, consumer groups, replication. |
| Redis | `git clone https://github.com/redis/redis.git` | In-memory store used for registrations/presence. |
| PostgreSQL | `git clone https://github.com/postgres/postgres.git` | Relational source if you need deep SQL behaviour. |
| keepalived | `git clone https://github.com/acassen/keepalived.git` | VRRP implementation used for SIP VIPs. |
| Opus | `git clone https://github.com/xiph/opus.git` | Codec reference and test vectors. |
| FFmpeg | `git clone https://github.com/FFmpeg/FFmpeg.git` | Audio/video conversion, RTP tools, analysis filters. |

## Reading order for the repositories

1. `sipp` + `pjproject` — make and capture calls.
2. `kamailio` — read `etc/kamailio.cfg` and dispatcher/usrloc docs.
3. `freeswitch` — read `conf/`, `mod_sofia`, `mod_dptools`, `libs/esl`.
4. `livekit` + `livekit-sip` — bridge WebRTC and SIP.
5. `rtpengine` — understand media anchoring.
6. `kafka` / `rabbitmq-server` / `redis` — pick based on your event design.

## Keeping local copies useful

```bash
mkdir -p ~/voip-src && cd ~/voip-src
git clone --depth 1 https://github.com/kamailio/kamailio.git
git clone --depth 1 https://github.com/signalwire/freeswitch.git
git clone --depth 1 https://github.com/sipp/sipp.git
git clone --depth 1 https://github.com/irontec/sngrep.git
git clone --depth 1 https://github.com/livekit/livekit.git
```

Use `--depth 1` for fast lab clones; remove it when you need history/blame.
