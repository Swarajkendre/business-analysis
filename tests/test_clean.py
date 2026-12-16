"""Unit tests for the Pandas cleaning layer (no DB / no network needed)."""

from datetime import timezone

import pandas as pd
import pytest

from etl.clean import (clean_alerts, clean_clients, clean_device_client_counts,
                       clean_devices, clean_networks, clean_usage_by_device_type)


def test_clean_devices_normalizes_and_dedupes():
    raw = [
        {"serial": "q2ab", "name": " AP-1 ", "model": "MR46", "mac": "AA:BB:CC:DD:EE:FF",
         "networkId": "N1", "organizationId": "O1", "tags": ["a", "a", "b"],
         "geo": {"lat": "40.4", "lng": "-3.7", "address": "Madrid"},
         "claimedAt": "2023-01-01T00:00:00Z"},
        {"serial": "Q2AB", "name": "AP-1 dup", "model": "mr46",
         "mac": "11:22:33:44:55:66", "networkId": "N1",
         "organizationId": "O1", "tags": ["x"], "firmware": "29.1"},  # richer dupe
        {"serial": "", "name": "garbage"},                                          # dropped
        {"serial": "Q3", "model": "MX84", "mac": "not-a-mac", "networkId": None},
    ]
    statuses = {"Q2AB": {"status": "OFFLINE", "lastUsedAt": "2024-05-05T10:00:00Z"}}
    df = clean_devices(raw, statuses)
    assert len(df) == 2                                   # empty serial dropped, dup merged
    ap = df[df["serial"] == "Q2AB"].iloc[0]
    assert ap["name"] == "AP-1"                            # richer row wins merge
    assert ap["mac"] == "aa:bb:cc:dd:ee:ff"               # normalized
    assert ap["tags"] == ["a", "b"]                       # deduped
    assert ap["status"] == "offline"                      # from statuses, lowercased
    assert isinstance(ap["last_used_at"], pd.Timestamp) and ap["last_used_at"].tz == timezone.utc
    assert ap["lat"] == pytest.approx(40.4)               # string → float
    mx = df[df["serial"] == "Q3"].iloc[0]
    assert mx["mac"] is None                              # invalid MAC scrubbed


def test_clean_clients_filters_bad_rows():
    raw = [
        {"mac": "11:22:33:44:55:66", "firstSeen": "2024-06-01T00:00:00Z",
         "lastSeen": "2024-06-01T02:00:00Z", "manufacturer": "apple",
         "ip": "10.0.0.5", "type": "802.11ax", "usageUp": "100", "usageDown": 200,
         "vlan": "7", "switch": {"name": "SW1"}},
        {"mac": "bogus", "firstSeen": "2024-06-01T00:00:00Z", "lastSeen": "x"},   # dropped
        {"mac": "11:22:33:44:55:66", "firstSeen": "2024-06-02T00:00:00Z",
         "lastSeen": "2024-06-01T00:00:00Z"},                                     # last<first → dropped
    ]
    df = clean_clients(raw, "N1")
    assert len(df) == 1
    r = df.iloc[0]
    assert r["vendor"] == "Apple"
    assert r["wireless_type"] == "802.11ax (Wi-Fi 6)"
    assert r["vlan"] == 7 and r["usage_up_kb"] == 100.0
    assert r["switch_name"] == "SW1"


def test_clean_networks():
    df = clean_networks([{"id": "N1", "organizationId": "O1", "name": "HQ",
                          "productTypes": ["ap", "ap", "mx"], "timeZone": "UTC"},
                         {"id": "N1", "organizationId": "O1", "name": "HQ2"}])
    assert len(df) == 1 and df.iloc[0]["product_types"] == ["ap", "mx"]


def test_clean_device_client_counts():
    raw = [{"serial": "q1", "counts": [["2024-06-01T00:00:00Z", "5"],
                                       ["2024-06-01T06:00:00Z", -3],
                                       ["garbage"], [1]]},
           {"serial": "", "counts": []}]
    df = clean_device_client_counts(raw)
    assert list(df["client_count"]) == [5, 0]             # negative clamped, bad points dropped


def test_clean_usage_aggregates_daily():
    raw = [{"deviceType": "AP",
            "usagePerDeviceType": {
                "2024-06-01T00:00:00Z": {"sent": 100, "recv": 900},
                "2024-06-01T12:00:00Z": {"sent": 50, "recv": 50}}}]
    df = clean_usage_by_device_type(raw, "N1")
    assert len(df) == 1                                   # same day merged
    assert int(df.iloc[0]["total_bytes"]) == 1100
    assert df.iloc[0]["device_type"] == "ap"


def test_clean_alerts_levels():
    raw = [{"ts": "2024-06-01T00:00:00Z", "type": "Appliance power supply uplink down",
            "text": "down!", "data": {"sn": "Q1"}},
           {"ts": "garbage", "type": "X"}]                # dropped (no ts)
    df = clean_alerts(raw, "N1")
    assert len(df) == 1 and df.iloc[0]["level"] == "critical"
