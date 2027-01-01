#!/bin/sh
#
# Render environment-specific values into the mounted FreeSWITCH config,
# then hand off to the stock safarov/freeswitch entrypoint.
#
# No config is copied from the image's "vanilla" profile: /etc/freeswitch
# is populated from ./conf by the Dockerfile, so the stock entrypoint skips
# its own bootstrap step.
set -eu

: "${EXTERNAL_IP:=127.0.0.1}"
: "${MYSQL_HOST:=mysql}"
: "${FS_DB:=freeswitch}"
: "${FS_DB_USER:=voip}"
: "${FS_DB_PASSWORD:=voippass}"
: "${ESL_PASSWORD:=ClueCon}"

escape_sed() {
  printf '%s' "$1" | sed -e 's/[&|\\]/\\&/g'
}

subst() {
  token="$1"
  value="$2"
  file="$3"
  sed -i "s|${token}|$(escape_sed "$value")|g" "$file"
}

subst "__EXTERNAL_IP__" "$EXTERNAL_IP" /etc/freeswitch/vars.xml
subst "__ESL_PASSWORD__" "$ESL_PASSWORD" /etc/freeswitch/autoload_configs/event_socket.conf.xml

CC=/etc/freeswitch/autoload_configs/callcenter.conf.xml
subst "__MYSQL_HOST__" "$MYSQL_HOST" "$CC"
subst "__FS_DB__" "$FS_DB" "$CC"
subst "__FS_DB_USER__" "$FS_DB_USER" "$CC"
subst "__FS_DB_PASSWORD__" "$FS_DB_PASSWORD" "$CC"

echo "FreeSWITCH config rendered (external IP ${EXTERNAL_IP}, DB ${FS_DB}@${MYSQL_HOST})"
exec /entrypoint.sh "$@"
