"""Bulk loading into PostgreSQL 16 with Psycopg 3 ``COPY``.

Strategy per table:
  1. COPY the cleaned DataFrame into a temporary staging table
     (single streamed text-format payload — no row-by-row INSERTs).
  2. ``INSERT ... SELECT ... ON CONFLICT DO UPDATE`` upsert from staging.

This keeps loads idempotent and fast even for tens of thousands of rows:
one COPY stream plus one server-side statement per table.
"""

from __future__ import annotations

import io
import json
import logging
from datetime import date, datetime

import pandas as pd
import psycopg
from psycopg.types.json import Json

log = logging.getLogger("loader")

_NULL = "\\N"


def _df_to_tsv(df: pd.DataFrame) -> io.StringIO:
    """Serialize a DataFrame to Postgres COPY *text* format."""

    def fmt(v) -> str:
        if v is None or v is pd.NaT or (isinstance(v, float) and pd.isna(v)):
            return _NULL
        if isinstance(v, bool):
            return "t" if v else "f"
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        if isinstance(v, (list, tuple)):
            # Postgres array literal: {a,b,c}
            inner = ",".join(str(x).replace("\\", "\\\\").replace('"', '\\"')
                             for x in v)
            return "{" + inner + "}" if inner else "{}"
        if isinstance(v, dict):
            v = json.dumps(v)
        s = str(v)
        return (s.replace("\\", "\\\\").replace("\t", "\\t")
                 .replace("\n", "\\n").replace("\r", "\\r"))

    buf = io.StringIO()
    for row in df.itertuples(index=False, name=None):
        buf.write("\t".join(fmt(v) for v in row) + "\n")
    buf.seek(0)
    return buf


def _stream_copy(cur, sql: str, stream: io.StringIO, chunk: int = 1 << 20) -> None:
    with cur.copy(sql) as cp:
        while True:
            data = stream.read(chunk)
            if not data:
                break
            cp.write(data.encode())


class Loader:
    def __init__(self, conninfo: str):
        self.conninfo = conninfo

    # ------------------------------------------------------------------
    def copy_upsert(self, conn: psycopg.Connection, table: str,
                    columns: list[str], df: pd.DataFrame,
                    conflict_cols: list[str]) -> int:
        """COPY df -> temp staging -> upsert into *table*. Returns row count."""
        if df is None or df.empty:
            return 0
        staging = f"stg_{table}"
        cols_sql = ", ".join(f'"{c}"' for c in columns)
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {staging}")
            cur.execute(
                f"CREATE TEMP TABLE {staging} (LIKE {table} INCLUDING DEFAULTS)")
            _stream_copy(cur,
                         f"COPY {staging} ({cols_sql}) FROM STDIN WITH (FORMAT text)",
                         _df_to_tsv(df[columns]))
            upd_cols = [c for c in columns if c not in conflict_cols]
            set_sql = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in upd_cols)
            conflict_sql = ", ".join(f'"{c}"' for c in conflict_cols)
            cur.execute(f"""
                INSERT INTO {table} ({cols_sql})
                SELECT {cols_sql} FROM {staging}
                ON CONFLICT ({conflict_sql})
                DO UPDATE SET {set_sql}, last_synced_at = now()
            """)
            loaded = cur.rowcount
            cur.execute(f"DROP TABLE IF EXISTS {staging}")
        log.info("%s: upserted %d rows", table, loaded)
        return loaded

    # ------------------------------------------------------------------
    def load_all(self, frames: dict[str, pd.DataFrame]) -> dict[str, int]:
        """frames keys: organizations | networks | devices |
        device_client_counts | clients | usage_samples | alerts."""
        specs = {
            "organizations":      (["org_id", "name"], ["org_id"]),
            "networks":           (["network_id", "org_id", "name", "timezone",
                                    "product_types", "tags", "enabled_vlans"],
                                   ["network_id"]),
            "devices":            (["serial", "name", "model", "mac", "network_id",
                                    "org_id", "floor_plan_id", "tags", "lat", "lng",
                                    "address", "firmware", "status", "claimed_at",
                                    "last_used_at", "refresher", "extra"],
                                   ["serial"]),
            "device_client_counts": (["serial", "ts", "client_count"],
                                      ["serial", "ts"]),
            "clients":            (["network_id", "mac", "description", "vendor",
                                    "ip", "switch_name", "wireless_type",
                                    "first_seen", "last_seen", "status", "vlan",
                                    "usage_up_kb", "usage_down_kb"],
                                   ["network_id", "mac", "first_seen"]),
            "usage_samples":      (["network_id", "bucket", "device_type",
                                    "total_bytes", "sent_bytes", "recv_bytes"],
                                   ["network_id", "bucket", "device_type"]),
            "alerts":             (["network_id", "ts", "type", "message",
                                    "code", "sn", "level"], []),
        }
        results: dict[str, int] = {}
        with psycopg.connect(self.conninfo) as conn:
            for table, (cols, pk) in specs.items():
                df = frames.get(table)
                if df is None or df.empty:
                    results[table] = 0
                    continue
                if table == "devices":                 # JSONB column wrapper
                    df = df.assign(extra=df["extra"].map(Json))
                if table == "alerts":                  # no PK → append w/ anti-join
                    results[table] = self._append_alerts(conn, df)
                    continue
                if not pk:
                    results[table] = 0
                    continue
                results[table] = self.copy_upsert(conn, table, cols, df, pk)
            conn.commit()
            try:
                conn.execute("SELECT refresh_analytics()")
                conn.commit()
            except psycopg.Error as exc:               # MVs may not exist yet
                conn.rollback()
                log.warning("refresh_analytics() failed: %s", exc)
        return results

    # ------------------------------------------------------------------
    def _append_alerts(self, conn: psycopg.Connection, df: pd.DataFrame) -> int:
        cols = ["network_id", "ts", "type", "message", "code", "sn", "level"]
        staging = "stg_alerts"
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {staging}")
            cur.execute(f"CREATE TEMP TABLE {staging} (LIKE alerts INCLUDING DEFAULTS)")
            _stream_copy(cur,
                         f"COPY {staging} ({', '.join(cols)}) FROM STDIN",
                         _df_to_tsv(df[cols]))
            cur.execute(f"""
                INSERT INTO alerts ({', '.join(cols)})
                SELECT {', '.join('s.' + c for c in cols)} FROM {staging} s
                WHERE NOT EXISTS (
                    SELECT 1 FROM alerts a
                    WHERE a.network_id IS NOT DISTINCT FROM s.network_id
                      AND a.ts = s.ts
                      AND a.type IS NOT DISTINCT FROM s.type
                      AND a.message IS NOT DISTINCT FROM s.message)""")
            n = cur.rowcount
            cur.execute(f"DROP TABLE IF EXISTS {staging}")
        log.info("alerts: appended %d new rows", n)
        return n
