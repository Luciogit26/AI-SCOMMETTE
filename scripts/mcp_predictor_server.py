"""Server MCP locale (FastMCP / stdio) per AI SCOMMETTE — Strategia Giornaliera."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fastmcp import FastMCP

from models import MATCHES_FILE, load_dataset, load_dotenv
from predict_ai import evaluate_match_gemini, evaluate_match_local
from settle_results import settle_single_match

load_dotenv()

mcp = FastMCP(
    name="mcp-soccer-predictor",
    instructions=(
        "Server MCP statistico giornaliero per AI SCOMMETTE. Espone tool per consultare le previsioni di domani (D+1), "
        "lo storico verificato di ieri (D-1), valutare una partita e chiudere gli esiti con aggiornamento di Win Rate, ROI e Streak."
    ),
)


@mcp.tool()
def get_open_bets(target_date: str = "all") -> dict[str, Any]:
    """Restituisce le partite aperte (D+1) filtrate opzionalmente per data YYYY-MM-DD (default: 'all')."""
    normalized = target_date.strip().lower()
    dataset = load_dataset(MATCHES_FILE)
    items = dataset.open_predictions
    if normalized not in {"all", "", "tomorrow"}:
        items = [p for p in items if p.match_date == target_date.strip()]

    return {
        "updated_at": dataset.updated_at,
        "target_date": dataset.target_date,
        "count": len(items),
        "open_predictions": [p.model_dump() for p in items],
    }


@mcp.tool()
def get_yesterday_results() -> dict[str, Any]:
    """Restituisce lo storico verificato del giorno precedente (D-1) con riepilogo di giornata."""
    dataset = load_dataset(MATCHES_FILE)
    return {
        "history_date": dataset.history_date,
        "yesterday_stats": dataset.yesterday_stats.model_dump(),
        "count": len(dataset.history),
        "history": [h.model_dump() for h in dataset.history],
    }


@mcp.tool()
def evaluate_match(match_data: dict[str, Any]) -> dict[str, Any]:
    """Analizza statistiche, forma e quote di un match restituendo ai_pick, ai_confidence_pct, edge_pct e short_rationale."""
    load_dotenv()
    mode = os.getenv("AI_SCOMMETTE_MODE", "auto").lower()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    if mode != "offline" and gemini_key:
        try:
            result = evaluate_match_gemini(match_data, gemini_key, gemini_model)
            result["engine"] = f"gemini:{gemini_model}"
            return result
        except Exception as exc:
            fallback = evaluate_match_local(match_data)
            fallback["engine"] = "local-fallback"
            fallback["warning"] = f"Gemini non disponibile ({exc}), usato motore locale."
            return fallback

    result = evaluate_match_local(match_data)
    result["engine"] = "local-statistical"
    return result


@mcp.tool()
def settle_match(match_id: str, score: str) -> dict[str, Any]:
    """Chiude una previsione aperta con il punteggio finale (es. '2-1' o 'VOID'), calcola WIN/LOSS/VOID e aggiorna le statistiche."""
    return settle_single_match(match_id=match_id, final_score=score)


@mcp.tool()
def get_global_stats() -> dict[str, Any]:
    """Restituisce il riepilogo statistico globale cumulativo e quello di ieri."""
    dataset = load_dataset(MATCHES_FILE)
    return {
        "updated_at": dataset.updated_at,
        "target_date": dataset.target_date,
        "history_date": dataset.history_date,
        "data_source": dataset.data_source,
        "stats": dataset.stats.model_dump(),
        "yesterday_stats": dataset.yesterday_stats.model_dump(),
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
