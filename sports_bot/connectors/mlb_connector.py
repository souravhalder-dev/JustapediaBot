"""Official MLB Stats API connector for Baseball."""
from typing import List
from sports_bot.connectors.base import BaseSportsConnector, PlayerCandidate, NormalizedStatsRecord


class MLBStatsConnector(BaseSportsConnector):
    source_slug = "mlb_stats"
    source_name = "MLB Official Stats API"
    supported_sports = ["baseball"]

    BASE = "https://statsapi.mlb.com/api/v1"

    def search_player(self, name: str, sport_slug: str) -> List[PlayerCandidate]:
        if sport_slug != "baseball":
            return []
        data = self.http.get_json(f"{self.BASE}/people/search", params={"names": name})
        results: List[PlayerCandidate] = []
        for p in data.get("people", [])[:8]:
            pid = str(p.get("id", ""))
            if not pid:
                continue
            results.append(
                PlayerCandidate(
                    source_slug=self.source_slug,
                    external_id=pid,
                    full_name=p.get("fullName", name),
                    sport_slug="baseball",
                    birth_date=p.get("birthDate"),
                    nationality=p.get("birthCountry"),
                    team_name=(p.get("currentTeam") or {}).get("name"),
                    source_url=f"https://www.mlb.com/player/{pid}",
                    metadata={"primaryPosition": (p.get("primaryPosition") or {}).get("abbreviation")},
                )
            )
        return results

    def fetch_player_stats(self, external_id: str, sport_slug: str) -> List[NormalizedStatsRecord]:
        data = self.http.get_json(
            f"{self.BASE}/people/{external_id}",
            params={"hydrate": "stats(group=[hitting,pitching],type=[career,yearByYear])"},
        )
        people = data.get("people", [])
        if not people:
            return []
        person = people[0]
        records: List[NormalizedStatsRecord] = []
        source_url = f"https://www.mlb.com/player/{external_id}"

        career_hitting: dict = {}
        career_pitching: dict = {}

        for stat_block in person.get("stats", []):
            group_name = (stat_block.get("group") or {}).get("displayName", "").lower()
            stat_type = (stat_block.get("type") or {}).get("displayName", "").lower()
            splits = stat_block.get("splits", [])

            if stat_type == "career" and splits:
                s = splits[0].get("stat", {})
                if group_name == "hitting":
                    career_hitting = {
                        "games": s.get("gamesPlayed"),
                        "hits": s.get("hits"),
                        "home_runs": s.get("homeRuns"),
                        "rbis": s.get("rbi"),
                        "batting_average": s.get("avg"),
                    }
                elif group_name == "pitching":
                    career_pitching = {
                        "wins": s.get("wins"),
                        "losses": s.get("losses"),
                        "era": s.get("era"),
                        "strikeouts": s.get("strikeOuts"),
                    }

        combined_career = {k: v for k, v in {**career_hitting, **career_pitching}.items() if v is not None}
        if combined_career:
            records.append(
                NormalizedStatsRecord(
                    scope="career",
                    season_label="career",
                    competition_name="MLB",
                    team_name=(person.get("currentTeam") or {}).get("name", ""),
                    stats=combined_career,
                    source_provider=self.source_name,
                    source_url=source_url,
                )
            )
        return records
