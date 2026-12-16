"""Client for the data.gov.in Open Data API (resource endpoint).

Docs: https://developer.data.gov.in/  -> GET /resource/{resource-id}
Auth: `api-key` query parameter. Pagination via limit/offset.
Filters via rt_{field_name}=... ; field projection via fields=f1,f2.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Iterator, List, Optional

import requests

from .config import Settings, get_settings

log = logging.getLogger("etl.datagov")

RETRY_STATUS = {429, 500, 502, 503, 504}


class DataGovError(RuntimeError):
    pass


class DataGovClient:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.s = settings or get_settings()
        if not self.s.api_key:
            raise DataGovError("DATA_GOV_API_KEY is not set (see .env.example)")
        self.session = requests.Session()

    # ------------------------------------------------------------------ #
    def _get(self, params: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.s.base_url}/{self.s.resource_id}"
        base = {"api-key": self.s.api_key, "format": "json"}
        last_err: Optional[Exception] = None
        for attempt in range(5):
            try:
                resp = self.session.get(url, params={**base, **params},
                                        timeout=self.s.timeout)
                if resp.status_code in RETRY_STATUS:
                    wait = min(2 ** attempt * 2, 60)
                    log.warning("HTTP %s from data.gov.in, retrying in %ss",
                                resp.status_code, wait)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("status") == "error":
                    raise DataGovError(f"API error: {payload.get('message')}")
                return payload
            except (requests.RequestException, ValueError) as exc:
                last_err = exc
                time.sleep(min(2 ** attempt * 2, 60))
        raise DataGovError(f"Failed after retries: {last_err}")

    # ------------------------------------------------------------------ #
    def total(self) -> int:
        meta = self._get({"limit": 0})
        return int(meta.get("total", 0))

    def fields(self) -> List[Dict[str, Any]]:
        return self._get({"limit": 0}).get("field", [])

    def iter_records(self, filters: Optional[Dict[str, str]] = None,
                     max_records: Optional[int] = None) -> Iterator[Dict[str, Any]]:
        """Yield raw records, paging with limit/offset until exhausted."""
        page = self.s.page_size
        cap = max_records if max_records is not None else self.s.max_records
        offset, yielded = 0, 0
        rt = {f"rt_{k}": v for k, v in (filters or {}).items()}
        while True:
            payload = self._get({**rt, "limit": page, "offset": offset})
            records = payload.get("records", [])
            if not records:
                break
            for r in records:
                yield r
                yielded += 1
                if cap and yielded >= cap:
                    return
            offset += len(records)
            total = int(payload.get("total", 0) or 0)
            log.info("fetched %s/%s records", offset, total)
            if total and offset >= total:
                break
