"""Data validation & conflict detection before publishing any statistics update."""
from typing import Any, Dict, List, Tuple
from sports_bot.connectors.base import NormalizedStatsRecord

# Fields that must NEVER be negative
NON_NEGATIVE_FIELDS = {
    "appearances", "goals", "assists", "yellow_cards", "red_cards", "clean_sheets",
    "matches_played", "international_appearances", "international_goals",
    "matches", "innings", "runs", "centuries", "half_centuries", "wickets",
    "games_played", "points", "rebounds", "steals", "blocks",
    "games", "home_runs", "rbis", "hits", "strikeouts",
    "wins", "losses", "titles", "tries", "conversions", "penalties",
    "penalty_minutes", "spikes", "aces",
}


def _to_number(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.replace(",", "").replace("%", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def validate_stats_records(
    records: List[NormalizedStatsRecord],
    existing_article_stats: Dict[str, Any],
) -> Tuple[bool, List[NormalizedStatsRecord], List[str], bool]:
    """
    Validate collected statistics records.
    Returns:
      (is_valid, valid_records, warnings_or_errors, needs_human_review)
    """
    if not records:
        return False, [], ["No statistics records returned by external provider."], False

    valid_records: List[NormalizedStatsRecord] = []
    issues: List[str] = []
    needs_review = False

    for rec in records:
        if not rec.source_url or not rec.source_provider:
            issues.append("Missing source_url or source_provider.")
            continue

        cleaned_stats: Dict[str, Any] = {}
        for k, v in rec.stats.items():
            # Never overwrite with null/empty values
            if v is None or v == "":
                continue

            num = _to_number(v)
            if k.lower() in NON_NEGATIVE_FIELDS and num is not None and num < 0:
                issues.append(f"Rejected negative value for {k}: {v}")
                continue

            cleaned_stats[k] = v

        if not cleaned_stats:
            issues.append(f"Record {rec.scope}/{rec.season_label} had no non-empty valid fields.")
            continue

        # Check for large unexpected drops compared to existing career totals
        if rec.scope == "career":
            for k, old_val in existing_article_stats.items():
                if k in cleaned_stats:
                    old_num = _to_number(old_val)
                    new_num = _to_number(cleaned_stats[k])
                    if old_num is not None and new_num is not None and old_num > 0:
                        if new_num < old_num * 0.85:
                            issues.append(
                                f"Significant drop detected in {k}: existing={old_num} vs new={new_num}. Flagged for human review."
                            )
                            needs_review = True

        rec.stats = cleaned_stats
        valid_records.append(rec)

    return len(valid_records) > 0, valid_records, issues, needs_review
