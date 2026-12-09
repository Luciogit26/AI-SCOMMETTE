"""Modulo 3 (Giornaliero): Chiusura automatica risultati D-1 (via ESPN ufficiale), archivio e metriche."""

from __future__ import annotations

import argparse
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from fetch_matches import ESPN_LEAGUES
from models import (
    MATCHES_FILE,
    HistoryEntry,
    compute_profit_units,
    evaluate_outcome,
    load_dataset,
    load_dotenv,
    save_dataset,
    sync_archive,
)

LEAGUE_CODE_BY_NAME = {name.lower(): code for code, name in ESPN_LEAGUES}


def _norm_team(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _fetch_espn_scores_for_dates(dates_iso: set[str], league_codes: set[str]) -> dict[str, str]:
    """Recupera punteggi finali ufficiali da ESPN indicizzati sia per espn_id sia per coppia squadre normalizzata."""
    scores: dict[str, str] = {}
    # Interroga anche il giorno adiacente (+1) per evitare mancate corrispondenze dovute al fuso EST/UTC di ESPN
    expanded_dates: set[str] = set()
    for d in dates_iso:
        expanded_dates.add(d)
        try:
            expanded_dates.add((date.fromisoformat(d) + timedelta(days=1)).isoformat())
        except ValueError:
            pass

    with httpx.Client(timeout=12.0) as client:
        for day_iso in sorted(expanded_dates):
            yyyymmdd = day_iso.replace("-", "")
            for code in league_codes:
                url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/scoreboard?dates={yyyymmdd}"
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
                    is_completed = bool(st_type.get("completed", False))
                    if status_name in {"STATUS_POSTPONED", "STATUS_CANCELED"}:
                        final_score = "VOID"
                    elif is_completed or status_name in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_FINAL_AET", "STATUS_FINAL_PEN"}:
                        comp = (ev.get("competitions") or [{}])[0]
                        competitors = comp.get("competitors") or []
                        if len(competitors) < 2:
                            continue
                        home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                        away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                        final_score = f"{home_c.get('score', '0')}-{away_c.get('score', '0')}"
                        h_name = (home_c.get("team") or {}).get("shortDisplayName", "")
                        a_name = (away_c.get("team") or {}).get("shortDisplayName", "")
                        scores[f"{_norm_team(h_name)}|{_norm_team(a_name)}"] = final_score
                    else:
                        continue

                    ev_id = f"espn_{code.replace('.', '_')}_{ev.get('id', '')}"
                    scores[ev_id] = final_score
    return scores


def settle_single_match(match_id: str, final_score: str) -> dict[str, Any]:
    """Chiude una previsione aperta dato il punteggio finale (es. '2-1') e aggiorna archivio + statistiche."""
    dataset = load_dataset(MATCHES_FILE)
    target = next((p for p in dataset.open_predictions if p.id == match_id), None)
    if target is None:
        raise KeyError(f"Partita '{match_id}' non trovata tra le previsioni aperte.")

    status = evaluate_outcome(target.market, target.ai_pick, final_score)
    profit = compute_profit_units(status, target.reference_odds)

    entry = HistoryEntry(
        id=target.id,
        match_date=target.match_date,
        competition=target.competition,
        match=target.match,
        kickoff=target.kickoff,
        market=target.market,
        ai_pick=target.ai_pick,
        closing_odds=target.reference_odds,
        ai_confidence_pct=target.ai_confidence_pct,
        implied_prob_pct=target.implied_prob_pct,
        edge_pct=target.edge_pct,
        short_rationale=target.short_rationale,
        final_score=final_score.strip(),
        status=status,
        profit_units=profit,
        resolved_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    dataset.open_predictions = [p for p in dataset.open_predictions if p.id != match_id]
    dataset.history.insert(0, entry)
    dataset.history_date = entry.match_date
    saved = save_dataset(dataset, MATCHES_FILE)

    return {
        "settled": entry.model_dump(),
        "yesterday_stats": saved.yesterday_stats.model_dump(),
        "stats": saved.stats.model_dump(),
        "remaining_open": len(saved.open_predictions),
    }


def auto_settle_past_matches(mode: str | None = None) -> dict[str, Any]:
    """Chiude automaticamente le open_predictions con match_date < oggi recuperando i risultati ufficiali da ESPN."""
    load_dotenv()
    resolved_mode = (mode or os.getenv("AI_SCOMMETTE_MODE", "auto")).lower()

    dataset = load_dataset(MATCHES_FILE)
    today_iso = date.today().isoformat()
    due = [p for p in dataset.open_predictions if p.match_date < today_iso]
    newly_settled: list[HistoryEntry] = []

    if due and resolved_mode != "offline":
        dates_needed = {p.match_date for p in due}
        leagues_needed = {
            LEAGUE_CODE_BY_NAME[p.competition.lower()]
            for p in due
            if p.competition.lower() in LEAGUE_CODE_BY_NAME
        }
        if not leagues_needed:
            leagues_needed = {code for code, _ in ESPN_LEAGUES[:12]}

        try:
            scores_map = _fetch_espn_scores_for_dates(dates_needed, leagues_needed)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            settled_ids: set[str] = set()
            for pred in due:
                raw_score = scores_map.get(pred.id)
                if not raw_score and " vs " in pred.match:
                    h_str, a_str = pred.match.split(" vs ", 1)
                    raw_score = scores_map.get(f"{_norm_team(h_str)}|{_norm_team(a_str)}")
                if not raw_score:
                    continue
                try:
                    status = evaluate_outcome(pred.market, pred.ai_pick, raw_score)
                except ValueError:
                    continue
                profit = compute_profit_units(status, pred.reference_odds)
                newly_settled.append(
                    HistoryEntry(
                        id=pred.id,
                        match_date=pred.match_date,
                        competition=pred.competition,
                        match=pred.match,
                        kickoff=pred.kickoff,
                        market=pred.market,
                        ai_pick=pred.ai_pick,
                        closing_odds=pred.reference_odds,
                        ai_confidence_pct=pred.ai_confidence_pct,
                        implied_prob_pct=pred.implied_prob_pct,
                        edge_pct=pred.edge_pct,
                        short_rationale=pred.short_rationale,
                        final_score=raw_score,
                        status=status,
                        profit_units=profit,
                        resolved_at=now_iso,
                    )
                )
                settled_ids.add(pred.id)

            if newly_settled:
                dataset.open_predictions = [p for p in dataset.open_predictions if p.id not in settled_ids]
                latest_settled_date = max(e.match_date for e in newly_settled)
                if dataset.history and dataset.history_date == latest_settled_date:
                    merged_by_id = {e.id: e for e in dataset.history}
                    for entry in newly_settled:
                        if entry.match_date == latest_settled_date:
                            merged_by_id[entry.id] = entry
                    dataset.history = list(merged_by_id.values())
                else:
                    if any(e.match_date < latest_settled_date for e in newly_settled):
                        sync_archive(newly_settled)
                    dataset.history = [e for e in newly_settled if e.match_date == latest_settled_date]
                    dataset.history_date = latest_settled_date
        except Exception as exc:
            print(f"[settle_results] Avviso auto-settlement ESPN fallito: {exc}")

    saved = save_dataset(dataset, MATCHES_FILE)
    return {
        "newly_settled": len(newly_settled),
        "history_date": saved.history_date,
        "yesterday_count": len(saved.history),
        "open_predictions": len(saved.open_predictions),
        "yesterday_stats": saved.yesterday_stats.model_dump(),
        "stats": saved.stats.model_dump(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Chiusura risultati D-1 e ricalcolo metriche AI SCOMMETTE.")
    parser.add_argument("--match-id", default=None, help="ID della previsione aperta da chiudere manualmente")
    parser.add_argument("--score", default=None, help="Punteggio finale manuale (es. '2-1' oppure 'VOID')")
    parser.add_argument("--mode", choices=["auto", "live", "offline"], default=None)
    args = parser.parse_args()

    if args.match_id and args.score:
        res = settle_single_match(args.match_id, args.score)
        s = res["settled"]
        st = res["stats"]
        print(
            f"[settle_results] SETTLED {s['id']} ({s['match']}) -> {s['final_score']} = {s['status']} "
            f"| Global WinRate={st['win_rate_pct']}% | ROI={st['simulated_roi_pct']}% | Streak={st['current_streak']}"
        )
    else:
        res = auto_settle_past_matches(mode=args.mode)
        st = res["stats"]
        yst = res["yesterday_stats"]
        print(
            f"[settle_results] VERIFIED | newly_settled={res['newly_settled']} | open={res['open_predictions']} "
            f"| yesterday({res['history_date']})={res['yesterday_count']} ({yst['wins']}W-{yst['losses']}L, {yst['net_units']:+.2f}u) "
            f"| Global: WinRate={st['win_rate_pct']}% | ROI={st['simulated_roi_pct']}% | Net={st['net_units']:+.2f}u | Streak={st['current_streak']}"
        )


if __name__ == "__main__":
    main()
