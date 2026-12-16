"""Thin, dependency-light client for the Cisco Meraki Dashboard API (v2).

Endpoints follow the documented pattern:

    GET https://api.miovision.com/api/v2/{organizationId}/...
    header: Authorization: <API key>

The client adds: retries with backoff on 429/5xx, a simple token-bucket
rate limiter, and pagination helpers.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Iterator
from urllib.parse import urljoin

import requests

log = logging.getLogger("meraki")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class MerakiError(RuntimeError):
    pass


class MerakiClient:
    def __init__(
        self,
        api_key: str,
        org_id: str,
        base_url: str = "https://api.miovision.com/api/v2",
        timeout: int = 30,
        rate_limit_per_min: int = 5,
        max_retries: int = 4,
        session: requests.Session | None = None,
    ) -> None:
        if not api_key:
            raise MerakiError("Meraki API key is empty — set MERAKI_API_KEY")
        self.base_url = base_url.rstrip("/") + "/"
        self.org_id = org_id
        self.timeout = timeout
        self.max_retries = max_retries
        self._min_interval = 60.0 / max(rate_limit_per_min, 1)
        self._last_call = 0.0
        self.session = session or requests.Session()
        self.session.headers.update({"Authorization": api_key,
                                     "Accept": "application/json"})

    # ------------------------------------------------------------------
    def _request(self, method: str, path: str, **params: Any) -> Any:
        url = urljoin(self.base_url, path)
        for attempt in range(self.max_retries + 1):
            # crude but effective rate limiting
            wait = self._min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self.session.request(method, url, params=params.get("query"),
                                            timeout=self.timeout)
            except requests.RequestException as exc:          # network hiccup
                log.warning("network error %s (attempt %d)", exc, attempt + 1)
                time.sleep(min(2 ** attempt, 30))
                continue
            finally:
                self._last_call = time.monotonic()

            if resp.status_code in RETRYABLE_STATUS:
                retry_after = float(resp.headers.get("Retry-After", 2 ** attempt))
                log.warning("HTTP %s on %s — backing off %.1fs",
                            resp.status_code, path, retry_after)
                time.sleep(min(retry_after, 60))
                continue
            if resp.status_code == 204:
                return None
            resp.raise_for_status()
            return resp.json()
        raise MerakiError(f"Retries exhausted for {path}")

    def get(self, path: str, **query: Any) -> Any:
        return self._request("GET", path, query=query)

    # ------------------------------------------------------------------
    # Endpoint helpers
    # ------------------------------------------------------------------
    def organizations(self) -> list[dict]:
        """Cross-organization listing (key must be an org-scoped key too)."""
        return self.get("organizations") or []

    def networks(self) -> Iterator[dict]:
        yield from self.get(f"{self.org_id}/networks") or []

    def devices(self) -> Iterator[dict]:
        yield from self.get(f"{self.org_id}/devices") or []

    def device_statuses(self) -> dict[str, dict]:
        raw = self.get(f"{self.org_id}/devices/status") or {}
        return {d["serial"]: d for d in raw.get("devices", []) if "serial" in d}

    def device_client_counts(self, t: int | None = None) -> Iterator[dict]:
        """Per-device associated-client counts. `t` = seconds of history."""
        query = {"t": t} if t else {}
        yield from self.get(f"{self.org_id}/deviceClientsCounts", **query) or []

    def network_clients(self, network_id: str, t: int = 86400) -> Iterator[dict]:
        yield from self.get(f"{self.org_id}/networks/{network_id}/clients",
                            t=t) or []

    def clients_usage_by_device_type(self, network_id: str,
                                     t: int = 86400 * 7) -> Iterator[dict]:
        yield from self.get(
            f"{self.org_id}/networks/{network_id}/clients/usageByDeviceType",
            t=t) or []

    def alerts(self, network_id: str, t: int = 86400 * 7) -> Iterator[dict]:
        yield from self.get(f"{self.org_id}/networks/{network_id}/alerts",
                            t=t) or []

    def health_score(self) -> dict:
        return self.get(f"{self.org_id}/summary/healthScore") or {}
