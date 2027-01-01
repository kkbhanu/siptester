# VoIP Operations Portal — Plan & Architecture

> One self-hosted portal for SIP functional testing, load & security testing, packet
> analysis, FreeSWITCH/Kamailio debugging and HA failover validation.

This document is the blueprint for the tool implemented in `portal/`. It is deliberately
self-contained: Python 3.11+ standard library only, no pip install, works offline on a
laptop or on a jump host inside a lab.

---

## 1. Goals

| # | Goal | Portal capability |
|---|---|---|
| G1 | Exercise every common SIP flow from a browser | REGISTER, INVITE/ACK/BYE, CANCEL, OPTIONS, SUBSCRIBE/NOTIFY, PUBLISH, MESSAGE, REFER, INFO, UPDATE, raw request editor |
| G2 | Generate realistic SIP load | OPTIONS/REGISTER/INVITE/SUBSCRIBE/MESSAGE scenarios, CPS control, concurrency, ramp, RTP, live metrics |
| G3 | Find SIP security weaknesses safely | auth enforcement, method/Allow fingerprint, TLS certificate review, open-registration/open-relay heuristics, controlled credential probe, resilience flood |
| G4 | Understand traffic without Wireshark | PCAP/PCAPNG upload, SIP ladder diagrams, call metrics (PDD/setup/duration), RTP loss/jitter/MOS, issue detection |
| G5 | Debug the platforms | FreeSWITCH ESL console, Kamailio `kamcmd` console, allow-listed commands, log tailing |
| G6 | Validate high availability | continuous SIP/TCP/HTTP probes, state timeline, availability/MTTR, mock primary/standby failover scenarios, keepalived generator |
| G7 | Be safe and auditable | target scope allow-list, explicit confirmation for active tests, audit log, localhost bind by default |

### Non-goals (for this version)

- Billing-grade CDR storage, multi-tenant RBAC, SSO.
- Line-rate packet capture on the NIC. The portal analyses uploaded PCAPs and receives
  HEP/mirror traffic. For full-line capture use `dumpcap`/`heplify` and upload or forward.
- Replacing sipp/tshark. The portal offers a built-in engine and *detects* these tools so
  they can be used from the same workflow.

---

## 2. Personas & main journeys

- **VoIP engineer** — "Call the lab IVR, subscribe to presence, see the ladder." → SIP Flows.
- **QA / performance engineer** — "Run 50 CPS for 5 min against Kamailio and watch p95." → Load Test.
- **Security engineer** — "Check that REGISTER is challenged and TLS is not expired." → Security.
- **NOC / support** — "A customer sent a PCAP; show the failed calls and RTP loss." → PCAP.
- **Platform engineer** — "Tail FreeSWITCH logs and check sofia profile state." → Debug.
- **SRE** — "Kill the primary and measure how long probes take to see the standby." → HA.

---

## 3. Architecture

```
                  ┌──────────────────────────── Browser SPA ────────────────────────────┐
                  │ Overview | Flows | Load | Security | PCAP | Capture | FS | KAM | HA  │
                  └───────────────▲──────────────────────────────┬──────────────────────┘
                                  │ JSON / polling               │ raw pcap upload
┌─────────────────────────────────┴──────────────────────────────▼──────────────────────┐
│                          portal/server.py  (ThreadingHTTPServer)                       │
│  auth token · routing · static files · audit · job API · scope guard                    │
├──────────────┬──────────────┬──────────────┬──────────────┬──────────────┬─────────────┤
│ sip/client   │ loadtest     │ security     │ pcap/analyze │ adapters     │ ha          │
│ message      │ metrics      │ scope        │ pcap parser  │ ESL / kamcmd │ probes      │
│ digest auth  │ RTP          │ findings     │ SIP + RTP    │ logs         │ mock HA     │
├──────────────┴──────────────┴──────────────┴──────────────┴──────────────┴─────────────┤
│ Lab: SIP registrar/UAS · RTP echo · HEP/mirror capture · mock primary/standby            │
└──────────────────────────────────────────────────────────────────────────────────────────┘
                    UDP/TCP/TLS SIP        PCAP files        HEP 9060      ESL 8021 / kamcmd 2046
```

### Key design decisions

1. **No third-party runtime dependencies.** The SIP stack, digest auth, SDP, RTP, PCAP
   and PCAPNG parsers are implemented with the standard library. This keeps deployment to
   "copy the folder, run one command" and works in locked-down customer networks.
2. **Synchronous SIP engine per call, threaded executor.** Each call owns its socket, so
   there is no shared transaction state. Load tests are a bounded worker pool fed by a
   token bucket, which makes CPS predictable and cancellation immediate.
3. **Jobs for anything slow.** Flows, load, security, PCAP, HA monitors and scenario runs
   are jobs with live event streams (polled by the UI) and persisted results.
4. **Safety by allow-list.** Active tests are refused unless the target is localhost or
   matches the configured hosts/CIDRs. Every action is written to the audit log.
5. **Built-in lab.** A real SIP registrar/UAS + RTP echo + mock HA pair means the portal
   is demonstrable with zero external infrastructure; point it at Kamailio/FreeSWITCH
   when ready.
6. **Optional tool integration.** When `sipp`, `tshark`, `fs_cli`, `kamcmd` exist they are
   detected and used by the relevant modules; the portal still works without them.

---

## 4. Module detail

### 4.1 SIP engine (`portal/sip/`)

- `message.py` — lossless SIP message parse/build, compact headers, CRLF folding,
  header parameters, URI parsing, deterministic branch/tag/Call-ID generation.
- `transport.py` — connected UDP, TCP frame decoder (Content-Length), TLS with
  `verify` on/off; IPv4/IPv6; exact local address/port used in Via/Contact.
- `client.py` — UAC with:
  - transaction matching on Call-ID + CSeq method, provisional collection, UDP retransmit;
  - digest auth (MD5, SHA-256, `qop=auth`, nonce count, 401/407, ACK before re-INVITE);
  - dialog handling (To tag, Contact target, Record-Route reverse route set);
  - flows: OPTIONS, REGISTER (and unregister), INVITE + SDP + ACK + RTP + BYE, CANCEL,
    SUBSCRIBE + NOTIFY handling + unsubscribe, PUBLISH, MESSAGE, REFER, INFO, UPDATE, raw;
  - transcript events (tx/rx with parsed summary + raw) for the ladder UI.

### 4.2 Load test (`portal/loadtest.py`)

- Scenarios: `options`, `register`, `invite`, `subscribe`, `message`, `publish`.
- Controls: target CPS, concurrency, ramp, duration, call duration, unique users, auth.
- Token bucket with global schedule; effective rate ramps linearly.
- RTP sent at 20 ms (PCMU) during INVITE calls; optional media receive statistics.
- Metrics: attempted/completed/success/failed/active, achieved CPS, response-code mix,
  latency min/avg/p50/p90/p95/p99/max, error samples, 1-second timeline.
- Safety: projected packets/sec is compared with `safety.maxPps`; explicit
  `acknowledge: true` is required above the cap. Scope guard applies.

### 4.3 Security tests (`portal/security.py`)

Passive-to-mildly-active checks only; all bounded and rate-limited:

| Check | What it proves | Severity if failed |
|---|---|---|
| `auth` | REGISTER/INVITE/SUBSCRIBE are challenged | Critical if 2xx |
| `methods` | OPTIONS/method Allow fingerprint, Server header | Info |
| `tls` | protocol, cipher, expiry, self-signed, SAN | High if expired/weak |
| `ports` | 5060/5061/5080 reachability (TCP + SIP OPTIONS) | Info |
| `relay` | unauthenticated INVITE is not relayed | High if 180/200 |
| `credential-probe` | small, rate-limited password list against REGISTER | Critical if hit |
| `resilience` | short capped OPTIONS flood, then service check | High if outage |

Every finding carries evidence, a remediation hint and the exact request/response excerpt.
A `credential-probe` never runs unless the operator supplies the wordlist and confirms
authorization. Scope is re-checked per target.

### 4.4 PCAP analysis (`portal/pcap.py`, `portal/analyze.py`)

- Reader: classic PCAP (little/big endian, µs/ns) and PCAPNG (SHB/IDB/EPB/SPB), link types
  Ethernet, Linux SLL/SLL2, NULL/loopback, raw IP; VLAN; IPv4/IPv6; UDP/TCP.
- SIP extraction: port 5060/5061 or payload signature; TCP stream reassembly by sequence.
- RTP extraction: RTP v2 heuristic, SSRC grouping, RFC 3550 jitter, loss/out-of-order/dup,
  bitrate, payload type, estimated MOS (clearly marked as an estimate).
- SIP intelligence: calls by Call-ID, PDD, setup time, talk duration, method/status mix,
  retransmissions, missing ACK/BYE, 4xx/5xx with reason, REGISTER/SUBSCRIBE counts,
  ladder per call with raw messages.
- Issues: high loss/jitter, one-way media, failed calls, auth loops, no final response.
- UI: file drop, summary, call table → ladder, RTP table, issues, JSON export.
- Sample generator produces a deterministic multi-call PCAP for demos/tests.

### 4.5 Live capture (`portal/capture.py`)

- HEP v3 listener (default UDP 9060) for Kamailio `siptrace`/`hep` and heplify/FreeSWITCH.
- Plain UDP mirror listener (default 9062) that parses SIP and RTP.
- In-memory ring buffer, per-call grouping, live ladder, start/stop/reset from the UI.
- Included config snippets for Kamailio (`siptrace` → HEP) and FreeSWITCH (`hep` module).

### 4.6 Platform adapters (`portal/adapters/`)

- **FreeSWITCH ESL** — auth, `api` command, status/version/sofia/channels/registrations,
  allow-list prefixes, configurable custom allow-list, timeouts.
- **Kamailio** — `kamcmd`/`kamctl` via argument arrays (no shell), JSON-aware output,
  dispatcher/usrloc/stats shortcuts, allow-listed command families.
- **Logs** — tail any file with grep + line limit for `freeswitch.log`, `kamailio.log`.
- All adapters degrade gracefully with a clear "not installed/not reachable" status.

### 4.7 HA lab (`portal/ha.py`)

- Probes: SIP OPTIONS (expected 200/401/403...), TCP connect, HTTP GET; timeout,
  consecutive-failure threshold, interval.
- Monitor job: live up/down state, latency, transitions, availability %, outage time,
  detection latency, timeline snapshots.
- Scenario runner: steps `wait`, `set mock up/down`, using built-in **mock primary** and
  **mock standby** SIP responders. Ideal for demonstrating detection and failover logic.
- keepalived config generator (VIP, interface, priority, peer, auth, check script) with
  copy/download; no remote command execution.
- For real keepalived/VRRP tests, point probes at the VIP and use the lab steps as the
  runbook; the portal records the evidence.

### 4.8 Lab (`portal/lab.py`)

- Real UDP+TCP SIP server: digest challenge, registrar with expiry, OPTIONS, INVITE/UAS
  with SDP, ACK, BYE, CANCEL, SUBSCRIBE → NOTIFY, PUBLISH, MESSAGE, REFER, INFO, UPDATE.
- RTP echo endpoint so media statistics are non-zero.
- Counters exposed to the dashboard (registrations, calls, requests by method, auth fails).
- Default users `alice/secret`, `bob/secret`, realm `voip.lab`, auth required (can disable).

---

## 5. Data & API

SQLite (`data/portal.db`) stores job summaries, audit entries and settings. Large artifacts
(results, transcripts, ladders) are stored as JSON in the job row and also kept in memory
for live polling. In-memory bounded event logs avoid unbounded growth.

API is same-origin JSON under `/api/*`:

```
GET  /api/state                 capabilities, lab/capture/HA status, recent jobs, settings
GET  /api/jobs                  recent job summaries
GET  /api/jobs/{id}?since=N     job + events after N + result when finished
POST /api/jobs/{id}/cancel
POST /api/flows                 SIP flow job
POST /api/loadtest              load-test job
POST /api/security/scan         security job
POST /api/pcap/analyze?name=    raw PCAP upload → analysis job
POST /api/pcap/sample           generate + analyze demo PCAP
POST /api/capture/start|stop    HEP / mirror capture
POST /api/lab/start|stop|reset  built-in SIP lab
POST /api/adapters/...          FreeSWITCH / Kamailio / logs
POST /api/ha/monitor|scenario   HA jobs
POST /api/ha/mock/start|toggle  HA mock pair
POST /api/ha/config             keepalived config text
GET  /api/audit                 audit trail
POST /api/settings              scope / adapters / safety
```

---

## 6. Safety & compliance model

1. **Bind to 127.0.0.1 by default.** Optional token (`VOIP_PORTAL_TOKEN` or settings) for
   remote access; put behind TLS/reverse proxy if exposed beyond localhost.
2. **Scope allow-list.** Empty scope = localhost only. Hosts may be exact, `*.example.com`
   or CIDR (resolved target IPs are checked). No scope bypass flag in the UI.
3. **Explicit acknowledgement** for floods/high CPS and credential probes. The API rejects
   the job without it, and the UI displays the authorization reminder.
4. **Audit everything active**: time, action, target, params (secrets redacted), outcome.
5. **No shell execution.** Adapters use argument arrays and allow-listed prefixes.
6. **Secrets never persisted** by default; adapter passwords live in the request/session.
   Settings persist only non-secret defaults unless the operator opts in.

> The portal is a lab/authorized-testing tool. Do not point active tests at networks you
> do not own or have written permission to test.

---

## 7. Delivery roadmap

| Phase | Scope | Exit criteria |
|---|---|---|
| P0 | Foundation, jobs, SQLite, scope guard, dashboard | Portal starts, API/UI healthy, audit works |
| P1 | SIP engine + lab + all flows + ladder UI | All flows pass against the lab; transcript visible |
| P2 | Load engine + metrics + charts | 20 CPS OPTIONS and 5 CPS INVITE stable against lab; p95 reported |
| P3 | Security suite | Findings + evidence on lab; scope refusal verified |
| P4 | PCAP/PCAPNG parser + analyzer + sample PCAP | Sample PCAP renders calls/ladder/RTP/issues |
| P5 | FS/Kamailio/log adapters | Adapter status accurate; allow-list enforced |
| P6 | HA monitor + scenario + mock pair + config generator | Failover detected, timeline and availability shown |
| P7 | Hardening, docs, Docker lab recipes | Smoke test green, README/runbook complete |

Phases P0–P6 are implemented in this repository. P7 continues as the lab grows.

---

## 8. Reference HA test topology

```
        VIP 10.0.0.100 (keepalived/VRRP)
                │
      ┌─────────┴─────────┐
  kam-1 (MASTER)      kam-2 (BACKUP)      ← dispatcher set "fs"
      │                   │
  ┌───┴───┐           ┌───┴───┐
  fs-1    fs-2        fs-1    fs-2          ← media/registrar failover
```

Test recipe:
1. Add VIP and both nodes as SIP OPTIONS targets (interval 1 s, threshold 3).
2. Start monitor, confirm both green.
3. Fail the MASTER (stop keepalived or `systemctl stop kamailio`).
4. Acceptance: transition detected ≤ threshold × interval; VIP responds again after
   failover; availability ≥ target SLA; calls that were up either survive (media relay)
   or fail with a recorded reason.
5. Repeat with FreeSWITCH node failure and with `dispatcher` set removal.
6. For a dry run without infrastructure, use the built-in mock pair + scenario runner.

---

## 9. Acceptance criteria (implemented smoke test)

`scripts/portal_smoke.py` starts the portal on a spare port and verifies:

1. `/api/state` is healthy and reports capabilities.
2. Lab starts; REGISTER (digest), OPTIONS, INVITE/RTP/BYE, SUBSCRIBE/NOTIFY, PUBLISH,
   MESSAGE and CANCEL flows succeed.
3. A 3-second load test produces > 0 successful calls and latency percentiles.
4. Security scan produces findings and refuses an out-of-scope target.
5. Sample PCAP analysis detects calls and RTP streams.
6. HA monitor observes the mock primary and detects a forced down/up transition.
7. Audit log contains the actions.

---

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Active tests cause outages | Scope allow-list, CPS caps, explicit acknowledgement, bounded duration, cancel button, audit |
| Credentials leak | Never persisted/logged; redact auth headers in transcripts; secrets sent in request body only |
| Large PCAP exhausts memory | Save upload to disk, stream parse, cap messages/calls, snapshot length cap, delete temp file |
| Thread explosion in load test | Concurrency cap, worker pool, token bucket, hard duration |
| TCP reassembly gaps | Sequence-aware assembly, cap per-flow buffer, report truncation |
| Portal exposed remotely | Localhost bind, token, docs for TLS reverse proxy, warnings in UI |
| Tool drift (FS/Kam versions) | Adapter detection, raw output shown, allow-list configurable |

---

## 11. Deployment options

1. **Laptop demo** — `start-portal.cmd`; use the built-in lab. No Docker needed.
2. **Lab jump host** — run on a Linux host with `python3 portal/run.py --host 0.0.0.0
   --token …` behind nginx TLS; reach Kamailio/FreeSWITCH management networks.
3. **Container** — mount `data/` for SQLite/results; expose 8088; use host networking only
   if HEP/ESL must be reached on localhost of the telephony node.
4. **CI smoke** — `python scripts/portal_smoke.py`; exits non-zero on failure, safe ports.

See `README.md` for quick start and `docs/15-portal-runbook.md` for operations.
