# LiveKit and real-time media

LiveKit is an open-source WebRTC SFU (Selective Forwarding Unit) and server framework. Clients publish audio/video/data tracks to a **room**; the SFU forwards them to subscribers without transcoding by default. It is commonly used for browser/mobile conferencing and can be bridged to SIP with the official SIP integration.

## Components

| Component | Role |
|---|---|
| `livekit-server` | Go SFU: rooms, participants, tracks, WebRTC transport, TURN, Egress/Ingress control |
| Client SDKs | JS/React, iOS, Android, Flutter, React Native, Unity, Python, Go |
| Server SDKs | Token creation, room management, participant control, Egress/Ingress APIs |
| SIP integration | `livekit-sip` service plus config connecting SIP trunks to LiveKit rooms |
| Ingress | Push/pull external streams (RTMP, WHIP, OBS) into a room |
| Egress | Record/compose/stream room output (MP4, RTMP, S3, etc.) |
| `livekit-cli` | Join rooms, load-test, inspect, manage tokens |

## Core concepts mapped to SIP terms

| LiveKit | SIP/VoIP analogue |
|---|---|
| Room | Conference bridge / conference room |
| Participant | Endpoint / conference leg |
| Track (audio/video/data) | Media stream / m-line |
| Publication | Offer of a track to the room |
| Subscription | Request to receive a track |
| Identity | Participant identity, similar to `From` user |
| Metadata / attributes | Custom channel variables / headers |
| SFU | RTP mixer/router (but no transcoding unless configured) |
| Data channel | MSRP/INFO-like data path, ordered or lossy |

## Architecture

```
 Browser / App SDK --WebRTC--> LiveKit SFU <--WebRTC-- Other clients
                                  |
                         ┌────────┴────────┐
                         |  livekit-sip    |
                         | (SIP UA / B2BUA)|
                         └────────┬────────┘
                             SIP over UDP/TCP/TLS
                                  |
                       Kamailio / FreeSWITCH / carrier
                                  |
                               PSTN / SIP phones
```

## Quick local run (Docker)

```powershell
docker run --rm -p 7880:7880 -p 7881:7881 -p 7882:7882/udp `
  -e LIVEKIT_KEYS="devkey: secret" livekit/livekit-server --dev
```

Ports:

- 7880: HTTP API / WebSocket signalling
- 7881: HTTP alternative for WebSocket
- 7882/udp: WebRTC media (configurable range)

Generate a JWT with the server SDK or `livekit-cli`:

```powershell
livekit-cli create-join-token --key devkey --secret secret `
  --identity alice --room demo
```

Then open https://livekit.io/meet (or your app) with `ws://localhost:7880` and the token.

## Node.js server SDK example

```javascript
import { AccessToken } from 'livekit-server-sdk';

const token = new AccessToken('devkey', 'secret', {
  identity: 'sip-gateway',
  ttl: '1h',
});
token.addGrant({ roomJoin: true, room: 'demo', canPublish: true, canSubscribe: true });
console.log(token.toJwt());
```

Use server-side tokens; never expose the API secret in a browser.

## Front-end (browser) example

```javascript
import { Room, RoomEvent, Track } from 'livekit-client';

const room = new Room({ adaptiveStream: true, dynacast: true });
await room.connect('wss://media.example.com', token);
await room.localParticipant.enableCameraAndMicrophone();
room.on(RoomEvent.TrackSubscribed, (track, publication, participant) => {
  const el = track.attach();
  document.getElementById('remote').appendChild(el);
});
```

## SIP integration (`livekit-sip`)

The SIP service acts as a bridge: it answers/creates SIP calls and joins participants to a LiveKit room. Typical config (`livekit-sip.yaml`):

```yaml
api_key: devkey
api_secret: secret
ws_url: ws://127.0.0.1:7880
sip:
  listen:
    - udp:0.0.0.0:5060
    - tcp:0.0.0.0:5060
  # outgoing trunk to Kamailio/FreeSWITCH/carrier
  trunk:
    host: 10.0.0.10
    port: 5060
    transport: udp
  # incoming DID -> room mapping via Dispatcher rule or API
```

Common flows:

1. **SIP → LiveKit**: carrier INVITEs a DID; `livekit-sip` answers, creates/joins a room, publishes SIP audio as a track; browser participants subscribe.
2. **LiveKit → SIP**: a participant requests "dial out"; the server API creates a SIP participant that INVITEs a phone number and publishes its audio into the room.
3. **PSTN conference**: multiple SIP legs join the same room; LiveKit acts as the conferencing core.

Things to verify during interop:

- **Codecs**: WebRTC defaults to Opus + VP8/H.264; SIP trunks may offer PCMU/PCMA or H.264 only. Transcoding is required; LiveKit handles Opus well, but video transcoding may need Egress/config support.
- **DTMF**: SIP RFC 4733 telephone-event → LiveKit data messages or participant events → in-app UI; reverse path for IVR navigation.
- **DTLS-SRTP ↔ SDES/RTP**: the bridge terminates encryption on both sides. Never treat it as end-to-end encrypted.
- **API callbacks**: use LiveKit webhooks/participant attributes to map a Call-ID to a room/participant for troubleshooting.
- **Scaling**: run multiple `livekit-sip` instances behind Kamailio dispatcher; room state is in LiveKit, so any SIP node can join a room.

## WebRTC protocols to know alongside LiveKit

| Protocol/RFC | Why |
|---|---|
| RFC 6455 WebSocket | Signalling transport |
| RFC 7064 / TURN URI | STUN/TURN configuration |
| RFC 5763 / 5764 | DTLS-SRTP keying |
| RFC 7587 | Opus in RTP |
| RFC 6184 | H.264 in RTP |
| RFC 4585 | RTCP feedback (NACK, PLI, FIR) |
| ICE / trickle ICE | Candidate discovery; trickle requires careful SDP handling in SIP bridges |

## Observability

- LiveKit has Prometheus metrics and a `livekit-cli` for room inspection.
- Log room name, participant identity, track SID and SIP Call-ID together. Without that correlation, debugging a SIP-to-browser call is painful.
- Load test with `livekit-cli load-test` before changing SFU sizing.
- For SFU quality, watch `bytes sent/received`, `nack`, `pli`, `jitter`, and participant RTT.

## When to use LiveKit vs a classic SIP conference

- Use **LiveKit** when the primary users are browsers/apps, you need data channels, adaptive streaming, recording/Egress, or multi-modal (video + screen share) rooms.
- Use **FreeSWITCH mod_conference** when the primary users are SIP phones/PSTN, you need tight dialplan control and telephony features.
- Use **both** with `livekit-sip` or a SIP trunk when you need browser users and telephony users in the same conference.
