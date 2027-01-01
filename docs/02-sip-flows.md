# SIP flows with full messages

All examples use `alice@example.com` calling `bob@example.com`. Domain `example.com` resolves to proxy `proxy.example.com`. travis is a B2BUA-free proxy unless stated otherwise. Values such as tags and branch IDs are illustrative.

Legend for diagrams:

```
 UA ──request──> proxy ──request──> UA
 UA <─response── proxy <─response── UA
```

## 1. REGISTER (and authenticated REGISTER)

```
Alice                    Proxy/Registrar
  |-- REGISTER (no auth) ---------------->|
  |<-- 401 Unauthorized (nonce, realm) ---|
  |-- REGISTER (Authorization) ---------->|
  |<-- 200 OK (Contact, Expires) ---------|
```

```text
REGISTER sip:example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK reg1;rport
From: <sip:alice@example.com>;tag=4f3a1
To: <sip:alice@example.com>
Call-ID: reg-alice-001@example.com
CSeq: 1 REGISTER
Contact: <sip:alice@192.0.2.10:5060>;expires=3600
Expires: 3600
Max-Forwards: 70
User-Agent: Softphone/1.0
Content-Length: 0
```

```text
SIP/2.0 401 Unauthorized
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK reg1;received=203.0.113.5;rport=5060
From: <sip:alice@example.com>;tag=4f3a1
To: <sip:alice@example.com>;tag=px1
Call-ID: reg-alice-001@example.com
CSeq: 1 REGISTER
WWW-Authenticate: Digest realm="example.com", nonce="4c2f...", qop="auth", algorithm=MD5
Content-Length: 0
```

```text
REGISTER sip:example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK reg2;rport
From: <sip:alice@example.com>;tag=4f3a1
To: <sip:alice@example.com>
Call-ID: reg-alice-001@example.com
CSeq: 2 REGISTER
Contact: <sip:alice@192.0.2.10:5060>;expires=3600
Authorization: Digest username="alice", realm="example.com", nonce="4c2f...",
 uri="sip:example.com", response="...", algorithm=MD5, qop=auth, nc=00000001, cnonce="0a4f"
Expires: 3600
Content-Length: 0
```

```text
SIP/2.0 200 OK
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK reg2;received=203.0.113.5;rport=5060
From: <sip:alice@example.com>;tag=4f3a1
To: <sip:alice@example.com>;tag=px2
Call-ID: reg-alice-001@example.com
CSeq: 2 REGISTER
Contact: <sip:alice@192.0.2.10:5060>;expires=3600
Date: Mon, 24 Nov 2025 10:00:00 GMT
Content-Length: 0
```

Key points: CSeq increments on the retry; branch changes (new transaction); To tag appears in responses; registrar stores AoR → Contact binding. Remove a binding with `Expires: 0` on a specific Contact.

## 2. Basic call: INVITE / 180 / 200 / ACK / BYE

```
Alice              Proxy              Bob
  |-- INVITE (SDP offer) ---->|--- INVITE -------->|
  |<-- 100 Trying ------------|                    |
  |                           |<-- 180 Ringing ----|
  |<-- 180 Ringing -----------|                    |
  |                           |<-- 200 OK (SDP ans)|
  |<-- 200 OK (SDP answer) ---|                    |
  |-- ACK ------------------->|---- ACK ---------->|
  |<=========== RTP / RTCP =======================>|
  |-- BYE ------------------->|---- BYE ---------->|
  |<-- 200 OK ----------------|<-- 200 OK ---------|
```

INVITE:

```text
INVITE sip:bob@example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call1;rport
From: "Alice" <sip:alice@example.com>;tag=1a2b3c
To: <sip:bob@example.com>
Call-ID: call-1001@example.com
CSeq: 1 INVITE
Contact: <sip:alice@192.0.2.10:5060>
Max-Forwards: 70
Supported: replaces, timer
Allow: INVITE, ACK, BYE, CANCEL, OPTIONS, UPDATE, SUBSCRIBE, NOTIFY, REFER, INFO
Session-Expires: 1800;refresher=uac
Content-Type: application/sdp
Content-Length: 187

v=0
o=- 2890844526 2890844526 IN IP4 192.0.2.10
s=-
c=IN IP4 192.0.2.10
t=0 0
m=audio 49170 RTP/AVP 0 101
a=rtpmap:0 PCMU/8000
a=rtpmap:101 telephone-event/8000
a=fmtp:101 0-16
a=sendrecv
```

Provisional and final responses:

```text
SIP/2.0 100 Trying
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call1;received=203.0.113.5;rport=5060
From: "Alice" <sip:alice@example.com>;tag=1a2b3c
To: <sip:bob@example.com>
Call-ID: call-1001@example.com
CSeq: 1 INVITE
Content-Length: 0
```

```text
SIP/2.0 180 Ringing
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call1;received=203.0.113.5;rport=5060
From: "Alice" <sip:alice@example.com>;tag=1a2b3c
To: <sip:bob@example.com>;tag=bobtag7
Call-ID: call-1001@example.com
CSeq: 1 INVITE
Contact: <sip:bob@192.0.2.20:5060>
Content-Length: 0
```

```text
SIP/2.0 200 OK
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call1;received=203.0.113.5;rport=5060
From: "Alice" <sip:alice@example.com>;tag=1a2b3c
To: <sip:bob@example.com>;tag=bobtag7
Call-ID: call-1001@example.com
CSeq: 1 INVITE
Contact: <sip:bob@192.0.2.20:5060>
Session-Expires: 1800;refresher=uac
Require: timer
Content-Type: application/sdp
Content-Length: 165

v=0
o=- 2890844600 2890844600 IN IP4 192.0.2.20
s=-
c=IN IP4 192.0.2.20
t=0 0
m=audio 5004 RTP/AVP 0 101
a=rtpmap:0 PCMU/8000
a=rtpmap:101 telephone-event/8000
a=fmtp:101 0-16
a=sendrecv
```

```text
ACK sip:bob@192.0.2.20:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK ack1;rport
From: "Alice" <sip:alice@example.com>;tag=1a2b3c
To: <sip:bob@example.com>;tag=bobtag7
Call-ID: call-1001@example.com
CSeq: 1 ACK
Route: <sip:proxy.example.com;lr>
Max-Forwards: 70
Content-Length: 0
```

```text
BYE sip:alice@192.0.2.10:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.20:5060;branch=z9hG4bK bye1;rport
From: "Bob" <sip:bob@example.com>;tag=bobtag7
To: "Alice" <sip:alice@example.com>;tag=1a2b3c
Call-ID: call-1001@example.com
CSeq: 2 BYE
Route: <sip:proxy.example.com;lr>
Reason: SIP;cause=200;text="Call completed"
Content-Length: 0
```

Observe: ACK and BYE reuse Call-ID and tags, but use new branches; CSeq number goes 1 (INVITE/ACK), then 2 (BYE) in each direction independently.

## 3. Early media with PRACK (RFC 3262)

```
Alice                 Bob
  |-- INVITE ---------->|
  |<- 183 (Require:100rel, RSeq:1, SDP) -|
  |-- PRACK (RAck:1 1 INVITE) ---------->|
  |<- 200 OK (PRACK) ----|
  |<- 180 Ringing -------|
  |<- 200 OK (INVITE) ---|
  |-- ACK -------------->|
```

```text
SIP/2.0 183 Session Progress
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call2;rport
From: "Alice" <sip:alice@example.com>;tag=aa11
To: <sip:bob@example.com>;tag=bb22
Call-ID: call-1002@example.com
CSeq: 1 INVITE
Require: 100rel
RSeq: 1
Contact: <sip:bob@192.0.2.20:5060>
Content-Type: application/sdp
Content-Length: ...

v=0
o=- 1 1 IN IP4 192.0.2.20
s=-
c=IN IP4 192.0.2.20
t=0 0
m=audio 5004 RTP/AVP 0
a=rtpmap:0 PCMU/8000
a=sendrecv
```

```text
PRACK sip:bob@192.0.2.20:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK prack1;rport
From: "Alice" <sip:alice@example.com>;tag=aa11
To: <sip:bob@example.com>;tag=bb22
Call-ID: call-1002@example.com
CSeq: 2 PRACK
RAck: 1 1 INVITE
Max-Forwards: 70
Content-Length: 0
```

`RAck: <RSeq> <CSeq> <method>` must match the 18x being acknowledged.

## 4. CANCEL

```
Alice              Bob
  |-- INVITE ------->|
  |<- 100 Trying ----|
  |-- CANCEL ------->|
  |<- 200 OK(CANCEL)-|
  |<- 487 Request Terminated (for INVITE) -|
  |-- ACK ---------->|
```

```text
CANCEL sip:bob@example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK call3;rport
From: "Alice" <sip:alice@example.com>;tag=cc11
To: <sip:bob@example.com>
Call-ID: call-1003@example.com
CSeq: 1 CANCEL
Max-Forwards: 70
Content-Length: 0
```

CANCEL reuses the INVITE's branch and CSeq number but has method CANCEL. It stops the transaction, not an established dialog. Once a 2xx for INVITE exists, CANCEL is too late — use BYE.

## 5. OPTIONS (capability / keepalive)

```text
OPTIONS sip:bob@example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK opt1;rport
From: <sip:alice@example.com>;tag=opt11
To: <sip:bob@example.com>
Call-ID: opt-1004@example.com
CSeq: 1 OPTIONS
Max-Forwards: 70
Accept: application/sdp
Content-Length: 0
```

```text
SIP/2.0 200 OK
Via: ...
From: ...;tag=opt11
To: <sip:bob@example.com>;tag=opt22
Call-ID: opt-1004@example.com
CSeq: 1 OPTIONS
Allow: INVITE, ACK, BYE, CANCEL, OPTIONS, INFO, SUBSCRIBE, NOTIFY, REFER, MESSAGE
Accept: application/sdp, application/pidf+xml
Supported: 100rel, timer, replaces
Content-Length: 0
```

## 6. SUBSCRIBE / NOTIFY (presence, MWI, dialog, refer)

```
Watcher                Presence server
  |-- SUBSCRIBE (Event: presence, Expires: 3600) ->|
  |<- 200 OK -------------------------------------|
  |<- NOTIFY (Subscription-State: active; PIDF) --|
  |-- 200 OK (NOTIFY) ---------------------------->|
  |<- NOTIFY (Subscription-State: terminated;reason=timeout) -|
  |-- 200 OK ------------------------------------->|
```

```text
SUBSCRIBE sip:presence.example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK sub1;rport
From: <sip:alice@example.com>;tag=sub11
To: <sip:bob@example.com>
Call-ID: sub-1005@example.com
CSeq: 1 SUBSCRIBE
Contact: <sip:alice@192.0.2.10:5060>
Event: presence
Expires: 3600
Accept: application/pidf+xml
Max-Forwards: 70
Content-Length: 0
```

```text
NOTIFY sip:alice@192.0.2.10:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.53:5060;branch=z9hG4bK nfy1;rport
From: <sip:bob@example.com>;tag=nfy11
To: <sip:alice@example.com>;tag=sub11
Call-ID: sub-1005@example.com
CSeq: 1 NOTIFY
Contact: <sip:presence.example.com>
Event: presence
Subscription-State: active;expires=3600
Content-Type: application/pidf+xml
Content-Length: ...

<?xml version="1.0" encoding="UTF-8"?>
<presence xmlns="urn:ietf:params:xml:ns:pidf" entity="sip:bob@example.com">
  <tuple id="b1">
    <status><basic>open</basic></status>
    <contact priority="1.0">sip:bob@192.0.2.20</contact>
  </tuple>
</presence>
```

Common event packages:

| Event package | Body | Use |
|---|---|---|
| `presence` | PIDF XML | Buddy status |
| `dialog` | dialog-info XML | Call state / busy lamp field |
| `message-summary` | `application/simple-message-summary` | Message waiting indicator (MWI) |
| `refer` | empty / multipart | Transfer progress |
| `reg` | registration XML | Registration state (RFC 3680) |
| ` conference-info` | XML | Conference state |

## 7. PUBLISH (presence state)

```
Publisher               Presence server
  |-- PUBLISH (Event: presence, SDP/PIDF, Expires) ->|
  |<- 200 OK with Expires and SIP-ETag ------------|
  |-- PUBLISH (SIP-If-Match: previous ETag) ------->|  (update)
  |<- 200 OK with new SIP-ETag --------------------|
  |-- PUBLISH (SIP-If-Match: etag, Expires: 0) ---->|  (withdraw)
  |<- 200 OK --------------------------------------|
```

```text
PUBLISH sip:alice@example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK pub1;rport
From: <sip:alice@example.com>;tag=pub11
To: <sip:alice@example.com>
Call-ID: pub-1006@example.com
CSeq: 1 PUBLISH
Event: presence
Expires: 3600
Content-Type: application/pidf+xml
Content-Length: ...

<?xml version="1.0" encoding="UTF-8"?>
<presence xmlns="urn:ietf:params:xml:ns:pidf" entity="sip:alice@example.com">
  <tuple id="a1">
    <status><basic>open</basic><note>In a meeting</note></status>
  </tuple>
</presence>
```

```text
SIP/2.0 200 OK
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK pub1;rport
From: <sip:alice@example.com>;tag=pub11
To: <sip:alice@example.com>;tag=ps11
Call-ID: pub-1006@example.com
CSeq: 1 PUBLISH
Expires: 3600
SIP-ETag: etag-abc123
Content-Length: 0
```

The `SIP-ETag` conditionally updates or removes published state with `SIP-If-Match`. When training, compare PUBLISH (client pushes state) against SUBSCRIBE/NOTIFY (server pushes state to watchers).

## 8. REFER (call transfer)

Scenario: Alice and Bob are talking. Alice transfers Bob to Carol.

```
Alice                 Bob                  Carol
  |-- REFER (Refer-To: carol) ------------>|
  |<- 202 Accepted ------------------------|
  |<- NOTIFY (refer; state: trying) -------|
  |-- 200 OK (NOTIFY) -------------------->|
  |                     |-- INVITE (Replaces: old dialog?) -->|
  |                     |<- 200 OK ---------------------------|
  |                     |-- ACK ----------------------------->|
  |<- NOTIFY (refer; state: complete) -----|
  |-- 200 OK (NOTIFY) -------------------->|
```

```text
REFER sip:bob@192.0.2.20:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK ref1;rport
From: "Alice" <sip:alice@example.com>;tag=ref11
To: "Bob" <sip:bob@example.com>;tag=ref22
Call-ID: call-1007@example.com
CSeq: 3 REFER
Refer-To: <sip:carol@example.com>
Referred-By: <sip:alice@example.com>
Contact: <sip:alice@192.0.2.10:5060>
Allow-Events: refer
Content-Length: 0
```

```text
SIP/2.0 202 Accepted
Via: ...
CSeq: 3 REFER
Content-Length: 0
```

```text
NOTIFY sip:alice@192.0.2.10:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.20:5060;branch=z9hG4bK nref1;rport
From: "Bob" <sip:bob@example.com>;tag=ref22
To: "Alice" <sip:alice@example.com>;tag=ref11
Call-ID: call-1007@example.com
CSeq: 4 NOTIFY
Event: refer
Subscription-State: terminated;reason=noresource
Content-Type: message/sipfrag
Content-Length: 23

SIP/2.0 200 OK
```

Notes: RFC 3515 says the REFER receiver implicitly subscribes to the `refer` event; many implementations send an explicit SUBSCRIBE anyway. Attended transfer uses `Replaces: <call-id>;to-tag=...;from-tag=...` on the new INVITE to swap the existing leg.

## 9. INFO (DTMF, ISUP, media-server control)

```
Alice                  Bob
  |-- INFO (application/dtmf-relay) ------->|
  |<- 200 OK -------------------------------|
```

```text
INFO sip:bob@192.0.2.20:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK info1;rport
From: "Alice" <sip:alice@example.com>;tag=inf11
To: "Bob" <sip:bob@example.com>;tag=inf22
Call-ID: call-1008@example.com
CSeq: 5 INFO
Info-Package: dtmf-relay
Content-Type: application/dtmf-relay
Content-Length: 22

Signal=5
Duration=160
```

For RFC 6086 Info Packages, the responder advertises `Recv-Info:` in INVITE/18x/2xx and rejects unknown packages with `469 Bad Info Package`. Prefer RFC 4733 telephone-event for DTMF in new systems; INFO DTMF is legacy but widespread.

## 10. MESSAGE (page-mode IM/SMS)

```text
MESSAGE sip:bob@example.com SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK msg1;rport
From: <sip:alice@example.com>;tag=msg11
To: <sip:bob@example.com>
Call-ID: msg-1009@example.com
CSeq: 1 MESSAGE
Content-Type: text/plain;charset=utf-8
Content-Length: 12

Hello Bob!
```

No dialog, no SDP. 200 OK ends it. For long-lived chat use MSRP (RFC 4975).

## 11. UPDATE (early media change)

```
Alice                     Bob
  |-- INVITE (offer1) ------------>|
  |<- 183 (answer1, 100rel) ------|
  |-- PRACK --------------------->|
  |-- UPDATE (offer2) ----------->|   (before final response)
  |<- 200 OK (answer2) -----------|
  |<- 200 OK (INVITE) ------------|
  |-- ACK ----------------------->|
```

```text
UPDATE sip:bob@192.0.2.20:5060 SIP/2.0
Via: SIP/2.0/UDP 192.0.2.10:5060;branch=z9hG4bK upd1;rport
From: <sip:alice@example.com>;tag=u11
To: <sip:bob@example.com>;tag=u22
Call-ID: call-1010@example.com
CSeq: 3 UPDATE
Content-Type: application/sdp
Content-Length: ...

v=0
o=- 2 2 IN IP4 192.0.2.10
s=-
c=IN IP4 192.0.2.10
t=0 0
m=audio 49170 RTP/AVP 111
a=rtpmap:111 opus/48000/2
```

## 12. Session timer refresh (RFC 4028)

```
  |-- re-INVITE (Session-Expires: 1800) --->|
  |<- 200 OK -------------------------------|
  |-- ACK --------------------------------->|
```

or, with `refresher=uas`, the other side sends the refresh. If nobody refreshes before the timer expires, both UAs send BYE. This is why calls "randomly drop" at a fixed interval.

## 13. Loop / fork / failure route (proxy view)

```
            INVITE
              |
        +-----+------+
        |            |
     branch 1     branch 2
     (480 Busy)   (200 OK)
        |            |
     failure     best branch wins
     route       200 OK to UAC, CANCEL other branch
```

A stateful proxy adds Record-Route, forks with distinct branches, and sends CANCEL on losing branches after a final 2xx/6xx. In Kamailio this is `tm_fork_request()` plus `failure_route` and `branch_route`.

## 14. Fast way to generate each flow with sipp

```powershell
# Basic UAC
sipp -sn uac 192.0.2.53:5060 -s bob -l 1 -m 1

# UAS
sipp -sn uas

# Custom scenario from file
sipp -sf scenario_publish.xml 192.0.2.53:5060 -m 1
```

Example files are in `scripts/sipp/`. Use `-trace_msg` and `-trace_err` to dump messages, or capture with `sngrep -l`.

## Reading checklist for any trace

1. Which dialog? Call-ID + tags.
2. Which transaction? Via branch + CSeq method.
3. Who sent the offer, who sent the answer? Are m-lines aligned?
4. Was a 1xx reliable? Is there PRACK/RAck?
5. Which hop added/removed Record-Route, Via, P-Asserted-Identity?
6. What ended the session: BYE, CANCEL, session timer, or transport failure?
