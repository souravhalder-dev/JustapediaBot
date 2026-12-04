"""ESPN Public Sports API connector supporting Football, Basketball, NFL, Baseball, Tennis, Hockey, Rugby."""
from typing import Any, Dict, List
from sports_bot.connectors.base import BaseSportsConnector, PlayerCandidate, NormalizedStatsRecord

ESPN_SPORT_MAP = {
    "football": "soccer",
    "basketball": "basketball",
    "american-football": "football",
    "baseball": "baseball",
    "tennis": "tennis",
    "ice-hockey": "hockey",
    "rugby": "rugby",
}


class ESPNConnector(BaseSportsConnector):
    source_slug = "espn"
    source_name = "ESPN Public Sports API"
    supported_sports = list(ESPN_SPORT_MAP.keys())

    SEARCH_URL = "https://site.api.espn.com/apis/common/v3/search"

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        espn_sport = ESPN_SPORT_MAP.get(sport_slug)
        if not espn_sport:
            return []

        data = self.http.get_json(
            self.SEARCH_URL,
            params={"query": name, "limit": 8, "type": "player"},
        )
        results: List[PlayerCandidate] = []
        for item in data.get("items", []):
            if item.get("sport") and item.get("sport") != espn_sport:
                continue
            eid = str(item.get("id", ""))
            if not eid:
                continue
            league = item.get("league") or ""
            composite_id = f"{espn_sport}:{league}:{eid}" if league else f"{espn_sport}::{eid}"
            links = item.get("links") or []
            web_url = next((l.get("href") for l in links if isinstance(l, dict) and l.get("href")), None)
            team_name = None
            if item.get("teamRelationships"):
                team_name = (item["teamRelationships"][0].get("core") or {}).get("displayName")
            results.append(
                PlayerCandidate(
                    source_slug=self.source_slug,
                    external_id=composite_id,
                    full_name=item.get("displayName", name),
                    sport_slug=sport_slug,
                    team_name=team_name,
                    source_url=web_url or f"https://www.espn.com/{espn_sport}/player/_/id/{eid}",
                    metadata={"league": league, "espn_id": eid, "espn_sport": espn_sport},
                )
            )
        return results

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        parts = external_id.split(":")
        if len(parts) == 3:
            espn_sport, league, eid = parts
        else:
            espn_sport = ESPN_SPORT_MAP.get(sport_slug, "soccer")
            league = ""
            eid = external_id

        if not league:
            league = {
                "basketball": "nba",
                "football": "nfl",
                "baseball": "mlb",
                "hockey": "nhl",
                "tennis": "atp",
                "soccer": "eng.1",
            }.get(espn_sport, "all")

        url = f"https://site.web.api.espn.com/apis/common/v3/sports/{espn_sport}/{league}/athletes/{eid}/overview"
        try:
            data = self.http.get_json(url)
        except Exception:
            return []

        stats_block = data.get("statistics") or {}
        names = stats_block.get("names") or []
        splits = stats_block.get("splits") or []
        if not names or not splits:
            return []

        records: List[NormalizedStatsRecord] = []
        source_url = f"https://www.espn.com/{espn_sport}/player/_/id/{eid}"

        for split in splits:
            display = split.get("displayName") or ""
            vals = split.get("stats") or []
            if not vals or len(vals) != len(names):
                continue
            mapped: Dict[str, Any] = dict(zip(names, vals))
            is_career = "career" in display.lower()
            scope = "career" if is_career else "season"
            records.append(
                NormalizedStatsRecord(
                    scope=scope,
                    season_label="career" if is_career else display[:64],
                    competition_name=league.upper(),
                    stats=mapped,
                    source_provider=self.source_name,
                    source_url=source_url,
                )
            )
        return records
