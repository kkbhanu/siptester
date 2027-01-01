FROM alpine:3.20

# Kamailio 5.8 from Alpine, with the MySQL driver and the modules used by
# kamailio.cfg.  kamailio-utils supplies kamcmd/kamctl/kamdbctl; the extras
# pull in common modules used by the learning configs as well.
RUN apk add --no-cache \
        kamailio \
        kamailio-mysql \
        kamailio-utils \
        kamailio-tls \
        kamailio-extras \
        kamailio-sipdump \
        kamailio-json \
        mariadb-client \
    && mkdir -p /run/kamailio

COPY kamailio.cfg /etc/kamailio/kamailio.cfg
COPY kamctlrc /etc/kamailio/kamctlrc
COPY entrypoint.sh /usr/local/bin/voip-entrypoint.sh

RUN chmod +x /usr/local/bin/voip-entrypoint.sh

EXPOSE 5060/udp 5060/tcp

ENTRYPOINT ["/usr/local/bin/voip-entrypoint.sh"]
