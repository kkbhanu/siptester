# High availability for VoIP

Realtime systems expose HA weaknesses that web systems hide: a 2-second failover may be fine for HTTP but unacceptable mid-call. Design for **signaling HA** and **media HA** separately.

## Layers and their HA options

| Layer | Active/standby | Active/active | Notes |
|---|---|---|---|
| SIP proxy (Kamailio) | VRRP VIP + standby | Multiple nodes behind LVS/anycast/DNS | Stateless-ish; easiest to scale out |
| Registrar | Shared DB + failover | Shared DB/Redis, multiple registrars | Registration must reach all nodes or be replicated |
| B2BUA / media (FreeSWITCH) | VIP + standby | Multiple nodes + dispatcher | Calls are stateful; failover means re-INVITE or lost calls |
| Media relay (RTPengine) | VIP + standby | Multiple relays, one per call | Keep RTP mapping replicated or re-anchor |
| Database | Primary/replica + automatic failover | Read replicas | Writes need a single primary |
| Cache (Redis) | Sentinel / managed failover | Redis Cluster | Registrations often ephemeral |
| Queue | Broker cluster | Partitioned cluster | Durability matters more than instantaneous failover |
| LiveKit SFU | Multiple nodes + region failover | Active/active with room affinity | Room state must be shared/routed correctly |

## Keepalived / VRRP basics

keepalived implements VRRP: several hosts share a virtual IP (VIP). One is MASTER, others BACKUP. If the master fails, a backup takes over the VIP after a few seconds.

Example: `configs/keepalived/keepalived.conf`

```text
vrrp_script chk_sip {
    script "/usr/local/bin/check_sip.sh"
    interval 2
    weight -20
    fall 3
    rise 2
}

vrrp_instance VI_SIP {
    state MASTER
    interface eth0
    virtual_router_id 51
    priority 150            # backup uses 100
    advert_int 1
    authentication {
        auth_type PASS
        auth_pass sipvrrp
    }
    virtual_ipaddress {
        10.0.0.100/24 dev eth0
    }
    track_script {
        chk_sip
    }
    notify_master "/etc/keepalived/notify.sh master"
    notify_backup "/etc/keepalived/notify.sh backup"
    notify_fault  "/etc/keepalived/notify.sh fault"
}
```

Health check that actually tests SIP:

```bash
#!/bin/bash
# /usr/local/bin/check_sip.sh
sipsak -s sip:127.0.0.1 -T 1 >/dev/null 2>&1 || exit 1
pgrep -x kamailio >/dev/null || exit 1
exit 0
```

A plain `ping` check only proves the kernel is alive, not that Kamailio is accepting requests.

## Scenario A — Active/standby SIP proxy

```
                 VIP 10.0.0.100
                       |
        +--------------+--------------+
        |                             |
   Kamailio-A (MASTER)          Kamailio-B (BACKUP)
   priority 150                 priority 100
        |                             |
        +------- shared MariaDB ------+
```

- REGISTER/INVITE target the VIP.
- On failover, the VIP moves; clients retransmit INVITE over UDP/TCP and re-register when registration expires.
- Existing dialogs with Record-Route pointing at the VIP survive if the new master has the same dialog state (shared DB / `dialog` replication) — otherwise in-dialog requests can 481.
- Failover time: ~1–3 s with `advert_int 1` and aggressive health checks.

## Scenario B — Active/active SIP proxies with dispatcher

```
                  DNS / anycast / L4 LB
                     /            \
              Kamailio-A       Kamailio-B
                     \            /
              FreeSWITCH pool (dispatcher groups)
```

- Both proxies are live; no VIP needed for signalling.
- Use consistent hashing (`ds_select_dst(group, algorithm 1 or 8)`) so in-dialog requests hit the same media server.
- Registrations must be visible to both proxies: shared `usrloc` DB or Redis. With `db_mode=0`, replicate registrations or ensure clients register to both.
- Add `topos`/`rr` carefully: Record-Route addresses must be reachable to both nodes (a VIP or shared anycast address helps).

## Scenario C — FreeSWITCH media servers behind Kamailio dispatcher

```
Kamailio -> ds_select_dst("1","1") -> FS-01
                                  -> FS-02
```

- `dispatcher` probes with OPTIONS and removes dead nodes automatically.
- `failure_route` retries another node on 480/500/503.
- If a FreeSWITCH node dies mid-call, the call dies. To improve this, use:
  - shorter session timers so dead legs are detected quickly,
  - `mod_callcenter`/`bridge` to a second leg that can be re-INVITEd,
  - or a media relay (RTPengine) that can re-anchor media without dropping the SIP dialog.
- Keep FreeSWITCH config and recordings on shared storage if you need restores on another node.

## Scenario D — Registrar HA with shared database

```
  clients -> VIP -> Kamailio-A / B -> MariaDB primary
                                       | (replication)
                                    MariaDB replica
```

- Run `usrloc` DB mode 1 (write-through) or 3 with carefully tuned timers.
- On failover, the new registrar reads existing bindings from DB/Redis.
- Watch for stale contacts: clients that silently disappear keep bindings until expiry. Use shorter expiry + keepalives.

## Scenario E — Multi-region

- Local registrars per region; route calls by location/prefix.
- Use GeoDNS/anycast for SIP ingress.
- Keep a global CDR/analytics pipeline (Kafka mirroring or SQS cross-region replication).
- Emergency calls must be routed locally; do not send them to a remote region for policy decisions.

## Split-brain and fencing

VRRP with a broken network link can give you two masters. Mitigations:

- STONITH / fencing (power or API-based) for critical nodes.
- `garp` and a short `advert_int`.
- Store registration and dialog state centrally so neither master diverges.
- Monitor for " VIP on two hosts" as a paging alert.

## Testing HA properly

1. Place a call through the VIP.
2. Kill `kamailio` (not the host) and confirm VIP move and new INVITE success.
3. Reboot the master mid-call and document whether the call survives.
4. Pull the network cable (split-brain) and verify only one master owns the VIP.
5. Kill a FreeSWITCH node and confirm dispatcher removes it and new calls go elsewhere.
6. Restart the failed node and verify it rejoins without duplicating registrations.

## HA checklist

- NTP on every node.
- Health checks test application, not just ICMP.
- Config under version control, pushed identically to all nodes.
- DB credentials and TLS certs present on standby nodes *before* failover.
- Logs shipped off-box so you can debug the node that died.
- Runbooks with exact `systemctl`/`kamctl`/`fs_cli` commands.
- Tested restore from backup; CDR DLQ monitored.
- Alerting on VRRP state changes, dispatcher node down, registration count drop and queue depth.

## Common anti-patterns

- Running VRRP on a single NIC with no switch redundancy.
- PUTting calls on a B2BUA then expecting an L4 load balancer to save them.
- Using DNS round-robin with short TTL as the only SIP failover mechanism (UDP clients cache badly).
- Letting registrations live only in one process's memory with no replication.
- Assuming SRTP keys or dialog state will magically exist on the standby.
