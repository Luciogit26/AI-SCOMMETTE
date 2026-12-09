"""Modulo 2 (Giornaliero): Generazione pronostici AI in batch (Gemini API -> motore statistico locale)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from typing import Any

import httpx

from fetch_matches import SCHEDULE_CACHE
from models import (
    MATCHES_FILE,
    OpenPrediction,
    compute_implied_and_edge,
    load_dataset,
    load_dotenv,
    save_dataset,
)


def evaluate_match_local(match_data: dict[str, Any]) -> dict[str, Any]:
    """Motore statistico deterministico offline: calcola pick, confidenza, edge e motivazione."""
    match_name = str(match_data.get("match", "Home vs Away"))
    competition = str(match_data.get("competition", "European Football"))
    odds = float(match_data.get("reference_odds") or 1.80)
    market = str(match_data.get("market") or "").strip()

    if match_data.get("ai_pick") and match_data.get("ai_confidence_pct") and match_data.get("short_rationale"):
        conf = int(match_data["ai_confidence_pct"])
        implied, edge = compute_implied_and_edge(conf, odds)
        return {
            "market": market or "1X2",
            "ai_pick": str(match_data["ai_pick"]),
            "reference_odds": odds,
            "ai_confidence_pct": conf,
            "implied_prob_pct": implied,
            "edge_pct": edge,
            "short_rationale": str(match_data["short_rationale"]),
        }

    home_form = float(match_data.get("home_form_pts", 10))
    away_form = float(match_data.get("away_form_pts", 8))
    h2h_goals_avg = float(match_data.get("h2h_goals_avg", 2.6))

    seed = int(hashlib.sha256(f"{competition}:{match_name}".encode("utf-8")).hexdigest()[:8], 16)
    implied_raw = (1.0 / odds) * 100.0

    if not market:
        if h2h_goals_avg >= 2.8:
            market = "Under/Over 2.5"
        elif abs(home_form - away_form) >= 4:
            market = "1X2"
        else:
            market = "Gol/NoGol"

    if market == "1X2":
        pick = "1" if home_form >= away_form else "2"
        form_bonus = min(10.0, abs(home_form - away_form) * 1.4)
        conf = int(max(45, min(78, round(implied_raw + 5.0 + form_bonus * 0.4))))
        rationale = (
            f"Rendimento recente favorevole ({home_form:.0f} vs {away_form:.0f} pt nelle ultime 5) "
            f"e quota di riferimento ({odds:.2f}) con valore statistico positivo."
        )
    elif market == "Doppia Chance":
        pick = "1X" if home_form >= away_form else "X2"
        conf = int(max(62, min(84, round(implied_raw + 4.5))))
        rationale = f"Copertura statistica solida in {competition}: equilibrio tattico che riduce la varianza."
    elif market == "Under/Over 2.5":
        pick = "Over 2.5" if (h2h_goals_avg >= 2.65 or seed % 2 == 0) else "Under 2.5"
        conf = int(max(52, min(74, round(implied_raw + 6.0))))
        rationale = f"Media gol attesi ({h2h_goals_avg:.1f}) coerente con lo scenario {pick} rispetto al mercato."
    else:
        market = "Gol/NoGol"
        pick = "Gol" if h2h_goals_avg >= 2.3 else "NoGol"
        conf = int(max(54, min(76, round(implied_raw + 6.5))))
        rationale = f"Produzione offensiva costante in {competition}; profilo coerente con esito {pick}."

    implied, edge = compute_implied_and_edge(conf, odds)
    return {
        "market": market,
        "ai_pick": pick,
        "reference_odds": round(odds, 2),
        "ai_confidence_pct": conf,
        "implied_prob_pct": implied,
        "edge_pct": edge,
        "short_rationale": rationale,
    }


def evaluate_match_gemini(match_data: dict[str, Any], api_key: str, model: str) -> dict[str, Any]:
    """Valutazione singola via Google Gemini API (usata anche dal tool MCP evaluate_match)."""
    batch_res = evaluate_batch_gemini([match_data], api_key, model)
    return batch_res[0]


def evaluate_batch_gemini(fixtures: list[dict[str, Any]], api_key: str, model: str) -> list[dict[str, Any]]:
    """Valuta tutte le 15+ partite in una sola chiamata batch Gemini (risparmia quota API)."""
    prompt = (
        "Agisci come analista quantitativo calcistico. Valuta TUTTE le seguenti partite e restituisci SOLO un array JSON "
        "con lo stesso numero di elementi e nello stesso ordine. Ogni oggetto deve avere: "
        '"id", "market" ("1X2"|"Doppia Chance"|"Under/Over 2.5"|"Gol/NoGol"), '
        '"ai_pick" (es. "1", "1X", "Over 2.5", "Under 2.5", "Gol", "NoGol"), '
        '"reference_odds" (float > 1.1), "ai_confidence_pct" (int 48..82), '
        '"short_rationale" (1 frase tecnica in italiano max 140 caratteri, tono neutro statistico).\n'
        f"Partite: {json.dumps(fixtures, ensure_ascii=False)}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json"},
    }
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(url, params={"key": api_key}, json=body)
        resp.raise_for_status()
        data = resp.json()

    text = ""
    for cand in data.get("candidates", []):
        for part in (cand.get("content") or {}).get("parts", []):
            if "text" in part:
                text += part["text"]

    m = re.search(r"\[.*\]", text, flags=re.DOTALL)
    if not m:
        raise ValueError("Risposta Gemini batch non contiene un array JSON valido.")
    parsed_list = json.loads(m.group(0))

    results: list[dict[str, Any]] = []
    for idx, parsed in enumerate(parsed_list):
        base = fixtures[idx] if idx < len(fixtures) else {}
        odds = float(parsed.get("reference_odds") or base.get("reference_odds") or 1.80)
        conf = int(parsed["ai_confidence_pct"])
        implied, edge = compute_implied_and_edge(conf, odds)
        results.append(
            {
                "id": str(parsed.get("id") or base.get("id") or f"m_{idx + 1}"),
                "market": str(parsed["market"]),
                "ai_pick": str(parsed["ai_pick"]),
                "reference_odds": round(odds, 2),
                "ai_confidence_pct": conf,
                "implied_prob_pct": implied,
                "edge_pct": edge,
                "short_rationale": str(parsed["short_rationale"]).strip(),
            }
        )
    return results


def run_predictions(mode: str | None = None) -> dict[str, Any]:
    load_dotenv()
    resolved_mode = (mode or os.getenv("AI_SCOMMETTE_MODE", "auto")).lower()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    dataset = load_dataset(MATCHES_FILE)
    existing_by_id = {p.id: p.model_dump() for p in dataset.open_predictions}

    if SCHEDULE_CACHE.exists():
        cache = json.loads(SCHEDULE_CACHE.read_text(encoding="utf-8"))
        fixtures = cache.get("fixtures", [])
        source = cache.get("source", "offline-fallback")
        dataset.target_date = cache.get("target_date", dataset.target_date)
    else:
        fixtures = [p.model_dump() for p in dataset.open_predictions]
        source = dataset.data_source

    fixture_ids = {fx["id"] for fx in fixtures}
    # Preserva tutti i pronostici già pubblicati non ancora chiusi (anche se già iniziati/terminati oggi)
    # così settle_results.py potrà chiuderli regolarmente il giorno successivo senza perdite.
    preserved_existing = [
        p.model_dump() for p in dataset.open_predictions if p.id not in fixture_ids
    ]
    existing_in_fixtures = [{**fx, **existing_by_id[fx["id"]]} for fx in fixtures if fx["id"] in existing_by_id]
    new_from_fixtures = [fx for fx in fixtures if fx["id"] not in existing_by_id]
    locked = preserved_existing + existing_in_fixtures
    slots_left = max(0, len(fixtures) - len(locked))
    merged_list = locked + new_from_fixtures[:slots_left]
    merged_list.sort(key=lambda m: str(m.get("kickoff", "")))
    use_gemini = resolved_mode != "offline" and bool(gemini_key) and source != "offline-fallback"

    # Blocca i pronostici già pubblicati (immutabilità pre-match): chiama Gemini solo per le nuove partite
    eval_results: list[dict[str, Any] | None] = [None] * len(merged_list)
    new_indices: list[int] = []
    for idx, m in enumerate(merged_list):
        if m["id"] in existing_by_id and m.get("ai_pick") and m.get("short_rationale"):
            eval_results[idx] = evaluate_match_local(m)
        else:
            new_indices.append(idx)

    if new_indices:
        new_items = [merged_list[i] for i in new_indices]
        if use_gemini:
            try:
                batch_out = evaluate_batch_gemini(new_items, gemini_key, gemini_model)
                if len(batch_out) != len(new_items):
                    raise ValueError("Lunghezza batch Gemini diversa dal numero di partite nuove.")
                for i, ev in zip(new_indices, batch_out):
                    eval_results[i] = ev
            except Exception as exc:
                print(f"[predict_ai] Fallback locale sul batch ({exc})")
                for i in new_indices:
                    eval_results[i] = evaluate_match_local(merged_list[i])
                use_gemini = False
        else:
            for i in new_indices:
                eval_results[i] = evaluate_match_local(merged_list[i])

    updated_predictions: list[OpenPrediction] = []
    for merged, ev in zip(merged_list, eval_results):
        updated_predictions.append(
            OpenPrediction(
                id=str(merged["id"]),
                match_date=str(merged.get("match_date") or dataset.target_date),
                competition=str(merged["competition"]),
                match=str(merged["match"]),
                kickoff=str(merged["kickoff"]),
                market=ev["market"],
                ai_pick=ev["ai_pick"],
                reference_odds=ev["reference_odds"],
                ai_confidence_pct=ev["ai_confidence_pct"],
                implied_prob_pct=ev["implied_prob_pct"],
                edge_pct=ev["edge_pct"],
                short_rationale=ev["short_rationale"],
            )
        )

    dataset.open_predictions = updated_predictions
    dataset.data_source = f"{source}+gemini-batch" if use_gemini else source
    saved = save_dataset(dataset, MATCHES_FILE)
    return {
        "count": len(saved.open_predictions),
        "data_source": saved.data_source,
        "target_date": saved.target_date,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generazione e validazione pronostici AI giornalieri (batch).")
    parser.add_argument("--mode", choices=["auto", "live", "offline"], default=None)
    args = parser.parse_args()

    res = run_predictions(mode=args.mode)
    print(
        f"[predict_ai] OK | pronostici={res['count']} | target_date={res['target_date']} | source={res['data_source']}"
    )


if __name__ == "__main__":
    main()
