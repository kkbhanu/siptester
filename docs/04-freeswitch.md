# FreeSWITCH basics

FreeSWITCH is a scalable, multi-protocol telephony platform. Internally it is a **B2BUA**: it terminates one call leg and originates another. That distinction explains most of its behaviour — it owns both dialogs and can rewrite signalling and media independently.

## Architecture in one picture

```
   SIP phones / carriers / WebRTC
             |
        mod_sofia (SIP endpoint)
             |
       Core session / channel
             |
   dialplan -> applications -> bridge -> other leg
             |
      mod_dptools, mod_conference, mod_callcenter,
      mod_verto, mod_opus, mod_av, mod_shout ...
             |
     RTP/SRTP media + timing (clocking)
```

Key concepts:

| Term | Meaning |
|---|---|
| **Channel** | One call leg (a session). Has variables and a state machine. |
| **Core** | Session manager, media engine, event engine and clock. |
| **Endpoint module** | Protocol front end: `mod_sofia` (SIP), `mod_verto` (WebSocket/WebRTC), `mod_portaudio`, `mod_skinny`. |
| **Dialplan** | XML or inline rules executed when a channel is created. |
| **Application** | What the dialplan tells the channel to do: `answer`, `playback`, `bridge`, `record_session`. |
| **Variable** | Per-channel or global settings (`${caller_id_number}`, `${sip_from_user}`). |
| **Interface / profile** | SIP profile = listener + settings (external/internal). |

## Directory layout

```
/usr/local/freeswitch/conf/
  autoload_configs/       # modules loaded at startup (modules.conf.xml + *.conf.xml)
  dialplan/               # default.xml, public.xml, features.xml
  sip_profiles/
    internal.xml          # LAN/registered users, port 5060, auth
    external.xml          # carriers / trunks, usually no auth, port 5080
    external/
  vars.xml                # global variables
  directory/              # user definitions (default/1000.xml etc.)
  ivr/                    # prompts + XML menus
  lang/                   # multi-language prompts
  chatplan/, db/, ...
```

On Windows builds, paths differ but the layout is the same. Use `fs_cli` to inspect at runtime.

## First commands in fs_cli

```text
fs_cli                          # connect to running FreeSWITCH
status                          # uptime, channels, calls
show channels                   # active channels
show calls                      # bridged calls
show registrations              # registered endpoints
show modules                    # loaded modules
show applications               # available applications
show api_commands
reload mod_sofia                # reload SIP profile config
reloadxml                       # reload dialplan/XML
sofia status                    # profile and gateway status
sofia status profile internal
originate user/1000 1001         # place a call from extension 1000 to 1001
bgapi originate sofia/gateway/mygw/15551234567 1000
uuid_bridge <uuid-a> <uuid-b>
uuid_kill <uuid>
```

Use `fs_cli -x "command"` for one-shot commands in scripts.

## SIP profiles (mod_sofia)

```xml
<profile name="internal">
  <settings>
    <param name="auth-calls" value="true"/>
    <param name="context" value="internal"/>
    <param name="dialplan" value="XML"/>
    <param name="rtp-ip" value="$${local_ip_v4}"/>
    <param name="sip-ip" value="$${local_ip_v4}"/>
    <param name="sip-port" value="5060"/>
    <param name="tls" value="true"/>
    <param name="tls-port" value="5061"/>
    <param name="inbound-codec-prefs" value="OPUS,G722,PCMU,PCMA"/>
    <param name="outbound-codec-prefs" value="OPUS,G722,PCMU,PCMA"/>
    <param name="dtmf-type" value="rfc2833"/>
    <param name="rport" value="true"/>
    <param name="keepalive-interval" value="30"/>
  </settings>
</profile>
```

Practical notes:

- `internal` authenticates and routes to the `internal` dialplan context; `external` usually does not and routes to `public`.
- `dtmf-type=rfc2833` is preferred; `info` is legacy compatibility only.
- `inbound-codec-prefs` and `outbound-codec-prefs` combined with `codec-negotiation` (`speed`/`score`) decide what gets used.
- `rtp-ip`/`sip-ip` must be set correctly behind NAT; use `$${external_rtp_ip}` / `$${external_sip_ip}` variables when needed.
- Gateways are defined under a profile as `<gateway name="...">` with `realm`, `username`, `password`, `proxy`, `register=true`.

## XML dialplan

A dialplan is a list of extensions matching conditions; first matching extension with a matching condition wins (unless `continue="true"`).

```xml
<include>
  <context name="internal">
    <extension name="local_extensions">
      <condition field="destination_number" expression="^1\d{3}$">
        <action application="answer"/>
        <action application="bridge" data="user/${destination_number}@${domain_name}"/>
      </condition>
    </extension>

    <extension name="voicemail">
      <condition field="destination_number" expression="^\*98$">
        <action application="answer"/>
        <action application="voicemail" data="default ${domain_name} ${sip_from_user}"/>
      </condition>
    </extension>
  </context>
</include>
```

Conditions can test channel variables, caller-ID, time-of-day (`<time>`), and more. Anti-actions run when a condition fails.

Common pattern variables:

| Variable | Example value | Meaning |
|---|---|---|
| `destination_number` | `1001` | Dialled number after processing |
| `caller_id_number` | `1000` | Caller ID |
| `sip_from_user` / `sip_to_user` | `1000` / `1001` | SIP URI users before dialplan rewrite |
| `domain_name` | `example.com` | SIP domain |
| `channel_name` | `sofia/internal/1000@...` | Current leg identifier |
| `uuid` | UUID | Unique channel ID for API commands |

## Applications you must know

| Application | What it does |
|---|---|
| `answer` | Answer the channel (send 200 OK to INVITE) |
| `bridge` | Connect two channels (media flows between them) |
| `playback` | Play a file/prompt |
| `say` | Speak numbers/date/time/currency |
| `record_session` | Record audio to disk |
| `record` | Record with file/bytes limits and keyboard actions |
| `detect_speech` | Voice recognition (mod_dptools + ASR module) |
| `start_dtmf` / `stop_dtmf` | DTMF detection controls |
| `bind_digit_action` | Bind digit sequences to actions |
| `transfer` | Transfer to another dialplan extension / dialplan |
| `execute_extension` | Jump to another extension and return |
| `goto` / `label` | Conditional jumps |
| `hangup` | End the call with a cause |
| `park` / `valet_park` | Park a call |
| `conference` | Bridge into a conference (mod_conference) |
| `voicemail` | Voicemail application |
| `limit` / `limit_execute` | Concurrency limiting |
| `respond` | Send a SIP response (e.g. `respond 486`) |
| `intercept` / `attended_transfer` | Transfer features |
| `ring_ready` | Send 180 Ringing before media |
| `pre_answer` | Early media without answering |

Get the full list with `show applications`; read an application's usage with `<app> help` in `fs_cli`.

## Modules worth learning first

| Module | Why |
|---|---|
| `mod_sofia` | SIP endpoint: profiles, gateways, registrations |
| `mod_dptools` | Core dialplan applications (answer, bridge, playback, record...) |
| `mod_commands` | CLI/API commands (`originate`, `status`, `uuid_*`) |
| `mod_callcenter` | ACD/queue: agents, tiers, strategies |
| `mod_conference` | Multi-party conferences, video, modes |
| `mod_verto` | WebSocket/WebRTC signalling in the browser |
| `mod_opus`, `mod_isac`, `mod_amr`, `mod_g729`, `mod_av` | Codecs and video |
| `mod_syslog`, `mod_json_cdr`, `mod_odbc_cdr`, `mod_xml_cdr` | CDR output |
| `mod_event_socket` | ESL — external control via TCP |
| `mod_http_api`, `mod_xml_rpc` | HTTP control interfaces |
| `mod_lua`, `mod_python` | Scripted dialplans and apps |
| `mod_dialplan_xml`, `mod_dialplan_asterisk` | Dialplan engines |
| `mod_natl` / `mod_rtp` helpers | NAT/media support depending on build |
| `mod_shout`, `mod_local_stream` | Music on hold and streaming audio |

Modules are enabled in `conf/autoload_configs/modules.conf.xml`. An unloaded module means its applications are unavailable (`-ERR no such application`).

## Event Socket (ESL)

ESL is the most useful integration point: you can control calls and receive events from a separate process.

```python
# scripts/esl/esl_monitor.py
import socket

HOST, PORT, PASSWORD = "127.0.0.1", 8021, "ClueCon"

def send(sock, cmd):
    sock.sendall((cmd + "\n\n").encode())
    return sock.recv(65536).decode(errors="replace")

with socket.create_connection((HOST, PORT)) as s:
    print(send(s, f"auth {PASSWORD}"))
    print(send(s, "event plain CHANNEL_CREATE CHANNEL_ANSWER CHANNEL_HANGUP"));
    print(send(s, "show channels"))
    print(send(s, 'originate user/1001 9192'))
```

`mod_event_socket` uses a simple line protocol with a blank line ending each command/response. For production, prefer the `ESLpy` library (in the upstream repo's `libs/esl/python`) or the `python-ESL` package, and bind ESL to localhost or a private network.

## CDRs and call detail

- XML CDRs via `mod_xml_cdr`, JSON CDRs via `mod_json_cdr`, ODBC/CSV via other modules.
- Each CDR includes `uuid`, `caller_id_number`, `destination_number`, `start_stamp`, `end_stamp`, `duration`, `billsec`, `hangup_cause`, and all channel variables.
- Set custom variables with `<action application="set" data="my_tenant=acme"/>`; they appear in the CDR and can feed Kafka/RabbitMQ.

## Troubleshooting FreeSWITCH

| Symptom | Where to look |
|---|---|
| `403 Forbidden` / no auth | SIP profile auth-calls, user directory password, realm |
| `no such application` | module not loaded, wrong dialplan context |
| One-way audio | `rtp-ip`, NAT external IP, firewall RTP range, codec mismatch |
| DTMF not detected | `dtmf-type`, `rfc2833` payload negotiation, `start_dtmf` |
| Calls drop after 30s | session timers / keepalive / SIP profile timeouts |
| Extension rings busy | `limit`, callcenter tier state, DND variable |
| CPU spike | too many transcodings, `show channels`, recording, video |

Useful commands:

```text
uuid_debug_media <uuid> both on     # detailed RTP debug for a channel
sofia profile internal siptrace on  # log full SIP messages
sofia profile internal siptrace off
log 7                              # max debug level
console loglevel 7
```

## Practice path

1. Register a softphone to extension 1000 in `directory/default/1000.xml`.
2. Dial 1001 → `answer` → `playback` → `hangup`.
3. Add DTMF collection with `bind_digit_action` and log the digits.
4. Bridge 1000 to a SIP gateway (`sofia/gateway/...`).
5. Write an ESL script that originates a call and hangs up after 10 seconds.
6. Add `mod_callcenter` with a queue and one agent; call the queue.
