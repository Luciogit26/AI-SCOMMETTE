/* AI SCOMMETTE — Due Schede: Previsioni di Domani (griglia compatta) + Storico di Ieri (1:1 allineato) */

(function () {
  "use strict";

  const DATA_URLS = ["./data/matches.json", "../data/matches.json"];

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDateTime(isoString) {
    if (!isoString) return "—";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return isoString;
    return new Intl.DateTimeFormat("it-IT", {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  }

  function formatDayLabel(yyyyMmDd) {
    if (!yyyyMmDd) return "—";
    const date = new Date(`${yyyyMmDd}T12:00:00`);
    if (Number.isNaN(date.getTime())) return yyyyMmDd;
    return new Intl.DateTimeFormat("it-IT", {
      weekday: "short",
      day: "2-digit",
      month: "long",
    }).format(date);
  }

  function competitionClass(competition) {
    const c = String(competition || "").toLowerCase();
    if (c.includes("champions")) return "comp-ucl";
    if (c.includes("europa")) return "comp-uel";
    if (c.includes("conference")) return "comp-uecl";
    if (c.includes("serie a")) return "comp-seriea";
    if (c.includes("serie b")) return "comp-serieb";
    if (c.includes("premier")) return "comp-epl";
    if (c.includes("championship")) return "comp-champ";
    if (c.includes("laliga") || c.includes("la liga")) return "comp-laliga";
    if (c.includes("bundesliga")) return "comp-bundes";
    if (c.includes("ligue 1")) return "comp-ligue1";
    if (c.includes("eredivisie")) return "comp-eredivisie";
    if (c.includes("portugal")) return "comp-portugal";
    if (c.includes("süper") || c.includes("super lig")) return "comp-turk";
    if (c.includes("belgian")) return "comp-belg";
    return "";
  }

  function formatSigned(num, suffix) {
    const n = Number(num || 0);
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(suffix === "u" ? 2 : 1)}${suffix}`;
  }

  function renderPredictionCell(item, index, oddsValue) {
    const idxLabel = String(index + 1).padStart(2, "0");
    const odds = Number(oddsValue || item.reference_odds || item.closing_odds || 0);
    const conf = Number(item.ai_confidence_pct || 62);
    const edge = item.edge_pct ?? Number((((conf / 100) * odds - 1) * 100).toFixed(1));
    const edgeClass = edge >= 0 ? "pill-edge-pos" : "pill-edge-neg";
    const compCls = competitionClass(item.competition);

    return `
      <div class="cell-card cell-left">
        <div class="row-top">
          <div class="row-top-left">
            <span class="row-idx">#${idxLabel}</span>
            <span class="comp-badge ${compCls}">${escapeHtml(item.competition)}</span>
          </div>
          <time class="kickoff-time" datetime="${escapeHtml(item.kickoff)}">${escapeHtml(formatDateTime(item.kickoff))}</time>
        </div>
        <div class="left-main">
          <h3 class="match-name" title="${escapeHtml(item.match)}">${escapeHtml(item.match)}</h3>
          <span class="inline-pill">
            <span class="pill-market">${escapeHtml(item.market)}</span>
            <span class="pill-pick">${escapeHtml(item.ai_pick)}</span>
          </span>
          <span class="inline-pill pill-odds">@ ${odds.toFixed(2)}</span>
          <span class="inline-pill ${edgeClass}">${formatSigned(edge, "%")}</span>
        </div>
        <div class="left-bottom">
          <p class="rationale-compact" title="${escapeHtml(item.short_rationale || "")}">${escapeHtml(item.short_rationale || "Analisi statistica pre-match.")}</p>
          <span class="conf-mini">
            <span>${conf}%</span>
            <span class="conf-bar" aria-hidden="true"><span class="conf-fill" style="width:${Math.max(0, Math.min(100, conf))}%"></span></span>
          </span>
        </div>
      </div>
    `;
  }

  function renderYesterdayRow(hist, index) {
    const compCls = competitionClass(hist.competition);
    const status = String(hist.status || "VOID").toUpperCase();
    const stateCls = status === "WIN" ? "state-win" : status === "LOSS" ? "state-loss" : "state-void";
    const badgeCls = status === "WIN" ? "status-win" : status === "LOSS" ? "status-loss" : "status-void";
    const closingOdds = Number(hist.closing_odds || 0);
    const profit =
      hist.profit_units !== undefined && hist.profit_units !== null
        ? Number(hist.profit_units)
        : status === "WIN"
        ? closingOdds - 1
        : status === "LOSS"
        ? -1
        : 0;
    const profitCls = profit > 0 ? "profit-pos" : profit < 0 ? "profit-neg" : "profit-zero";

    const leftCell = renderPredictionCell(hist, index, closingOdds);
    const rightCell = `
      <div class="cell-card cell-right ${stateCls}">
        <div class="row-top">
          <span class="comp-badge ${compCls}">${escapeHtml(hist.competition)}</span>
          <span class="kickoff-time">Verificato: ${escapeHtml(formatDateTime(hist.resolved_at))}</span>
        </div>
        <div class="right-main">
          <h3 class="match-name" title="${escapeHtml(hist.match)}">${escapeHtml(hist.match)}</h3>
          <span class="score-pill">${escapeHtml(hist.final_score)}</span>
          <span class="status-badge ${badgeCls}">${escapeHtml(status)}</span>
          <span class="profit-val ${profitCls}">${formatSigned(profit, "u")}</span>
        </div>
        <div class="right-bottom">
          <span>Pick: <strong>${escapeHtml(hist.ai_pick)}</strong> (${escapeHtml(hist.market)})</span>
          <span>Quota chiusura: <strong>${closingOdds.toFixed(2)}</strong></span>
        </div>
      </div>
    `;

    return `<article class="paired-row">${leftCell}${rightCell}</article>`;
  }

  function renderHeader(data) {
    const stats = data.stats || {};
    const yStats = data.yesterday_stats || stats;

    document.getElementById("meta-target-date").textContent = formatDayLabel(data.target_date);
    document.getElementById("updated-at").textContent = formatDateTime(data.updated_at);

    document.getElementById("stat-total").textContent = String(stats.total_predictions ?? 0);
    document.getElementById("stat-breakdown").textContent =
      `${stats.wins ?? 0}W • ${stats.losses ?? 0}L${stats.voids ? ` • ${stats.voids}V` : ""}`;

    document.getElementById("stat-winrate").textContent = `${Number(stats.win_rate_pct ?? 0).toFixed(1)}%`;

    const roiEl = document.getElementById("stat-roi");
    const roiVal = Number(stats.simulated_roi_pct ?? 0);
    roiEl.textContent = formatSigned(roiVal, "%");
    roiEl.classList.add(roiVal >= 0 ? "kpi-positive" : "kpi-negative");

    const unitsEl = document.getElementById("stat-units");
    const unitsVal = Number(stats.net_units ?? 0);
    unitsEl.textContent = formatSigned(unitsVal, "u");
    unitsEl.classList.add(unitsVal >= 0 ? "kpi-positive" : "kpi-negative");

    const streakEl = document.getElementById("stat-streak");
    const streak = String(stats.current_streak || "0");
    streakEl.textContent = streak;
    if (streak.endsWith("W")) streakEl.classList.add("kpi-positive");
    if (streak.endsWith("L")) streakEl.classList.add("kpi-negative");

    // Labels schede
    const openCount = Array.isArray(data.open_predictions) ? data.open_predictions.length : 0;
    document.getElementById("tab-tomorrow-badge").textContent = `${openCount} gare`;
    document.getElementById("tab-yesterday-badge").textContent = `${yStats.wins ?? 0}W • ${yStats.losses ?? 0}L`;

    document.getElementById("tomorrow-date-label").textContent = formatDayLabel(data.target_date);
    document.getElementById("tomorrow-count-chip").textContent = `${openCount} previsioni`;

    document.getElementById("yesterday-date-label").textContent = formatDayLabel(data.history_date);
    document.getElementById("yesterday-summary-chip").textContent =
      `${yStats.wins ?? 0}W • ${yStats.losses ?? 0}L | ${formatSigned(yStats.net_units ?? 0, "u")} | ROI ${formatSigned(yStats.simulated_roi_pct ?? 0, "%")}`;
  }

  function setupTabs() {
    const btnTomorrow = document.getElementById("tab-btn-tomorrow");
    const btnYesterday = document.getElementById("tab-btn-yesterday");
    const panelTomorrow = document.getElementById("panel-tomorrow");
    const panelYesterday = document.getElementById("panel-yesterday");

    function activate(target) {
      const isTomorrow = target === "tomorrow";
      btnTomorrow.classList.toggle("is-active", isTomorrow);
      btnTomorrow.setAttribute("aria-selected", String(isTomorrow));
      panelTomorrow.classList.toggle("is-active", isTomorrow);
      panelTomorrow.hidden = !isTomorrow;

      btnYesterday.classList.toggle("is-active", !isTomorrow);
      btnYesterday.setAttribute("aria-selected", String(!isTomorrow));
      panelYesterday.classList.toggle("is-active", !isTomorrow);
      panelYesterday.hidden = isTomorrow;
    }

    btnTomorrow.addEventListener("click", () => activate("tomorrow"));
    btnYesterday.addEventListener("click", () => activate("yesterday"));
  }

  async function fetchMatchesJson() {
    let lastError = null;
    for (const url of DATA_URLS) {
      try {
        const res = await fetch(url, { cache: "no-store" });
        if (res.ok) return await res.json();
        lastError = new Error(`HTTP ${res.status} su ${url}`);
      } catch (err) {
        lastError = err;
      }
    }
    throw lastError || new Error("Impossibile caricare matches.json");
  }

  async function init() {
    setupTabs();
    const tomorrowEl = document.getElementById("tomorrow-grid");
    const yesterdayEl = document.getElementById("yesterday-grid");

    try {
      const data = await fetchMatchesJson();
      renderHeader(data);

      const openList = Array.isArray(data.open_predictions) ? data.open_predictions : [];
      const historyList = Array.isArray(data.history) ? data.history : [];

      tomorrowEl.innerHTML = openList.length
        ? openList.map((p, i) => renderPredictionCell(p, i, p.reference_odds)).join("")
        : '<div class="empty-state">Nessuna previsione disponibile per domani.</div>';

      yesterdayEl.innerHTML = historyList.length
        ? historyList.map((h, i) => renderYesterdayRow(h, i)).join("")
        : '<div class="empty-state">Nessun evento verificato per la giornata di ieri.</div>';
    } catch (err) {
      const errHtml = `<div class="empty-state">Errore caricamento dati (${escapeHtml(err.message)}).</div>`;
      tomorrowEl.innerHTML = errHtml;
      yesterdayEl.innerHTML = errHtml;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
