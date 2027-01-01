# Hands-on labs

All labs assume a Linux VM or WSL with Docker, plus a Windows host with Wireshark. Keep a notebook and save pcaps.

## Lab 0 — Tool installation check

```bash
sudo apt-get install -y sipp sngrep tcpdump tshark pjsua ngrep dnsutils
docker --version
```

Verify:

```bash
sipp -v
sngrep -V
dig +short NAPTR example.com
```

## Lab 1 — Two PJSUA clients registering to Kamailio

1. Start Kamailio with the cfg from `configs/kamailio/kamailio.cfg`.
2. Create users `1000` and `1001` with HA1 passwords.
3. Register two clients:

```bash
pjsua --id sip:1000@example.com --registrar sip:example.com \
      --realm example.com --username 1000 --password test123 \
      --proxy sip:127.0.0.1:5060 --no-local

pjsua --id sip:1001@example.com --registrar sip:example.com \
      --realm example.com --username 1001 --password test123 \
      --proxy sip:127.0.0.1:5060 --no-local
```

4. Check `kamctl ul show` and place a call from one client to the other.
5. Capture with `sngrep` and annotate REGISTER + INVITE + BYE.

## Lab 2 — Generate every method with sipp

```bash
# Basic call as UAC
sipp -sn uac 127.0.0.1:5060 -s 1001 -m 1 -trace_msg -trace_err

# Custom PUBLISH scenario
sipp -sf scripts/sipp/publish.xml 127.0.0.1:5060 -m 1

# Custom REFER scenario
sipp -sf scripts/sipp/refer.xml 127.0.0.1:5060 -m 1
```

Goal: identify each scenario in `sngrep` by method and event package without looking at the scenario file.

## Lab 3 — FreeSWITCH IVR with DTMF

1. Register softphone extension 1000 to FreeSWITCH.
2. Dial 5000; dialplan answers, plays a prompt, collects digits, logs them.
3. Add `record_session` and inspect the WAV in Wireshark's RTP player or `ffmpeg`.
4. Force a codec mismatch by limiting the phone to G.729 only; observe 488 or no audio.

## Lab 4 — Kamailio dispatcher failover

1. Start two FreeSWITCH containers/VMs on `10.0.1.11` and `10.0.1.12`.
2. Configure `dispatcher.list` group 1 with both nodes.
3. INVITE through Kamailio; confirm which node received it (`fs_cli show channels`).
4. Stop one node; wait for OPTIONS probe failure; call again and confirm failover.
5. Re-INVITE mid-call and verify the same node is selected with Call-ID hashing.

## Lab 5 — Presence PUBLISH → SUBSCRIBE → NOTIFY

1. Use `sipp` or Python to PUBLISH presence state with `SIP-ETag`.
2. Register a watcher and SUBSCRIBE to `Event: presence`.
3. Update the PUBLISH with `SIP-If-Match`; confirm a new NOTIFY is generated.
4. Withdraw with `Expires: 0`; confirm `Subscription-State: terminated`.

## Lab 6 — SIP over TLS

1. Generate a self-signed certificate; configure Kamailio `tls` listener and FreeSWITCH Sofia TLS.
2. Connect with `openssl s_client -connect 127.0.0.1:5061`.
3. Place a `sips:` call and verify TLS in Wireshark (Decrypt with SSLKEYLOGFILE if needed).
4. Discuss why SIPS requires TLS on every hop.

## Lab 7 — LiveKit + SIP bridge

1. Run `livekit-server --dev` and `livekit-sip` locally.
2. Generate a join token with `livekit-cli`.
3. Join from a browser; then have `livekit-sip` invite a SIP client into the room.
4. Capture SIP signalling and WebRTC SDP side by side; list codec and encryption differences.

## Lab 8 — CDR to queue to database

1. Configure FreeSWITCH `mod_json_cdr` to write JSON files.
2. Use a small watcher script (or Filebeat) to publish to RabbitMQ/Kafka/SQS emulator (LocalStack for SQS).
3. Consume and insert into PostgreSQL with `ON CONFLICT DO NOTHING`.
4. Kill the consumer mid-message; restart and verify no duplicate rows.

## Lab 9 — HA with keepalived

1. Create two Kamailio VMs with keepalived; configure master priority 150, backup 100.
2. Place a call through the VIP.
3. `systemctl stop kamailio` on master; confirm VIP moves within ~3 seconds.
4. Verify a new call succeeds through the VIP on the backup.
5. Document what happened to the original call.

## Lab 10 — Packet-loss and jitter experiment

1. Use `tc netem` on the media path:

```bash
sudo tc qdisc add dev eth0 root netem loss 5% delay 40ms jitter 20ms
```

2. Place a call; capture RTP; run Wireshark RTP stream analysis.
3. Compare PCMU vs Opus with `useinbandfec=1` and note audio quality.
4. Remove the qdisc: `sudo tc qdisc del dev eth0 root`.

## Lab checklist template

```text
Lab #:
Date:
Versions:
What I expected:
What actually happened:
Call-ID / pcap file:
Three things I learned:
One thing I still do not understand:
```
