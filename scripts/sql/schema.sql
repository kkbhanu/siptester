-- Teaching schema for a SIP/VoIP platform (PostgreSQL-flavoured).
-- Safe to run in an empty lab database. Not a drop-in Kamailio schema.

CREATE TABLE tenant (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE sip_user (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant(id),
    username TEXT NOT NULL,
    domain TEXT NOT NULL,
    password_ha1 TEXT NOT NULL,
    realm TEXT NOT NULL,
    display_name TEXT,
    voicemail_enabled BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (domain, username)
);

-- Live registration bindings. In production often Redis/Kamailio usrloc memory.
CREATE TABLE registration (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL,
    domain TEXT NOT NULL,
    contact TEXT NOT NULL,
    call_id TEXT,
    cseq INTEGER,
    instance TEXT,
    reg_id INTEGER DEFAULT 0,
    q REAL DEFAULT 1.0,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    UNIQUE (username, domain, contact, instance)
);
CREATE INDEX registration_expires_idx ON registration(expires_at);

CREATE TABLE dialplan_rule (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant(id),
    prefix TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    match_type TEXT NOT NULL DEFAULT 'prefix',
    action TEXT NOT NULL,
    target TEXT,
    enabled BOOLEAN NOT NULL DEFAULT true
);
CREATE INDEX dialplan_lookup_idx ON dialplan_rule(tenant_id, prefix, priority);

CREATE TABLE carrier (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant(id),
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 5060,
    transport TEXT NOT NULL DEFAULT 'udp',
    active BOOLEAN NOT NULL DEFAULT true,
    capacity INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE lcr_rate (
    carrier_id BIGINT NOT NULL REFERENCES carrier(id),
    prefix TEXT NOT NULL,
    rate_per_min NUMERIC(10,4) NOT NULL,
    effective_from DATE NOT NULL DEFAULT CURRENT_DATE,
    PRIMARY KEY (carrier_id, prefix, effective_from)
);

CREATE TABLE cdr (
    uuid TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant(id),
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

CREATE TABLE presence_publication (
    aor TEXT NOT NULL,
    event_package TEXT NOT NULL DEFAULT 'presence',
    etag TEXT NOT NULL,
    body TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (aor, event_package)
);

CREATE TABLE processed_event (
    event_id TEXT PRIMARY KEY,
    consumer TEXT NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Idempotent CDR insert pattern used by queue consumers.
-- INSERT INTO cdr (uuid, tenant_id, call_id, caller_id, callee_id, start_ts, duration_sec, hangup_cause, raw)
-- VALUES (...)
-- ON CONFLICT (uuid) DO NOTHING;

-- Seed data for labs
INSERT INTO tenant (id, name) VALUES ('acme', 'Acme Telecom') ON CONFLICT DO NOTHING;

INSERT INTO sip_user (tenant_id, username, domain, password_ha1, realm, display_name)
VALUES
  ('acme', '1000', 'example.com', md5('1000:example.com:test123'), 'example.com', 'Alice'),
  ('acme', '1001', 'example.com', md5('1001:example.com:test123'), 'example.com', 'Bob')
ON CONFLICT (domain, username) DO NOTHING;

INSERT INTO dialplan_rule (tenant_id, prefix, priority, action, target)
VALUES
  ('acme', '1', 100, 'bridge', 'user'),
  ('acme', '5000', 50, 'ivr', 'learning_ivr'),
  ('acme', '9', 200, 'gateway', 'mygw')
ON CONFLICT DO NOTHING;
