# FreeSWITCH 1.11 demo image.
#
# The upstream safarov/freeswitch image already ships every module used by
# this stack (mod_sofia, mod_conference, mod_callcenter, mod_mariadb,
# mod_event_socket, mod_json_cdr...).  We only add our own configuration
# and a small entrypoint that renders environment values into it.
FROM safarov/freeswitch:latest

COPY conf/ /etc/freeswitch/
COPY entrypoint.sh /usr/local/bin/voip-entrypoint.sh

RUN chmod +x /usr/local/bin/voip-entrypoint.sh

# SIP, ESL.  RTP is configured in switch.conf.xml and exposed by compose.
EXPOSE 5060/udp 5060/tcp 8021/tcp

ENTRYPOINT ["/usr/local/bin/voip-entrypoint.sh"]
