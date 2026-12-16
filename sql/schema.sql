-- =====================================================================
-- Meraki Business Analysis — PostgreSQL 16 schema
-- Star-ish model: organizations -> networks -> devices, plus fact tables
-- for device clients, usage samples and alerts.
-- =====================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS organizations (
    org_id          TEXT PRIMARY KEY,            -- Meraki organization ID
    name            TEXT NOT NULL,
    api_base        TEXT,                        -- region / API base used to pull it
    last_synced_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS networks (
    network_id      TEXT PRIMARY KEY,
    org_id          TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE,
    name            TEXT,
    timezone        TEXT,
    product_types   TEXT[] DEFAULT '{}',         -- {ap, switch, camera, ...}
    tags            TEXT[] DEFAULT '{}',
    enabled_vlans   BOOLEAN,
    last_synced_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS devices (
    serial          TEXT PRIMARY KEY,
    name            TEXT,
    model           TEXT,
    mac             TEXT,
    network_id      TEXT REFERENCES networks(network_id) ON DELETE SET NULL,
    org_id          TEXT REFERENCES organizations(org_id) ON DELETE SET NULL,
    floor_plan_id   TEXT,
    tags            TEXT[] DEFAULT '{}',
    lat             DOUBLE PRECISION,            -- geolocation (map layer)
    lng             DOUBLE PRECISION,
    address         TEXT,
    firmware        TEXT,
    status          TEXT,                        -- online | offline | DNU | NULL
    claimed_at      TIMESTAMPTZ,
    last_used_at    TIMESTAMPTZ,                 -- last seen communicating with the cloud
    refresher       TEXT,
    extra           JSONB DEFAULT '{}'::jsonb,   -- raw payload tail for forward compat
    last_synced_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_devices_network ON devices(network_id);
CREATE INDEX IF NOT EXISTS idx_devices_org     ON devices(org_id);
CREATE INDEX IF NOT EXISTS idx_devices_status  ON devices(status);
CREATE INDEX IF NOT EXISTS idx_devices_model   ON devices(model);
CREATE INDEX IF NOT EXISTS idx_devices_geo     ON devices(lat, lng) WHERE lat IS NOT NULL;

-- Per-device client counts (deviceClientsCounts endpoint snapshots)
CREATE TABLE IF NOT EXISTS device_client_counts (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    serial          TEXT NOT NULL REFERENCES devices(serial) ON DELETE CASCADE,
    ts              TIMESTAMPTZ NOT NULL,
    client_count    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (serial, ts)
);

CREATE INDEX IF NOT EXISTS idx_dcc_ts ON device_client_counts (ts DESC);

-- Network client list (cleaned via ETL). One row per (network, mac, first_seen)
CREATE TABLE IF NOT EXISTS clients (
    network_id      TEXT REFERENCES networks(network_id) ON DELETE CASCADE,
    mac             TEXT NOT NULL,               -- normalized lower-case
    description     TEXT,
    vendor          TEXT,
    ip              INET,
    switch_name     TEXT,
    wireless_type   TEXT,                        -- normalized '802.11ax' etc.
    first_seen      TIMESTAMPTZ NOT NULL,
    last_seen       TIMESTAMPTZ NOT NULL,
    status          TEXT,
    vlan            INTEGER,
    usage_up_kb     NUMERIC(14,2),
    usage_down_kb   NUMERIC(14,2),
    PRIMARY KEY (network_id, mac, first_seen)
);

CREATE INDEX IF NOT EXISTS idx_clients_last_seen ON clients (last_seen DESC);

-- Usage timeseries buckets (clientsUsageByDeviceType / per-network usage)
CREATE TABLE IF NOT EXISTS usage_samples (
    network_id      TEXT NOT NULL REFERENCES networks(network_id) ON DELETE CASCADE,
    bucket          DATE NOT NULL,               -- day bucket (materialized views aggregate on this)
    device_type     TEXT NOT NULL DEFAULT 'all', -- ap | mx | mr | sensor | all
    total_bytes     BIGINT NOT NULL DEFAULT 0,
    sent_bytes      BIGINT NOT NULL DEFAULT 0,
    recv_bytes      BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (network_id, bucket, device_type)
);

-- Alerts / health events
CREATE TABLE IF NOT EXISTS alerts (
    alert_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    network_id      TEXT REFERENCES networks(network_id) ON DELETE CASCADE,
    ts              TIMESTAMPTZ NOT NULL,
    type            TEXT,
    message         TEXT,
    code            TEXT,
    sn              TEXT,                        -- device serial when present
    level           TEXT CHECK (level IN ('info','warning','critical'))
);

CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts (ts DESC);

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    entity          TEXT NOT NULL,               -- organizations|devices|clients|usage|alerts
    rows_loaded     BIGINT DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'running', -- running|ok|error
    detail          TEXT
);

COMMIT;
