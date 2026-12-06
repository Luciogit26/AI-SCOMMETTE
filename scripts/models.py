"""Modelli Pydantic e logica deterministica giornaliera (D+1 previsioni, D-1 storico) per AI SCOMMETTE."""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MATCHES_FILE = DATA_DIR / "matches.json"
ARCHIVE_FILE = DATA_DIR / "history_archive.json"
WEB_DIR = BASE_DIR / "web"
WEB_DATA_FILE = WEB_DIR / "data" / "matches.json"


def load_dotenv(env_path: Optional[Path] = None) -> None:
    """Carica variabili da .env senza dipendenze esterne (non sovrascrive env già settate)."""
    path = env_path or (BASE_DIR / ".env")
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def default_tomorrow_iso() -> str:
    return (date.today() + timedelta(days=1)).isoformat()


def default_yesterday_iso() -> str:
    return (date.today() - timedelta(days=1)).isoformat()


class GlobalStats(BaseModel):
    total_predictions: int = 0
    wins: int = 0
    losses: int = 0
    voids: int = 0
    win_rate_pct: float = 0.0
    simulated_roi_pct: float = 0.0
    net_units: float = 0.0
    current_streak: str = "0"


class OpenPrediction(BaseModel):
    id: str
    match_date: str = Field(default_factory=default_tomorrow_iso)
    competition: str
    match: str
    kickoff: str
    market: str
    ai_pick: str
    reference_odds: float = Field(gt=1.0)
    ai_confidence_pct: int = Field(ge=1, le=99)
    implied_prob_pct: Optional[float] = None
    edge_pct: Optional[float] = None
    short_rationale: str


class HistoryEntry(BaseModel):
    id: str
    match_date: str = Field(default_factory=default_yesterday_iso)
    competition: str
    match: str
    kickoff: str
    market: str
    ai_pick: str
    closing_odds: float = Field(gt=1.0)
    ai_confidence_pct: int = Field(default=62, ge=1, le=99)
    implied_prob_pct: Optional[float] = None
    edge_pct: Optional[float] = None
    short_rationale: str = ""
    final_score: str
    status: Literal["WIN", "LOSS", "VOID"]
    profit_units: Optional[float] = None
    resolved_at: str


class MatchesDataset(BaseModel):
    updated_at: str
    strategy: str = "daily"
    target_date: str = Field(default_factory=default_tomorrow_iso)
    history_date: str = Field(default_factory=default_yesterday_iso)
    data_source: str = "offline-fallback"
    stats: GlobalStats
    yesterday_stats: GlobalStats = Field(default_factory=GlobalStats)
    open_predictions: list[OpenPrediction]
    history: list[HistoryEntry]


def compute_implied_and_edge(confidence_pct: int, odds: float) -> tuple[float, float]:
    """Calcola probabilità implicita dalla quota ed Edge/EV% teorico."""
    implied = round((1.0 / odds) * 100.0, 1)
    edge = round(((confidence_pct / 100.0) * odds - 1.0) * 100.0, 1)
    return implied, edge


def parse_score(score: str) -> tuple[int, int]:
    """Estrae (gol_casa, gol_trasferta) da stringhe tipo '2-1' o '2 - 1'."""
    m = re.match(r"^\s*(\d+)\s*[-:]\s*(\d+)\s*$", score.strip())
    if not m:
        raise ValueError(f"Formato risultato non valido: '{score}'. Atteso 'H-A' (es. '2-1').")
    return int(m.group(1)), int(m.group(2))


def evaluate_outcome(market: str, ai_pick: str, score: str) -> Literal["WIN", "LOSS", "VOID"]:
    """Valuta in modo deterministico l'esito di una previsione dato il punteggio finale."""
    normalized_score = score.strip().upper()
    if normalized_score in {"VOID", "POSTPONED", "CANCELLED", "ABANDONED", "N/A"}:
        return "VOID"

    home, away = parse_score(score)
    total = home + away
    pick = ai_pick.strip().upper()

    if pick == "1":
        return "WIN" if home > away else "LOSS"
    if pick == "X":
        return "WIN" if home == away else "LOSS"
    if pick == "2":
        return "WIN" if away > home else "LOSS"
    if pick == "1X":
        return "WIN" if home >= away else "LOSS"
    if pick == "X2":
        return "WIN" if away >= home else "LOSS"
    if pick == "12":
        return "WIN" if home != away else "LOSS"

    m_uo = re.match(r"^(OVER|UNDER)\s+(\d+(?:\.\d+)?)$", pick)
    if m_uo:
        direction, line_str = m_uo.group(1), m_uo.group(2)
        line = float(line_str)
        if total == line:
            return "VOID"
        if direction == "OVER":
            return "WIN" if total > line else "LOSS"
        return "WIN" if total < line else "LOSS"

    if pick in {"GOL", "GG", "BTTS", "BTTS YES"}:
        return "WIN" if (home > 0 and away > 0) else "LOSS"
    if pick in {"NOGOL", "NG", "NO GOL", "BTTS NO"}:
        return "WIN" if (home == 0 or away == 0) else "LOSS"

    raise ValueError(f"Pick non supportato per market='{market}': '{ai_pick}'")


def compute_profit_units(status: Literal["WIN", "LOSS", "VOID"], odds: float) -> float:
    if status == "WIN":
        return round(odds - 1.0, 2)
    if status == "LOSS":
        return -1.0
    return 0.0


def compute_stats_for_entries(entries: list[HistoryEntry]) -> GlobalStats:
    ordered = sorted(entries, key=lambda h: h.resolved_at, reverse=True)
    wins = losses = voids = 0
    net_units = 0.0

    for item in ordered:
        status = evaluate_outcome(item.market, item.ai_pick, item.final_score)
        profit = compute_profit_units(status, item.closing_odds)
        if status == "WIN":
            wins += 1
        elif status == "LOSS":
            losses += 1
        else:
            voids += 1
        net_units += profit

    settled_non_void = wins + losses
    total = len(ordered)
    win_rate = round((wins / settled_non_void) * 100.0, 1) if settled_non_void > 0 else 0.0
    roi = round((net_units / settled_non_void) * 100.0, 1) if settled_non_void > 0 else 0.0

    streak_char = ""
    streak_count = 0
    for item in ordered:
        if item.status == "VOID":
            continue
        ch = "W" if item.status == "WIN" else "L"
        if not streak_char:
            streak_char = ch
            streak_count = 1
        elif ch == streak_char:
            streak_count += 1
        else:
            break

    return GlobalStats(
        total_predictions=total,
        wins=wins,
        losses=losses,
        voids=voids,
        win_rate_pct=win_rate,
        simulated_roi_pct=roi,
        net_units=round(net_units, 2),
        current_streak=f"{streak_count}{streak_char}" if streak_count > 0 else "0",
    )


def load_archive(path: Path = ARCHIVE_FILE) -> list[HistoryEntry]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [HistoryEntry.model_validate(item) for item in raw]


def sync_archive(entries: list[HistoryEntry], path: Path = ARCHIVE_FILE) -> list[HistoryEntry]:
    """Unisce le voci correnti di storico nell'archivio cumulativo senza duplicati."""
    by_id: dict[str, HistoryEntry] = {e.id: e for e in load_archive(path)}
    for entry in entries:
        by_id[entry.id] = entry
    merged = sorted(by_id.values(), key=lambda h: h.resolved_at, reverse=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps([e.model_dump() for e in merged], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(path)
    return merged


def recompute_dataset(dataset: MatchesDataset, use_archive: bool = True) -> MatchesDataset:
    """Normalizza campi derivati, sincronizza l'archivio cumulativo e ricalcola stats globali e di ieri."""
    for pred in dataset.open_predictions:
        implied, edge = compute_implied_and_edge(pred.ai_confidence_pct, pred.reference_odds)
        pred.implied_prob_pct = implied
        pred.edge_pct = edge

    dataset.history.sort(key=lambda h: h.resolved_at, reverse=True)
    for item in dataset.history:
        item.status = evaluate_outcome(item.market, item.ai_pick, item.final_score)
        item.profit_units = compute_profit_units(item.status, item.closing_odds)
        implied, edge = compute_implied_and_edge(item.ai_confidence_pct, item.closing_odds)
        item.implied_prob_pct = implied
        item.edge_pct = edge

    dataset.yesterday_stats = compute_stats_for_entries(dataset.history)

    if use_archive:
        all_history = sync_archive(dataset.history)
        dataset.stats = compute_stats_for_entries(all_history)
    else:
        dataset.stats = dataset.yesterday_stats

    return dataset


def load_dataset(path: Path = MATCHES_FILE, use_archive: bool = True) -> MatchesDataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    dataset = MatchesDataset.model_validate(raw)
    return recompute_dataset(dataset, use_archive=use_archive)


def save_dataset(dataset: MatchesDataset, path: Path = MATCHES_FILE) -> MatchesDataset:
    dataset = recompute_dataset(dataset, use_archive=True)
    dataset.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(dataset.model_dump(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(path)
    return dataset
