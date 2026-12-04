"""Reliable multi-signal player matching across Wikidata and external sports APIs."""
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from sports_bot.connectors.base import PlayerCandidate
from sports_bot.connectors.configurable_connectors import ConnectorRegistry


def _name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.strip().lower(), b.strip().lower()).ratio()


def score_candidate(player: Dict[str, Any], candidate: PlayerCandidate) -> Tuple[float, List[str]]:
    """Compute confidence score in [0.0, 1.0] using name, birth date, nationality, and team."""
    reasons: List[str] = []
    score = 0.0

    # 1. Name match (up to 0.50)
    sim = _name_similarity(player.get("full_name", ""), candidate.full_name)
    if sim >= 0.96:
        score += 0.50
        reasons.append("exact_name")
    elif sim >= 0.85:
        score += 0.38
        reasons.append(f"close_name({sim:.2f})")
    elif sim >= 0.72:
        score += 0.22
        reasons.append(f"partial_name({sim:.2f})")
    else:
        return 0.0, ["name_mismatch"]

    # 2. Birth date match (strong disambiguator: +0.35 or penalty -0.40 if both present and different)
    p_dob = str(player.get("birth_date") or "")[:10]
    c_dob = str(candidate.birth_date or "")[:10]
    if p_dob and c_dob:
        if p_dob == c_dob:
            score += 0.35
            reasons.append("exact_dob")
        elif p_dob[:4] == c_dob[:4]:
            score += 0.10
            reasons.append("same_birth_year")
        else:
            score -= 0.40
            reasons.append("dob_conflict")

    # 3. Team / career overlap (+0.20)
    p_teams = [t.lower() for t in (player.get("career_teams") or [])]
    if player.get("current_team_name"):
        p_teams.append(str(player["current_team_name"]).lower())
    c_team = (candidate.team_name or "").lower()
    if c_team and any(c_team in pt or pt in c_team for pt in p_teams if pt):
        score += 0.20
        reasons.append("team_match")

    # 4. Nationality overlap (+0.10)
    p_nat = (player.get("nationality") or "").lower()
    c_nat = (candidate.nationality or "").lower()
    if p_nat and c_nat and (c_nat in p_nat or p_nat in c_nat):
        score += 0.10
        reasons.append("nationality_match")

    return max(0.0, min(1.0, score)), reasons


def match_player_to_sources(
    player: Dict[str, Any], registry: ConnectorRegistry
) -> Dict[str, Any]:
    """
    Attempt to match a Justapedia player against Wikidata + sport-specific connectors.
    Returns:
      - status: 'matched' | 'needs_review' | 'unmatched'
      - confidence: float
      - matches: list of {source_slug, external_id, source_url, confidence, reasons}
      - wikidata_qid: optional str
    """
    wikidata_qid = player.get("wikidata_qid")
    wd_birth_date = None
    wd_ext_ids: Dict[str, str] = {}

    if not wikidata_qid:
        wd_hits = registry.wikidata.search_entity(player["full_name"], limit=3)
        for hit in wd_hits:
            desc = (hit.get("description") or "").lower()
            if any(k in desc for k in ["football", "soccer", "cricket", "basketball", "baseball", "tennis", "hockey", "rugby", "volleyball", "athlete", "player"]):
                wikidata_qid = hit["id"]
                break

    if wikidata_qid:
        try:
            details = registry.wikidata.get_entity_details(wikidata_qid)
            wd_birth_date = details.get("birth_date")
            wd_ext_ids = details.get("external_ids", {})
        except Exception:
            pass

    enriched_player = dict(player)
    if not enriched_player.get("birth_date") and wd_birth_date:
        enriched_player["birth_date"] = wd_birth_date

    connectors = registry.get_connectors_for_sport(player["sport_slug"])
    best_matches: List[Dict[str, Any]] = []
    review_candidates: List[Dict[str, Any]] = []

    for conn in connectors:
        # Direct Wikidata ID shortcut if available
        if conn.source_slug in wd_ext_ids:
            ext_id = wd_ext_ids[conn.source_slug]
            best_matches.append({
                "source_slug": conn.source_slug,
                "external_id": ext_id,
                "source_url": None,
                "confidence": 0.98,
                "reasons": ["wikidata_qid_external_id"],
                "full_name": player["full_name"],
            })
            continue

        try:
            candidates = conn.search_player(player["full_name"], player["sport_slug"])
        except Exception:
            continue

        scored: List[Tuple[float, List[str], PlayerCandidate]] = []
        for cand in candidates:
            sc, reasons = score_candidate(enriched_player, cand)
            if sc > 0:
                scored.append((sc, reasons, cand))

        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            continue

        top_score, top_reasons, top_cand = scored[0]
        # Ambiguity check: if 2nd candidate is almost tied with top candidate
        ambiguous = len(scored) > 1 and (top_score - scored[1][0]) < 0.08 and top_score < 0.85

        entry = {
            "source_slug": conn.source_slug,
            "external_id": top_cand.external_id,
            "source_url": top_cand.source_url,
            "confidence": round(top_score, 3),
            "reasons": top_reasons,
            "full_name": top_cand.full_name,
            "team_name": top_cand.team_name,
            "birth_date": top_cand.birth_date,
        }

        if top_score >= 0.70 and not ambiguous:
            best_matches.append(entry)
        elif top_score >= 0.45:
            review_candidates.append(entry)

    if best_matches:
        top_conf = max(m["confidence"] for m in best_matches)
        return {
            "status": "matched",
            "confidence": top_conf,
            "matches": best_matches,
            "review_candidates": review_candidates,
            "wikidata_qid": wikidata_qid,
        }
    if review_candidates:
        top_conf = max(m["confidence"] for m in review_candidates)
        return {
            "status": "needs_review",
            "confidence": top_conf,
            "matches": [],
            "review_candidates": review_candidates,
            "wikidata_qid": wikidata_qid,
        }
    return {
        "status": "unmatched",
        "confidence": 0.0,
        "matches": [],
        "review_candidates": [],
        "wikidata_qid": wikidata_qid,
    }
