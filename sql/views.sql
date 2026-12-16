-- ============================================================================
-- Analytics layer: materialized views + refresh function
-- ============================================================================

DROP MATERIALIZED VIEW IF EXISTS mv_district_summary CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_sector_trend    CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_top_industries  CASCADE;

-- 1) Per-district rollup with share-of-state window functions
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_district_summary AS
SELECT
    district,
    COUNT(*)                                            AS units,
    COUNT(*) FILTER (WHERE enterprise_type = 'Micro')   AS micro,
    COUNT(*) FILTER (WHERE enterprise_type = 'Medium')  AS medium,
    COUNT(*) FILTER (WHERE enterprise_type = 'Large')   AS large,
    COUNT(*) FILTER (WHERE sector = 'Manufacturing')    AS manufacturing,
    COUNT(*) FILTER (WHERE sector = 'Services')         AS services,
    SUM(COALESCE(employees_total, 0))                   AS total_employees,
    ROUND(AVG(NULLIF(turnover_in_rs, 0))::numeric, 0)   AS avg_turnover,
    SUM(COALESCE(turnover_in_rs, 0))                    AS total_turnover,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2)  AS pct_of_state,
    RANK() OVER (ORDER BY COUNT(*) DESC)                AS rank_by_units
FROM units
WHERE district IS NOT NULL
GROUP BY district;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_district ON mv_district_summary (district);

-- 2) Registrations by month with MoM growth + 3-month rolling average
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_sector_trend AS
WITH monthly AS (
    SELECT
        date_trunc('month', date_of_registration)          AS month,
        sector,
        COUNT(*)                                           AS new_units
    FROM units
    WHERE date_of_registration IS NOT NULL
    GROUP BY 1, 2
)
SELECT
    month,
    sector,
    new_units,
    LAG(new_units)     OVER w                             AS prev_month,
    new_units - COALESCE(LAG(new_units) OVER w, 0)        AS mom_delta,
    ROUND((new_units - LAG(new_units) OVER w) * 100.0
          / NULLIF(LAG(new_units) OVER w, 0), 1)          AS mom_pct,
    ROUND(AVG(new_units) OVER (PARTITION BY sector
              ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
              ))                                          AS rolling_avg_3m
FROM monthly
WINDOW w AS (PARTITION BY sector ORDER BY month);

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_trend ON mv_sector_trend (month, sector);

-- 3) Top NIC industries per district (ROW_NUMBER keeps top-5 per district)
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_top_industries AS
SELECT district, nic_code, sector, units, rn
FROM (
    SELECT
        district,
        COALESCE(nic_code, 'UNKNOWN')                     AS nic_code,
        MAX(sector)                                       AS sector,
        COUNT(*)                                          AS units,
        ROW_NUMBER() OVER (
            PARTITION BY district
            ORDER BY COUNT(*) DESC, COALESCE(nic_code, '') ASC
        )                                                 AS rn
    FROM units
    WHERE district IS NOT NULL
    GROUP BY district, COALESCE(nic_code, 'UNKNOWN')
) t
WHERE rn <= 5;

CREATE INDEX IF NOT EXISTS idx_mv_top ON mv_top_industries (district);

CREATE OR REPLACE FUNCTION refresh_analytics() RETURNS void AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_district_summary;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_sector_trend;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_top_industries;
END;
$$ LANGUAGE plpgsql;
