"""Official NHL API connector for Ice Hockey."""
from typing import List
from sports_bot.connectors.base import BaseSportsConnector, PlayerCandidate, NormalizedStatsRecord


class NHLConnector(BaseSportsConnector):
    source_slug = "nhl_api"
    source_name = "NHL Official API"
    supported_sports = ["ice-hockey"]

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        if sport_slug != "ice-hockey":
            return []
        data = self.http.get_json(
            "https://search.d3.nhle.com/api/v1/search/player",
            params={"culture": "en-us", "limit": 8, "q": name},
        )
        results: List[PlayerCandidate] = []
        for p in (data if isinstance(data, list) else []):
            pid = str(p.get("playerId", ""))
            if not pid:
                continue
            results.append(
                PlayerCandidate(
                    source_slug=self.source_slug,
                    external_id=pid,
                    full_name=p.get("name", name),
                    sport_slug="ice-hockey",
                    team_name=p.get("teamAbbrev"),
                    source_url=f"https://www.nhl.com/player/{pid}",
                    metadata={"positionCode": p.get("positionCode")},
                )
            )
        return results

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        data = self.http.get_json(f"https://api-web.nhle.com/v1/player/{external_id}/landing")
        source_url = f"https://www.nhl.com/player/{external_id}"
        career = (data.get("careerTotals") or {}).get("regularSeason") or {}
        if not career:
            return []

        stats = {
            "games_played": career.get("gamesPlayed"),
            "goals": career.get("goals"),
            "assists": career.get("assists"),
            "points": career.get("points"),
            "plus_minus": career.get("plusMinus"),
            "penalty_minutes": career.get("pim"),
        }
        cleaned = {k: v for k, v in stats.items() if v is not None}
        if not cleaned:
            return []

        return [
            NormalizedStatsRecord(
                scope="career",
                season_label="career",
                competition_name="NHL Regular Season",
                team_name=(data.get("currentTeamAbbrev") or ""),
                stats=cleaned,
                source_provider=self.source_name,
                source_url=source_url,
            )
        ]
