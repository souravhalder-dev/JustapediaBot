"""Wikidata API connector for QID resolution, DOB, nationality, and cross-provider external IDs."""
from typing import Any, Dict, List, Optional
from sports_bot.connectors.base import CachedHttpClient

WIKIDATA_API = "https://www.wikidata.org/w/api.php"

# Wikidata external ID properties relevant to sports
WIKIDATA_EXT_PROPS = {
    "P3681": "espn",          # ESPN athlete ID (various)
    "P3683": "espn_nba",      # ESPN NBA player ID
    "P3541": "mlb_stats",     # MLB.com player ID
    "P3522": "nhl_api",       # NHL.com player ID
    "P2446": "transfermarkt", # Transfermarkt player ID
    "P2698": "cricinfo",      # ESPNcricinfo player ID
    "P536": "atp",            # ATP player ID
    "P597": "wta",            # WTA player ID
}


class WikidataConnector:
    def __init__(self, http: Optional[CachedHttpClient] = None):
        self.http = http or CachedHttpClient(min_interval_sec=0.35, ttl_seconds=3600)

    def search_entity(self, name: str, limit: int = 5) -> List[Dict[str, Any]]:
        data = self.http.get_json(
            WIKIDATA_API,
            params={
                "action": "wbsearchentities",
                "search": name,
                "language": "en",
                "format": "json",
                "limit": limit,
            },
        )
        return data.get("search", [])

    def get_entity_details(self, qid: str) -> Dict[str, Any]:
        data = self.http.get_json(
            WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": qid,
                "props": "claims|labels|descriptions",
                "languages": "en",
                "format": "json",
            },
        )
        entity = data.get("entities", {}).get(qid, {})
        claims = entity.get("claims", {})

        # Birth date P569
        birth_date: Optional[str] = None
        if "P569" in claims:
            try:
                t = claims["P569"][0]["mainsnak"]["datavalue"]["value"]["time"]
                birth_date = t.lstrip("+").split("T")[0]
            except Exception:
                pass

        external_ids: Dict[str, str] = {}
        for prop, slug in WIKIDATA_EXT_PROPS.items():
            if prop in claims:
                try:
                    val = claims[prop][0]["mainsnak"]["datavalue"]["value"]
                    if isinstance(val, str) and val:
                        external_ids[slug] = val
                except Exception:
                    pass

        return {
            "qid": qid,
            "label": entity.get("labels", {}).get("en", {}).get("value"),
            "description": entity.get("descriptions", {}).get("en", {}).get("value"),
            "birth_date": birth_date,
            "external_ids": external_ids,
        }
