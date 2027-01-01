# 15 — VoIP Operations Portal Runbook

The portal is a self-hosted web application for operating, testing and debugging a
SIP platform from one place. It uses **only the Python standard library** (no pip
packages) and works offline. The design and acceptance criteria live in
`docs/14-portal-plan.md`; this document is the operator runbook.

Views:

1. Overview — lab state, capabilities, job counters, recent activity.
2. SIP Flows — OPTIONS, REGISTER, INVITE + RTP, CANCEL, SUBSCRIBE/NOTIFY, PUBLISH,
   MESSAGE, REFER, INFO, UPDATE and raw requests, with a full transaction ladder.
3. Load Test — CPS/ramp/concurrency generator with live CPS, response codes and
   latency percentiles.
4. Security — bounded checks for authentication, dangerous methods, TLS, open
   ports/relay behaviour, credential probing and flood resilience.
5. PCAP Analysis — classic PCAP and PCAPNG parsing, SIP call reconstruction, RTP
   quality (loss/jitter/MOS), retransmissions and issue detection.
6. Live Capture — HEP v3 or a plain UDP mirror, with a live SIP/RTP message feed.
7. FreeSWITCH — ESL connect + command execution through an allow-list.
8. Kamailio — `kamcmd` probe + command execution through an allow-list.
9. HA Failover — SIP/TCP/HTTP availability probes, a controllable mock
   primary/standby pair, timed failover scenarios and keepalived generation.
10. Audit & Settings — target scope, safety caps, tokens, job history and the
    append-only audit trail.

## Quick start (Windows)

Double-click or run:

```powershell
.\start-portal.cmd
```

or, with options:

```powershell
.\start-portal.ps1 -Port 8099 -Token s3cret
```

The launcher starts the built-in SIP lab on UDP/TCP `5060` and the mock HA pair on
`5090`/`5091`, chooses a free HTTP port (default `8088`) and opens
`http://127.0.0.1:8088/`.

Manual start (works on any OS):

```bash
python -m portal.run --start-lab --start-ha-mocks --open
python -m portal.run --host 127.0.0.1 --port 8088 --token s3cret
python -m portal.run --help
```

Requirements: Python 3.10+ (3.11+ recommended). No internet access is needed.
External tools are optional and auto-detected: `fs_cli`/ESL, `kamcmd`, `tshark`,
`dumpcap`, `sipdump`/`sngrep`, `sipp`, `docker`, `openssl`.

## Built-in lab

The lab is a real SIP registrar/UAS with digest authentication, RTP echo,
SUBSCRIBE/NOTIFY and OPTIONS, so every flow and most tests are demonstrable with
zero infrastructure:

| Setting | Default |
|---|---|
| SIP UDP / TCP | `127.0.0.1:5060` |
| RTP echo | `127.0.0.1:40000` |
| Realm | `voip.lab` |
| Users | `alice:secret`, `bob:secret` |
| Unknown users | accepted with the wildcard password (`secret`) |
| Answer delay | 350 ms (deliberate, so CANCEL/487 can be demonstrated) |

Use **SIP Flows → Use lab** or **Load Test → Use lab** to fill the form. The lab is
not a production registrar: it has no persistence, no TLS listener and no media
proxy.

## Safety model

The portal is designed for authorized testing only.

- The HTTP server binds `127.0.0.1` by default. Put it behind an authenticated
  reverse proxy if you expose it; use `--token` to require `X-Portal-Token` (or
  `?token=`) on every API call.
- Every active operation passes through the target scope guard. Empty scope means
  localhost/loopback only. Add explicit hosts or CIDR networks in
  **Audit & Settings → Target scope** before touching other systems.
- Aggressive security checks (`credential-probe`, `resilience`) and load tests
  above the projected-pps cap require `confirm: true` / the acknowledgement
  checkbox.
- Settings expose safety caps for pps, concurrency, load duration and upload size.
- Actions and scope rejections are written to the SQLite audit trail, visible in
  **Audit & Settings**. Credentials and challenge headers are redacted in UI
  transcripts.

Out-of-scope requests return HTTP `403` and an audit entry with outcome
`blocked`. Do not disable the guard on a shared host.

## Using the portal for a demo

1. Start with `.\start-portal.cmd`.
2. **SIP Flows → Use lab → Execute flow**. Select `INVITE → RTP → BYE`; inspect
   the ladder, SDP and RTP counters. Try `INVITE + CANCEL` for the 487 path and
   `SUBSCRIBE / NOTIFY` for the NOTIFY.
3. **Load Test → Use lab**, set `5 cps`, `3 s`, `4` concurrent, start. Watch the
   live chart and p95, then the final result.
4. **PCAP Analysis → Analyse generated sample**. The generated capture has three
   calls (one answered, one busy, one cancelled) plus RTP streams and intentional
   issues.
5. **Live Capture** mirrors or HEP: start a `mirror` listener on `9062`, run a
   flow pointed at it, and watch SIP/RTP rows appear.
6. **HA Failover → Monitor** with the mock pair running. Set one mock down and
   run **Run failover scenario**, then generate a keepalived config.
7. **Audit & Settings** shows the job history and audit trail.

## Verification

Run the end-to-end smoke test (real HTTP server, real SIP lab, temporary data
directory, no external services):

```bash
python scripts/portal_smoke.py
python scripts/portal_smoke.py -v
```

It covers all SIP flows, load tests, a security scan, sample/uploaded PCAP
analysis, live capture, HA monitor/scenario/keepalived, graceful adapter
failures, scope enforcement, audit and static UI delivery. Exit code `0` means
every check passed.

Manual spot checks:

```bash
curl -s http://127.0.0.1:8088/api/health
curl -s http://127.0.0.1:8088/api/state
curl -s http://127.0.0.1:8088/api/jobs?limit=5
```

## API overview

All JSON endpoints accept/return `application/json`; the PCAP upload endpoint
takes the raw file body. When a token is configured, send `X-Portal-Token`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness/version |
| GET | `/api/state` | Lab, capture, HA, settings, capabilities, jobs |
| GET | `/api/jobs?limit=100` | Job list |
| GET | `/api/jobs/{id}?since=seq` | Job snapshot + events after `seq` |
| POST | `/api/jobs/{id}/cancel` | Request cancellation |
| DELETE | `/api/jobs/{id}` | Delete a terminal job |
| POST | `/api/flows` | Run a SIP flow (returns a job id) |
| POST | `/api/loadtest` | Start a load test |
| POST | `/api/security/scan` | Run selected security checks |
| POST | `/api/pcap/analyze?name=file.pcap` | Upload + analyse a capture |
| POST | `/api/pcap/sample` | Generate + analyse the sample capture |
| GET/POST | `/api/capture`, `/api/capture/start`, `/stop`, `/reset` | Live capture |
| POST | `/api/lab/start`, `/stop`, `/state` | Built-in SIP lab |
| POST | `/api/adapters/freeswitch/test`, `/exec` | ESL |
| POST | `/api/adapters/kamailio/test`, `/exec` | kamcmd |
| POST | `/api/logs/tail` | Filtered log tail |
| GET/POST | `/api/ha`, `/api/ha/mock/*`, `/api/ha/monitor`, `/api/ha/scenario`, `/api/ha/config` | HA |
| GET/POST | `/api/audit`, `/api/settings` | Audit/settings |

Jobs run in background threads. `GET /api/jobs/{id}?since=N` returns only events
newer than `N`; keep `seq` to avoid re-rendering. Terminal statuses are
`succeeded`, `failed` and `cancelled`; the `result` object is included only on a
terminal snapshot.

Example flow job:

```bash
curl -s -X POST http://127.0.0.1:8088/api/flows \
  -H "Content-Type: application/json" \
  -d '{"flow":"invite","target":{"host":"127.0.0.1","port":5060,"transport":"udp"},
       "auth":{"username":"alice","password":"secret","domain":"voip.lab"},
       "from":"sip:alice@voip.lab","to":"sip:ivr@voip.lab","duration":1,"rtp":true}'
```

## Architecture

```
portal/
  run.py            CLI launcher, HTTP bind, startup options
  server.py         ThreadingHTTPServer, API routing, token/scope enforcement, CSP
  config.py         Settings, scope validation, redaction
  store.py          JobManager (threads, event seq, cancel), SQLite jobs + audit
  sip/              Message model, UDP/TCP/TLS transport, UAC flows, SIP lab
  flows.py          Flow job wrapper, scope check, transcript events
  loadtest.py       Rate gate, workers, live metrics, percentiles, timeline
  security.py       Auth/methods/TLS/ports/relay/credential/resilience checks
  pcap.py            PCAP + PCAPNG parser, SIP/RTP analysis, issue detection
  samples.py        Deterministic sample capture generator
  analysis.py       Analyze/sample job wrappers
  capture.py        HEP v3 + plain UDP mirror capture manager
  ha.py             Probes, monitor, mock pair, failover scenario, keepalived
  adapters/         FreeSWITCH ESL, Kamailio kamcmd, log tail
  capabilities.py   Runtime/tool detection
  static/           Vanilla JS SPA (index.html, app.js, styles.css)
scripts/
  portal_smoke.py   End-to-end HTTP/API smoke test
start-portal.cmd    Windows launcher
start-portal.ps1    PowerShell launcher
```

Runtime state is stored under `data/portal/` (override with
`VOIP_PORTAL_DATA`): `settings.json`, `portal.db` (jobs + audit) and `uploads/`.
Deleting this directory resets the portal to defaults on next start.

## Configuration

Settings are stored in `data/portal/settings.json` and edited in the UI:

- `portal`: bind host/port, optional token (the token is not echoed back).
- `scope`: `allow_localhost`, explicit `hosts`, explicit `networks`.
- `safety`: `max_pps`, `max_concurrency`, `max_load_duration`, `max_upload_mb`.
- `adapters.freeswitch`: host/port/password and custom allow-list entries.
- `adapters.kamailio`: `kamcmd` path, server socket and custom allow-list.
- `adapters.logs.paths`: allowed log files for the log-tail adapter.
- `lab`: default SIP/RTP ports, realm, users, auth and advertised host.

Environment overrides are checked at startup (`VOIP_PORTAL_DATA`, and the CLI flags
take precedence over stored settings for host/port/token).

## Troubleshooting

| Symptom | Check |
|---|---|
| `API token required` banner | Put the token in **Audit & Settings → Portal → API token**; it is kept in `localStorage` for this browser only. |
| `403 outside the configured scope` | Add the host/CIDR in Settings, or use the built-in lab. |
| Lab will not start on 5060 | Another SIP stack is bound; choose other ports in the lab form or stop the other process. |
| Load test reports pps-cap error | Lower the rate/duration or tick **Acknowledge high-rate test** after authorization. |
| PCAP upload rejected | Increase `max_upload_mb`; only classic PCAP/PCAPNG is supported. |
| No RTP in a PCAP | The capture may be SRTP or missing media; payloads cannot be decoded without keys. |
| FreeSWITCH test fails | Verify ESL host/port/password and that the switch accepts ESL from this host. Adapter is optional. |
| Kamailio test fails | Set the exact `kamcmd` path/server; `kamcmd` is not bundled. |
| HA monitor shows unknown | Start the mock pair or supply reachable targets; SIP probes accept 200/401/403/404 as alive. |
| Port 8088 busy | `--find-port` is used by the launchers; otherwise pass `--port 8099`. |

## Limits and security notes

- The lab terminates no TLS and is not an SBC/media relay. TLS client flows work
  against real targets with `--tls-verify` optional.
- Security checks are intentionally bounded; they are not a replacement for a
  full pen-test or a SIP-aware IDS.
- PCAP parsing uses a pure-Python dissector for SIP/RTP. It does not decode every
  link type, VLAN stack or SRTP.
- The portal is single-node and uses SQLite; do not run multiple writers against
  the same data directory.
- Audit entries include target details and outcomes, but not plaintext
  credentials. Keep the data directory on a trusted volume.

## Extending

- Add a flow: implement it in `portal/sip/client.py`, expose it in
  `portal/flows.py` and the flow `<select>` in `portal/static/index.html`.
- Add a security check: add a function in `portal/security.py`, register it in the
  check map, then add a checkbox in the Security view.
- Add an adapter: create `portal/adapters/<name>.py` with an allow-list, register
  routes in `server.py`, add a view and handlers in `app.js`.
- Keep the CSP contract: no inline scripts or inline event handlers in `index.html`;
  all behavior belongs in `static/app.js`.
