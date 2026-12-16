"""SQLAlchemy 2.0 Core data-access layer for the Streamlit dashboard.

All analytics queries are raw SQL executed through a pooled Engine —
the materialized views (mv_device_health, mv_daily_trend, mv_client_stats)
do the heavy lifting inside PostgreSQL 16.
"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from etl.config import settings


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(
        settings.sqlalchemy_url,
        pool_size=settings.db_pool_size,
        max_overflow=4,
        pool_pre_ping=True,          # survive DB restarts in docker-compose
    )


def query_df(sql: str, **params) -> pd.DataFrame:
    """Run a parameterized raw-SQL query and return a tidy DataFrame."""
    engine = get_engine()
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


# ----------------------------------------------------------------------
# Dashboard-facing helpers
# ----------------------------------------------------------------------
def kpis(org_id: str | None = None) -> pd.DataFrame:
    where = "WHERE org_id = :org" if org_id else ""
    sql = f"""
        SELECT
            COUNT(DISTINCT network_id)                       AS networks,
            SUM(total_devices)                               AS devices,
            SUM(online_devices)                              AS devices_online,
            ROUND(100.0 * SUM(online_devices)
                  / NULLIF(SUM(total_devices),0), 1)         AS online_pct
        FROM mv_device_health {where}
    """
    p = {"org": org_id} if org_id else {}
    df = query_df(sql, **p)
    alerts = query_df(
        f"SELECT COUNT(*) AS alerts_7d FROM alerts "
        f"WHERE ts > now() - interval '7 days' "
        f"{'AND network_id IN (SELECT network_id FROM networks WHERE org_id = :org)' if org_id else ''}",
        **p)
    clients = query_df(
        f"SELECT COUNT(DISTINCT mac) AS unique_clients FROM clients c "
        f"WHERE c.last_seen > now() - interval '24 hours' "
        f"{'AND c.network_id IN (SELECT network_id FROM networks WHERE org_id = :org)' if org_id else ''}",
        **p)
    out = pd.concat([df, alerts, clients], axis=1)
    return out.fillna(0)


def device_health(org_id: str | None = None,
                  network_ids: list[str] | None = None) -> pd.DataFrame:
    conds, p = [], {}
    if org_id:
        conds.append("org_id = :org"); p["org"] = org_id
    if network_ids:
        conds.append("network_id = ANY(:nets)"); p["nets"] = network_ids
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    return query_df(f"SELECT * FROM mv_device_health {where} ORDER BY health_rank", **p)


def daily_trend(org_id: str | None = None,
                network_ids: list[str] | None = None,
                days: int = 30) -> pd.DataFrame:
    conds, p = ["bucket >= current_date - (:days)::int"], {"days": days}
    if org_id:
        conds.append("org_id = :org"); p["org"] = org_id
    if network_ids:
        conds.append("network_id = ANY(:nets)"); p["nets"] = network_ids
    return query_df(
        f"SELECT * FROM mv_daily_trend WHERE {' AND '.join(conds)} "
        f"ORDER BY bucket, network_id", **p)


def client_stats(org_id: str | None = None,
                 network_ids: list[str] | None = None) -> pd.DataFrame:
    conds, p = [], {}
    if org_id:
        conds.append("org_id = :org"); p["org"] = org_id
    if network_ids:
        conds.append("network_id = ANY(:nets)"); p["nets"] = network_ids
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    return query_df(f"SELECT * FROM mv_client_stats {where} "
                    f"ORDER BY vendor_volume_rank", **p)


def device_map(org_id: str | None = None,
               network_ids: list[str] | None = None) -> pd.DataFrame:
    conds, p = ["lat IS NOT NULL AND lng IS NOT NULL"], {}
    if org_id:
        conds.append("org_id = :org"); p["org"] = org_id
    if network_ids:
        conds.append("network_id = ANY(:nets)"); p["nets"] = network_ids
    return query_df(f"""
        SELECT serial, name, model, status, lat, lng, address, network_id
        FROM devices WHERE {' AND '.join(conds)}""", **p)


def recent_alerts(org_id: str | None = None, limit: int = 200) -> pd.DataFrame:
    p: dict = {"limit": limit}
    conds = ["a.ts > now() - interval '30 days'"]
    if org_id:
        conds.insert(0, "n.org_id = :org"); p["org"] = org_id
    return query_df(f"""
        SELECT a.ts, a.level, a.type, a.message, a.sn,
               COALESCE(n.name, '—') AS network
        FROM alerts a
        LEFT JOIN networks n ON n.network_id = a.network_id
        WHERE {' AND '.join(conds)}
        ORDER BY a.ts DESC LIMIT :limit""", **p)


def filter_options() -> dict:
    orgs = query_df("SELECT org_id, name FROM organizations ORDER BY name")
    nets = query_df("""
        SELECT n.network_id, n.name, n.org_id, o.name AS org_name
        FROM networks n JOIN organizations o ON o.org_id = n.org_id
        ORDER BY o.name, n.name""")
    models = query_df("SELECT DISTINCT model FROM devices WHERE model IS NOT NULL ORDER BY model")
    return {"orgs": orgs, "networks": nets, "models": models["model"].tolist()}


def last_sync() -> pd.DataFrame:
    return query_df("""
        SELECT entity, status, rows_loaded, started_at, finished_at
        FROM sync_runs ORDER BY run_id DESC LIMIT 10""")
