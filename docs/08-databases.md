# Databases for VoIP systems

VoIP platforms normally use several storage types, each for a different job. Trying to force everything into one database is a common design mistake.

| Data | Typical store | Why |
|---|---|---|
| Users, auth credentials, dialplan rules | PostgreSQL / MySQL | Relational, transactional |
| SIP registrations (live bindings) | Redis or Kamailio `usrloc` DB | Very fast, ephemeral, TTL |
| CDRs / billing | PostgreSQL + Kafka/S3 archive | Analytic queries, retention |
| Presence / call state | Redis | Pub/sub, TTL, low latency |
| Routing prefixes / LCR | PostgreSQL + in-memory cache | Complex rules, cheap lookups |
| Configuration / feature flags | PostgreSQL + etcd/Consul | Versioning and distribution |
| Search across calls | Elasticsearch/OpenSearch | Full-text on SIP headers and logs |
| Time-series metrics | Prometheus / VictoriaMetrics / InfluxDB | RTCP XR, MOS, QoS |

## Core entities

```
users (id, tenant_id, username, domain, password_ha1, realm, ...)
  |
  +-- devices / contacts (registration bindings)
  +-- dialplan_rules (prefix, priority, action, target)
  +-- cdrs (call records)
  +-- presence_events
  +-- call_routes / lcr_carriers
```

## Registration storage

SIP registrations are **not** permanent user records. They map an AoR (`sip:alice@example.com`) to one or more Contacts with expiry.

Kamailio `usrloc` in DB mode writes to `location` table (see `scripts/sql/schema.sql` for a teaching variant):

```sql
CREATE TABLE location (
  id INT AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(64) NOT NULL,
  domain VARCHAR(128) NOT NULL,
  contact VARCHAR(255) NOT NULL,
  expires DATETIME NOT NULL,
  q REAL NOT NULL DEFAULT 1.0,
  callid VARCHAR(255),
  cseq INT,
  flags INT DEFAULT 0,
  instance VARCHAR(255),
  reg_id INT DEFAULT 0
);
CREATE INDEX idx_location_aor ON location(username, domain);
```

In high-volume systems, keep registrations in memory (`usrloc` `db_mode=1` write-through or `db_mode=0` no DB) and persist only on shutdown, or use Redis with TTL keys like `reg:alice@example.com` → list of contacts + expiry.

Key design decisions:

- Multiple contacts per user → fork or pick by q-value/priority.
- `+sip.instance` + `reg-id` (RFC 5626) identify the same device across reconnects; use them to avoid duplicate bindings.
- TTL must be longer than SIP keepalive interval; otherwise users disappear.

## CDR schema

```sql
CREATE TABLE cdr (
  uuid TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  call_id TEXT NOT NULL,
  leg INTEGER NOT NULL DEFAULT 0,
  caller_id TEXT,
  callee_id TEXT,
  start_ts TIMESTAMPTZ NOT NULL,
  answer_ts TIMESTAMPTZ,
  end_ts TIMESTAMPTZ,
  duration_sec INTEGER,
  billsec INTEGER,
  hangup_cause TEXT,
  media_server TEXT,
  codec TEXT,
  mos REAL,
  raw jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX cdr_tenant_time_idx ON cdr(tenant_id, start_ts DESC);
CREATE INDEX cdr_callid_idx ON cdr(call_id);
```

Important: store the **raw** JSON from FreeSWITCH/Kamailio alongside normalized columns. When a billing question arrives months later, the raw record saves you.

Idempotent ingestion from a queue:

```sql
INSERT INTO cdr (uuid, tenant_id, call_id, ...)
VALUES (...)
ON CONFLICT (uuid) DO NOTHING;
```

Partition large CDR tables by month (`PARTITION BY RANGE (start_ts)`) and archive old partitions to S3/object storage.

## Routing / LCR tables

```sql
CREATE TABLE dialplan_rule (
  id BIGSERIAL PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  prefix TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 100,
  match_type TEXT NOT NULL DEFAULT 'prefix',
  action TEXT NOT NULL,             -- bridge, ring_group, voicemail
  target TEXT,
  enabled BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE carrier (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  host TEXT NOT NULL,
  port INTEGER DEFAULT 5060,
  transport TEXT DEFAULT 'udp',
  active BOOLEAN DEFAULT true,
  capacity INTEGER DEFAULT 100
);

CREATE TABLE lcr_rate (
  carrier_id BIGINT REFERENCES carrier(id),
  prefix TEXT NOT NULL,
  rate_per_min NUMERIC(10,4),
  effective_from DATE NOT NULL
);
```

Cache these tables in Kamailio (via `db` + `htable`/`sqlops`) or FreeSWITCH (`mod_db` / Lua) so call setup does not hit the DB on every INVITE. Refresh on change events, not on a tight polling loop.

## Presence and call state in Redis

```text
presence:bob@example.com -> {status:"open", note:"In a meeting", etag:"abc", expires:...}
dialogs:call-1001@example.com -> {state:"confirmed", legs:[...], ttl:3600}
reg:alice@example.com -> [{contact:"sip:alice@10.0.0.5", reg_id:1, expires:...}]
```

Use `SET key value EX ttl`, `PUBLISH`/`SUBSCRIBE` for change notifications, and `HASH` structures for per-field updates. Never store passwords or SRTP keys here without the same protections as your main DB.

## Connection and performance rules

- SIP proxies must not block on slow DB queries during INVITE processing. Use short timeouts (<100 ms) and local caches.
- Use read replicas for reporting; keep CDR writes on primary.
- Set `statement_timeout` so a bad analytic query cannot stall call setup.
- Use `pooler` (PgBouncer) or equivalent; unbounded connections kill databases under registration storms.
- Normalize phone numbers to E.164 before storing; keep `dialled_number` original for debugging.
- Encrypt at rest for PII and follow local retention rules for call recordings and CDRs.

## Backup and retention

| Data | Retention suggestion |
|---|---|
| Registrations | Ephemeral; rebuild by clients re-registering |
| CDRs | 1–7 years depending on regulation/billing |
| SIP signalling logs | 7–90 days; archive to object storage |
| Media recordings | Policy-driven, often 30–365 days |
| Presence state | Hours; re-published by clients |
| Routing config | Versioned in git + DB, keep audit table |

## Observability queries

```sql
-- calls per minute
SELECT date_trunc('minute', start_ts) AS minute, count(*)
FROM cdr WHERE start_ts > now() - interval '1 hour'
GROUP BY 1 ORDER BY 1;

-- top hangup causes
SELECT hangup_cause, count(*) FROM cdr
WHERE start_ts > now() - interval '1 day'
GROUP BY 1 ORDER BY 2 DESC LIMIT 20;

-- average billsec by carrier
SELECT c.name, avg(d.billsec)
FROM cdr d JOIN carrier c ON c.name = d.media_server
WHERE d.start_ts > now() - interval '1 day'
GROUP BY 1;
```
