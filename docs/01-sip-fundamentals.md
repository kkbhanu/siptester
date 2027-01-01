# SIP fundamentals

SIP (Session Initiation Protocol, RFC 3261) is an application-layer signalling protocol for creating, modifying and terminating multimedia sessions. It does **not** carry media. It is text-based, HTTP-like and designed to be routed through proxies.

## What SIP does and does not do

| Does | Does not |
|---|---|
| Locate users (REGISTER, location service) | Encode voice samples |
| Create/modify/terminate sessions (SDP offer/answer) | Guarantee QoS |
| Authenticate and authorize requests | Provide media encryption by itself (that is SRTP/DTLS) |
| Fork to multiple endpoints, redirect, transfer | Act as a media relay (unless it is a B2BUA with media) |
| Carry small pieces of application data (INFO, MESSAGE, NOTIFY) | Act as a message queue |

## Logical components

- **User Agent Client (UAC)** — sends requests.
- **User Agent Server (UAS)** — receives requests and sends responses.
- **Proxy** — forwards requests on behalf of UACs. Can be stateless or transaction-stateful. Does not terminate a dialog.
- **Registrar** — accepts REGISTER and stores bindings in a location service.
- **Redirect server** — answers with 3xx and lets the UAC try a new address.
- **B2BUA** — terminates and re-creates dialogs (e.g. FreeSWITCH). It *is* two UAs, so it sees and can rewrite everything.
- **Location service** — database mapping AoR (address-of-record) to one or more contacts.
- **Presence server** — accepts PUBLISH, answers SUBSCRIBE, sends NOTIFY.

## Addresses and identifiers

| Concept | Example | Notes |
|---|---|---|
| SIP URI | `sip:alice@example.com` | User@domain; not tied to a device. |
| SIPS URI | `sips:alice@example.com` | Requires TLS on every hop. |
| tel URI | `tel:+15551234567` | RFC 3966; E.164 number. |
| AoR | `sip:alice@example.com` | Identity used for registration. |
| Contact | `sip:alice@192.0.2.10:5060;transport=udp` | Actual device location; can have `+sip.instance` and `reg-id`. |
| Call-ID | `f81d4fae-7dec-11d0-a765-00a0c91e6bf6@example.com` | Globally unique per session. |
| Tag | `;tag=1a2b3c` | Local identifier added by each UA; To tag + From tag + Call-ID identify a dialog. |
| Branch | `z9hG4bK...` | Magic cookie identifies a transaction. |

## Request line and methods

```
INVITE sip:bob@example.com SIP/2.0
```

Methods in RFC 3261: `INVITE`, `ACK`, `BYE`, `CANCEL`, `OPTIONS`, `REGISTER`.
Extensions: `PRACK` (3262), `SUBSCRIBE`/`NOTIFY` (6665), `UPDATE` (3311), `MESSAGE` (3428), `REFER` (3515), `INFO` (6086), `PUBLISH` (3903), `ACK`.

Method classification matters:

- **Invite transaction** — INVITE uses a special state machine with retransmissions and a final ACK.
- **Non-INVITE transaction** — all other methods; simple request/response with retransmissions.

## Core headers you will see in every trace

| Header | Meaning / where it changes |
|---|---|
| `Via` | Route back for responses; each proxy adds its own top Via. Contains `branch`, `rport`, `received`. |
| `From` | Logical caller; has `tag`. |
| `To` | Logical callee; gains a `tag` in responses (dialog creation). |
| `Call-ID` | Session identifier, unchanged throughout. |
| `CSeq` | Method + integer sequence; increases for each new request in a dialog. ACK matched to INVITE's CSeq number. |
| `Contact` | Where to send subsequent requests directly; address-of-record vs contact distinction is critical. |
| `Route` / `Record-Route` | Forced hop list. Proxy inserts Record-Route in INVITE; UAs copy it into Route for in-dialog requests. |
| `Max-Forwards` | Hop limit, like IP TTL; default 70. |
| `Content-Type` / `Content-Length` | Body description (usually `application/sdp`). |
| `Supported` / `Require` / `Unsupported` | Option tags. `Require` forces 420 if unsupported. Common tags: `100rel`, `timer`, `outbound`, `replaces`. |
| `Allow` | Methods the UA supports. |
| `User-Agent` / `Server` | Fingerprinting information — useful when debugging interop. |
| `Authorization` / `Proxy-Authorization` | Digest credentials for REGISTER/INVITE. |
| `WWW-Authenticate` / `Proxy-Authenticate` | 401/407 challenge with realm, nonce, algorithm, qop. |
| `Expires` | Registration or subscription lifetime. |

## Dialogs

A dialog is a peer-to-peer relationship between two UAs that lasts for some time. It is identified by:

```
Call-ID + local tag (From tag in one direction) + remote tag (To tag)
```

- A dialog starts when a UAS sends a 2xx to INVITE (or a reliable 18x with a To tag).
- An early dialog exists after a provisional response with a To tag.
- Requests inside a dialog increment `CSeq` and include the same Call-ID and tags.
- `BYE` ends the dialog; REFER creates a new one (with `Replaces`).

## Transactions

A transaction = request + all responses + retransmissions, identified by the top `Via: branch` and the CSeq method.

- INVITE client transaction: `Trying → Proceeding → Completed → Done`.
- Non-INVITE: `Trying → Proceeding/Completed → Done`.
- UDP retransmissions use timers T1 (500 ms default), T2 (4 s), T4 (5 s).
- A proxy that is transaction-stateful can match retransmissions and avoid duplicate forwarding.

Understanding "dialog vs transaction" explains most confusing behaviour: CANCEL terminates a transaction, not a dialog; BYE terminates a dialog; a retransmitted 200 OK belongs to the same transaction but a new ACK belongs to a new transaction with the same CSeq number.

## Status codes

| Class | Meaning | Common examples |
|---|---|---|
| 1xx | Provisional / progress | 100 Trying, 180 Ringing, 183 Session Progress, 187 Session Progress |
| 2xx | Success | 200 OK, 202 Accepted (REFER) |
| 3xx | Redirection | 301 Moved Permanently, 302 Moved Temporarily, 300 Multiple Choices |
| 4xx | Client error | 401 Unauthorized, 403 Forbidden, 404 Not Found, 405 Method Not Allowed, 407 Proxy Auth Required, 408 Request Timeout, 410 Gone, 415 Unsupported Media Type, 420 Bad Extension, 480 Temporarily Unavailable, 481 Call/Transaction Does Not Exist, 486 Busy Here, 488 Not Acceptable Here, 491 Request Pending |
| 5xx | Server error | 500 Internal Server Error, 501 Not Implemented, 502 Bad Gateway, 503 Service Unavailable, 504 Gateway Timeout |
| 6xx | Global failure | 600 Busy Everywhere, 603 Decline, 604 Does Not Exist Anywhere, 606 Not Acceptable |

## SDP in one paragraph

SDP (RFC 8866 / 4566) is a line-oriented format:

```
v=0
o=- 3724394400 3724394405 IN IP4 192.0.2.10
s=Call
c=IN IP4 192.0.2.10
t=0 0
m=audio 49170 RTP/AVP 0 101
a=rtpmap:0 PCMU/8000
a=rtpmap:101 telephone-event/8000
a=fmtp:101 0-16
a=sendrecv
```

Read it as: "session-level defaults, then media sections". Each `m=` line is a media stream. `a=rtpmap` maps payload numbers to codecs/clock rates. `a=fmtp` adds codec parameters. Direction attributes control who sends. In an offer/answer exchange, the answerer keeps the same number of `m=` lines and sets `port 0` for anything it refuses.

## NAT and transport in practice

- UDP/5060 is classic; TCP/5060 and TLS/5061 matter for large bodies and NAT.
- MTU: keep SIP messages under ~1300 bytes over UDP to avoid IP fragmentation; use TCP/TLS when bodies grow (many ICE candidates, large NOTIFY bodies).
- `rport` (RFC 3581) fixes responses to the observed source port.
- SIP outbound (RFC 5626) keeps a TCP/TLS connection alive with CRLF pings and uses the same connection for inbound requests.
- Media NAT traversal is ICE/STUN/TURN, usually with an RTPengine/media relay on the SIP side.

## The one rule that saves hours

**Follow `Call-ID` + `CSeq` + `Via branch`.** If those line up, it is the same transaction/dialog; if not, you are looking at a different call leg. Label each leg (caller side, proxy, B2BUA, carrier side) before you decide whose bug it is.
