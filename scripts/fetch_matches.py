"""Modulo 1: Acquisizione palinsesto ESCLUSIVAMENTE da dati reali (API ufficiali o calendario ufficiale locale).

Regole rigide:
1. Nessun LLM viene mai chiamato per generare squadre, date o palinsesti.
2. Rispetta le finestre reali del calcio europeo:
   - Domenica / Lunedì / Martedì / Mercoledì -> finestra 'midweek' (Martedì–Giovedì: Champions, Europa, Conference, Coppe).
   - Giovedì / Venerdì / Sabato              -> finestra 'weekend' (Venerdì–Domenica: campionati europei).
3. Offline fallback: carica SOLO eventi reali verificati da data/official_calendar.json coerenti con le date della finestra,
   senza mai inventare turni fittizi del lunedì sera.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from models import DATA_DIR, load_dotenv

SCHEDULE_CACHE = DATA_DIR / "schedule_cache.json"
OFFICIAL_CALENDAR_FILE = DATA_DIR / "official_calendar.json"

# Priorità competizioni per finestra Midweek (Mar-Gio: Coppe UEFA prima di tutto)
MIDWEEK_ESPN_LEAGUES: list[tuple[str, str]] = [
    ("uefa.champions", "UEFA Champions League"),
    ("uefa.europa", "UEFA Europa League"),
    ("uefa.europa.conf", "UEFA Conference League"),
    ("ita.coppa_italia", "Coppa Italia"),
    ("eng.fa", "FA Cup"),
    ("esp.copa_del_rey", "Copa del Rey"),
    ("ger.dfb_pokal", "DFB-Pokal"),
    ("fra.coupe_de_france", "Coupe de France"),
    ("ita.1", "Serie A"),
    ("eng.1", "Premier League"),
    ("esp.1", "LaLiga"),
    ("ger.1", "Bundesliga"),
    ("fra.1", "Ligue 1"),
    ("eng.2", "Championship"),
    ("ned.1", "Eredivisie"),
    ("por.1", "Liga Portugal"),
]

# Priorità competizioni per finestra Weekend (Ven-Dom: Top Campionati Europei)
WEEKEND_ESPN_LEAGUES: list[tuple[str, str]] = [
    ("ita.1", "Serie A"),
    ("eng.1", "Premier League"),
    ("esp.1", "LaLiga"),
    ("ger.1", "Bundesliga"),
    ("fra.1", "Ligue 1"),
    ("ned.1", "Eredivisie"),
    ("por.1", "Liga Portugal"),
    ("ita.2", "Serie B"),
    ("eng.2", "Championship"),
    ("esp.2", "Segunda División"),
    ("ger.2", "2. Bundesliga"),
    ("fra.2", "Ligue 2"),
    ("bel.1", "Belgian Pro League"),
    ("tur.1", "Süper Lig"),
    ("sco.1", "Scottish Premiership"),
]

# Unione deduplicata usata anche da settle_results.py per chiudere i risultati ufficiali
ESPN_LEAGUES: list[tuple[str, str]] = list(dict.fromkeys(MIDWEEK_ESPN_LEAGUES + WEEKEND_ESPN_LEAGUES))


def compute_window_dates(reference_day: date | None = None, explicit_window: str | None = None) -> tuple[str, list[str]]:
    """Calcola la finestra reale attiva ('midweek' Mar-Gio o 'weekend' Ven-Dom) e le relative date ISO.

    - Di Lunedì (e Domenica) elabora Martedì, Mercoledì e Giovedì (Coppe/Midweek), MAI il lunedì sera.
    - Di Martedì/Mercoledì elabora i giorni rimanenti fino a Giovedì.
    - Di Giovedì/Venerdì/Sabato elabora Venerdì, Sabato e Domenica (Weekend).
    """
    today = reference_day or date.today()
    wd = today.weekday()  # 0=Lun, 1=Mar, 2=Mer, 3=Gio, 4=Ven, 5=Sab, 6=Dom

    if explicit_window == "midweek":
        window = "midweek"
    elif explicit_window == "weekend":
        window = "weekend"
    else:
        window = "midweek" if wd in {6, 0, 1, 2} else "weekend"

    if window == "midweek":
        # Trova il Martedì della finestra midweek imminente/corrente
        if wd == 6:  # Domenica -> Martedì (+2), Mercoledì (+3), Giovedì (+4)
            days = [today + timedelta(days=offset) for offset in (2, 3, 4)]
        elif wd == 0:  # Lunedì -> Martedì (+1), Mercoledì (+2), Giovedì (+3)
            days = [today + timedelta(days=offset) for offset in (1, 2, 3)]
        elif wd == 1:  # Martedì -> Mar, Mer, Gio
            days = [today + timedelta(days=offset) for offset in (0, 1, 2)]
        elif wd == 2:  # Mercoledì -> Mer, Gio
            days = [today + timedelta(days=offset) for offset in (0, 1)]
        else:  # Richiesta esplicita midweek da Gio/Ven/Sab -> prossima settimana Mar-Gio
            days_until_tue = (1 - wd) % 7
            if days_until_tue == 0:
                days_until_tue = 7
            days = [today + timedelta(days=days_until_tue + i) for i in range(3)]
    else:
        # Finestra weekend: Venerdì, Sabato, Domenica
        if wd == 3:  # Giovedì -> Ven (+1), Sab (+2), Dom (+3)
            days = [today + timedelta(days=offset) for offset in (1, 2, 3)]
        elif wd == 4:  # Venerdì -> Ven, Sab, Dom
            days = [today + timedelta(days=offset) for offset in (0, 1, 2)]
        elif wd == 5:  # Sabato -> Sab, Dom
            days = [today + timedelta(days=offset) for offset in (0, 1)]
        else:  # Richiesta esplicita weekend da Dom/Lun/Mar/Mer -> prossimo Ven-Dom
            days_until_fri = (4 - wd) % 7
            if days_until_fri == 0:
                days_until_fri = 7
            days = [today + timedelta(days=days_until_fri + i) for i in range(3)]

    return window, [d.isoformat() for d in days]


def _extract_espn_odds(comp: dict[str, Any]) -> float:
    """Estrae una quota decimale indicativa se fornita da ESPN, altrimenti stima neutra 1.78."""
    odds_list = comp.get("odds") or []
    for od in odds_list:
        if not isinstance(od, dict):
            continue
        ml = od.get("homeTeamOdds") or {}
        if not isinstance(ml, dict):
            continue
        dec = ml.get("moneyLine")
        if isinstance(dec, (int, float)) and dec != 0:
            val = round(1.0 + (dec / 100.0), 2) if dec > 0 else round(1.0 + (100.0 / abs(dec)), 2)
            if 1.15 <= val <= 4.50:
                return val
    return 1.78


def _fetch_from_espn(window: str, window_dates: list[str], min_matches: int) -> list[dict[str, Any]]:
    """Acquisisce esclusivamente partite ufficiali reali da ESPN nelle date della finestra."""
    leagues = MIDWEEK_ESPN_LEAGUES if window == "midweek" else WEEKEND_ESPN_LEAGUES
    by_day: dict[str, list[dict[str, Any]]] = {d: [] for d in window_dates}
    seen_ids: set[str] = set()

    with httpx.Client(timeout=12.0) as client:
        for day_iso in window_dates:
            yyyymmdd = day_iso.replace("-", "")
            for league_code, league_name in leagues:
                url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league_code}/scoreboard?dates={yyyymmdd}"
                try:
                    resp = client.get(url)
                    if resp.status_code != 200:
                        continue
                    events = resp.json().get("events") or []
                except Exception:
                    continue

                for ev in events:
                    if not isinstance(ev, dict):
                        continue
                    st_type = (ev.get("status") or {}).get("type") or {}
                    status_name = st_type.get("name", "")
                    status_state = st_type.get("state", "")
                    if status_state in {"in", "post"} or status_name in {
                        "STATUS_FULL_TIME",
                        "STATUS_FINAL",
                        "STATUS_POSTPONED",
                        "STATUS_CANCELED",
                    }:
                        continue
                    comp = (ev.get("competitions") or [{}])[0]
                    competitors = comp.get("competitors") or []
                    if len(competitors) < 2:
                        continue
                    home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                    away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                    home_name = (home_c.get("team") or {}).get("shortDisplayName") or (home_c.get("team") or {}).get("displayName", "")
                    away_name = (away_c.get("team") or {}).get("shortDisplayName") or (away_c.get("team") or {}).get("displayName", "")
                    if not home_name or not away_name:
                        continue
                    ev_id = f"espn_{league_code.replace('.', '_')}_{ev.get('id', '')}"
                    if ev_id in seen_ids:
                        continue
                    seen_ids.add(ev_id)
                    by_day[day_iso].append(
                        {
                            "id": ev_id,
                            "espn_league": league_code,
                            "espn_event_id": str(ev.get("id", "")),
                            "match_date": day_iso,
                            "window": window,
                            "competition": league_name,
                            "match": f"{home_name} vs {away_name}",
                            "kickoff": ev.get("date") or f"{day_iso}T20:00:00Z",
                            "reference_odds": _extract_espn_odds(comp),
                            "source": "espn-official",
                        }
                    )

    # Selezione bilanciata round-robin tra i giorni della finestra (es. Mar + Mer + Gio)
    selected: list[dict[str, Any]] = []
    day_queues = [list(by_day[d]) for d in window_dates if by_day[d]]
    while len(selected) < min_matches and any(day_queues):
        for q in day_queues:
            if q and len(selected) < min_matches:
                selected.append(q.pop(0))

    # Ordina cronologicamente per kickoff
    selected.sort(key=lambda m: m["kickoff"])
    return selected


def _fetch_from_football_data(api_key: str, window: str, window_dates: list[str], min_matches: int) -> list[dict[str, Any]]:
    headers = {"X-Auth-Token": api_key}
    date_from = window_dates[0]
    date_to = window_dates[-1]
    url = f"https://api.football-data.org/v4/matches?dateFrom={date_from}&dateTo={date_to}&status=SCHEDULED,TIMED"

    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    valid_dates = set(window_dates)
    matches: list[dict[str, Any]] = []
    for item in payload.get("matches", []):
        kickoff = item.get("utcDate", "")
        match_date = kickoff[:10]
        if match_date not in valid_dates:
            continue
        comp = item.get("competition") or {}
        comp_code = comp.get("code", "EUR")
        home = (item.get("homeTeam") or {}).get("shortName") or (item.get("homeTeam") or {}).get("name", "")
        away = (item.get("awayTeam") or {}).get("shortName") or (item.get("awayTeam") or {}).get("name", "")
        if not home or not away:
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", f"{comp_code}_{home[:3]}_{away[:3]}".lower()).strip("_")
        matches.append(
            {
                "id": f"fd_{match_date.replace('-', '')}_{slug}_{item.get('id', len(matches) + 1)}",
                "match_date": match_date,
                "window": window,
                "competition": comp.get("name", comp_code),
                "match": f"{home} vs {away}",
                "kickoff": kickoff,
                "reference_odds": 1.80,
                "source": "football-data.org",
            }
        )
        if len(matches) >= min_matches:
            break
    return matches


def _save_official_calendar(fixtures: list[dict[str, Any]], window: str, window_dates: list[str]) -> None:
    """Salva uno snapshot del calendario ufficiale scaricato per eventuale uso offline verificato."""
    if not fixtures:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "saved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": window,
        "window_dates": window_dates,
        "fixtures": fixtures,
    }
    OFFICIAL_CALENDAR_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _load_verified_official_calendar(window: str, window_dates: list[str], min_matches: int) -> list[dict[str, Any]]:
    """Carica SOLO partite reali dal calendario ufficiale locale coerenti con la finestra (Mar-Gio o Ven-Dom)."""
    if not OFFICIAL_CALENDAR_FILE.exists():
        return []
    raw = json.loads(OFFICIAL_CALENDAR_FILE.read_text(encoding="utf-8"))
    fixtures = raw.get("fixtures") or []
    valid_weekdays = {1, 2, 3} if window == "midweek" else {4, 5, 6}
    valid_dates = set(window_dates)

    # 1) Prima cerca corrispondenza esatta sulle date correnti della finestra
    exact = [f for f in fixtures if f.get("match_date") in valid_dates]
    if exact:
        return exact[:min_matches]

    # 2) Altrimenti solo gare del calendario ufficiale che appartengono ai giorni reali della finestra (mai lunedì!)
    same_window = []
    for f in fixtures:
        md = str(f.get("match_date", ""))
        try:
            if date.fromisoformat(md).weekday() in valid_weekdays:
                same_window.append(f)
        except ValueError:
            continue
    return same_window[:min_matches]


def fetch_schedule(
    reference_date: str | None = None,
    window: str | None = None,
    mode: str | None = None,
    min_matches: int = 15,
) -> dict[str, Any]:
    load_dotenv()
    ref_day = date.fromisoformat(reference_date) if reference_date else date.today()
    resolved_window, window_dates = compute_window_dates(ref_day, explicit_window=window)
    resolved_mode = (mode or os.getenv("AI_SCOMMETTE_MODE", "auto")).lower()
    fd_key = os.getenv("FOOTBALL_DATA_API_KEY", "").strip()

    fixtures: list[dict[str, Any]] = []
    source = "official-calendar-local"

    if resolved_mode != "offline":
        if fd_key:
            try:
                fixtures = _fetch_from_football_data(fd_key, resolved_window, window_dates, min_matches)
                if fixtures:
                    source = "football-data.org"
            except Exception as exc:
                print(f"[fetch_matches] Avviso football-data.org fallito: {exc}")

        if len(fixtures) < min_matches:
            try:
                espn_fixtures = _fetch_from_espn(resolved_window, window_dates, min_matches)
                if espn_fixtures:
                    existing = {f["match"].lower() for f in fixtures}
                    for item in espn_fixtures:
                        if item["match"].lower() not in existing:
                            fixtures.append(item)
                    source = "football-data+espn" if source == "football-data.org" else "espn-official"
            except Exception as exc:
                print(f"[fetch_matches] Avviso ESPN ufficiale fallito: {exc}")

        if fixtures:
            _save_official_calendar(fixtures[:min_matches], resolved_window, window_dates)
        elif resolved_mode == "live":
            raise RuntimeError(
                f"Modalità 'live' richiesta ma nessuna API ufficiale ha restituito partite per {resolved_window} ({window_dates})."
            )

    if not fixtures:
        fixtures = _load_verified_official_calendar(resolved_window, window_dates, min_matches)
        source = "official-calendar-local"

    final_fixtures = fixtures[:min_matches]
    target_date = final_fixtures[0]["match_date"] if final_fixtures else window_dates[0]

    result = {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": resolved_window,
        "window_dates": window_dates,
        "target_date": target_date,
        "source": source,
        "count": len(final_fixtures),
        "fixtures": final_fixtures,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SCHEDULE_CACHE.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Acquisizione palinsesto reale (Midweek Mar-Gio / Weekend Ven-Dom) senza generazione LLM."
    )
    parser.add_argument("--date", default=None, help="Data di riferimento YYYY-MM-DD (default: oggi)")
    parser.add_argument("--window", choices=["midweek", "weekend"], default=None)
    parser.add_argument("--mode", choices=["auto", "live", "offline"], default=None)
    parser.add_argument("--min-matches", type=int, default=15)
    args = parser.parse_args()

    out = fetch_schedule(
        reference_date=args.date,
        window=args.window,
        mode=args.mode,
        min_matches=args.min_matches,
    )
    print(
        f"[fetch_matches] OK | window={out['window']} ({out['window_dates'][0]}..{out['window_dates'][-1]}) "
        f"| source={out['source']} | partite={out['count']}"
    )


if __name__ == "__main__":
    main()
