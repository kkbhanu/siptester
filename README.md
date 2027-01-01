# VoIP Learning Bundle

A self-contained, offline-friendly learning kit for SIP / VoIP engineering. Open **`index.html`** in a browser: the entire bundle (RFC library with inline verbatim highlights, graphical SIP/RTP sequence diagrams, RTP/media guide, FreeSWITCH, Kamailio, LiveKit, queues, databases, troubleshooting and HA) is embedded in that one file and is searchable without internet access.

Regenerate `index.html` after editing any file under `docs/` or `data/` with:

```powershell
.\.venv\Scripts\python.exe .\voip\build.py
```

(from `D:\BMA`, i.e. `D:\BMA\.venv\Scripts\python.exe D:\BMA\voip\build.py`).

To refresh the verbatim RFC excerpts from rfc-editor.org, run `scripts\fetch_highlights.py` before `build.py`; both use only the Python standard library.

## VoIP Operations Portal (interactive)

The `portal/` application is a self-hosted operations console that turns the
material in this bundle into hands-on work: run SIP flows, generate load, scan
for weaknesses, analyse PCAPs, capture live SIP/RTP, debug FreeSWITCH/Kamailio
and test HA failover. It uses only the Python standard library, binds to
`127.0.0.1` by default and keeps an audit trail.

```powershell
.\start-portal.cmd
# or
python -m portal.run --start-lab --start-ha-mocks --open
```

Open `http://127.0.0.1:8088/`. The built-in SIP lab (`127.0.0.1:5060`,
`alice`/`bob` = `secret`, realm `voip.lab`) lets every flow and most tests run
without any external infrastructure. See
[`docs/15-portal-runbook.md`](docs/15-portal-runbook.md) for the UI tour, API,
safety model and troubleshooting, and [`docs/14-portal-plan.md`](docs/14-portal-plan.md)
for the design.

Verify the whole portal end-to-end (no external services required):

```powershell
python scripts\portal_smoke.py
```

## Contents

| Path | What it is |
|---|---|
| `index.html` | The browsable, searchable, single-file handbook. Start here. |
| `build.py` | Regenerates `index.html` from markdown + JSON. No third-party packages. |
| `data/rfcs.json` | Curated list of 50 important VoIP RFCs with readable summaries. |
| `data/rfc_highlights.json` | Verbatim abstract + section excerpts extracted from each official RFC; embedded inline in `index.html`. |
| `data/flows.json` | Message data used to draw the graphical SIP/RTP sequence diagrams. |
| `docs/00-learning-roadmap.md` | Suggested study order and milestones. |
| `docs/01-sip-fundamentals.md` | Architecture, addresses, headers, dialogs, transactions, status codes. |
| `docs/02-sip-flows.md` | Call flows with full message examples (INVITE, REGISTER, PUBLISH, NOTIFY, SUBSCRIBE, REFER, INFO, MESSAGE, OPTIONS, CANCEL, BYE, PRACK, UPDATE). |
| `docs/03-sip-methods-messages.md` | Method-by-method reference and header cheat sheet. |
| `docs/04-freeswitch.md` | FreeSWITCH basics, modules/applications, dialplan, ESL. |
| `docs/05-kamailio.md` | Kamailio routing, dispatcher, cfg structure, examples. |
| `docs/06-livekit.md` | LiveKit architecture and its SIP bridge. |
| `docs/07-queues.md` | RabbitMQ / SQS / Kafka strategies for VoIP workloads. |
| `docs/08-databases.md` | Data models and SQL for registrations, CDRs, routing and presence. |
| `docs/09-troubleshooting.md` | Tools and repeatable debugging workflows. |
| `docs/10-high-availability.md` | Keepalived, VRRP, active/active SIP and media HA patterns. |
| `docs/11-glossary.md` | Terms and acronyms. |
| `docs/12-labs.md` | Hands-on labs using sipp, PJSUA, Docker and local VMs. |
| `docs/13-rtp-and-media.md` | RTP header, RTCP, timestamps, codecs, DTMF, SRTP, NAT/ICE and media troubleshooting. |
| `docs/14-portal-plan.md` | Portal architecture, API surface, safety model and acceptance criteria. |
| `docs/15-portal-runbook.md` | Portal quick start, UI tour, API reference, operations and troubleshooting. |
| `portal/` | Self-hosted operations portal: SIP flows, load/security tests, PCAP, live capture, FreeSWITCH/Kamailio, HA. |
| `start-portal.cmd`, `start-portal.ps1` | One-command launchers for the portal (lab + mock HA started, free port, browser opened). |
| `scripts/portal_smoke.py` | End-to-end portal smoke test over the real HTTP API and SIP lab. |
| `repos.md` | Full GitHub repositories worth cloning/readings. |
| `configs/` | Ready-to-adapt Kamailio, FreeSWITCH and keepalived examples. |
| `scripts/` | sipp scenarios, ESL monitor, SQL schema, queue examples, `fetch_highlights.py`, and the portal smoke test. |

## How to use it

1. Read `docs/00-learning-roadmap.md` and follow the order.
2. Use `index.html` search box to jump between topics (try `REFER`, `rport`, `dispatcher`, `keepalived`, `fraction lost`). The search also scans the inline RFC highlights.
3. Read the RFC cards in `index.html` — each has a plain-English summary, key points, operational notes and verbatim excerpts from the official RFC, plus a link to the full text on rfc-editor.
4. Study the graphical flow diagrams in `index.html`, then compare them with the full SIP messages in `docs/02-sip-flows.md`.
5. Read `docs/13-rtp-and-media.md` before debugging one-way audio, DTMF or quality complaints.
6. Run the labs in `docs/12-labs.md`; nothing beats reading a real SIP trace.
7. Clone the repositories in `repos.md` when you need production-grade source and examples.

## Scope and accuracy

RFC titles, numbers and dates were verified against `https://www.rfc-editor.org/`. Config snippets are teaching examples — review security, sizing and syntax against the version you deploy before using them in production.
