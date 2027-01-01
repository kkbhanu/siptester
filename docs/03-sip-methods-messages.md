# SIP methods and message reference

## Method quick table

| Method | RFC | Dialog? | Body | Purpose |
|---|---|---|---|---|
| INVITE | 3261 | Creates (or refreshes) | SDP offer | Establish a session |
| ACK | 3261 | In-dialog | Usually none, can carry SDP answer | Acknowledge final response to INVITE |
| BYE | 3261 | In-dialog | none | Terminate a dialog |
| CANCEL | 3261 | Not a dialog request | none | Cancel a pending transaction |
| OPTIONS | 3261 | No (usually) | optional SDP | Capability discovery / keepalive |
| REGISTER | 3261 | No | none | Bind AoR to Contact(s) |
| PRACK | 3262 | Early dialog | optional SDP | Acknowledge reliable 1xx |
| SUBSCRIBE | 6665 | Creates subscription dialog | none | Request state of an event package |
| NOTIFY | 6665 | In subscription dialog | event body | Deliver event state |
| PUBLISH | 3903 / 6665 family | No (uses SIP-ETag) | PIDF etc. | Publish my state to a server |
| REFER | 3515 | In-dialog | none | Ask peer to contact a third party (transfer) |
| INFO | 6086 | In INVITE dialog | application data | Carry DTMF, ISUP, control data |
| MESSAGE | 3428 | No | text/cpim | Page-mode instant message |
| UPDATE | 3311 | Early/established dialog | SDP | Change session parameters before final answer |
| ACK (for 2xx) | 3261 | In-dialog | optional | Unique to INVITE transaction |

## Header reference by job

### Routing and topology

| Header | Written by | Read for |
|---|---|---|
| `Via` | Every UA/proxy hop | Response path, branch/transaction ID, NAT (`received`, `rport`) |
| `Route` | UAC from Record-Route | Forced next hops for in-dialog requests |
| `Record-Route` | Proxy | "Stay in the path for future requests" |
| `Contact` | UA | Direct URI for subsequent requests/registration binding |
| `Path` | Registrar client/proxy | Record outbound proxies in registration (RFC 3327) |
| `Max-Forwards` | UAC | Loop protection |
| `Request-URI` | UAC | Target of the request; can be rewritten by proxies |

### Identity and security

| Header | Purpose |
|---|---|
| `From` + `From tag` | Local identity and dialog participant |
| `To` + `To tag` | Remote identity; To tag added by responder |
| `P-Asserted-Identity` | Verified caller identity inside trusted network (RFC 3325) |
| `P-Preferred-Identity` | Caller's preferred identity, to be asserted by network |
| `Privacy` | Restrict exposure of identity (e.g. `id`, `none`) |
| `Authorization` / `Proxy-Authorization` | Digest response |
| `WWW-Authenticate` / `Proxy-Authenticate` | 401/407 challenge |
| `Reason` | Protocol cause carried across boundaries (RFC 3326) |

### Dialog, transaction and feature negotiation

| Header | Purpose |
|---|---|
| `Call-ID`, `CSeq` | Dialog and message ordering |
| `Supported`, `Require`, `Unsupported`, `Proxy-Require` | Option tags |
| `Allow`, `Allow-Events` | Supported methods / event packages |
| `Session-Expires`, `Min-SE` | Session timers (RFC 4028) |
| `RSeq`, `RAck` | Reliable provisional responses (RFC 3262) |
| `Refer-To`, `Referred-By`, `Replaces` | Transfers (RFC 3515 / 3891) |
| `Subscription-State`, `Event`, `Expires` | Event notification (RFC 6665) |
| `SIP-ETag`, `SIP-If-Match` | Conditional PUBLISH |
| `Recv-Info`, `Info-Package` | INFO packages (RFC 6086) |
| `Geolocation`, `Geolocation-Routing`, `Geolocation-Error` | Location (RFC 6442) |

### SDP-related

| Header / attribute | Meaning |
|---|---|
| `Content-Type: application/sdp` | Body is SDP |
| `a=rtpmap:<pt> <codec>/<clock>[/<channels>]` | Payload type mapping |
| `a=fmtp:<pt> ...` | Codec parameters |
| `a=ptime`, `a=maxptime` | Packetization time |
| `a=sendrecv`, `sendonly`, `recvonly`, `inactive` | Media direction |
| `a=candidate` | ICE candidate (WebRTC / ICE SIP) |
| `a=fingerprint` | DTLS-SRTP certificate fingerprint |
| `a=crypto` | SDES-SRTP key (RFC 4568) |
| `a=rtcp-fb` | RTCP feedback for video (RFC 4585) |
| `a=ice-ufrag`, `a=ice-pwd` | ICE credentials |

## Dialog-creating rules (memorize)

A UAS creates a dialog when it sends a response with a **To tag** to a dialog-creating request (INVITE, SUBSCRIBE, REFER). A UAC creates a dialog when it receives such a response.

- 180 Ringing with To tag → early dialog.
- 200 OK to INVITE with To tag → confirmed dialog.
- 200 OK to OPTIONS with no To tag → no dialog (usually).
- CANCEL never has a To tag from the UAS in the sense of creating a dialog.

## CSeq rules

- Each new request inside a dialog increments CSeq.
- Retransmissions keep the same CSeq *and* branch.
- ACK to a non-2xx final response uses the same CSeq number as the INVITE but method ACK.
- ACK to 2xx is a **new transaction** with the same CSeq number.

## Common status codes and what they actually mean in operations

| Code | Practical meaning | First thing to check |
|---|---|---|
| 401 | Registrar/UA wants digest auth | realm, nonce, algorithm, username |
| 407 | Proxy wants auth | Proxy-Authorization in retried request |
| 403 | Authenticated but not allowed | ACL, IP, dialplan permission, blocked number |
| 404 | AoR not found | registration state, domain, ENUM/DNS |
| 408 | No response beforetimer | firewall, NAT binding, client offline |
| 480 | Temporarily unavailable | DND, no registered contact, call-forward rules |
| 481 | Call/transaction does not exist | stale dialog, wrong tags, restarted UAS |
| 486 | Busy here | endpoint busy, call-waiting off |
| 487 | Request terminated | CANCEL worked |
| 488 | Not acceptable here | codec/SDP mismatch |
| 491 | Request pending | glare: two re-INVITEs collided |
| 500/503 | Server failure / overloaded | proxy error log, dispatcher state, DB |
| 603 | Decline | user rejected; do not retry elsewhere |

## Compact forms

SIP defines compact header names, common in older carrier gear:

| Compact | Full |
|---|---|
| `v` | Via |
| `f` | From |
| `t` | To |
| `i` | Call-ID |
| `m` | Contact |
| `l` | Content-Length |
| `s` | Subject |
| `e` | Content-Encoding |
| `c` | Content-Type |

Your parser must accept both. `sngrep` and Wireshark normalize them.

## Bodies you will meet

| Content-Type | Where | Notes |
|---|---|---|
| `application/sdp` | INVITE, 200, ACK, UPDATE, PRACK | Media negotiation |
| `application/pidf+xml` | PUBLISH, NOTIFY | Presence |
| `application/dialog-info+xml` | NOTIFY | Dialog state / BLF |
| `application/simple-message-summary` | NOTIFY | MWI |
| `message/sipfrag` | NOTIFY (refer) | Embedded SIP status line |
| `application/dtmf-relay` | INFO | Proprietary/legacy DTMF |
| `application/isup` | INFO, 183 | PSTN interop |
| `text/plain`, `message/cpim` | MESSAGE | IM/SMS |
| `multipart/mixed` | 183, NOTIFY, INFO | SDP + ISUP + location together |
| `application/pidf+xml` (PIDF-LO) | INVITE, NOTIFY | Emergency location |

## Debugging heuristics

- A 100 Trying from a proxy does not mean the endpoint received the INVITE. Look for the forwarded INVITE and the endpoint's 180/200.
- "Ringing but no audio on answer" usually means SDP answer port mismatch, late media, or NAT pinhole not opened.
- Repeated 401 with the same response means credentials or nonce handling are broken; repeated 407 means proxy auth or the wrong realm.
- 481 after a transfer usually means the `Replaces` tags are wrong or the original dialog was already destroyed.
- If CANCEL gets 200 OK but INVITE still rings, the UAS is likely a B2BUA that created a second dialog your CANCEL cannot reach.
