"""Optional API-keyed connectors (API-Football, CricAPI, TheSportsDB) & unified stats collector."""
from typing import Dict, List, Optional
from sports_bot.config import get_settings
from sports_bot.connectors.base import (
    BaseSportsConnector,
    CachedHttpClient,
    NormalizedStatsRecord,
    PlayerCandidate,
)
from sports_bot.connectors.espn_connector import ESPNConnector
from sports_bot.connectors.mlb_connector import MLBStatsConnector
from sports_bot.connectors.nhl_connector import NHLConnector
from sports_bot.connectors.wikidata_connector import WikidataConnector


class APIFootballConnector(BaseSportsConnector):
    source_slug = "api_football"
    source_name = "API-Football (v3)"
    supported_sports = ["football"]
    BASE = "https://v3.football.api-sports.io"

    def __init__(self, http: Optional[CachedHttpClient] = None):
        super().__init__(http)
        self.api_key = get_settings().api_football_key

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        if not self.api_key or sport_slug != "football":
            return []
        data = self.http.get_json(
            f"{self.BASE}/players/profiles",
            params={"search": name},
            headers={"x-apisports-key": self.api_key},
        )
        results: List[PlayerCandidate] = []
        for item in data.get("response", [])[:6]:
            p = item.get("player") or {}
            pid = str(p.get("id", ""))
            if not pid:
                continue
            results.append(
                PlayerCandidate(
                    source_slug=self.source_slug,
                    external_id=pid,
                    full_name=p.get("name", name),
                    sport_slug="football",
                    birth_date=(p.get("birth") or {}).get("date"),
                    nationality=p.get("nationality"),
                    source_url=f"https://www.api-football.com/player/{pid}",
                )
            )
        return results

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        if not self.api_key:
            return []
        data = self.http.get_json(
            f"{self.BASE}/players",
            params={"id": external_id},
            headers={"x-apisports-key": self.api_key},
        )
        records: List[NormalizedStatsRecord] = []
        for item in data.get("response", []):
            for st in item.get("statistics", []):
                games = st.get("games") or {}
                goals = st.get("goals") or {}
                cards = st.get("cards") or {}
                league = st.get("league") or {}
                team = st.get("team") or {}
                stats = {
                    "appearances": games.get("appearences"),
                    "goals": goals.get("total"),
                    "assists": goals.get("assists"),
                    "yellow_cards": cards.get("yellow"),
                    "red_cards": cards.get("red"),
                }
                cleaned = {k: v for k, v in stats.items() if v is not None}
                if cleaned:
                    season = str(league.get("season") or "season")
                    records.append(
                        NormalizedStatsRecord(
                            scope="competition",
                            season_label=season,
                            competition_name=league.get("name") or "League",
                            team_name=team.get("name") or "",
                            stats=cleaned,
                            source_provider=self.source_name,
                            source_url=f"https://www.api-football.com/player/{external_id}",
                        )
                    )
        return records


class CricAPIConnector(BaseSportsConnector):
    source_slug = "cricapi"
    source_name = "CricAPI / CricketData"
    supported_sports = ["cricket"]
    BASE = "https://api.cricapi.com/v1"

    def __init__(self, http: Optional[CachedHttpClient] = None):
        super().__init__(http)
        self.api_key = get_settings().cricapi_key

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        if not self.api_key or sport_slug != "cricket":
            return []
        data = self.http.get_json(
            f"{self.BASE}/players",
            params={"apikey": self.api_key, "search": name},
        )
        results: List[PlayerCandidate] = []
        for p in data.get("data", [])[:6]:
            pid = str(p.get("id", ""))
            if not pid:
                continue
            results.append(
                PlayerCandidate(
                    source_slug=self.source_slug,
                    external_id=pid,
                    full_name=p.get("name", name),
                    sport_slug="cricket",
                    nationality=p.get("country"),
                    source_url=f"https://www.cricapi.com/player/{pid}",
                )
            )
        return results

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        if not self.api_key:
            return []
        data = self.http.get_json(
            f"{self.BASE}/players_info",
            params={"apikey": self.api_key, "id": external_id},
        )
        p = data.get("data") or {}
        stats_list = p.get("stats") or []
        by_format: Dict[str, Dict[str, str]] = {}
        for row in stats_list:
            fmt = (row.get("matchtype") or "unknown").lower()
            stat_name = (row.get("stat") or "").strip().lower()
            val = row.get("value")
            if val is not None:
                by_format.setdefault(fmt, {})[stat_name] = val

        records: List[NormalizedStatsRecord] = []
        for fmt, st in by_format.items():
            records.append(
                NormalizedStatsRecord(
                    scope="competition",
                    season_label="career",
                    competition_name=fmt.upper(),
                    stats=st,
                    source_provider=self.source_name,
                    source_url=f"https://www.cricapi.com/player/{external_id}",
                )
            )
        return records


class ConnectorRegistry:
    """Central extensible registry of all sports data connectors."""

    def __init__(self):
        self.http = CachedHttpClient(min_interval_sec=0.45, ttl_seconds=900)
        self.wikidata = WikidataConnector(self.http)
        self.mlb = MLBStatsConnector(self.http)
        self.nhl = NHLConnector(self.http)
        self.espn = ESPNConnector(self.http)
        self.api_football = APIFootballConnector(self.http)
        self.cricapi = CricAPIConnector(self.http)

    def get_connectors_for_sport(self, sport_slug: str) -> List[BaseSportsConnector]:
        connectors: List[BaseSportsConnector] = []
        if sport_slug == "baseball":
            connectors.extend([self.mlb, self.espn])
        elif sport_slug == "ice-hockey":
            connectors.extend([self.nhl, self.espn])
        elif sport_slug == "football":
            if self.api_football.is_configured():
                connectors.append(self.api_football)
            connectors.append(self.espn)
        elif sport_slug == "cricket":
            if self.cricapi.is_configured():
                connectors.append(self.cricapi)
        else:
            if sport_slug in self.espn.supported_sports:
                connectors.append(self.espn)
        return connectors

    def get_connector_by_slug(self, slug: str) -> Optional[BaseSportsConnector]:
        return {
            "mlb_stats": self.mlb,
            "nhl_api": self.nhl,
            "espn": self.espn,
            "api_football": self.api_football,
            "cricapi": self.cricapi,
        }.get(slug)
