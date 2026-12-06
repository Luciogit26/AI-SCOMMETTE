"""Modulo 4: Validazione dataset ed esportazione dei file statici per GitHub Pages (web/)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from models import BASE_DIR, MATCHES_FILE, WEB_DATA_FILE, WEB_DIR, load_dataset

DOCS_DIR = BASE_DIR / "docs"
REQUIRED_WEB_FILES = ["index.html", "style.css", "app.js"]


def build_site() -> dict[str, object]:
    dataset = load_dataset(MATCHES_FILE)

    WEB_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    WEB_DATA_FILE.write_text(
        json.dumps(dataset.model_dump(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    missing = [name for name in REQUIRED_WEB_FILES if not (WEB_DIR / name).exists()]
    if missing:
        raise FileNotFoundError(f"File web mancanti in {WEB_DIR}: {', '.join(missing)}")

    # Sincronizza web/ -> docs/ per deploy immediato su GitHub Pages (branch main /docs)
    if DOCS_DIR.exists():
        shutil.rmtree(DOCS_DIR)
    shutil.copytree(WEB_DIR, DOCS_DIR)

    return {
        "web_dir": str(WEB_DIR),
        "docs_dir": str(DOCS_DIR),
        "exported_json": str(WEB_DATA_FILE),
        "open_predictions": len(dataset.open_predictions),
        "history_entries": len(dataset.history),
        "updated_at": dataset.updated_at,
    }


def main() -> None:
    res = build_site()
    print(
        f"[build_site] OK | open={res['open_predictions']} | history={res['history_entries']} "
        f"| exported={Path(str(res['exported_json'])).name}"
    )


if __name__ == "__main__":
    main()
