-- ============================================================================
-- Maharashtra MSME (Udyam) Registered Units — PostgreSQL 16 schema
-- Source: data.gov.in Open Data API (resource id in .env: DATA_GOV_RESOURCE_ID)
-- ============================================================================

DROP TABLE IF EXISTS units CASCADE;
DROP TABLE IF EXISTS sync_runs CASCADE;

CREATE TABLE IF NOT EXISTS units (
    udyam_reg_no      TEXT PRIMARY KEY,              -- UDYAM registration number
    unit_name         TEXT,                          -- legal / trade name of the establishment
    enterprise_type   TEXT,                          -- Micro / Medium / Large
    nic_code         TEXT,                           -- NIC-2008 industry code
    sector            TEXT,                          -- Manufacturing / Services (derived from NIC)
    district          TEXT,                          -- Maharashtra district
    taluka            TEXT,                          -- tahsil
    town_village      TEXT,                          -- location
    pincode           TEXT,
    state             TEXT DEFAULT 'Maharashtra',
    date_of_registration DATE,                       -- when the unit registered
    original_reg_date    DATE,                       -- as per old DEDB/MSME registry
    employees_male     INTEGER,
    employees_female   INTEGER,
    employees_total    INTEGER,                      -- COALESCE(total, male+female)
    turnover_in_rs     NUMERIC(18,2),                -- annual turnover (INR)
    investment_in_rs   NUMERIC(18,2),                -- plant & machinery / equipment (INR)
    latitude           DOUBLE PRECISION,
    longitude          DOUBLE PRECISION,
    source_updated_at  TIMESTAMPTZ,                  -- row timestamp from the portal
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_units_district   ON units (district);
CREATE INDEX IF NOT EXISTS idx_units_sector     ON units (sector);
CREATE INDEX IF NOT EXISTS idx_units_type       ON units (enterprise_type);
CREATE INDEX IF NOT EXISTS idx_units_reg_date   ON units (date_of_registration);
CREATE INDEX IF NOT EXISTS idx_units_nic        ON units (nic_code);

-- ETL bookkeeping (incremental pulls, row counts, errors)
CREATE TABLE IF NOT EXISTS sync_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    resource_id     TEXT,
    filters         JSONB,
    rows_fetched    INTEGER DEFAULT 0,
    rows_upserted   INTEGER DEFAULT 0,
    status          TEXT DEFAULT 'running',          -- running | success | failed
    error           TEXT
);
