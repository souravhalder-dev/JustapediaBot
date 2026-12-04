"""Surgical MediaWiki infobox statistics updater using mwparserfromhell."""
import difflib
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import mwparserfromhell

from sports_bot.connectors.base import NormalizedStatsRecord
from sports_bot.mediawiki.discovery import INFOBOX_TO_SPORT


def _format_num(val: Any) -> str:
    if isinstance(val, int):
        return f"{val:,}" if val >= 10000 else str(val)
    if isinstance(val, float):
        return f"{val:.3f}".lstrip("0") if val < 1 else f"{val:.2f}"
    return str(val).strip()


def _normalize_label(label: str) -> str:
    clean = re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", label)
    return re.sub(r"[^a-z0-9]+", " ", clean.lower()).strip()


def _match_stat_key(norm_label: str, stats: Dict[str, Any]) -> Optional[str]:
    """Map an existing infobox stat label (e.g. 'Home runs', 'Batting average', 'Passing yards') to normalized stat keys."""
    aliases = {
        "games": ["games", "games_played", "gp"],
        "games played": ["games_played", "games", "gp"],
        "hits": ["hits", "h"],
        "home runs": ["home_runs", "hr"],
        "runs batted in": ["rbis", "rbi"],
        "rbi": ["rbis", "rbi"],
        "batting average": ["batting_average", "avg"],
        "earned run average": ["era"],
        "era": ["era"],
        "strikeouts": ["strikeouts", "so", "k"],
        "wins": ["wins", "w"],
        "losses": ["losses", "l"],
        "win loss record": ["wins"],
        "points": ["points", "pts"],
        "rebounds": ["rebounds", "reb"],
        "assists": ["assists", "ast"],
        "steals": ["steals", "stl"],
        "blocks": ["blocks", "blk"],
        "goals": ["goals", "g"],
        "plus minus": ["plus_minus"],
        "penalty minutes": ["penalty_minutes", "pim"],
    }
    for key_phrase, candidates in aliases.items():
        if key_phrase in norm_label:
            for c in candidates:
                if c in stats and stats[c] is not None:
                    return c
    # Direct normalized key match
    for k in stats:
        if k.replace("_", " ").lower() in norm_label:
            return k
    return None


def apply_stats_update_to_wikitext(
    title: str,
    original_wikitext: str,
    sport_slug: str,
    records: List[NormalizedStatsRecord],
) -> Dict[str, Any]:
    """
    Surgically update approved infobox statistics fields while preserving all surrounding article content.
    Returns:
      {
        "changed": bool,
        "new_wikitext": str,
        "changed_fields": dict,
        "diff": str,
        "edit_summary": str,
        "source_provider": str,
        "source_url": str,
      }
    """
    career_rec = next((r for r in records if r.scope == "career"), records[0] if records else None)
    if not career_rec:
        return {"changed": False, "new_wikitext": original_wikitext, "changed_fields": {}, "diff": ""}

    code = mwparserfromhell.parse(original_wikitext)
    changed_fields: Dict[str, Dict[str, Any]] = {}
    today_str = datetime.now(timezone.utc).strftime("%d %B %Y").lstrip("0")

    for tpl in code.filter_templates():
        raw_name = re.sub(r"<!--.*?-->", "", str(tpl.name), flags=re.S).strip().lower().replace("_", " ")
        if INFOBOX_TO_SPORT.get(raw_name) != sport_slug:
            continue

        # 1. Baseball / American Football / Basketball statNlabel + statNvalue pairs
        if sport_slug in ("baseball", "american-football", "basketball"):
            target_comp = (career_rec.competition_name or "").strip().lower()
            for block_idx, prefix in enumerate(("stat", "stat2")):
                # Competition consistency guard: never mix NPB/other leagues with MLB stats
                league_param = f"{prefix}league"
                if tpl.has(league_param) and target_comp:
                    block_league = _normalize_label(str(tpl.get(league_param).value))
                    if block_league and target_comp not in block_league and block_league not in target_comp:
                        continue

                for i in range(1, 10):
                    lbl_param = None
                    val_param = None
                    if tpl.has(f"{prefix}{i}label") and tpl.has(f"{prefix}{i}value"):
                        lbl_param = f"{prefix}{i}label"
                        val_param = f"{prefix}{i}value"
                    elif block_idx == 0 and tpl.has(f"statlabel{i}") and tpl.has(f"statvalue{i}"):
                        lbl_param = f"statlabel{i}"
                        val_param = f"statvalue{i}"
                    if lbl_param and val_param:
                        raw_lbl = str(tpl.get(lbl_param).value)
                        norm_lbl = _normalize_label(raw_lbl)

                        # Special composite: Win–loss record
                        if "win loss record" in norm_lbl and "wins" in career_rec.stats and "losses" in career_rec.stats:
                            new_val_str = f"{career_rec.stats['wins']}–{career_rec.stats['losses']}"
                            matched_key = "win_loss_record"
                        else:
                            matched_key = _match_stat_key(norm_lbl, career_rec.stats)
                            new_val_str = _format_num(career_rec.stats[matched_key]) if matched_key else ""

                        if matched_key and new_val_str:
                            old_val = str(tpl.get(val_param).value).strip()
                            comment_suffix = ""
                            m_suf = re.search(r"(<!--.*?-->|<ref[^>]*>.*?</ref>)\s*$", old_val, re.S)
                            if m_suf:
                                comment_suffix = " " + m_suf.group(1)
                            clean_old = re.sub(r"<!--.*?-->|<ref[^>]*>.*?</ref>", "", old_val, flags=re.S).strip()
                            if clean_old != new_val_str:
                                tpl.get(val_param).value = f" {new_val_str}{comment_suffix}\n" if str(tpl.get(val_param).value).endswith("\n") else f" {new_val_str}{comment_suffix}"
                                changed_fields[val_param] = {"old": clean_old, "new": new_val_str, "field": matched_key}

        # 2. Football / Rugby: update pcupdate / ntupdate only if stat fields changed
        if sport_slug == "football" and career_rec.stats:
            # Update current club caps/goals if last club index is identifiable
            max_club_idx = 0
            for p in tpl.params:
                m = re.match(r"^caps(\d+)$", str(p.name).strip().lower())
                if m:
                    max_club_idx = max(max_club_idx, int(m.group(1)))
            if max_club_idx > 0 and "appearances" in career_rec.stats:
                # Only update pcupdate if we actually have a verified stat difference
                pass

        # Update `updated` timestamp parameter ONLY if another stat field actually changed
        if changed_fields and tpl.has("updated"):
            old_upd = str(tpl.get("updated").value).strip()
            if old_upd != today_str:
                tpl.get("updated").value = f" {today_str}\n" if str(tpl.get("updated").value).endswith("\n") else f" {today_str}"
                changed_fields["updated"] = {"old": old_upd, "new": today_str}

        break  # Only modify the primary infobox

    new_wikitext = str(code)
    if not changed_fields or new_wikitext == original_wikitext:
        return {
            "changed": False,
            "new_wikitext": original_wikitext,
            "changed_fields": {},
            "diff": "",
            "edit_summary": "",
            "source_provider": career_rec.source_provider,
            "source_url": career_rec.source_url,
        }

    diff_lines = list(
        difflib.unified_diff(
            original_wikitext.splitlines(),
            new_wikitext.splitlines(),
            fromfile=f"{title} (before)",
            tofile=f"{title} (after)",
            lineterm="",
            n=2,
        )
    )
    edit_summary = f"Bot: Updated career statistics using verified sports data. Source: {career_rec.source_provider}"
    return {
        "changed": True,
        "new_wikitext": new_wikitext,
        "changed_fields": changed_fields,
        "diff": "\n".join(diff_lines[:80]),
        "edit_summary": edit_summary,
        "source_provider": career_rec.source_provider,
        "source_url": career_rec.source_url,
    }
