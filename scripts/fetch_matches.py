"""Modulo 1 (Giornaliero): Acquisizione palinsesto D+1 (>= 15 partite) — API Sportive -> Gemini Grounding -> Offline."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from models import DATA_DIR, MATCHES_FILE, default_tomorrow_iso, load_dataset, load_dotenv

SCHEDULE_CACHE = DATA_DIR / "schedule_cache.json"


def _fetch_from_football_data(api_key: str, target_date: str, limit: int) -> list[dict[str, Any]]:
    headers = {"X-Auth-Token": api_key}
    url = f"https://api.football-data.org/v4/matches?dateFrom={target_date}&dateTo={target_date}&status=SCHEDULED,TIMED"

    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    matches: list[dict[str, Any]] = []
    for item in payload.get("matches", []):
        comp = item.get("competition") or {}
        comp_code = comp.get("code", "EUR")
        home = (item.get("homeTeam") or {}).get("shortName") or (item.get("homeTeam") or {}).get("name", "Home")
        away = (item.get("awayTeam") or {}).get("shortName") or (item.get("awayTeam") or {}).get("name", "Away")
        kickoff = item.get("utcDate", f"{target_date}T20:00:00Z")
        slug = re.sub(r"[^a-z0-9]+", "_", f"{comp_code}_{home[:3]}_{away[:3]}".lower()).strip("_")
        matches.append(
            {
                "id": f"{target_date.replace('-', '')}_{slug}_{item.get('id', len(matches) + 1)}",
                "match_date": target_date,
                "competition": comp.get("name", comp_code),
                "match": f"{home} vs {away}",
                "kickoff": kickoff,
                "reference_odds": 1.80,
                "source": "football-data.org",
            }
        )
        if len(matches) >= limit:
            break
    return matches


def _fetch_from_gemini_grounding(api_key: str, model: str, target_date: str, min_matches: int) -> list[dict[str, Any]]:
    """Usa Google Gemini API + Google Search Grounding per reperire almeno min_matches partite reali per target_date."""
    prompt = (
        f"Trova almeno {min_matches} partite reali di calcio in programma il giorno {target_date}. "
        "Usa questa priorità di competizioni: "
        "1) Champions/Europa/Conference League, Serie A, Premier League, LaLiga, Bundesliga, Ligue 1, coppe nazionali; "
        "2) Serie B, Championship, Eredivisie, Liga Portugal, Belgian Pro League, Süper Lig, 2. Bundesliga, Segunda División; "
        "3) solo se necessario per arrivare a " + str(min_matches) + ", Brasileirão, Liga Argentina, MLS. "
        "Rispondi SOLO con un array JSON valido (senza markdown), dove ogni oggetto ha: "
        '{"id": "slug_breve_unico", "match_date": "' + target_date + '", "competition": "...", '
        '"match": "Casa vs Trasferta", "kickoff": "' + target_date + 'THH:MM:00+01:00", '
        '"market": "1X2|Doppia Chance|Under/Over 2.5|Gol/NoGol", "reference_odds": 1.75}.'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.2},
    }
    with httpx.Client(timeout=40.0) as client:
        resp = client.post(url, params={"key": api_key}, json=body)
        resp.raise_for_status()
        data = resp.json()

    text = ""
    for cand in data.get("candidates", []):
        for part in (cand.get("content") or {}).get("parts", []):
            if "text" in part:
                text += part["text"]

    match_json = re.search(r"\[.*\]", text, flags=re.DOTALL)
    if not match_json:
        raise ValueError("Gemini Grounding non ha restituito un array JSON valido.")
    items = json.loads(match_json.group(0))
    for item in items:
        item["match_date"] = target_date
        item["source"] = "gemini-grounding"
    return items


def _fetch_offline_fallback(explicit_date: str | None, min_matches: int) -> tuple[str, list[dict[str, Any]]]:
    if MATCHES_FILE.exists():
        ds = load_dataset(MATCHES_FILE, use_archive=False)
        target = explicit_date or ds.target_date
        return (
            target,
            [
                {
                    "id": p.id,
                    "match_date": explicit_date or p.match_date,
                    "competition": p.competition,
                    "match": p.match,
                    "kickoff": p.kickoff,
                    "market": p.market,
                    "reference_odds": p.reference_odds,
                    "source": "offline-fallback",
                }
                for p in ds.open_predictions[: max(min_matches, len(ds.open_predictions))]
            ],
        )
    return explicit_date or default_tomorrow_iso(), []


def fetch_schedule(target_date: str | None = None, mode: str | None = None, min_matches: int = 15) -> dict[str, Any]:
    load_dotenv()
    resolved_date = target_date or default_tomorrow_iso()
    resolved_mode = (mode or os.getenv("AI_SCOMMETTE_MODE", "auto")).lower()

    fd_key = os.getenv("FOOTBALL_DATA_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    fixtures: list[dict[str, Any]] = []
    source = "offline-fallback"

    if resolved_mode != "offline":
        if fd_key:
            try:
                fixtures = _fetch_from_football_data(fd_key, resolved_date, min_matches)
                if fixtures:
                    source = "football-data.org"
            except Exception as exc:
                print(f"[fetch_matches] Avviso football-data.org fallito: {exc}")

        if len(fixtures) < min_matches and gemini_key:
            try:
                gem_fixtures = _fetch_from_gemini_grounding(gemini_key, gemini_model, resolved_date, min_matches)
                if gem_fixtures:
                    existing_names = {f["match"].lower() for f in fixtures}
                    for gf in gem_fixtures:
                        if gf.get("match", "").lower() not in existing_names:
                            fixtures.append(gf)
                    source = "football-data+gemini" if source == "football-data.org" else "gemini-grounding"
            except Exception as exc:
                print(f"[fetch_matches] Avviso Gemini Grounding fallito: {exc}")

        if not fixtures and resolved_mode == "live":
            raise RuntimeError(
                "Modalità 'live' richiesta ma nessuna API ha restituito partite. "
                "Verifica GEMINI_API_KEY o FOOTBALL_DATA_API_KEY nel file .env."
            )

    if not fixtures:
        resolved_date, fixtures = _fetch_offline_fallback(target_date, min_matches)
        source = "offline-fallback"

    result = {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target_date": resolved_date,
        "source": source,
        "count": len(fixtures),
        "fixtures": fixtures,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SCHEDULE_CACHE.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Acquisizione palinsesto giornaliero D+1 (>= 15 partite).")
    parser.add_argument("--date", default=None, help="Data target YYYY-MM-DD (default: domani)")
    parser.add_argument("--mode", choices=["auto", "live", "offline"], default=None)
    parser.add_argument("--min-matches", type=int, default=15)
    args = parser.parse_args()

    out = fetch_schedule(target_date=args.date, mode=args.mode, min_matches=args.min_matches)
    print(f"[fetch_matches] OK | target_date={out['target_date']} | source={out['source']} | partite={out['count']}")


if __name__ == "__main__":
    main()
