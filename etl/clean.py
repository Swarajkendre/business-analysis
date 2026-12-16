"""Pandas-based cleaning / transformation layer.

Every ``clean_*`` function is pure: raw Meraki JSON (as list[dict]) in,
tidy DataFrame out — ready for the Psycopg 3 COPY loader.
"""

from __future__ import annotations

import ipaddress
import json
import re
from datetime import datetime, timezone

import pandas as pd

MAC_RE = re.compile(r"^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$")

WIRELESS_MAP = {
    "802.11a": "802.11a", "802.11b": "802.11b", "802.11g": "802.11g",
    "802.11n": "802.11n (Wi-Fi 4)", "802.11ac": "802.11ac (Wi-Fi 5)",
    "802.11ax": "802.11ax (Wi-Fi 6)", "bt": "Bluetooth",
}


def _to_dt(value) -> pd.Timestamp | None:
    """Meraki returns ISO-8601 strings or epoch seconds; normalize both."""
    if value in (None, "", "DNU"):
        return None
    if isinstance(value, (int, float)):
        return pd.Timestamp(datetime.fromtimestamp(value, tz=timezone.utc))
    try:
        ts = pd.to_datetime(value, utc=True, errors="coerce", format="ISO8601")
    except (TypeError, ValueError):
        ts = pd.to_datetime(value, utc=True, errors="coerce")
    return None if pd.isna(ts) else ts


def _norm_mac(value) -> str | None:
    """Return a canonical lower-case colon-separated MAC, or None."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower().replace("-", ":")
    return v if MAC_RE.match(v) else None


def _valid_ip(value) -> str | None:
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


def _num(value, cast=float):
    try:
        v = cast(value)
        return v if v == v else None          # NaN guard
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------
def clean_devices(raw: list[dict], statuses: dict[str, dict] | None = None) -> pd.DataFrame:
    statuses = statuses or {}
    rows = []
    for d in raw:
        serial = (d.get("serial") or "").strip()
        if not serial:
            continue
        su = (d.get("serial") or "").strip().upper()
        st = statuses.get(serial) or statuses.get(su) or {}
        geo = d.get("geo") or {}
        rows.append({
            "serial": serial.upper(),
            "name": (d.get("name") or "").strip() or None,
            "model": (d.get("model") or "").lower() or None,
            "mac": _norm_mac(d.get("mac")),
            "network_id": d.get("networkId"),
            "org_id": d.get("organizationId"),
            "floor_plan_id": d.get("floorPlanId"),
            "tags": list(dict.fromkeys(d.get("tags") or [])),
            "lat": _num(geo.get("lat")),
            "lng": _num(geo.get("lng")),
            "address": (geo.get("address") or d.get("address") or None),
            "firmware": d.get("firmware"),
            "status": (st.get("status") or d.get("status") or "unknown").lower(),
            "claimed_at": _to_dt(d.get("claimedAt")),
            "last_used_at": _to_dt(st.get("lastUsedAt") or d.get("lastUsedAt")),
            "refresher": st.get("refresher"),
            "extra": json.dumps({k: v for k, v in d.items()
                                 if k not in {"serial", "name", "model", "mac",
                                              "networkId", "organizationId"}}),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    # merge duplicates on serial: prefer the row that carries more information
    df["_nn"] = df.notna().sum(axis=1)
    df = (df.sort_values(["serial", "_nn"])
            .drop_duplicates(subset="serial", keep="last")
            .drop(columns="_nn"))
    return df.reset_index(drop=True)


def clean_networks(raw: list[dict]) -> pd.DataFrame:
    rows = [{
        "network_id": n.get("id"),
        "org_id": n.get("organizationId"),
        "name": (n.get("name") or n.get("id") or "").strip(),
        "timezone": n.get("timeZone"),
        "product_types": list(dict.fromkeys(n.get("productTypes") or [])),
        "tags": list(dict.fromkeys(n.get("tags") or [])),
        "enabled_vlans": n.get("enabledVlans"),
    } for n in raw if n.get("id")]
    df = pd.DataFrame(rows)
    return df.drop_duplicates(subset="network_id").reset_index(drop=True) if not df.empty else df


def clean_clients(raw: list[dict], network_id: str) -> pd.DataFrame:
    rows = []
    for c in raw:
        mac = _norm_mac(c.get("mac"))
        first = _to_dt(c.get("firstSeen"))
        last = _to_dt(c.get("lastSeen"))
        if mac is None or first is None or last is None:
            continue                                  # unusable record
        sw = c.get("switch") or {}
        rows.append({
            "network_id": network_id,
            "mac": mac,
            "description": (c.get("description") or "").strip() or None,
            "vendor": (c.get("manufacturer") or c.get("vendor") or "").title() or None,
            "ip": _valid_ip(c.get("ip")),
            "switch_name": sw.get("name") if isinstance(sw, dict) else None,
            "wireless_type": WIRELESS_MAP.get((c.get("type") or "").lower(),
                                              c.get("type")),
            "first_seen": first,
            "last_seen": last,
            "status": (c.get("status") or "online").lower(),
            "vlan": _num(c.get("vlan"), int),
            "usage_up_kb": _num(c.get("usageUp")),
            "usage_down_kb": _num(c.get("usageDown")),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df[df["last_seen"] >= df["first_seen"]]      # sanity: monotonic window
    return df.drop_duplicates(subset=["network_id", "mac", "first_seen"],
                              keep="last").reset_index(drop=True)


def clean_device_client_counts(raw: list[dict]) -> pd.DataFrame:
    """deviceClientsCounts → long-form (serial, ts, client_count)."""
    rows = []
    for d in raw:
        serial = (d.get("serial") or "").strip().upper()
        counts = d.get("counts") or []
        if not serial or not isinstance(counts, list):
            continue
        for point in counts:
            if not isinstance(point, list) or len(point) < 2:
                continue
            ts, cnt = _to_dt(point[0]), _num(point[1], int)
            if ts is not None and cnt is not None:
                rows.append({"serial": serial, "ts": ts, "client_count": max(cnt, 0)})
    df = pd.DataFrame(rows)
    return df.drop_duplicates(subset=["serial", "ts"]).reset_index(drop=True) if not df.empty else df


def clean_usage_by_device_type(raw: list[dict], network_id: str) -> pd.DataFrame:
    """clients/usageByDeviceType buckets → daily usage_samples rows."""
    rows = []
    for item in raw:
        device_type = (item.get("deviceType") or "all").lower()
        for bucket_raw, stats in (item.get("usagePerDeviceType") or {}).items():
            bucket = _to_dt(bucket_raw)
            if bucket is None or not isinstance(stats, dict):
                continue
            sent = _num(stats.get("sent"), int) or 0
            recv = _num(stats.get("recv"), int) or 0
            rows.append({
                "network_id": network_id,
                "bucket": bucket.date(),
                "device_type": device_type,
                "sent_bytes": sent,
                "recv_bytes": recv,
                "total_bytes": sent + recv,
            })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    agg = (df.groupby(["network_id", "bucket", "device_type"], as_index=False)
             .sum(numeric_only=True))
    return agg


def clean_alerts(raw: list[dict], network_id: str) -> pd.DataFrame:
    rows = [{
        "network_id": network_id,
        "ts": _to_dt(a.get("ts")),
        "type": a.get("type"),
        "message": (a.get("text") or a.get("message") or "").strip() or None,
        "code": a.get("code") or a.get("alertId"),
        "sn": (a.get("data", {}) or {}).get("sn"),
        "level": _alert_level(a.get("type")),
    } for a in raw]
    df = pd.DataFrame(rows)
    return df.dropna(subset=["ts"]).reset_index(drop=True) if not df.empty else df


def _alert_level(alert_type: str | None) -> str:
    t = (alert_type or "").lower()
    if any(k in t for k in ("down", "fail", "critical", "power loss", "vnf")):
        return "critical"
    if any(k in t for k in ("warn", "high", "appliance", "vpn", "rf")):
        return "warning"
    return "info"


def clean_organizations(raw: list[dict]) -> pd.DataFrame:
    rows = [{"org_id": o.get("id"), "name": o.get("name")} for o in raw if o.get("id")]
    df = pd.DataFrame(rows)
    return df.drop_duplicates(subset="org_id").reset_index(drop=True) if not df.empty else df
