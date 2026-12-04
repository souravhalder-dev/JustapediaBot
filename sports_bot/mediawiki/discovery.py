"""Player discovery and MediaWiki infobox parsing for Justapedia."""
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
import mwparserfromhell

from sports_bot.mediawiki.client import JustapediaClient

# Map Justapedia infobox template names to canonical sport slugs
INFOBOX_TO_SPORT: Dict[str, str] = {
    "infobox football biography": "football",
    "infobox soccer biography": "football",
    "infobox cricketer": "cricket",
    "infobox basketball biography": "basketball",
    "infobox baseball biography": "baseball",
    "infobox mlb player": "baseball",
    "infobox nfl biography": "american-football",
    "infobox nfl player": "american-football",
    "infobox college football player": "american-football",
    "infobox tennis biography": "tennis",
    "infobox rugby biography": "rugby",
    "infobox rugby league biography": "rugby",
    "infobox ice hockey player": "ice-hockey",
    "infobox volleyball biography": "volleyball",
    "infobox volleyball player": "volleyball",
}


def normalize_player_name(name: str) -> str:
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.lower()


def _clean_wikitext_value(val: str) -> str:
    # Remove HTML comments, refs, and wikilinks
    text = re.sub(r"<!--.*?-->", "", val, flags=re.S)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S | re.I)
    text = re.sub(r"<ref[^/]*/>", "", text, flags=re.I)
    parsed = mwparserfromhell.parse(text)
    plain = parsed.strip_code().strip()
    return re.sub(r"\s+", " ", plain)


def _extract_birth_date(raw_val: str) -> Optional[date]:
    # Match {{birth date and age|YYYY|M|D}} or {{birth date|YYYY|M|D}} or ISO YYYY-MM-DD
    m = re.search(r"\{\{\s*birth[ _]date(?: and age)?\s*\|(?:df=y(?:es)?\||mf=y(?:es)?\|)?(\d{4})\|(\d{1,2})\|(\d{1,2})", raw_val, re.I)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", raw_val)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass
    return None


def parse_player_infobox(title: str, wikitext: str) -> Optional[Dict[str, Any]]:
    """Inspect wikitext to identify a supported sports player infobox and extract metadata + stats."""
    code = mwparserfromhell.parse(wikitext)
    for tpl in code.filter_templates():
        raw_name = re.sub(r"<!--.*?-->", "", str(tpl.name), flags=re.S).strip().lower().replace("_", " ")
        sport_slug = INFOBOX_TO_SPORT.get(raw_name)
        if not sport_slug:
            continue

        params: Dict[str, str] = {}
        raw_params: Dict[str, str] = {}
        for p in tpl.params:
            k = str(p.name).strip().lower()
            v = str(p.value).strip()
            raw_params[k] = v
            params[k] = _clean_wikitext_value(v)

        full_name = params.get("name") or params.get("fullname") or params.get("full_name") or re.sub(r"\s*\([^)]*\)$", "", title)
        birth_date = _extract_birth_date(raw_params.get("birth_date", ""))
        nationality = params.get("nationality") or params.get("country") or params.get("birth_place") or ""
        current_team = (
            params.get("currentclub")
            or params.get("current_team")
            or params.get("team")
            or params.get("club")
            or ""
        )

        # Collect career teams list
        career_teams: List[str] = []
        for k, v in params.items():
            if re.match(r"^(clubs|team|club)\d+$", k) and v:
                career_teams.append(v)

        # Check if retired/inactive
        is_active = True
        status_val = (params.get("status") or "").lower()
        if status_val in ("retired", "inactive") or params.get("death_date"):
            is_active = False

        # Extract existing numeric stats snapshot from infobox
        existing_stats: Dict[str, Any] = {}
        if sport_slug == "football":
            total_caps = 0
            total_goals = 0
            for k, v in params.items():
                if re.match(r"^caps\d+$", k) and v.replace(",", "").isdigit():
                    total_caps += int(v.replace(",", ""))
                elif re.match(r"^goals\d+$", k) and v.replace(",", "").isdigit():
                    total_goals += int(v.replace(",", ""))
            existing_stats["club_appearances"] = total_caps
            existing_stats["club_goals"] = total_goals
        elif sport_slug in ("baseball", "american-football"):
            for i in range(1, 10):
                lbl = params.get(f"stat{i}label") or params.get(f"statlabel{i}")
                val = params.get(f"stat{i}value") or params.get(f"statvalue{i}")
                if lbl and val:
                    existing_stats[lbl.lower()] = val
        elif sport_slug == "tennis":
            existing_stats["singles_titles"] = params.get("singlestitles", "")
            existing_stats["current_singles_ranking"] = params.get("currentsinglesranking", "")

        return {
            "justapedia_title": title,
            "full_name": full_name,
            "normalized_name": normalize_player_name(full_name),
            "sport_slug": sport_slug,
            "infobox_template": str(tpl.name).strip(),
            "birth_date": birth_date,
            "nationality": nationality[:128] if nationality else None,
            "current_team_name": current_team[:255] if current_team else None,
            "career_teams": career_teams,
            "is_active": is_active,
            "existing_stats": existing_stats,
            "raw_params": raw_params,
        }
    return None


def discover_players_batch(
    client: JustapediaClient,
    sport_slug: str,
    templates: List[str],
    categories: List[str],
    limit_per_source: int = 15,
    tokens: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Discover eligible sports player pages on Justapedia via template transclusions & categories."""
    tokens = dict(tokens or {})
    discovered_titles: List[str] = []
    seen = set()

    for tpl in templates:
        key = f"tpl:{tpl}"
        titles, next_tok = client.get_template_transclusions(tpl, limit=limit_per_source, eicontinue=tokens.get(key))
        if next_tok:
            tokens[key] = next_tok
        else:
            tokens.pop(key, None)
        for t in titles:
            if t not in seen:
                seen.add(t)
                discovered_titles.append(t)

    # Fallback/supplement with category discovery if needed
    if len(discovered_titles) < limit_per_source:
        for cat in categories:
            if "living people" in cat.lower():
                continue  # Too broad without intersection
            key = f"cat:{cat}"
            titles, next_tok = client.get_category_members(cat, limit=limit_per_source, cmcontinue=tokens.get(key))
            if next_tok:
                tokens[key] = next_tok
            else:
                tokens.pop(key, None)
            for t in titles:
                if t not in seen:
                    seen.add(t)
                    discovered_titles.append(t)

    players: List[Dict[str, Any]] = []
    for title in discovered_titles:
        page = client.get_page(title)
        if not page.get("exists"):
            continue
        parsed = parse_player_infobox(page["title"], page["wikitext"])
        if parsed:
            parsed["justapedia_page_id"] = page["pageid"]
            parsed["last_revid"] = page["revid"]
            parsed["wikidata_qid"] = page.get("wikidata_qid")
            players.append(parsed)

    return players, tokens
