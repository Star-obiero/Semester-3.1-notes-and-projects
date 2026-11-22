"""Small HTTP helper: timeouts, retries, explicit User-Agent, clear errors. No paywall/access-control bypassing."""
from __future__ import annotations

import time
from typing import Optional

import requests


class DataSourceError(RuntimeError):
    """Raised when a source cannot be reached or returns unusable data."""


def http_get(url: str, *, params: Optional[dict] = None, headers: Optional[dict] = None,
             timeout: int = 20, retries: int = 2) -> requests.Response:
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (401, 403, 404):  # do not hammer sources that refuse us
                raise DataSourceError(f"HTTP {r.status_code} from {url.split('?')[0]}")
            last = DataSourceError(f"HTTP {r.status_code} from {url.split('?')[0]}")
        except DataSourceError:
            raise
        except requests.RequestException as e:
            last = DataSourceError(f"{type(e).__name__}: {str(e)[:160]}")
        time.sleep(min(2 ** attempt, 4))
    raise last or DataSourceError("unknown HTTP failure")
