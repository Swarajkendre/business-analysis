"""ETL pipeline orchestrator: Meraki API → Pandas clean → Psycopg COPY.

Usage:
    python -m etl.pipeline                     # full sync (env config)
    python -m etl.pipeline --generate-demo     # write realistic sample JSON to ./data
    python -m etl.pipeline --history-days 14
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from etl.clean import (clean_alerts, clean_clients, clean_device_client_counts,
                       clean_devices, clean_networks, clean_organizations,
                       clean_usage_by_device_type)
from etl.config import settings

log = logging.getLogger("etl.pipeline")


def extract(client) -> dict[str, pd.DataFrame]:
    """Pull everything from the Meraki dashboard API."""
    log.info("Fetching organizations…")
    orgs = clean_organizations(client.organizations())

    log.info("Fetching networks & devices…")
    nets = clean_networks(list(client.networks()))
    statuses = client.device_statuses()
    devs = clean_devices(list(client.devices()), statuses)

    frames = {
        "organizations": orgs,
        "networks": nets,
        "devices": devs,
        "clients": pd.DataFrame(),
        "usage_samples": pd.DataFrame(),
        "alerts": pd.DataFrame(),
    }

    log.info("Fetching device client counts…")
    frames["device_client_counts"] = clean_device_client_counts(
        list(client.device_client_counts(t=24 * 3600)))

    for _, net in nets.iterrows():
        nid = net["network_id"]
        log.info("Fetching clients / usage / alerts for network %s…", nid)
        try:
            cl = clean_clients(list(client.network_clients(nid, t=24 * 3600)), nid)
            us = clean_usage_by_device_type(
                list(client.clients_usage_by_device_type(nid, t=7 * 86400)), nid)
            al = clean_alerts(list(client.alerts(nid, t=7 * 86400)), nid)
        except Exception as exc:                       # noqa: BLE001
            log.exception("network %s failed: %s", nid, exc)
            continue
        frames["clients"] = pd.concat([frames["clients"], cl])
        frames["usage_samples"] = pd.concat([frames["usage_samples"], us])
        frames["alerts"] = pd.concat([frames["alerts"], al])

    return {k: v.reset_index(drop=True) for k, v in frames.items()}


def run(history_days: int = 14) -> dict[str, int]:
    from etl.loader import Loader                    # heavy import only when needed

    client_kwargs = dict(api_key=settings.meraki_api_key,
                         org_id=settings.meraki_org_id,
                         base_url=settings.meraki_base_url,
                         timeout=settings.request_timeout,
                         rate_limit_per_min=settings.rate_limit_per_min)
    if not client_kwargs["org_id"]:
        raise SystemExit("MERAKI_ORG_ID is required (the numeric organization id)")

    from etl.meraki_api import MerakiClient
    client = MerakiClient(**client_kwargs)
    frames = extract(client)
    loader = Loader(settings.dsn)
    counts = loader.load_all(frames)
    log.info("Load complete: %s", counts)
    return counts


# ----------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Meraki → PostgreSQL ETL")
    ap.add_argument("--history-days", type=int, default=14)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    try:
        run(history_days=args.history_days)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:                                  # noqa: BLE001
        log.exception("ETL failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
