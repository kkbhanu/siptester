# Kamailio routing rule snippets

Small, reusable route blocks for common tasks. Paste into the relevant section of `kamailio.cfg`.

## 1. E.164 normalisation and tenant tagging

```text
route[NORMALIZE] {
    # strip a leading 00 and replace with +
    if ($rU =~ "^00[1-9]") {
        $rU = "+" + $(rU{s.substr,2,0});
    }
    # prepend + for 11-digit NANP numbers
    if ($rU =~ "^1[2-9][0-9]{9}$") {
        $rU = "+" + $rU;
    }
    $var(tenant) = $fU;
    if ($fU =~ "^[0-9]{4}$") {
        xlog("L_INFO", "Extension caller $fU\n");
    }
}
```

## 2. Prefix-based least-cost routing

```text
route[LCR] {
    if ($rU =~ "^\\+44") {
        ds_select_dst("3", "4");     # carrier group
        t_on_failure("RTF_DISPATCH");
    } else if ($rU =~ "^\\+1") {
        ds_select_dst("1", "1");     # local FS group
    } else {
        sl_send_reply("403", "Destination Not Allowed");
        exit;
    }
}
```

## 3. Allow only trusted carriers

```text
route[TRUSTED_PEERS] {
    if (!allow_trusted()) {
        xlog("L_WARN", "Untrusted source $si - 403\n");
        sl_send_reply("403", "Forbidden");
        exit;
    }
}
```

Add trusted peers in the `trusted` DB table or via `permissions` module parameters.

## 4. Record routing with topology hiding

```text
route[RELAY] {
    record_route();
    if (is_method("INVITE")) {
        setflag(FLB_DLG);
        dlg_manage();
    }
    t_relay();
}
```

For real topology hiding use `topos` module rather than just `rr`:

```text
loadmodule "topos.so"
modparam("topos", "storage", "db")
modparam("topos", "db_url", "mysql://kamailio:secret@127.0.0.1/kamailio")
```

## 5. Handling PUBLISH and SUBSCRIBE with presence server

If you use a dedicated presence server, route these methods to it instead of replying 501:

```text
if (is_method("PUBLISH") || is_method("SUBSCRIBE")) {
    if (!ds_select_dst("4", "1")) {  # presence group
        sl_send_reply("503", "Presence Unavailable");
        exit;
    }
    t_on_failure("RTF_DISPATCH");
    route(RELAY);
}
```

## 6. Rate limiting REGISTER per source

```text
request_route {
    if (is_method("REGISTER")) {
        if ($sht(reg_limit=>$si) > 20) {
            sl_send_reply("429", "Too Many Requests");
            exit;
        }
        $shtinc(reg_limit=>$si);
    }
}
```

Expire the hash entry with `shtimer=60` or use the `pike` module as in the main cfg.

## 7. RTPengine anchoring for NAT

```text
if (is_method("INVITE") && has_body("application/sdp")) {
    if (nat_uac_test("19") || isflagset(FLB_NAT)) {
        rtpengine_manage("replace-origin replace-session-connection ICE=force RTP/SAVPF");
    } else {
        rtpengine_manage("replace-origin replace-session-connection");
    }
}
```

Call `rtpengine_manage()` again in `onreply_route` for the SDP answer and on re-INVITE/UPDATE.

## 8. Debug route

```text
route[DEBUG] {
    xlog("L_DBG", "--- start ---\n");
    xlog("L_DBG", "method=$rm ruri=$ru from=$fu to=$tu callid=$ci\n");
    xlog("L_DBG", "src=$si:$sp proto=$pr len=$ml branches=$bn\n");
    xlog("L_DBG", "flags=$mf bflags=$bf\n");
}
```
