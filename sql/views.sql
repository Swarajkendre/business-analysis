-- =====================================================================
-- Meraki Business Analysis — analytics layer (PostgreSQL 16)
-- Materialized views refresh strategy: `SELECT refresh_analytics();`
-- (ETL calls it after every bulk COPY load.)
-- =====================================================================

-- ---------------------------------------------------------------------
-- MV 1: Device fleet health per organization / network.
-- Uses window functions to rank networks by offline share.
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_device_health AS
WITH base AS (
    SELECT
        d.org_id,
        d.network_id,
        n.name                    AS network_name,
        o.name                    AS org_name,
        COALESCE(d.model, 'unknown') AS model,
        COUNT(*)                                                   AS total_devices,
        COUNT(*) FILTER (WHERE d.status = 'online')                AS online_devices,
        COUNT(*) FILTER (WHERE d.status = 'offline')               AS offline_devices,
        COUNT(*) FILTER (WHERE d.status IS DISTINCT FROM 'online'
                              AND d.status IS DISTINCT FROM 'offline') AS unknown_devices,
        MAX(d.last_used_at)                                        AS last_activity
    FROM devices d
    LEFT JOIN networks      n ON n.network_id = d.network_id
    LEFT JOIN organizations o ON o.org_id     = d.org_id
    GROUP BY d.org_id, d.network_id, n.name, o.name, COALESCE(d.model, 'unknown')
)
SELECT
    b.*,
    ROUND(100.0 * b.online_devices  / NULLIF(b.total_devices, 0), 2) AS online_pct,
    ROUND(100.0 * b.offline_devices / NULLIF(b.total_devices, 0), 2) AS offline_pct,
    -- rank networks inside each org by how unhealthy they are
    RANK() OVER (PARTITION BY b.org_id
                 ORDER BY b.offline_devices::numeric
                          / NULLIF(b.total_devices, 0) DESC NULLS LAST) AS health_rank,
    -- device count share of the network
    SUM(b.total_devices) OVER (PARTITION BY b.network_id)              AS network_total,
    ROUND(100.0 * b.total_devices
          / NULLIF(SUM(b.total_devices) OVER (PARTITION BY b.network_id), 0), 2)
        AS model_share_pct
FROM base b;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_device_health
    ON mv_device_health (org_id, network_id, model);
CREATE INDEX IF NOT EXISTS idx_mv_device_health_org
    ON mv_device_health (org_id);

-- ---------------------------------------------------------------------
-- MV 2: Daily client + usage trend with day-over-day deltas and a
-- rolling 7-day average (window functions over usage_samples joined
-- with the clients fact).
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_daily_trend AS
WITH daily AS (
    SELECT
        n.org_id,
        u.network_id,
        n.name            AS network_name,
        u.bucket,
        SUM(u.total_bytes) AS total_bytes,
        SUM(u.sent_bytes)  AS sent_bytes,
        SUM(u.recv_bytes)  AS recv_bytes
    FROM usage_samples u
    JOIN networks n ON n.network_id = u.network_id
    WHERE u.device_type = 'all'
    GROUP BY n.org_id, u.network_id, n.name, u.bucket
),
daily_clients AS (
    SELECT
        n.org_id,
        c.network_id,
        c.last_seen::date AS bucket,
        COUNT(DISTINCT c.mac) AS active_clients
    FROM clients c
    JOIN networks n ON n.network_id = c.network_id
    GROUP BY n.org_id, c.network_id, c.last_seen::date
)
SELECT
    d.org_id,
    d.network_id,
    d.network_name,
    d.bucket,
    COALESCE(dc.active_clients, 0)                        AS active_clients,
    d.total_bytes,
    ROUND(d.total_bytes / 1e9::numeric, 3)                AS total_gb,
    -- day-over-day delta
    d.total_bytes - LAG(d.total_bytes) OVER w             AS bytes_delta_prev_day,
    ROUND(100.0 * (d.total_bytes - LAG(d.total_bytes) OVER w)
          / NULLIF(LAG(d.total_bytes) OVER w, 0), 2)      AS pct_change_prev_day,
    -- rolling 7-day averages
    ROUND(AVG(d.total_bytes)   OVER rw, 1)                AS avg7_bytes,
    ROUND(AVG(COALESCE(dc.active_clients, 0)) OVER rw, 1) AS avg7_clients,
    -- position within the trailing week
    RANK() OVER (PARTITION BY d.network_id
                 ORDER BY d.total_bytes DESC)             AS busiest_day_rank
FROM daily d
LEFT JOIN daily_clients dc
       ON dc.org_id = d.org_id
      AND dc.network_id = d.network_id
      AND dc.bucket = d.bucket
WINDOW
    w  AS (PARTITION BY d.network_id ORDER BY d.bucket),
    rw AS (PARTITION BY d.network_id ORDER BY d.bucket
           ROWS BETWEEN 6 PRECEDING AND CURRENT ROW);

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_daily_trend
    ON mv_daily_trend (network_id, bucket);
CREATE INDEX IF NOT EXISTS idx_mv_daily_trend_org
    ON mv_daily_trend (org_id, bucket DESC);

-- ---------------------------------------------------------------------
-- MV 3: Client / vendor analytics — most common device vendors per
-- network, top talkers ranked by volume.
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_client_stats AS
WITH ranked AS (
    SELECT
        n.org_id,
        c.network_id,
        n.name  AS network_name,
        c.mac,
        COALESCE(NULLIF(c.vendor, ''), 'Unknown') AS vendor,
        c.wireless_type,
        c.usage_up_kb,
        c.usage_down_kb,
        (COALESCE(c.usage_up_kb,0) + COALESCE(c.usage_down_kb,0)) AS usage_kb,
        c.first_seen,
        c.last_seen,
        ROW_NUMBER() OVER (PARTITION BY c.network_id, c.mac
                           ORDER BY c.last_seen DESC) AS rn  -- latest session per client
    FROM clients c
    JOIN networks n ON n.network_id = c.network_id
)
SELECT
    org_id,
    network_id,
    network_name,
    vendor,
    wireless_type,
    COUNT(DISTINCT mac)          AS unique_clients,
    SUM(usage_kb)                AS total_usage_kb,
    ROUND(AVG(usage_kb), 1)      AS avg_usage_kb,
    MAX(last_seen)               AS last_seen,
    RANK() OVER (PARTITION BY network_id
                 ORDER BY SUM(usage_kb) DESC NULLS LAST) AS vendor_volume_rank
FROM ranked
WHERE rn = 1
GROUP BY org_id, network_id, network_name, vendor, wireless_type;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_client_stats
    ON mv_client_stats (network_id, vendor, COALESCE(wireless_type, ''));

-- ---------------------------------------------------------------------
-- Helper: refresh everything in one call (CONCURRENTLY where possible)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION refresh_analytics() RETURNS void AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_device_health;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_daily_trend;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_client_stats;
END;
$$ LANGUAGE plpgsql;
