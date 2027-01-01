#!/bin/bash
# /etc/keepalived/check_sip.sh
# Exit 0 = healthy, 1 = unhealthy (keepalived lowers priority).

set -u

if ! pgrep -x kamailio >/dev/null 2>&1; then
    logger -t keepalived "kamailio process missing"
    exit 1
fi

# OPTIONS to localhost through the local SIP stack. Tune host/port.
if ! /usr/bin/sipsak -s sip:127.0.0.1 -T 1 >/dev/null 2>&1; then
    logger -t keepalived "SIP OPTIONS probe failed"
    exit 1
fi

# Optional: confirm dispatcher has at least one alive media server.
# if ! kamcmd dispatcher.list | grep -q '^DESTINATION.*OK'; then
#     logger -t keepalived "no alive dispatcher destinations"
#     exit 1
# fi

exit 0
