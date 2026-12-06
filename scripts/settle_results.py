"""Modulo 3 (Giornaliero): Chiusura risultati D-1, archivio cumulativo e ricalcolo statistiche."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

from models import (
    MATCHES_FILE,
    HistoryEntry,
    compute_profit_units,
    evaluate_outcome,
    load_dataset,
    load_dotenv,
    save_dataset,
)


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


def reconcile_history() -> dict[str, Any]:
    """Verifica coerenza dello storico di ieri + archivio cumulativo e ricalcola tutte le metriche."""
    load_dotenv()
    dataset = load_dataset(MATCHES_FILE)
    saved = save_dataset(dataset, MATCHES_FILE)
    return {
        "history_date": saved.history_date,
        "yesterday_count": len(saved.history),
        "open_predictions": len(saved.open_predictions),
        "yesterday_stats": saved.yesterday_stats.model_dump(),
        "stats": saved.stats.model_dump(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Chiusura risultati D-1 e ricalcolo metriche AI SCOMMETTE.")
    parser.add_argument("--match-id", default=None, help="ID della previsione aperta da chiudere")
    parser.add_argument("--score", default=None, help="Punteggio finale (es. '2-1' oppure 'VOID')")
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
        res = reconcile_history()
        st = res["stats"]
        yst = res["yesterday_stats"]
        print(
            f"[settle_results] VERIFIED | open={res['open_predictions']} | yesterday({res['history_date']})={res['yesterday_count']} "
            f"({yst['wins']}W-{yst['losses']}L, {yst['net_units']:+.2f}u) "
            f"| Global: WinRate={st['win_rate_pct']}% | ROI={st['simulated_roi_pct']}% | Net={st['net_units']:+.2f}u | Streak={st['current_streak']}"
        )


if __name__ == "__main__":
    main()
