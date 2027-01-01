# Kamailio routing and dispatcher

Kamailio (formerly OpenSER) is a high-performance SIP **proxy/router**, not a B2BUA by default. It does not terminate dialogs or generate media unless you explicitly use modules such as `dialog`, `rtpengine`, or `uac`. Think of it as the traffic cop in front of your media servers.

## Configuration structure

A `kamailio.cfg` has four logical parts:

```text
#!KAMAILIO

####### Global Defines #######
#!define WITH_MYSQL
#!define WITH_AUTH
#!define WITH_USRLOCDB
#!define FLT_ACC 1

####### Global Parameters #######
debug=2
log_stderror=no
listen=udp:10.0.0.10:5060
listen=tcp:10.0.0.10:5060
listen=tls:10.0.0.10:5061
alias=example.com
mpath="/usr/lib/x86_64-linux-gnu/kamailio/modules/"

loadmodule "tm.so"
loadmodule "rr.so"
loadmodule "pv.so"
loadmodule "maxfwd.so"
loadmodule "usrloc.so"
loadmodule "registrar.so"
loadmodule "auth.so"
loadmodule "auth_db.so"
loadmodule "dispatcher.so"
loadmodule "dialog.so"
loadmodule "nathelper.so"
loadmodule "rtpengine.so"
loadmodule "jsonrpcs.so"
loadmodule "ctl.so"

modparam("usrloc", "db_url", "mysql://kamailio:secret@127.0.0.1/kamailio")
modparam("auth_db", "calculate_ha1", yes)
modparam("auth_db", "password_column", "ha1")
modparam("dispatcher", "db_url", "mysql://kamailio:secret@127.0.0.1/kamailio")
modparam("dispatcher", "ds_default_socket", "udp:10.0.0.10:5060")

####### Routing Logic #######
request_route {
    ...
}
```

Note: module parameter prefixes are case sensitive (`modparam("dispatcher", ...)`). Always test with `kamailio -c` before restarting.

## Routing blocks

| Block | When it runs |
|---|---|
| `request_route` | Every incoming request, once per hop |
| `route[NAME]` | Subroutine called with `route(NAME);` |
| `branch_route[N]` | Just before sending each branch (forking) |
| `failure_route[N]` | When a branch receives a negative final response |
| `onreply_route[N]` | For each response (enable with `tm(onreply_route)`) |
| `onsend_route` | Just before a request leaves Kamailio |
| `event_route[module:event]` | Module events, e.g. `event_route[dispatcher:drvmsg]` |
| `error_route` | On processing errors |

## Minimal working cfg (teaching example)

See `configs/kamailio/kamailio.cfg` in this bundle for the full annotated file. The core logic looks like this:

```text
request_route {
    if (!mf_process_maxfwd_header("10")) {
        sl_send_reply("483", "Too Many Hops");
        exit;
    }
    if (msg:len >= 2048) {
        sl_send_reply("513", "Message Too Big");
        exit;
    }

    # NAT handling
    if (!is_method("REGISTER") && !has_totag() && nat_check()) {
        force_rport();
        fix_nated_contact();
        setflag(FL_NAT);
    }

    # ACK/route-set handling
    if (has_totag()) {
        if (loose_route()) {
            if (is_method("BYE")) { accounting(); }
            route(RELAY);
        } else {
            if (is_method("ACK")) {
                if (t_check_trans()) t_relay();
            }
            sl_send_reply("404", "Not Here");
        }
        exit;
    }

    # CANCEL must match an existing transaction
    if (is_method("CANCEL")) {
        if (t_check_trans()) t_relay();
        exit;
    }
    if (t_check_trans()) t_relay();   # retransmissions

    record_route();
    route(AUTH);
    route(LOCATION);
}
```

## Registration and authentication

```text
route[AUTH] {
    if (is_method("REGISTER")) {
        if (!auth_check("subscriber", "credentials")) {
            auth_challenge("example.com", "0");
            exit;
        }
        save("location");
        exit;
    }
    if (!is_method("INVITE")) return;
    if (!allow_trusted()) {
        if (!auth_check("subscriber", "credentials")) {
            auth_challenge("example.com", "0");
            exit;
        }
    }
}
```

Password storage: use HA1 digests (`auth_db` with `calculate_ha1=0`) so you do not store plaintext passwords. Generate HA1 as `MD5(username:realm:password)`.

## Location lookups

```text
route[LOCATION] {
    if (!lookup("location")) {
        switch ($rc) {
            case -1: case -3:
                t_newtran();
                sl_send_reply("404", "Not Found");
                exit;
            case -2:
                sl_send_reply("405", "Method Not Allowed");
                exit;
        }
    }
    # if multiple contacts, lookup forks automatically via tm
    route(RELAY);
}
```

`lookup()` rewrites the Request-URI to the registered Contact. Multiple Contacts create multiple branches. Combine with `append_branch()` for parallel forks.

## Dispatcher: load balancing and failover

`dispatcher` holds a table of destination sets (groups) and probes them.

`configs/kamailio/dispatcher.list`:

```text
# group, destination URI
1 sip:10.0.1.11:5060;transport=udp weight=10
1 sip:10.0.1.12:5060;transport=udp weight=10
2 sip:10.0.2.11:5060;transport=tcp
2 sip:10.0.2.12:5060;transport=tcp
```

Module parameters (common):

```text
loadmodule "dispatcher.so"
modparam("dispatcher", "list_file", "/etc/kamailio/dispatcher.list")
modparam("dispatcher", "ds_ping_interval", 30)
modparam("dispatcher", "ds_ping_method", "OPTIONS")
modparam("dispatcher", "ds_probing_mode", 1)
modparam("dispatcher", "ds_failed_code", "480, 486, 500, 503")
modparam("dispatcher", "ds_hash_size", 9)
```

Routing logic:

```text
route[TO_FREESWITCH] {
    if (!ds_select_dst("1", "4")) {   # group 1, algorithm 4 = round-robin
        sl_send_reply("503", "No Media Server Available");
        exit;
    }
    t_on_failure("RTF_DISPATCH");
    t_on_reply("MIRROR_REPLY");
    route(RELAY);
}

failure_route[RTF_DISPATCH] {
    if (t_is_canceled()) exit;
    if (t_check_status("480|486|487|500|503|408")) {
        if (ds_next_dst()) {
            t_on_failure("RTF_DISPATCH");
            t_relay();
            exit;
        }
    }
    t_relay();   # or send final reply from last branch
}
```

Dispatcher algorithms (value of second argument):

| Value | Algorithm |
|---|---|
| 0 | Round robin (no persistence) |
| 1 | Hash over Call-ID |
| 2 | Hash over From URI |
| 3 | Hash over To URI |
| 4 | Round robin with weights |
| 5 | Hash over username part of Request-URI |
| 6 | Random (weighted) |
| 7 | Random without weights |
| 8 | Hash over source IP + Call-ID |
| 9 | Hash over P-Asserted-Identity / From |
| 10 | Least load (requires `ds_set_attrs`/`ds_load_update`) |

For SIP calls, prefer Call-ID hashing (1) so all in-dialog requests reach the same media server, or use `ds_hash_fromparm` / `ds_hash_totag` if you need caller affinity.

Runtime commands:

```text
kamctl dispatcher list
kamctl dispatcher show
kamctl dispatcher add 1 sip:10.0.1.13:5060 0 0 'FS-3'
kamctl dispatcher reload
```

## Record-Route and loose routing

- `record_route()` in the initial request makes UAs send subsequent in-dialog requests back through the proxy.
- `loose_route()` handles the Route header on in-dialog requests.
- If you do not want to stay in the path (e.g. media-only proxy), skip `record_route()`, but then you cannot do accounting/dialog tracking for mid-call requests.

## NAT traversal

```text
if (nat_check()) {
    force_rport();               # RFC 3581
    fix_nated_contact();         # rewrite Contact with source IP:port
    setflag(FL_NAT);
}
# with RTPengine:
if (isflagset(FL_NAT)) {
    rtpengine_manage("replace-origin replace-session-connection ICE=force RTP/SAVPF");
}
```

`nathelper` can also use `nat_uac_test("19")` for legacy detection. Modern setups combine `rtpengine` with ICE handling; do not just rewrite SDP c= lines manually.

## TLS and SIPS

```text
listen=tls:10.0.0.10:5061
modparam("tls", "certificate", "/etc/kamailio/tls/cert.pem")
modparam("tls", "private_key", "/etc/kamailio/tls/key.pem")
modparam("tls", "verify_certificate", 1)
modparam("tls", "require_certificate", 0)
```

Route `sips:` URIs only over TLS. Use `proto`, `secure`, and `is_method` checks to enforce it. Test with `openssl s_client -connect host:5061`.

## Dialog and accounting

```text
loadmodule "dialog.so"
modparam("dialog", "db_url", "...")
modparam("dialog", "dlg_flag", 4)

request_route {
    if (is_method("INVITE")) {
        setflag(4);
        if (!dlg_manage()) t_newtran();
    }
}
```

`acc` module with `db_url` or `cdp` (JSON/CDR) writes start/end records. Combine `dialog` + `acc` for reliable CDRs, and mirror events into RabbitMQ/Kafka with `rabbitmq`/`kafka` modules or an external agent.

## Security basics

- `pike` for flood detection, `ipban` / `fail2ban` for repeat offenders.
- `permissions` / `allow_trusted()` to restrict which peers can send without auth.
- `topos` or `rr` with privacy headers to hide topology.
- Reject `Require: unknown` via `420`; validate `Max-Forwards` and message size.
- Rate-limit REGISTER and INVITE; throttle large NOTIFY/INFO bodies.
- Do not trust `P-Asserted-Identity` from untrusted interfaces.

## Useful commands

```text
kamailio -c -f /etc/kamailio/kamailio.cfg    # config test
kamailio -DD -E -f ...                      # foreground debug
kamctl stats
kamctl ps
kamctl rpc dispatcher.list
kamctl rpc core.ps
sipsak -s sip:example.com                   # external OPTIONS probe
```

## Common mistake checklist

1. Forgot `loadmodule "tm.so"` → `t_relay` unavailable.
2. `ds_select_dst` group not found → check group numbers and `kamctl dispatcher reload`.
3. Registrations stored but calls 404 → domain mismatch (`alias`, `domain` module, realm).
4. Forked calls ring all phones forever → missing failure/branch routes or `t_set_fr`.
5. One-way audio → SDP not handled by rtpengine/NAT helper, or `rtp-ip` of media server wrong.
6. 403 from carrier → missing `allow_trusted()` entry or wrong IP ACL.
