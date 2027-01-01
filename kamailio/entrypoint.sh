#!/bin/sh
#
# Build the MySQL connection URL from the environment, render it into the
# Kamailio config, then start Kamailio in the foreground.
set -eu

: "${KAM_DB_HOST:=mysql}"
: "${KAM_DB_NAME:=kamailio}"
: "${KAM_DB_USER:=voip}"
: "${KAM_DB_PASSWORD:=voippass}"

DBURL="mysql://${KAM_DB_USER}:${KAM_DB_PASSWORD}@${KAM_DB_HOST}:3306/${KAM_DB_NAME}"
ESCAPED=$(printf '%s' "$DBURL" | sed -e 's/[&|\\]/\\&/g')

mkdir -p /run/kamailio
sed "s|__DBURL__|${ESCAPED}|g" /etc/kamailio/kamailio.cfg > /tmp/kamailio.cfg

echo "Kamailio starting with database ${KAM_DB_NAME} on ${KAM_DB_HOST}"
exec kamailio -DD -E -f /tmp/kamailio.cfg
