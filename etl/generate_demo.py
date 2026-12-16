"""Generate realistic *sample* Meraki API payloads into ./data/*.json.

Useful for developing the ETL + dashboard without hitting the live
dashboard API. Shapes mirror the documented responses of:

    GET /organizations, /{org}/networks, /{org}/devices,
    /{org}/deviceClientsCounts, /{org}/networks/{n}/clients,
    /{org}/networks/{n}/clients/usageByDeviceType, /{org}/networks/{n}/alerts

Usage:  python -m etl.generate_demo
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ORG_ID = "579816"
VENDORS = ["Apple", "Samsung Electronics", "Google", "Microsoft", "Dell",
           "Cisco-Linksys", "OnePlus", "Xiaomi Communications"]
MODELS_AP = ["MR46", "MR44", "MV2", "MR36", "CW9164", "GR62"]
MODELS_MX = ["MX67C", "MX84", "MX68CW"]
MODELS_MS = ["MS220-8P", "MS120-8", "C9300-24U"]
TYPES = ["802.11a", "802.11ac", "802.11ax", "802.11n", "bt"]
NETWORKS = [
    ("N-1001", "HQ-Main", "Europe/Madrid", ["ap", "switch", "camera"], 40.4168, -3.7038),
    ("N-1002", "Store-Barcelona", "Europe/Madrid", ["ap", "mx"], 41.3874, 2.1686),
    ("N-1003", "Warehouse-Sevilla", "Europe/Madrid", ["ap", "switch"], 37.3891, -5.9845),
    ("N-1004", "Office-Valencia", "Europe/Madrid", ["ap", "mx", "sensor"], 39.4699, -0.3763),
]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mac(rng: random.Random) -> str:
    return ":".join(f"{rng.randrange(256):02x}" for _ in range(6))


def main(out_dir: str = "data", days: int = 14, seed: int = 42) -> None:
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    organizations = [{"id": ORG_ID, "name": "Acme Retail Group"}]

    networks, devices, clients, usage, alerts, counts = [], [], [], [], [], []
    serial_n = 2000000
    for nid, name, tz, prods, lat, lng in NETWORKS:
        networks.append({"id": nid, "organizationId": ORG_ID, "name": name,
                         "timeZone": tz, "productTypes": prods,
                         "tags": ["demo"], "enabledVlans": rng.choice([True, False])})
        n_dev = rng.randint(4, 9)
        for _ in range(n_dev):
            serial_n += rng.randint(1, 999)
            serial = f"Q{serial_n:07d}"
            model = rng.choice(MODELS_AP + MODELS_MX + MODELS_MS)
            online = rng.random() > 0.15
            devices.append({
                "serial": serial, "name": f"{name[:3].upper()}-{model}",
                "model": model, "mac": _mac(rng), "networkId": nid,
                "organizationId": ORG_ID, "tags": [], "firmware": "30.7",
                "claimedAt": _iso(now - timedelta(days=rng.randint(100, 900))),
                "geo": {"lat": lat + rng.uniform(-.02, .02),
                        "lng": lng + rng.uniform(-.02, .02),
                        "address": f"{name} street 1"},
            })
            # deviceClientsCounts: hourly points over `days`
            pts = []
            base = now - timedelta(days=days)
            for h in range(days * 24 // 6):
                ts = base + timedelta(hours=h * 6)
                busy = 12 if 8 <= ts.hour <= 20 else 2
                pts.append([_iso(ts), max(0, int(rng.gauss(busy, busy / 3)))])
            counts.append({"serial": serial, "counts": pts})
            if not online and rng.random() < 0.5:
                alerts.append({"ts": _iso(now - timedelta(hours=rng.randint(1, 72))),
                               "type": "Appliance power supply uplink down",
                               "text": f"{model} unreachable on {name}",
                               "data": {"sn": serial}})
        # clients
        for _ in range(rng.randint(40, 120)):
            first = now - timedelta(days=rng.randint(1, days), hours=rng.randint(0, 23))
            last = first + timedelta(minutes=rng.randint(5, 60 * 20))
            if last > now:
                last = now - timedelta(minutes=rng.randint(1, 60))
            clients.append({
                "networkId": nid, "mac": _mac(rng),
                "description": rng.choice(["", "iPhone de Juan", "POS-terminal",
                                           "Laptop-María", "SmartTV"]),
                "manufacturer": rng.choice(VENDORS),
                "ip": f"10.{rng.randint(0,9)}.{rng.randint(0,255)}.{rng.randint(2,254)}",
                "type": rng.choice(TYPES), "firstSeen": _iso(first),
                "lastSeen": _iso(last), "status": rng.choice(["online", "offline"]),
                "vlan": rng.randint(1, 20), "usageUp": rng.randint(10, 90000),
                "usageDown": rng.randint(50, 900000),
                "switch": {"name": f"SW-{rng.randint(1,4)}"} if "switch" in prods else {},
            })
        # usageByDeviceType — daily buckets per device type
        per_type = {}
        for dtype in ("ap", "mx"):
            buckets = {}
            for d in range(days):
                day = (now - timedelta(days=d)).date().isoformat()
                sent = rng.randint(5, 80) * 10**7
                recv = rng.randint(20, 400) * 10**7
                buckets[day] = {"sent": sent, "recv": recv}
            per_type[dtype] = {"deviceType": dtype, "usagePerDeviceType": buckets}
        usage.extend(per_type.values())

    (out / "organizations.json").write_text(json.dumps(organizations, indent=1))
    (out / "networks.json").write_text(json.dumps(networks, indent=1))
    (out / "devices.json").write_text(json.dumps(devices, indent=1))
    (out / "device_clients_counts.json").write_text(json.dumps(counts, indent=1))
    (out / "clients.json").write_text(json.dumps(clients, indent=1))
    (out / "usage_by_device_type.json").write_text(json.dumps(usage, indent=1))
    (out / "alerts.json").write_text(json.dumps(alerts, indent=1))
    print(f"Wrote demo payloads to {out}/ : "
          f"{len(devices)} devices, {len(clients)} clients, {len(alerts)} alerts")


if __name__ == "__main__":
    main()
