"""Modulo 3 (Giornaliero): Chiusura automatica risultati D-1 (via Gemini Grounding o manuale), archivio e metriche."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, timezone
from typing import Any

import httpx

from models import (
    MATCHES_FILE,
    HistoryEntry,
    compute_profit_units,
    evaluate_outcome,
    load_dataset,
    load_dotenv,
    save_dataset,
)


def _fetch_scores_gemini_grounding(
    matches_to_settle: list[dict[str, str]], api_key: str, model: str
) -> dict[str, str]:
    """Recupera i risultati finali ufficiali (90 minuti regolamentari) tramite Gemini + Google Search Grounding."""
    prompt = (
        "Cerca i risultati finali ufficiali (al 90' regolamentare) di queste partite di calcio già concluse. "
        "Rispondi SOLO con un oggetto JSON valido (senza markdown) nel formato "
        '{"id_partita": "H-A"} (es. {"tom_01": "2-1"}). '
        'Usa "VOID" se una partita è stata rinviata/annullata, oppure "PENDING" se non è ancora finita.\n'
        f"Partite: {json.dumps(matches_to_settle, ensure_ascii=False)}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.1},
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

    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        raise ValueError("Gemini Grounding non ha restituito un oggetto JSON valido per i risultati.")
    return json.loads(m.group(0))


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
    """Chiude automaticamente le open_predictions con match_date < oggi se GEMINI_API_KEY è attiva."""
    load_dotenv()
    resolved_mode = (mode or os.getenv("AI_SCOMMETTE_MODE", "auto")).lower()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    dataset = load_dataset(MATCHES_FILE)
    today_iso = date.today().isoformat()
    due = [p for p in dataset.open_predictions if p.match_date < today_iso]
    newly_settled: list[HistoryEntry] = []

    if due and resolved_mode != "offline" and gemini_key:
        payload = [
            {"id": p.id, "match_date": p.match_date, "competition": p.competition, "match": p.match}
            for p in due
        ]
        try:
            scores_map = _fetch_scores_gemini_grounding(payload, gemini_key, gemini_model)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            settled_ids: set[str] = set()
            for pred in due:
                raw_score = str(scores_map.get(pred.id, "")).strip()
                if not raw_score or raw_score.upper() == "PENDING":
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
                dataset.history = newly_settled
                dataset.history_date = max(e.match_date for e in newly_settled)
        except Exception as exc:
            print(f"[settle_results] Avviso auto-settlement Gemini fallito: {exc}")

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
