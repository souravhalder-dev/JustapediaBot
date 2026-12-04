"""Base connector types, TTL caching, and rate-limited HTTP transport."""
import time
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field
from curl_cffi import requests


class PlayerCandidate(BaseModel):
    source_slug: str
    external_id: str
    full_name: str
    sport_slug: str
    birth_date: Optional[str] = None
    nationality: Optional[str] = None
    team_name: Optional[str] = None
    source_url: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class NormalizedStatsRecord(BaseModel):
    scope: str = "career"  # career | season | competition
    season_label: str = "career"
    competition_name: str = "all"
    team_name: str = ""
    stats: Dict[str, Any] = Field(default_factory=dict)
    source_provider: str
    source_url: str
    retrieved_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CachedHttpClient:
    """Thread-safe rate-limited HTTP client with TTL response cache and Chrome TLS impersonation."""

    def __init__(self, min_interval_sec: float = 0.5, ttl_seconds: int = 900):
        self._lock = threading.Lock()
        self._last_ts = 0.0
        self._min_interval = min_interval_sec
        self._ttl = ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._session = requests.Session(impersonate="chrome124")

    def get_json(self, url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Any:
        cache_key = f"{url}|{sorted((params or {}).items())}"
        now = time.monotonic()
        with self._lock:
            if cache_key in self._cache:
                ts, cached = self._cache[cache_key]
                if now - ts < self._ttl:
                    return cached

            elapsed = now - self._last_ts
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_ts = time.monotonic()

        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                resp = self._session.get(url, params=params, headers=headers or {}, timeout=20)
                if resp.status_code in (429, 502, 503, 504):
                    time.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
                data = resp.json()
                with self._lock:
                    self._cache[cache_key] = (time.monotonic(), data)
                return data
            except Exception as exc:
                last_err = exc
                time.sleep(1.0 * (attempt + 1))
        raise RuntimeError(f"HTTP GET failed for {url}: {last_err}")


class BaseSportsConnector:
    source_slug: str = "base"
    source_name: str = "Base"
    supported_sports: List[str] = []

    def __init__(self, http: Optional[CachedHttpClient] = None):
        self.http = http or CachedHttpClient()

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        raise NotImplementedError

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        raise NotImplementedError
