"""Modulo 1 (Giornaliero): Acquisizione palinsesto D+1 (>= 15 partite) — ESPN Live -> football-data -> Gemini -> Offline."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from models import DATA_DIR, MATCHES_FILE, default_tomorrow_iso, load_dataset, load_dotenv

SCHEDULE_CACHE = DATA_DIR / "schedule_cache.json"

# Competizioni ordinate per priorità (Fascia 1 -> Fascia 2 -> Fascia 3)
ESPN_LEAGUES: list[tuple[str, str]] = [
    ("uefa.champions", "UEFA Champions League"),
    ("uefa.europa", "UEFA Europa League"),
    ("uefa.europa.conf", "UEFA Conference League"),
    ("ita.1", "Serie A"),
    ("eng.1", "Premier League"),
    ("esp.1", "LaLiga"),
    ("ger.1", "Bundesliga"),
    ("fra.1", "Ligue 1"),
    ("ita.coppa_italia", "Coppa Italia"),
    ("eng.fa", "FA Cup"),
    ("esp.copa_del_rey", "Copa del Rey"),
    ("ger.dfb_pokal", "DFB-Pokal"),
    ("ita.2", "Serie B"),
    ("eng.2", "Championship"),
    ("esp.2", "Segunda División"),
    ("ger.2", "2. Bundesliga"),
    ("fra.2", "Ligue 2"),
    ("ned.1", "Eredivisie"),
    ("por.1", "Liga Portugal"),
    ("bel.1", "Belgian Pro League"),
    ("tur.1", "Süper Lig"),
    ("sco.1", "Scottish Premiership"),
    ("gre.1", "Super League Greece"),
    ("aut.1", "Austrian Bundesliga"),
    ("sui.1", "Swiss Super League"),
    ("bra.1", "Brasileirão"),
    ("arg.1", "Liga Profesional"),
    ("usa.1", "MLS"),
    ("mex.1", "Liga MX"),
]


def _extract_espn_odds(comp: dict[str, Any]) -> float:
    """Estrae una quota decimale indicativa se fornita da ESPN, altrimenti stima bilanciata 1.78."""
    odds_list = comp.get("odds") or []
    for od in odds_list:
        if not isinstance(od, dict):
            continue
        ml = od.get("homeTeamOdds") or {}
        if not isinstance(ml, dict):
            continue
        dec = ml.get("moneyLine")
        if isinstance(dec, (int, float)) and dec != 0:
            if dec > 0:
                val = round(1.0 + (dec / 100.0), 2)
            else:
                val = round(1.0 + (100.0 / abs(dec)), 2)
            if 1.15 <= val <= 4.50:
                return val
    return 1.78


def _fetch_from_espn(target_date: str, min_matches: int) -> list[dict[str, Any]]:
    """Acquisisce partite ufficiali gratuite da ESPN per target_date (estende a D+2 solo se giorno scarico)."""
    base_day = date.fromisoformat(target_date)
    dates_to_query = [base_day.isoformat(), (base_day + timedelta(days=1)).isoformat()]

    matches: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with httpx.Client(timeout=12.0) as client:
        for day_idx, day_iso in enumerate(dates_to_query):
            if day_idx > 0 and len(matches) >= min_matches:
                break
            yyyymmdd = day_iso.replace("-", "")
            for league_code, league_name in ESPN_LEAGUES:
                if len(matches) >= min_matches and day_idx > 0:
                    break
                url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league_code}/scoreboard?dates={yyyymmdd}"
                try:
                    resp = client.get(url)
                    if resp.status_code != 200:
                        continue
                    events = resp.json().get("events") or []
                except Exception:
                    continue

                for ev in events:
                    status_name = ((ev.get("status") or {}).get("type") or {}).get("name", "")
                    if status_name in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_POSTPONED", "STATUS_CANCELED"}:
                        continue
                    comp = (ev.get("competitions") or [{}])[0]
                    competitors = comp.get("competitors") or []
                    if len(competitors) < 2:
                        continue
                    home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                    away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                    home_name = (home_c.get("team") or {}).get("shortDisplayName") or (home_c.get("team") or {}).get("displayName", "Home")
                    away_name = (away_c.get("team") or {}).get("shortDisplayName") or (away_c.get("team") or {}).get("displayName", "Away")
                    ev_id = f"espn_{league_code.replace('.', '_')}_{ev.get('id', len(matches) + 1)}"
                    if ev_id in seen_ids:
                        continue
                    seen_ids.add(ev_id)
                    matches.append(
                        {
                            "id": ev_id,
                            "espn_league": league_code,
                            "espn_event_id": str(ev.get("id", "")),
                            "match_date": day_iso,
                            "competition": league_name,
                            "match": f"{home_name} vs {away_name}",
                            "kickoff": ev.get("date") or f"{day_iso}T20:00:00Z",
                            "reference_odds": _extract_espn_odds(comp),
                            "source": "espn-live",
                        }
                    )
                    if len(matches) >= max(min_matches, 18):
                        return matches
    return matches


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

    fixtures: list[dict[str, Any]] = []
    source = "offline-fallback"

    if resolved_mode != "offline":
        try:
            fixtures = _fetch_from_espn(resolved_date, min_matches)
            if fixtures:
                source = "espn-live"
        except Exception as exc:
            print(f"[fetch_matches] Avviso ESPN live fallito: {exc}")

        if len(fixtures) < min_matches and fd_key:
            try:
                fd_fixtures = _fetch_from_football_data(fd_key, resolved_date, min_matches)
                existing_names = {f["match"].lower() for f in fixtures}
                for item in fd_fixtures:
                    if item["match"].lower() not in existing_names:
                        fixtures.append(item)
                if fd_fixtures:
                    source = "espn+football-data" if source == "espn-live" else "football-data.org"
            except Exception as exc:
                print(f"[fetch_matches] Avviso football-data.org fallito: {exc}")

        if not fixtures and resolved_mode == "live":
            raise RuntimeError("Modalità 'live' richiesta ma nessuna sorgente ha restituito partite.")

    if not fixtures:
        resolved_date, fixtures = _fetch_offline_fallback(target_date, min_matches)
        source = "offline-fallback"

    result = {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target_date": resolved_date,
        "source": source,
        "count": len(fixtures),
        "fixtures": fixtures[: max(min_matches, 15)],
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
