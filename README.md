# AI SCOMMETTE

Portale statico di sola consultazione statistica giornaliera sul calcio (**Editorial Sport Dashboard**), con due schede:
1. **Previsioni di Domani (`D+1`)**: ≥ 15 pronostici incolonnati a sinistra, con spazio destro riservato alla verifica del giorno successivo.
2. **Storico Verificato di Ieri (`D-1`)**: griglia compatta allineata 1:1 (Previsione AI a sinistra, Esito Verificato dello stesso evento a destra).

> **Avvertenza:** *Simulazione algoritmica a scopo statistico - Nessun invito al gioco d'azzardo.*

---

## Struttura del progetto

```text
SCOMMETTE AI/
├── .github/workflows/deploy.yml # Pipeline giornaliera automatica + deploy GitHub Pages
├── .env.example                 # Template chiavi API (Google Gemini + opzionali sportive)
├── requirements.txt             # Dipendenze Python (pydantic, httpx, fastmcp)
├── mcp_config.json              # Configurazione dei 4 server MCP per Antigravity
├── run_pipeline.bat             # Esecuzione rapida locale della pipeline Windows
├── preview_web.bat              # Anteprima locale immediata su http://localhost:8090
├── data/
│   ├── matches.json             # Dataset giornaliero (D+1 previsioni + D-1 storico)
│   └── history_archive.json     # Archivio storico cumulativo per i KPI globali
├── scripts/
│   ├── models.py                # Schema Pydantic + logica deterministica ROI/WinRate/Streak
│   ├── mcp_predictor_server.py  # Server MCP locale (FastMCP / stdio)
│   ├── fetch_matches.py         # Modulo 1: palinsesto D+1 (>= 15 partite, 3 livelli + offline)
│   ├── predict_ai.py            # Modulo 2: pronostici AI in batch (Gemini / locale)
│   ├── settle_results.py        # Modulo 3: chiusura esiti D-1 + archivio cumulativo
│   └── build_site.py            # Modulo 4: validazione ed export verso web/data/matches.json
└── web/                         # Sito statico pubblicato su GitHub Pages
    ├── index.html
    ├── style.css
    ├── app.js
    └── data/matches.json
```

---

## Pubblicazione su GitHub Pages (automatica)

1. Crea un repository vuoto su GitHub (es. `ai-scommette`).
2. Collega il remote e fai push:
   ```powershell
   git remote add origin https://github.com/<TUO-USERNAME>/ai-scommette.git
   git push -u origin main
   ```
3. Su GitHub → **Settings → Pages → Build and deployment → Source**, seleziona **GitHub Actions**.
4. Su GitHub → **Settings → Secrets and variables → Actions**, aggiungi il secret **`GEMINI_API_KEY`** (la tua chiave API Google).
5. Il workflow `.github/workflows/deploy.yml` pubblica subito `web/` e si aggiorna automaticamente ogni mattina alle **08:30 CET** (o manualmente da **Actions → Run workflow**).

---

## Esecuzione locale e MCP

- **Anteprima locale**: doppio clic su `preview_web.bat` (apre `http://localhost:8090`).
- **Pipeline locale**: esegui `run_pipeline.bat`.
- **MCP**: importa `mcp_config.json` in Antigravity (`mcp-filesystem`, `mcp-fetch`, `mcp-git`, `mcp-soccer-predictor`).
