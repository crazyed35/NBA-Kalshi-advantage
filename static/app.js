"use strict";
/* NBA Kalshi Edge - front end. All data rendered with textContent / createElement (no innerHTML of API data). */

const STAT_LABEL = { pts: "Points", reb: "Rebounds", ast: "Assists", fg3m: "Threes", pra: "Pts+Reb+Ast", pr: "Pts+Reb", pa: "Pts+Ast", ra: "Reb+Ast" };
const STAT_SHORT = { pts: "PTS", reb: "REB", ast: "AST", fg3m: "3PM", pra: "PRA", pr: "PR", pa: "PA", ra: "RA" };
const KIND_LABEL = { winner: "Winner", spread: "Spread", total: "Total" };

const S = {
  board: null, tab: "props",
  minEv: { props: "0.04", games: "0" },   // remembered per tab: game markets track the sportsbook line closely
  sort: { props: { key: "ev", asc: false }, games: { key: "ev", asc: false }, gaps: { key: "abs_gap_pct", asc: false } },
};

/* ---------- helpers ---------- */
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return n;
}
const svgEl = (tag, attrs) => { const n = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v); return n; };
const pct = (x, d = 0) => x == null ? "–" : (100 * x).toFixed(d) + "%";
const cents = (x) => x == null ? "–" : (x >= 0 ? "+" : "−") + Math.abs(100 * x).toFixed(1) + "¢";
const price = (x) => x == null ? "–" : Math.round(100 * x) + "¢";
const signed = (x, d = 1) => x == null ? "–" : (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(d);
const timeShort = (iso) => { try { return new Date(iso).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }); } catch { return ""; } };
const $ = (id) => document.getElementById(id);

/* ---------- data ---------- */
/* The last board is kept in this browser (Cache Storage), so a return visit draws instantly from it while the
   free server wakes up and fresh odds load. It's clearly marked as a saved copy until the live board arrives. */
const SNAP = { cache: "board-snapshot-v1", url: "/__board_snapshot", maxAge: 18 * 3600e3, saved: 0 };
async function showSnapshot() {
  try {
    if (!("caches" in window) || S.board) return;
    const hit = await (await caches.open(SNAP.cache)).match(SNAP.url);
    if (!hit || S.board) return;
    const j = await hit.json();
    const age = Date.now() - Date.parse(j.generated_at);
    if (!(age < SNAP.maxAge) || S.board) return;
    S.board = j; S.snapshot = true;
    $("status-text").textContent = `Saved copy from ${Math.max(1, Math.round(age / 60000))}m ago · getting fresh odds…`;
    document.body.classList.add("is-snapshot");
    fillDayFilter(); fillGameFilter(); render();
  } catch {}
}
function saveSnapshot(j) {
  if (!("caches" in window) || Date.now() - SNAP.saved < 5 * 60e3) return;
  SNAP.saved = Date.now();
  setTimeout(() => caches.open(SNAP.cache).then((c) => c.put(SNAP.url, new Response(JSON.stringify(j), { headers: { "Content-Type": "application/json" } }))).catch(() => {}), 1500);
}

function statusLine(age, building, error) {
  $("status-text").textContent = `Updated ${age < 60 ? age + "s" : Math.round(age / 60) + "m"} ago · ${S.board.market_count} prop markets` + (building ? " · refreshing…" : "") + (error ? " · last refresh failed" : "");
}

async function load() {
  try {
    // "no-cache" = revalidate: if the board hasn't changed since our copy, the server answers 304 with no body
    const r = await fetch("/api/board", { cache: "no-cache" });
    if (r.status === 202) {
      const j = await r.json();
      if (!S.snapshot) $("status-text").textContent = j.error ? "Error: " + j.error : "Server just woke up: loading today's odds (about 20s)…";
      setTimeout(load, 3000);
      return;
    }
    if (!r.ok) throw new Error("HTTP " + r.status);
    const age = +(r.headers.get("X-Stale-Seconds") || 0), building = r.headers.get("X-Building") === "1", error = r.headers.get("X-Error") || null;
    const etag = r.headers.get("ETag");
    if (S.board && !S.snapshot && etag && etag === S.etag) { statusLine(age, building, error); return; }   // nothing new
    const j = await r.json();
    if (j.status === "building") { setTimeout(load, 3000); return; }       // older server version
    Object.assign(j, { stale_seconds: j.stale_seconds ?? age, building: j.building ?? building, error: j.error ?? error });
    S.board = j; S.snapshot = false; S.etag = etag;
    document.body.classList.remove("is-snapshot");
    saveSnapshot(j);
    statusLine(j.stale_seconds, j.building, j.error);
    fillDayFilter(); fillGameFilter();
    if (typeof PickLog !== "undefined") { PickLog.record(j); PickLog.check().then((c) => { if (c && (S.tab === "picks" || S.tab === "gamepicks")) render(); }); }
    render();
  } catch (e) {
    if (!S.snapshot) $("status-text").textContent = "Can't reach server";
    else setTimeout(load, 5000);
  }
}

const dayKey = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const dayLabel = (key) => { const [y, m, d] = key.split("-").map(Number); return new Date(y, m - 1, d).toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" }); };
const clock = (iso) => { try { return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); } catch { return ""; } };

function boardGames() {
  // every game with a market: label -> tip time
  const games = new Map();
  for (const o of [...S.board.opportunities, ...(S.board.game_opportunities || [])]) if (!games.has(o.game)) games.set(o.game, o.game_time);
  return games;
}

function fillDayFilter() {
  const sel = $("f-day"), cur = sel.value;
  const days = new Map();
  for (const t of boardGames().values()) { const k = dayKey(t); days.set(k, (days.get(k) || 0) + 1); }
  const keys = [...days.keys()].filter(Boolean).sort();
  sel.replaceChildren(el("option", { value: "", text: "All days" }),
    ...keys.map((k) => el("option", { value: k, text: `${dayLabel(k)} (${days.get(k)} game${days.get(k) === 1 ? "" : "s"})` })));
  // until someone picks a day themselves, show just today's games (or the next day with games, if none today)
  // the earliest day that still has a game you'd see: one that hasn't started, or a live one when
  // "Show live" is ticked (so after midnight the games still in progress aren't skipped)
  if (!S.dayChosen) {
    const live = $("f-live").checked;
    const open = (S.board.games || []).filter((g) => !g.live || live).map((g) => dayKey(g.time)).filter((k) => days.has(k)).sort();
    const today = dayKey(new Date().toISOString());
    sel.value = open[0] || (days.has(today) ? today : (keys.find((k) => k >= today) || ""));
  } else sel.value = days.has(cur) || cur === "" ? cur : "";
}

function fillGameFilter() {
  // games on the chosen day (or all), in tip-off order
  const sel = $("f-game"), cur = sel.value, day = $("f-day").value;
  const games = [...boardGames()].filter(([, t]) => !day || dayKey(t) === day).sort((a, b) => new Date(a[1]) - new Date(b[1]));
  sel.replaceChildren(el("option", { value: "", text: day ? "All games that day" : "All games" }),
    ...games.map(([g, t]) => el("option", { value: g, text: `${g} · ${day ? clock(t) : timeShort(t)}` })));
  sel.value = games.some(([g]) => g === cur) ? cur : "";
}

function filters() {
  return { day: $("f-day").value, game: $("f-game").value, stat: $("f-stat").value, kind: $("f-kind").value, ev: parseFloat($("f-ev").value),
           grade: $("f-grade").value, side: $("f-side").value, inj: $("f-inj").value, live: $("f-live").checked, q: $("f-q").value.trim().toLowerCase() };
}

function sortRows(rows, sort) {
  const k = sort.key, m = sort.asc ? 1 : -1;
  return rows.slice().sort((a, b) => {
    const x = a[k], y = b[k];
    if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * m;
  });
}

/* ---------- table builder ---------- */
function table(cols, rows, sortState, onRow) {
  const head = el("tr", null, cols.map((c) => {
    const th = el("th", { class: (c.num ? "num " : "") + (c.hideSm ? "hide-sm " : "") + (sortState && sortState.key === c.key ? "sorted" + (sortState.asc ? " asc" : "") : ""), text: c.label, title: c.title || null });
    if (sortState && c.key) th.addEventListener("click", () => { sortState.asc = sortState.key === c.key ? !sortState.asc : false; sortState.key = c.key; render(); });
    return th;
  }));
  const body = el("tbody", null, rows.map((r) => {
    const tr = el("tr", { tabindex: "0" }, cols.map((c) => el("td", { class: (c.num ? "num " : "") + (c.hideSm ? "hide-sm" : "") }, c.render(r))));
    if (onRow) { tr.addEventListener("click", () => onRow(r)); tr.addEventListener("keydown", (e) => { if (e.key === "Enter") onRow(r); }); }
    return tr;
  }));
  return el("div", { class: "table-wrap" }, el("table", null, el("thead", null, head), body));
}

const sideCell = (r) => {
  const prop = r.stat && STAT_SHORT[r.stat];
  return el("span", { style: "white-space:nowrap", title: prop ? (r.side === "YES" ? "Over: buy YES on Kalshi" : "Under: buy NO on Kalshi") : null },
    el("span", { class: "side " + r.side, text: prop ? (r.side === "YES" ? "OVER" : "UNDER") : r.side }),
    prop ? ` ${r.side} @ ` : " @ ", el("span", { class: "num", text: price(r.price) }));
};
const evCell = (r) => el("span", { class: r.ev > 0 ? "pos" : "neg", text: cents(r.ev) });
const gradeCell = (r) => el("span", { class: "grade " + r.grade, text: r.grade, title: "A: strong data · B: ok · C: thin data, injury, or no sportsbook line" });
const notesCell = (r) => el("div", { class: "chips" }, (r.notes || []).map((n) => el("span", { class: "chip" + (/injury|missing|differs|volatile|only|far from/.test(n) ? " warn" : ""), text: n })));

function spark(values, k) {
  const vals = (values || []).slice(0, 10).reverse();
  const max = Math.max(k * 1.4, ...vals, 1);
  return el("span", { class: "spark", title: vals.join(", ") + ` (line ${k}+)` },
    vals.map((v) => el("i", { class: v >= k ? "hit" : "", style: `height:${Math.max(2, 22 * v / max)}px` })));
}

/* ---------- injury status ---------- */
const STATUS_ABBR = { OUT: "OUT", SUSPENDED: "SUSP", DOUBTFUL: "D", QUESTIONABLE: "Q", "DAY-TO-DAY": "DTD", GTD: "GTD", PROBABLE: "P" };
const statusClass = (label, p) => label === "OUT" || label === "SUSPENDED" || p === 0 ? "out" : label === "DOUBTFUL" || p < 0.35 ? "doubt" : p < 0.9 ? "ques" : "prob";
function statusBadge(st, long) {
  if (!st) return null;
  const abbr = STATUS_ABBR[st.label] || st.label;
  return el("span", { class: "inj " + statusClass(st.label, st.p_play), title: `${st.label}: our call ${pct(st.p_play)} to play (${st.call})${st.reasons ? "\n" + st.reasons.join(" · ") : ""}` },
    long ? `${st.label} · ${pct(st.p_play)} to play` : abbr);
}
const injOwn = (o) => o.status && o.status.p_play < 0.95;
const injDep = (o) => o.depends && o.depends.needs;
const injOk = (o, mode) => !mode || !((mode === "hide-own" || mode === "hide-both") && injOwn(o)) && !((mode === "hide-dep" || mode === "hide-both") && injDep(o));

/* ---------- views ---------- */
function propRows() {
  const f = filters();
  return S.board.opportunities.filter((o) =>
    (f.live || !o.live) && (!f.day || dayKey(o.game_time) === f.day) && (!f.game || o.game === f.game) && (!f.stat || o.stat === f.stat) && o.ev >= f.ev && (!f.side || o.side === f.side) && injOk(o, f.inj) &&
    f.grade.includes(o.grade) && (!f.q || (o.player + " " + o.team + " " + o.opp).toLowerCase().includes(f.q)));
}

function renderProps() {
  const rows = sortRows(propRows(), S.sort.props).map((o) => ({ ...o, side_prob: o.side === "YES" ? o.fair_prob : 1 - o.fair_prob,
    dk_side: o.book_prob == null ? null : (o.side === "YES" ? o.book_prob : 1 - o.book_prob), kelly_q: o.kelly / 4 }));
  const cols = [
    { label: "Player", key: "player", render: (r) => el("div", null, el("div", { class: "primary" }, r.player, " ", statusBadge(r.status),
          injDep(r) ? el("span", { class: "inj dep", title: r.notes.find((n) => n.startsWith("edge needs")) || "", text: r.depends.needs === "sit" ? "⚠ needs teammate out" : "⚠ needs teammate in" }) : null),
        el("div", { class: "secondary" }, `${r.team} ${r.home ? "vs" : "@"} ${r.opp} · ${timeShort(r.game_time)}`, r.live ? el("span", { class: "live-tag", text: r.game_status || "LIVE" }) : null)) },
    { label: "Market", key: "threshold", render: (r) => el("span", { class: "primary", text: `${STAT_SHORT[r.stat]} ${r.threshold}+` }) },
    { label: "Bet", key: "side", render: sideCell },
    { label: "Fair", key: "side_prob", num: true, title: "Fair probability for the side shown (mostly DraftKings, plus the model)", render: (r) => pct(r.side_prob) },
    { label: "DK", key: "dk_side", num: true, hideSm: true, title: "DraftKings' no-vig probability for the side shown", render: (r) => r.dk_side == null ? "–" : pct(r.dk_side) },
    { label: "Proj", key: "proj_mean", num: true, hideSm: true, title: "Projected average", render: (r) => r.proj_mean.toFixed(1) },
    { label: "Edge", key: "edge", num: true, hideSm: true, title: "Fair probability minus price", render: (r) => pct(r.edge, 1) },
    { label: "EV / $1", key: "ev", num: true, title: "Expected profit per contract after Kalshi's taker fee", render: evCell },
    { label: "¼ Kelly", key: "kelly_q", num: true, hideSm: true, title: "Quarter-Kelly stake as share of bankroll", render: (r) => pct(r.kelly_q, 1) },
    { label: "Last 10", key: "hit_l10", hideSm: true, title: "Recent games vs this line (blue = cleared)", render: (r) => spark(r.recent, r.threshold) },
    { label: "Grade", key: "grade", render: gradeCell },
    { label: "Notes", render: notesCell, hideSm: true },
  ];
  $("view-props").replaceChildren(rows.length ? table(cols, rows, S.sort.props, openProp) :
    el("div", { class: "table-wrap empty", text: S.board.opportunities.length ? "No props match these filters. Try lowering Min EV or showing live games." : "No open Kalshi player props right now. Kalshi usually lists the next slate in the morning." }));
  summaryTiles(rows, "props");
}

function gameRows() {
  const f = filters();
  return (S.board.game_opportunities || []).filter((o) =>
    (f.live || !o.live) && (!f.day || dayKey(o.game_time) === f.day) && (!f.game || o.game === f.game) && (!f.kind || o.kind === f.kind) && o.ev >= f.ev &&
    f.grade.includes(o.grade) && (!f.q || (o.game + " " + (o.team || "")).toLowerCase().includes(f.q)));
}

function renderGames() {
  const rows = sortRows(gameRows(), S.sort.games).map((o) => ({ ...o, side_prob: o.side === "YES" ? o.fair_prob : 1 - o.fair_prob, kelly_q: o.kelly / 4 }));
  const cols = [
    { label: "Game", key: "game", render: (r) => el("div", null, el("div", { class: "primary", text: r.game }),
        el("div", { class: "secondary" }, timeShort(r.game_time), r.live ? el("span", { class: "live-tag", text: r.game_status || "LIVE" }) : null)) },
    { label: "Market", key: "kind", render: (r) => el("div", null, el("div", { class: "primary", text: r.title }), el("div", { class: "secondary", text: KIND_LABEL[r.kind] })) },
    { label: "Bet", key: "side", render: sideCell },
    { label: "Fair", key: "side_prob", num: true, title: "Fair probability for the side shown", render: (r) => pct(r.side_prob) },
    { label: "Basis", key: "basis", hideSm: true, render: (r) => el("span", { class: "secondary", text: r.basis }) },
    { label: "Edge", key: "edge", num: true, hideSm: true, render: (r) => pct(r.edge, 1) },
    { label: "EV / $1", key: "ev", num: true, render: evCell },
    { label: "¼ Kelly", key: "kelly_q", num: true, hideSm: true, render: (r) => pct(r.kelly_q, 1) },
    { label: "Grade", key: "grade", render: gradeCell },
    { label: "Notes", render: notesCell, hideSm: true },
  ];
  $("view-games").replaceChildren(rows.length ? table(cols, rows, S.sort.games, openGame) :
    el("div", { class: "table-wrap empty", text: "No game markets match these filters. Games without a sportsbook line are grade C (choose Grade: All to see them)." }));
  summaryTiles(rows, "games");
}

function renderGaps() {
  const f = filters();
  const all = S.board.line_gaps || [];
  const rows = sortRows(all.filter((r) => (f.live || !r.live) && (!f.day || dayKey(r.game_time) === f.day) &&
      (!f.game || r.game === f.game) && (!f.stat || r.stat === f.stat) && (!f.side || r.lean === f.side) &&
      (!f.q || (r.player + " " + r.team + " " + r.opp).toLowerCase().includes(f.q)))
    .map((r) => ({ ...r, abs_gap: Math.abs(r.gap), abs_gap_pct: Math.abs(r.gap_pct), best_ev: r.best ? r.best.ev : null })), S.sort.gaps);
  const fmt = (x) => x.toFixed(1);
  const cols = [
    { label: "Player", key: "player", render: (r) => el("div", null, el("div", { class: "primary", text: r.player }),
        el("div", { class: "secondary" }, `${r.team} ${r.home ? "vs" : "@"} ${r.opp} · ${timeShort(r.game_time)}`)) },
    { label: "Market", key: "stat", render: (r) => el("span", { class: "primary", text: STAT_LABEL[r.stat] }) },
    { label: "DraftKings line", key: "dk_line", num: true, title: "Where DraftKings' prices put a 50/50 over/under (posted line and prices underneath)",
      render: (r) => el("div", null, el("div", { text: fmt(r.dk_line) }), r.dk_posted != null ? el("div", { class: "secondary", text: `posted ${r.dk_posted} (o ${r.dk_over} / u ${r.dk_under})` }) : el("div", { class: "secondary", text: "from milestone ladder" })) },
    { label: "Kalshi line", key: "kalshi_line", num: true, title: "Where Kalshi's ladder (mid prices) puts a 50/50 over/under", render: (r) => fmt(r.kalshi_line) },
    { label: "Gap", key: "abs_gap", num: true, title: "Kalshi line minus DraftKings line", render: (r) => el("span", { class: Math.abs(r.gap) >= 0.5 ? (r.gap > 0 ? "neg" : "pos") : "", text: (r.gap > 0 ? "+" : "") + fmt(r.gap) }) },
    { label: "Leans", key: "lean", title: "Kalshi line above DraftKings: Kalshi's overs are overvalued, so the under (NO) tends to be cheap. Below: the over (YES) tends to be cheap.",
      render: (r) => el("span", { style: "white-space:nowrap" }, el("span", { class: "side " + r.lean, text: r.lean === "NO" ? "UNDER" : "OVER" }), ` (${r.lean})`) },
    { label: "Best Kalshi bet that way", key: "best_ev", num: true, title: "Best-EV Kalshi rung on the side the gap leans toward", render: (r) => !r.best ? "–" : el("div", null,
        el("div", null, `${STAT_SHORT[r.stat]} ${r.best.threshold}+ ${r.best.side} @ ${price(r.best.price)}`),
        el("div", { class: r.best.ev > 0 ? "pos" : "neg", text: cents(r.best.ev) + " EV" })) },
  ];
  const openBest = (r) => { const o = r.best && S.board.opportunities.find((x) => x.ticker === r.best.ticker && x.side === r.best.side); if (o) openProp(o); };
  $("view-gaps").replaceChildren(
    el("p", { class: "secondary", text: "Each row compares where DraftKings and Kalshi put a player's 50/50 line. If Kalshi's line is higher (red gap), Kalshi's overs are overvalued, so the under (buy NO) tends to be cheap; if lower (green), the over (buy YES) tends to be cheap. Use the Bet filter to show only unders. The EV on every Kalshi rung already accounts for this; this view just shows the gap directly. Gaps under half a point are usually noise. Click a row for the full ladder." }),
    rows.length ? table(cols, rows, S.sort.gaps, openBest) : el("div", { class: "table-wrap empty", text: all.length ? "No rows match these filters." : "No players with both a DraftKings line and a priced Kalshi ladder right now." }));
  $("summary").replaceChildren();
}

function renderArbs() {
  const f = filters();
  const arbs = (S.board.arbs || []).filter((a) => !f.q || a.player.toLowerCase().includes(f.q));
  const cols = [
    { label: "Player / game", render: (r) => el("span", { class: "primary", text: r.player }) },
    { label: "Market", render: (r) => STAT_LABEL[r.stat] || KIND_LABEL[r.stat] || r.stat },
    { label: "Buy YES", render: (r) => `${r.yes_threshold}${typeof r.yes_threshold === "number" ? "+" : ""} @ ${price(r.yes_ask)}` },
    { label: "Buy NO", render: (r) => `${r.no_threshold}${typeof r.no_threshold === "number" ? "+" : ""} @ ${price(r.no_ask)}` },
    { label: "Cost incl. fees", num: true, render: (r) => "$" + r.cost.toFixed(2) },
    { label: "Locked profit", num: true, render: (r) => el("span", { class: "pos", text: cents(r.locked_profit) }) },
  ];
  const mono = S.board.monotonic_violations || [];
  $("view-arbs").replaceChildren(...[
    el("p", { class: "secondary", text: "A lock pays at least $1 in every outcome for less than $1 after fees: YES on a lower line plus NO on a higher line of the same ladder (pays $2 if the result lands between them), or YES on both teams to win. Check order-book depth before trading; these close fast." }),
    arbs.length ? table(cols, arbs, null, null) : el("div", { class: "table-wrap empty", text: "No locked arbitrage right now." }),
    mono.length ? el("h3", { text: `Ladder pricing out of order (${mono.length})` }) : null,
    mono.length ? table([
      { label: "Player", render: (r) => r.player }, { label: "Market", render: (r) => STAT_LABEL[r.stat] },
      { label: "Lower line YES ask", num: true, render: (r) => price(r.low_yes_ask) }, { label: "Higher line YES bid", num: true, render: (r) => price(r.high_yes_bid) },
    ], mono, null, null) : null].filter(Boolean));
  $("summary").replaceChildren();
}

function summaryTiles(rows, kind) {
  const pos = rows.filter((r) => r.ev > 0);
  const best = pos[0] ? pos.reduce((a, b) => (b.ev > a.ev ? b : a)) : null;
  const avg = pos.length ? pos.reduce((s, r) => s + r.ev, 0) / pos.length : null;
  const tile = (k, v, d) => el("div", { class: "tile" }, el("div", { class: "k", text: k }), el("div", { class: "v", text: v }), d ? el("div", { class: "d", text: d }) : null);
  $("summary").replaceChildren(
    tile(kind === "props" ? "Props shown" : "Markets shown", String(rows.length), "after filters"),
    tile("Best EV", best ? cents(best.ev) : "–", best ? (kind === "props" ? `${best.player} ${STAT_SHORT[best.stat]} ${best.threshold}+ ${best.side}` : `${best.title} ${best.side}`) : ""),
    tile("Average EV (positive)", avg == null ? "–" : cents(avg), "per $1 contract"),
    tile("Locked arbitrage", String((S.board.arbs || []).length), "see Arbitrage tab"),
  );
}

function renderAbout() {
  const p = (t) => el("p", { text: t }), li = (t) => el("li", { text: t });
  $("view-about").replaceChildren(
    el("h3", { text: "Player props" }),
    el("ul", null,
      li("Per-minute rates from recency-weighted game logs (this season, plus last season at a discount)."),
      li("Projected minutes, trimmed for blowout risk when the spread is large."),
      li("Game environment: Vegas implied team total for points; PBPStats pace for the rest."),
      li("Opponent: team-level rates allowed per 100 possessions. Defense vs. position (PG/SG/SF/PF/C) is shown in the player view for reference; in backtests it did not beat the team-level adjustment, mainly because splitting each defense five ways leaves too few games per cell."),
      li("Injuries: when rotation teammates are out, their share of points, rebounds, assists and threes is redistributed (fitted on 2025-26: players absorb about two-thirds of a proportional share)."),
      li("Each stat gets a negative-binomial distribution whose spread comes from the player's own game-to-game variation, giving P(N+) for every ladder rung."),
      li("DraftKings: their player-prop prices (over/under plus the N+ milestone ladder, via ESPN) with the vig removed. Fair value = 90% DraftKings + 10% model. In a walk-forward backtest DraftKings' lines beat the model on every stat, and when the two disagreed the results sided with DraftKings, so most real edges are Kalshi lagging the sportsbook. Props with no DraftKings line are model-only and graded C (not alerted)."),
      li("Lineups: RotoWire's expected/confirmed starting fives and play probabilities (0-100%) replace ESPN's injury statuses where RotoWire lists a player, since RotoWire updates faster.")),
    p("Backtest (walk-forward, 2026-27, Kalshi ladder rungs): 6-7% lower Brier score than each player's last-10 hit rate, and calibrated within about 1.5 points from 5% to 95%."),
    el("h3", { text: "Game lines" }),
    p("Fair value is the sportsbook line (the DraftKings moneyline with the vig removed for winners; the spread and total with fitted error widths otherwise). In backtests the closing line beat every blend with our own model, so the edge here is Kalshi drifting from the sportsbook price. Our ratings model (box-score team ratings + home court + rest + altitude + injuries) is used when no line is posted yet (grade C) and to flag games where it disagrees with the line by 4+ points, usually a sign of injury news."),
    el("h3", { text: "Reading the board" }),
    el("ul", null,
      li("Overs and unders: every Kalshi prop is \"N or more\". Buying YES is the over; buying NO is the under. The site picks whichever side is underpriced, and the Bet filter shows only overs or only unders."),
      li("Every bet listed is a Kalshi contract. DraftKings and RotoWire are only inputs to the fair price, never something to bet."),
      li("Edge = fair probability minus the price you pay. EV = expected profit per $1 contract after Kalshi's taker fee."),
      li("¼ Kelly = a conservative stake size as a share of bankroll. Full Kelly is too aggressive for model estimates."),
      li("Grade A/B/C reflects data quality: sample size, minutes stability, injury status, and whether a sportsbook line exists."),
      li("Live / started games are hidden by default: the model is pregame only."),
      li("Our picks: per game, up to three favorites (positive EV, grade A/B, several separate signals agreeing, with the reasons listed) and the five best-EV lines."),
      li("Matchups: each defense vs each position (per game and NBA rank), vs each shot type, and pick-and-roll rates, built from ESPN play-by-play. Pick-and-roll is estimated from shot labels because ESPN doesn't tag it. In backtests position splits and shot-type matchups add little beyond team-level opponent numbers, so they're used lightly (shot types) or shown for context (positions).")),
    p("Not financial advice. Kalshi prices move fast around injury news; re-check before trading."));
  $("summary").replaceChildren();
}

function render() {
  if (!S.board) return;
  const t = S.tab;
  for (const v of ["props", "picks", "games", "gamepicks", "injuries", "matchups", "gaps", "arbs", "bets", "about"]) $("view-" + v).hidden = v !== t;
  $("filters").hidden = t === "about" || t === "bets";
  $("f-stat-wrap").hidden = t !== "props" && t !== "gaps";
  $("f-side-wrap").hidden = t !== "props" && t !== "gaps";
  $("f-ev-wrap").hidden = t === "gaps" || t === "injuries";
  $("f-inj-wrap").hidden = t !== "props";
  const simple = t === "injuries" || t === "picks" || t === "matchups" || t === "gamepicks";
  for (const id of ["f-stat-wrap", "f-side-wrap", "f-ev-wrap"]) if (simple) $(id).hidden = true;
  $("f-grade").parentElement.hidden = simple || t === "gaps";
  $("f-kind-wrap").hidden = t !== "games";
  $("count-props").textContent = S.board.opportunities.filter((o) => !o.live).length;
  $("count-games").textContent = (S.board.game_opportunities || []).filter((o) => !o.live).length;
  $("count-gaps").textContent = (S.board.line_gaps || []).filter((r) => !r.live && Math.abs(r.gap) >= 0.5).length || "";
  $("count-inj").textContent = (S.board.games || []).filter((g) => !g.live).reduce((n, g) => n + Object.values(g.injuries || {}).flat().filter((r) => r.p_play > 0.05 && r.p_play < 0.95).length, 0) || "";
  if (typeof Bets !== "undefined") $("count-bets").textContent = Bets.count() || "";
  $("count-arbs").textContent = (S.board.arbs || []).length;
  $("count-picks").textContent = Object.values(S.board.picks || {}).reduce((n, p) => n + p.favorites.length + (p.home_runs || []).length, 0) || "";
  {
    const now = Date.now() - 600e3;
    $("count-gamepicks").textContent = Object.values(S.board.game_picks || {}).flatMap((d) => [...(d.solid || []), ...(d.hr || [])]).filter((p) => Date.parse(p.game_time) > now).length || "";
  }
  if (t === "props") renderProps();
  else if (t === "games") renderGames();
  else if (t === "gaps") renderGaps();
  else if (t === "injuries") renderInjuries();
  else if (t === "picks") renderPicks();
  else if (t === "gamepicks") renderGamePicks();
  else if (t === "matchups") renderMatchups();
  else if (t === "arbs") renderArbs();
  else if (t === "bets") Bets.renderTab($("view-bets"), $("summary"));
  else renderAbout();
}

/* ---------- tooltip ---------- */
function tip(evt, title, rows) {
  const t = $("tooltip");
  t.replaceChildren(el("div", { class: "secondary", text: title }),
    ...rows.map(([color, value, label]) => el("div", { class: "row" }, color ? el("span", { class: "key", style: `background:${color}` }) : null, el("strong", { text: value }), el("span", { class: "secondary", text: label }))));
  t.hidden = false;
  const x = Math.min(evt.clientX + 14, window.innerWidth - t.offsetWidth - 8);
  const y = Math.min(evt.clientY + 14, window.innerHeight - t.offsetHeight - 8);
  t.style.left = x + "px"; t.style.top = y + "px";
}
const hideTip = () => { $("tooltip").hidden = true; };

/* ---------- charts ---------- */
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

const fairOf = (r, w) => r.book == null ? r.model : (r.model == null ? r.book : w * r.book + (1 - w) * r.model);

function ladderChart(ladder, currentK) {
  // x: thresholds (categorical, evenly spaced); y: probability of YES. Model = line + dots; Kalshi = bid-ask range.
  const W = 580, H = 220, L = 40, R = 12, T = 12, B = 30;
  const n = ladder.length; if (!n) return el("div");
  const x = (i) => L + (n === 1 ? (W - L - R) / 2 : i * (W - L - R) / (n - 1));
  const y = (p) => T + (1 - p) * (H - T - B);
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Model probability vs Kalshi bid/ask by line" });
  for (const g of [0, 0.25, 0.5, 0.75, 1]) {
    s.append(svgEl("line", { x1: L, x2: W - R, y1: y(g), y2: y(g), stroke: css("--grid"), "stroke-width": 1 }));
    const t = svgEl("text", { x: L - 6, y: y(g) + 4, "text-anchor": "end" }); t.textContent = (g * 100) + "%"; s.append(t);
  }
  const c1 = css("--series-1"), c2 = css("--series-2"), c3 = css("--series-3");
  ladder.forEach((r, i) => {
    const t = svgEl("text", { x: x(i), y: H - 10, "text-anchor": "middle", "font-weight": r.threshold === currentK ? "700" : "400" });
    t.textContent = r.threshold + "+"; s.append(t);
    if (r.yes_bid != null || r.yes_ask != null) {
      const lo = r.yes_bid ?? 0, hi = r.yes_ask ?? 1;
      s.append(svgEl("rect", { x: x(i) - 5, y: y(hi), width: 10, height: Math.max(2, y(lo) - y(hi)), rx: 3, fill: c2, opacity: 0.35 }));
      s.append(svgEl("line", { x1: x(i) - 7, x2: x(i) + 7, y1: y((lo + hi) / 2), y2: y((lo + hi) / 2), stroke: c2, "stroke-width": 2, "stroke-linecap": "round" }));
    }
  });
  const pts = ladder.map((r, i) => r.model == null ? null : [x(i), y(r.model)]).filter(Boolean);
  if (pts.length > 1) s.append(svgEl("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: "none", stroke: c1, "stroke-width": 2, "stroke-linejoin": "round" }));
  const bpts = ladder.map((r, i) => r.book == null ? null : [x(i), y(r.book)]).filter(Boolean);
  if (bpts.length > 1) s.append(svgEl("polyline", { points: bpts.map((p) => p.join(",")).join(" "), fill: "none", stroke: c3, "stroke-width": 2, "stroke-dasharray": "5 4" }));
  ladder.forEach((r, i) => {
    if (r.book != null) s.append(svgEl("rect", { x: x(i) - 4, y: y(r.book) - 4, width: 8, height: 8, fill: c3, stroke: css("--surface-1"), "stroke-width": 1.5, transform: `rotate(45 ${x(i)} ${y(r.book)})` }));
    if (r.model != null) s.append(svgEl("circle", { cx: x(i), cy: y(r.model), r: 4.5, fill: c1, stroke: css("--surface-1"), "stroke-width": 2 }));
    const hit = svgEl("rect", { x: x(i) - (W - L - R) / Math.max(n, 2) / 2, y: T, width: (W - L - R) / Math.max(n, 2), height: H - T - B, fill: "transparent" });
    hit.addEventListener("pointermove", (e) => tip(e, `${r.threshold}+`, [[c3, pct(r.book, 1), "DraftKings"], [c1, pct(r.model, 1), "model"], [c2, `${price(r.yes_bid)} / ${price(r.yes_ask)}`, "Kalshi bid / ask"]]));
    hit.addEventListener("pointerleave", hideTip);
    s.append(hit);
  });
  return el("div", { class: "chart" },
    el("div", { class: "legend" }, el("span", null, el("span", { class: "key", style: `background:${c3}` }), "DraftKings P(YES)"), el("span", null, el("span", { class: "key", style: `background:${c1}` }), "Model P(YES)"), el("span", null, el("span", { class: "key", style: `background:${c2}` }), "Kalshi bid–ask (line = mid)")), s);
}

function recentChart(log, stat, k) {
  // last 15 games oldest -> newest, bars = stat value, dashed line = this market's line
  const comps = { pts: ["pts"], reb: ["reb"], ast: ["ast"], fg3m: ["fg3m"], pra: ["pts", "reb", "ast"], pr: ["pts", "reb"], pa: ["pts", "ast"], ra: ["reb", "ast"] }[stat];
  const rows = log.filter((g) => g.min > 0).slice(0, 15).reverse().map((g) => ({ ...g, v: comps.reduce((s, c) => s + g[c], 0) }));
  if (!rows.length) return el("div", { class: "secondary", text: "No games this season." });
  const W = 580, H = 170, L = 32, R = 8, T = 10, B = 26;
  const max = Math.max(k * 1.25, ...rows.map((r) => r.v)) || 1;
  const bw = (W - L - R) / rows.length;
  const y = (v) => T + (1 - v / max) * (H - T - B);
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${STAT_LABEL[stat]} in recent games` });
  for (const g of [0, max / 2, max]) {
    s.append(svgEl("line", { x1: L, x2: W - R, y1: y(g), y2: y(g), stroke: css("--grid") }));
    const t = svgEl("text", { x: L - 6, y: y(g) + 4, "text-anchor": "end" }); t.textContent = Math.round(g); s.append(t);
  }
  const c1 = css("--series-1"), miss = css("--text-secondary");
  rows.forEach((r, i) => {
    const h = Math.max(1, y(0) - y(r.v));
    const bx = L + i * bw + 1;
    s.append(svgEl("path", { d: `M${bx},${y(0)} v${-(h - 4)} q0,-4 4,-4 h${bw - 10} q4,0 4,4 v${h - 4} z`, fill: r.v >= k ? c1 : miss, opacity: r.v >= k ? 1 : 0.4 }));
    const t = svgEl("text", { x: bx + (bw - 2) / 2, y: H - 8, "text-anchor": "middle" }); t.textContent = (r.opp || "").slice(0, 4); s.append(t);
    const hit = svgEl("rect", { x: L + i * bw, y: T, width: bw, height: H - T - B, fill: "transparent" });
    hit.addEventListener("pointermove", (e) => tip(e, `${(r.date || "").slice(0, 10)} ${r.home ? "vs" : "@"} ${r.opp}`, [[r.v >= k ? c1 : miss, String(r.v), STAT_SHORT[stat]], [null, r.min.toFixed(0), "min"]]));
    hit.addEventListener("pointerleave", hideTip);
    s.append(hit);
  });
  s.append(svgEl("line", { x1: L, x2: W - R, y1: y(k - 0.5), y2: y(k - 0.5), stroke: css("--series-2"), "stroke-width": 2, "stroke-dasharray": "5 4" }));
  return el("div", { class: "chart" },
    el("div", { class: "legend" }, el("span", null, el("span", { class: "key", style: `background:${c1}` }), `Cleared ${k}+`),
      el("span", null, el("span", { class: "key", style: `background:${miss};opacity:.4` }), "Missed"),
      el("span", null, el("span", { class: "key", style: `background:${css("--series-2")}` }), "Line")), s);
}

/* ---------- drawer ---------- */
function openDrawer(...content) {
  $("drawer-body").replaceChildren(...content.filter((c) => c != null && c !== false));
  $("drawer").classList.add("open"); $("drawer").setAttribute("aria-hidden", "false"); $("scrim").hidden = false;
  $("drawer").scrollTop = 0;
}
function closeDrawer() { $("drawer").classList.remove("open"); $("drawer").setAttribute("aria-hidden", "true"); $("scrim").hidden = true; hideTip(); }
const kv = (pairs) => el("div", { class: "kv" }, pairs.map(([k, v]) => el("div", null, el("div", { class: "k", text: k }), el("div", { class: "v", text: v }))));

function openProp(o) {
  const player = S.board.players[o.player_id] || { log: [] };
  const ladder = S.board.ladders[o.ladder_key] || [];
  const q = encodeURIComponent(o.player);
  openDrawer(
    el("h2", { text: o.player }),
    el("div", { class: "meta" }, `${o.team} ${o.home ? "vs" : "@"} ${o.opp} · ${timeShort(o.game_time)}`, player.injury ? ` · Injury: ${player.injury}` : "",
      o.spread != null ? ` · Spread ${signed(o.spread)} · Total ${o.total}` : " · No Vegas line yet"),
    kv([
      ["Market", `${STAT_LABEL[o.stat]} ${o.threshold}+`], ["Best bet", `${o.side} @ ${price(o.price)}`],
      ["Fair P(YES)", pct(o.fair_prob, 1)], ["EV per $1", cents(o.ev)],
      ["DraftKings P(YES)", o.book_prob == null ? "no line" : pct(o.book_prob, 1)], ["Model P(YES)", pct(o.model_prob, 1)],
      ["DraftKings O/U", o.book_line == null ? "–" : `${o.book_line} (o ${o.book_over} / u ${o.book_under})` + (o.book_open_line != null && o.book_open_line !== o.book_line ? `, opened ${o.book_open_line}` : "")],
      ["RotoWire", !o.lineup ? "not listed" : `${o.lineup.play_pct}% to play · ${o.lineup.starter ? "starter" : "bench"}${o.lineup.confirmed ? " (confirmed)" : " (expected)"}${o.lineup.status ? " · " + o.lineup.status : ""}`],
      ["Projection", `${o.proj_mean.toFixed(1)} (median ${o.proj_median})`], ["Minutes", o.proj_minutes.toFixed(1)],
      ["Environment", signed(100 * (o.env_mult - 1), 1) + "%"], ["Teammates out", signed(100 * (o.usage_mult || 0), 1) + "%"],
      ["Hit rate L10", pct(o.hit_l10)], ["Hit rate season", `${pct(o.hit_season)} (${o.games} g)`],
    ]),
    o.notes.length ? el("div", { class: "chips", style: "margin-top:12px" }, o.notes.map((n) => el("span", { class: "chip", text: n }))) : null,
    Bets.trackButton(o, "prop"),
    injurySection(o),
    el("h3", { text: "Ladder: DraftKings and model vs Kalshi" }), ladderChart(ladder, o.threshold),
    el("div", { class: "table-wrap", style: "margin-top:8px" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, ["Line", "DK", "Model", "Bid", "Ask", "Fair − ask"].map((h) => el("th", { text: h })))),
      el("tbody", null, ladder.map((r) => el("tr", null, el("td", { text: r.threshold + "+" }), el("td", { class: "num", text: pct(r.book, 1) }), el("td", { class: "num", text: pct(r.model, 1) }),
        el("td", { class: "num", text: price(r.yes_bid) }), el("td", { class: "num", text: price(r.yes_ask) }),
        ((f) => el("td", { class: "num " + ((f ?? 0) - (r.yes_ask ?? 1) > 0 ? "pos" : ""), text: f == null || r.yes_ask == null ? "–" : pct(f - r.yes_ask, 1) }))(fairOf(r, o.book_weight))))))),
    el("h3", { text: `Recent games: ${STAT_LABEL[o.stat]}` }), recentChart(player.log, o.stat, o.threshold),
    o.dvp ? el("h3", { text: `Defense vs. position: ${o.opp} against ${o.position}s` }) : null,
    o.dvp ? el("p", { class: "secondary", text: "Allowed per possession vs. league average for this position (pace removed), shrunk toward average early in the season. Rank 1 = most generous of 30." +
      (o.dvp_variant === "dvp3" || o.dvp_variant === "dvp5" ? " Used in this projection." : " Reference only: in backtests position-level splits did not beat the team-level opponent adjustment, so the projection uses team-level.") }) : null,
    o.dvp ? el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, ["Stat", "Allowed vs avg", "Rank (1 = softest)"].map((h) => el("th", { text: h })))),
      el("tbody", null, ["pts", "reb", "ast", "fg3m"].map((st) => {
        const d = o.dvp[st];
        return el("tr", null, el("td", { text: STAT_LABEL[st] + (st === o.stat ? " ◂" : "") }),
          el("td", { class: "num " + (d.factor > 1.04 ? "pos" : d.factor < 0.96 ? "neg" : ""), text: signed(100 * (d.factor - 1), 1) + "%" }),
          el("td", { class: "num", text: d.rank ? `${d.rank} / 30` : "–" }));
      })))) : null,
    styleSection(o),
    el("h3", { text: "Research" }),
    el("div", { class: "links" },
      el("a", { href: o.kalshi_url, target: "_blank", rel: "noopener", text: "Kalshi market" }),
      el("a", { href: `https://www.basketball-reference.com/search/search.fcgi?search=${q}`, target: "_blank", rel: "noopener", text: "Basketball-Reference" }),
      el("a", { href: `https://www.espn.com/nba/player/_/id/${o.player_id}`, target: "_blank", rel: "noopener", text: "ESPN" }),
      el("a", { href: "https://databallr.com/", target: "_blank", rel: "noopener", text: "databallr (WOWY)" }),
      el("a", { href: "https://craftednba.com/", target: "_blank", rel: "noopener", text: "CraftedNBA" }),
      el("a", { href: "https://apanalytics.shinyapps.io/DARKO/", target: "_blank", rel: "noopener", text: "DARKO" })),
    el("div", { class: "links", style: "margin-top:8px" }, el("span", { class: "secondary", text: "DvP cross-checks: " }),
      el("a", { href: "https://hashtagbasketball.com/nba-defense-vs-position", target: "_blank", rel: "noopener", text: "Hashtag Basketball" }),
      el("a", { href: "https://www.rotowire.com/basketball/opp-avg.php", target: "_blank", rel: "noopener", text: "RotoWire" }),
      el("a", { href: "https://reko.bet/nba/dvp", target: "_blank", rel: "noopener", text: "Reko (last 15)" }),
      el("a", { href: "https://bucketsbase.com/", target: "_blank", rel: "noopener", text: "BucketsBase" })),
  );
}

function injurySection(o) {
  const game = (S.board.games || []).find((g) => g.label === o.game);
  const team = game ? (game.injuries || {})[o.team] || [] : [];
  const opp = game ? (game.injuries || {})[o.opp] || [] : [];
  if (!o.status && !team.length && !opp.length) return null;
  const rows = (lst) => lst.map((r) => el("tr", null, el("td", { text: r.name }), el("td", null, statusBadge({ label: r.label, p_play: r.p_play })),
    el("td", { class: "num", text: pct(r.p_play) }), el("td", { class: "secondary", text: r.reasons.slice(1).join(" · ") || r.reasons[0] })));
  const dep = o.depends;
  return el("div", null,
    el("h3", { text: "Injury report" }),
    o.status ? el("p", null, statusBadge(o.status, true), ` ${o.player}: ${o.status.call}. ${o.status.reasons.join(" · ")}.`) : null,
    dep ? el("p", { class: dep.needs ? "warn-box" : "secondary" },
      dep.needs ? `This edge needs ${dep.who.map((w) => `${w.name} (${w.status})`).join(", ")} to ${dep.needs}. ` : `Uncertain teammates: ${dep.who.map((w) => `${w.name} (${w.status}, ${pct(w.p_play)} to play)`).join(", ")}. `,
      `EV if they play: ${cents(dep.ev_if_play)} · if they sit: ${cents(dep.ev_if_sit)}.`) : null,
    team.length || opp.length ? el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, ["Player", "Status", "Plays?", "Why"].map((h) => el("th", { text: h })))),
      el("tbody", null, team.length ? el("tr", null, el("td", { colspan: 4, class: "secondary", text: o.team })) : null, rows(team),
        opp.length ? el("tr", null, el("td", { colspan: 4, class: "secondary", text: o.opp })) : null, rows(opp)))) : null);
}

function renderInjuries() {
  const f = filters();
  const games = (S.board.games || []).filter((g) => (f.live || !g.live) && (!f.day || dayKey(g.time) === f.day) && (!f.game || g.label === f.game));
  const q = f.q;
  const hit = (g) => !q || [g.away, g.home].some((t) => ((g.injuries || {})[t] || []).some((r) => (r.name + " " + t).toLowerCase().includes(q)));
  const cards = games.filter(hit).map((g) => {
    const teams = [g.away, g.home].map((t) => {
      const lst = ((g.injuries || {})[t] || []).filter((r) => !q || (r.name + " " + t).toLowerCase().includes(q));
      return el("div", { class: "inj-team" }, el("h4", { text: t }),
        lst.length ? el("table", { class: "small-table" },
          el("thead", null, el("tr", null, ["Player", "Status", "Our call", "Why", "Impact if they play or sit"].map((h) => el("th", { text: h })))),
          el("tbody", null, lst.map((r) => el("tr", null,
            el("td", null, el("div", { class: "primary", text: r.name }), el("div", { class: "secondary", text: r.position || "" })),
            el("td", null, statusBadge({ label: r.label, p_play: r.p_play })),
            el("td", null, el("div", { class: "call " + statusClass(r.label, r.p_play) }, el("b", { text: pct(r.p_play) }), ` ${r.call}`),
              el("div", { class: "bar" }, el("i", { style: `width:${Math.round(100 * r.p_play)}%` }))),
            el("td", { class: "secondary", text: r.reasons.join(" · ") }),
            el("td", null,
              r.impact ? el("div", null, el("span", { class: "impact " + r.impact.level, text: { major: "Big impact", moderate: "Some impact", minimal: "Little impact" }[r.impact.level] }),
                el("div", { class: "secondary", text: r.impact.text.replace(/^(Big|Some|Little) impact( either way| on the rotation)?: /, "") })) : null,
              r.affects.length ? el("div", { class: "secondary", style: "margin-top:4px" }, el("b", { text: "Boosts: " }), r.affects.map(([n, u]) => `${n} ${u >= 0 ? "+" : ""}${Math.round(100 * u)}%`).join(", ")) : null)))))
        : el("p", { class: "secondary", text: "Nobody on the injury report." }));
    });
    return el("section", { class: "inj-card" }, el("h3", null, g.label, el("span", { class: "secondary", text: ` · ${timeShort(g.time)}` })), el("div", { class: "inj-grid" }, teams));
  });
  $("view-injuries").replaceChildren(
    el("p", { class: "secondary", text: "Everyone on tonight's injury reports. Status = the official designation (ESPN) or RotoWire's tag. Our call starts from RotoWire's play % (or the ESPN status) and adjusts it with the player's history: recent missed games, how often the player has been available, and back-to-back rest habits (model fitted and tested on two seasons of box scores). Impact = how much it matters whether they play, from their role this season (minutes, share of team points); Boosts = teammates whose prop projections rise because of the likely absence. Refresh near tip-off: statuses change." }),
    ...(cards.length ? cards : [el("div", { class: "table-wrap empty", text: "No games match these filters." })]));
  $("summary").replaceChildren();
}

/* ---------- play styles ---------- */
const rankText = (r) => r == null ? "–" : r <= 15 ? `${ordinal(r)} most` : `${ordinal(31 - r)} fewest`;
const ordinal = (n) => n + ((n % 100 >= 11 && n % 100 <= 13) ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th"));
const rankClass = (r) => r == null ? "" : r <= 5 ? "pos" : r >= 26 ? "neg" : "";

function styleSection(o) {
  const st = o.style;
  if (!st || !st.diet) return null;
  const comps = Object.keys(st.diet);
  return el("div", null,
    el("h3", { text: `Shot diet vs. ${o.opp}` }),
    el("p", { class: "secondary", text: "How this player scores (from ESPN play-by-play this season and last) and how much " + o.opp + " allows of each kind. Green = a weak spot for the defense (top 5 in the NBA), red = a strength. In backtests this barely moved accuracy, so it's a small nudge on top of the team-level matchup." }),
    ...comps.map((c) => el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, [STAT_LABEL[c] + " from", "Share", `${o.opp} allows`, "NBA rank"].map((h) => el("th", { text: h })))),
      el("tbody", null, st.diet[c].map((r) => el("tr", null, el("td", { text: r.label }), el("td", { class: "num", text: pct(r.share) }),
        el("td", { class: "num " + rankClass(r.rank), text: r.vs_avg == null ? "–" : signed(100 * r.vs_avg, 0) + "%" }),
        el("td", { class: "num", text: rankText(r.rank) }))))))),
    el("p", { class: "secondary", text: "Net shot-diet effect (this player's mix vs. a typical player's mix against " + o.opp + "): " + comps.map((c) => `${STAT_LABEL[c]} ${signed(100 * (st.adj[c] - 1), 1)}%`).join(", ") }));
}

/* ---------- our picks ---------- */
function findOpp(ticker, side) {
  return S.board.opportunities.find((o) => o.ticker === ticker && o.side === side) ||
    (S.board.game_opportunities || []).find((o) => o.ticker === ticker && o.side === side);
}
const betText = (side, k, stat) => side === "YES" ? `OVER: ${k}+ ${stat}` : `UNDER: fewer than ${k} ${stat}`;

/* Every line rated as a basketball shot with about the same NBA make rate as the bet's chance of hitting. */
const SHOTS = [[0.88, "Uncontested dunk", "dunk", "🔨"], [0.74, "Free throw", "ft", "🎯"], [0.58, "Wide-open layup", "layup", "🧈"],
  [0.44, "Open floater", "floater", "🪶"], [0.36, "Wide-open corner three", "corner", "📐"], [0.28, "Above-the-break three", "atb", "🏹"],
  [0.20, "Contested step-back three", "stepback", "😬"], [0.10, "Logo three", "logo", "🚀"], [0, "Half-court heave", "heave", "🙏"]];
const shotOf = (p) => p == null ? null : SHOTS.find(([min]) => p >= min);
function shotBadge(p) {
  const s = shotOf(p);
  return s ? el("span", { class: "shot " + s[2], title: `${pct(p)} to hit: about as likely as an NBA player making a ${s[1].toLowerCase()}` }, s[3] + " " + s[1]) : null;
}

// picks in tip-off order (same game: our order of preference)
const chrono = (lst) => (lst || []).map((p, i) => [p, i])
  .sort((a, b) => (Date.parse(a[0].game_time) || 0) - (Date.parse(b[0].game_time) || 0) || a[1] - b[1]).map((x) => x[0]);

function pickList(lst, empty, hr, showGame) {
  lst = chrono(lst);
  return lst.length ? el("ol", { class: "picks" }, lst.map((p) => el("li", null,
      el("div", { class: "pick-head" },
        el("div", { class: "pick-who" }, TOP_KEYS.has(`${p.ticker}|${p.side}`) ? el("span", { class: "trophy", title: "One of our top 3 picks of the night" }, "🏆 ") : null, el("b", { text: p.player }), el("span", { class: "secondary", text: ` ${p.team}${showGame && p.game ? ` · ${p.game} · ${timeShort(p.game_time)}` : ""}` })),
        el("button", { class: "btn small", type: "button", onclick: () => { const o = findOpp(p.ticker, p.side); if (o) openProp(o); } }, "Details")),
      el("div", { class: "pick-bet" },
        el("span", { class: "side " + p.side, text: betText(p.side, p.threshold, p.stat_label) }),
        shotBadge(p.win_prob),
        el("span", { class: "secondary", text: `buy ${p.side} at ${price(p.price)}` }),
        el("span", { class: "chance", text: `${pct(p.win_prob)} to hit` + (hr && p.payout ? ` · pays ${p.payout}x` : "") }),
        evCell(p), gradeCell(p)),
      p.reasons.length ? el("ul", { class: "reasons" }, p.reasons.map((r) => el("li", { text: r }))) : null)))
      : el("p", { class: "secondary", text: empty });
}

const usDay = (iso) => { const t = Date.parse(iso); return isNaN(t) ? "" : new Date(t - 6 * 3600e3).toISOString().slice(0, 10); };

let TOP_KEYS = new Set();
const PICK_STATS = [["pts", "Points"], ["reb", "Rebounds"], ["ast", "Assists"], ["fg3m", "Threes"], ["pra", "Pts+Reb+Ast"]];
/* One row per stat, Solid on the left and Deep shots on the right, so every stat starts on the same line on
   both sides. Stats with nothing on either side are skipped unless `keepEmpty`. */
function statRows(solidBy, deepBy, showGame, keepEmpty) {
  const rows = PICK_STATS.map(([k, label]) => {
    const sl = (solidBy || {})[k] || [], dl = (deepBy || {})[k] || [];
    if (!sl.length && !dl.length && !keepEmpty) return null;
    return el("div", { class: "stat-block" },
      el("div", { class: "stat-name", text: label }),
      el("div", { class: "tchart" },
        el("div", null, el("div", { class: "sub", text: "Solid" }), pickList(sl, `Nothing super favorable for ${label.toLowerCase()} tonight, in our opinion.`, false, showGame)),
        el("div", null, el("div", { class: "sub", text: "Deep shot" }), pickList(dl, `No ${label.toLowerCase()} deep shot worth taking tonight.`, true, showGame))));
  }).filter(Boolean);
  return rows;
}
const tHead = () => el("div", { class: "tchart head" }, el("h4", { text: "Solid picks · 40%+ to hit" }), el("h4", { text: "Deep shots · long shots worth a small bet" }));

function renderPicks() {
  const f = filters();
  {
    const T = S.board.picks_top || {}, t0 = Date.now() - 600e3;
    TOP_KEYS = new Set([...Object.values(T.solid || {}), ...Object.values(T.hr || {})].flat()
      .filter((p) => Date.parse(p.game_time) > t0).map((p) => `${p.ticker}|${p.side}`));
  }
  const games = (S.board.games || []).filter((g) => !g.live && (!f.day || dayKey(g.time) === f.day) && (!f.game || g.label === f.game))
    .sort((a, b) => Date.parse(a.time) - Date.parse(b.time));
  const cards = games.map((g) => {
    const pk = (S.board.picks || {})[g.label] || { favorites: [], best_ev: [] };
    const posted = S.board.opportunities.some((o) => o.game === g.label);
    if (!posted && !pk.best_ev.length) return el("section", { class: "inj-card" }, el("h3", null, g.label, el("span", { class: "secondary", text: ` · ${timeShort(g.time)}` })),
      el("p", { class: "secondary", text: "Kalshi hasn't posted player props for this game yet (or DraftKings has no lines). Check back closer to the game." }));
    const rows = statRows(pk.solid_by_stat, pk.deep_by_stat, false, false);
    const tsec = rows.length ? [tHead(), ...rows]
      : [el("p", { class: "secondary", text: "Nothing super favorable in this game tonight, in our opinion: no points, rebounds, assists, threes or PRA bet passes our solid or deep-shot rules." })];
    const best = pk.best_ev.length ? el("div", { class: "table-wrap" }, el("table", { class: "small-table best-ev" },
      el("thead", null, el("tr", null, ["Line", "Bet", "Shot", "Price", "EV", "Grade"].map((h) => el("th", { text: h })))),
      el("tbody", null, pk.best_ev.map((l) => el("tr", { class: "clickable", onclick: () => { const o = findOpp(l.ticker, l.side); if (o) (l.kind === "prop" ? openProp : openGame)(o); } },
        el("td", null, el("div", { text: l.label }), el("div", { class: "shot-inline" }, shotBadge(l.win_prob))), el("td", null, el("span", { class: "side " + l.side, text: l.kind === "prop" ? (l.side === "YES" ? "OVER (YES)" : "UNDER (NO)") : l.side })),
        el("td", null, shotBadge(l.win_prob)),
        el("td", { class: "num", text: price(l.price) }), el("td", { class: "num" }, evCell(l), el("span", { class: "grade-inline" }, " ", gradeCell(l))), el("td", null, gradeCell(l)))))))
      : el("p", { class: "secondary", text: "No positive-EV lines right now." });
    return el("section", { class: "inj-card" }, el("h3", null, g.label, el("span", { class: "secondary", text: ` · ${timeShort(g.time)}` })),
      ...tsec,
      el("h4", { text: "Best EV lines" }), best);
  });
  const now = Date.now();
  const PBS = S.board.picks_by_stat || {};
  const sDays = [...new Set([...Object.keys(PBS.solid || {}), ...Object.keys(PBS.hr || {})])].sort();
  const upcoming = (lst) => (lst || []).filter((p) => Date.parse(p.game_time) > now - 600e3);
  const statCards = f.game ? [] : sDays.filter((day) => games.some((g) => usDay(g.time) === day)).map((day) =>
    el("section", { class: "inj-card" },
      el("h3", null, "Best by stat", el("span", { class: "secondary", text: ` · ${dayLabel(day)} · one or two per stat across every game` })),
      tHead(),
      ...statRows(Object.fromEntries(PICK_STATS.map(([k]) => [k, upcoming(((PBS.solid || {})[day] || {})[k])])),
                  Object.fromEntries(PICK_STATS.map(([k]) => [k, upcoming(((PBS.hr || {})[day] || {})[k])])), true, true)));
  const PT = S.board.picks_top || {};
  const tDays = [...new Set([...Object.keys(PT.solid || {}), ...Object.keys(PT.hr || {})])].sort()
    .filter((day) => games.some((g) => usDay(g.time) === day));
  const topCards = f.game ? [] : tDays.map((day) => el("section", { class: "inj-card top-card" },
    el("h3", null, "🏆 Top 3 of the night", el("span", { class: "secondary", text: ` · ${dayLabel(day)} · our favorites across every game` })),
    tHead(),
    el("div", { class: "tchart" },
      el("div", null, el("div", { class: "sub", text: "Solid" }), pickList(upcoming((PT.solid || {})[day]), "Nothing super favorable tonight, in our opinion.", false, true)),
      el("div", null, el("div", { class: "sub", text: "Deep shot" }), pickList(upcoming((PT.hr || {})[day]), "No deep shot worth taking tonight, in our opinion.", true, true)))));
  $("view-picks").replaceChildren(
    typeof PickLog !== "undefined" ? PickLog.section() : null,
    ...topCards,
    ...statCards,
    el("p", { class: "secondary", text: "Solid picks = bets that win at least 40% of the time (our fair probability) with a positive EV after fees, and that pass three forward-looking checks: DraftKings prices it above Kalshi, tonight's projection clears the line with room to spare (at least a quarter of a standard deviation), and the player's minutes are holding up. A hit streak alone never qualifies a pick; when a streak runs well above what tonight's data supports, it's flagged as likely to cool off. Deep shots = long shots (5–40% to hit) that still pay more than their fair odds: most of them lose, so size them small (the ¼ Kelly stake in Details is a good guide). Both need grade A or B, the player expected to play, and an edge that doesn't depend on a teammate's status; grouped by stat in this order: points, rebounds, assists, threes, PRA (up to two per stat on each side, per game and across the night). Best EV lines = the highest expected value in the game, props and game lines, whatever the signals say (check the grade). Each line's shot badge is a shot NBA players make about as often as the bet hits (legend above). These are opinions built on estimates, not guarantees; trend signals have not been shown to add accuracy beyond DraftKings' price." }),
    ...(cards.length ? cards : [el("div", { class: "table-wrap empty", text: "No upcoming games match these filters." })]));
  $("summary").replaceChildren();
}

/* ---------- game picks: game lines only, solid on the left and deep shots on the right ---------- */
const KIND_NAME = { winner: "Winner", spread: "Spread", total: "Total" };
function gamePickList(lst, empty, hr) {
  lst = chrono(lst);
  return lst.length ? el("ol", { class: "picks" }, lst.map((p) => el("li", null,
      el("div", { class: "pick-head" },
        el("div", { class: "pick-who" }, el("b", { text: p.game }), el("span", { class: "secondary", text: ` · ${KIND_NAME[p.kind] || p.kind} · ${timeShort(p.game_time)}` })),
        el("button", { class: "btn small", type: "button", onclick: () => { const o = findOpp(p.ticker, p.side); if (o) openGame(o); } }, "Details")),
      el("div", { class: "pick-bet" },
        el("span", { class: "side " + p.side, text: p.label }),
        shotBadge(p.win_prob),
        el("span", { class: "secondary", text: `buy ${p.side} at ${price(p.price)}` }),
        el("span", { class: "chance", text: `${pct(p.win_prob)} to hit` + (hr && p.payout ? ` · pays ${p.payout}x` : "") }),
        evCell(p), gradeCell(p)),
      el("div", { class: "pick-meta", text: `Kalshi market: "${p.title}" · buy ${p.side}` }),
      p.reasons.length ? el("ul", { class: "reasons" }, p.reasons.map((r) => el("li", { text: r }))) : null)))
    : el("p", { class: "secondary", text: empty });
}

function renderGamePicks() {
  const f = filters(), now = Date.now() - 600e3;
  const GP = S.board.game_picks || {};
  const games = (S.board.games || []).filter((g) => !g.live && (!f.day || dayKey(g.time) === f.day) && (!f.game || g.label === f.game));
  const labels = new Set(games.map((g) => g.label));
  const q = (f.q || "").toLowerCase();
  const keep = (lst) => (lst || []).filter((p) => Date.parse(p.game_time) > now && labels.has(p.game) && (!q || (p.game + " " + p.label).toLowerCase().includes(q)));
  const days = [...new Set([...Object.keys(GP), ...games.map((g) => usDay(g.time))])].sort().filter((d) => games.some((g) => usDay(g.time) === d));
  const cards = days.map((day) => {
    const sl = keep((GP[day] || {}).solid), dl = keep((GP[day] || {}).hr);
    const nGames = games.filter((g) => usDay(g.time) === day).length;
    return el("section", { class: "inj-card" },
      el("h3", null, dayLabel(day), el("span", { class: "secondary", text: ` · game lines across ${nGames} game${nGames === 1 ? "" : "s"}` })),
      el("div", { class: "tchart head" }, el("h4", { text: "Solid picks · 40%+ to hit" }), el("h4", { text: "Deep shots · long shots worth a small bet" })),
      el("div", { class: "tchart" },
        el("div", null, el("div", { class: "sub", text: "Solid" }), gamePickList(sl, "Nothing super favorable in the game lines tonight, in our opinion.", false)),
        el("div", null, el("div", { class: "sub", text: "Deep shot" }), gamePickList(dl, "No game-line deep shot worth taking tonight, in our opinion.", true))));
  });
  $("view-gamepicks").replaceChildren(...[
    typeof PickLog !== "undefined" ? PickLog.section({ title: "Game pick record", types: [["gsolid", "Solid game picks"], ["ghr", "Game deep shots"]] }) : null,
    ...(cards.length ? cards : [el("div", { class: "table-wrap empty", text: "No upcoming games match these filters." })]),
    el("p", { class: "secondary", text: "Spreads, totals and winners only (player props are on Our picks). Solid picks win at least 40% of the time with a positive EV after Kalshi fees, DraftKings' price behind them, and our team-ratings model (ratings, rest, travel and injuries) independently agreeing with room to spare. Deep shots are 5–40% long shots that still pay more than their fair odds and that our model doesn't argue against; most of them lose, so bet small. At most one pick per game per market type, up to five per side each night. Games without a DraftKings line yet are left out until lines post. Game lines are priced very efficiently, so edges here are usually small: an empty column is a normal night." })].filter(Boolean));
  $("summary").replaceChildren();
}

/* ---------- matchups ---------- */
const POS_ORDER = ["PG", "SG", "SF", "PF", "C"];
const SHOT_ROWS = [["rim_p", "Rim finishes (cuts, rolls, lobs)", "pts"], ["drv_p", "Drives", "pts"], ["pu_p", "Pull-ups & self-created jumpers", "pts"],
  ["cs_p", "Spot-up jumpers", "pts"], ["pb_p", "Putbacks", "pts"], ["pu3_m", "Pull-up threes made", "3PM"], ["cs3_m", "Catch-and-shoot threes made", "3PM"],
  ["ast_rim", "Assists on rim finishes", "AST"], ["ast_3", "Assists on threes", "AST"], ["pts", "Total points", "pts"]];

const TRUST_CLASS = { steady: "pos", "some signal": "", "mostly noise": "neg" };
const trustTag = (t) => el("span", { class: "trust " + (t || "").replace(/ /g, "-"), title: "How stable this number is through a season" }, t);
function actionTable(t, d, oppTeam, od) {
  const meta = S.board.action_meta || [];
  const A = d.actions || {};
  if (!meta.length || !Object.keys(A).length) return el("p", { class: "secondary", text: "Not enough games yet." });
  return el("div", { class: "table-wrap" }, el("table", { class: "small-table actions-table" },
    el("thead", null, el("tr", null, [`Action`, `Opponents run it vs ${t}`, `Points per shot allowed`, oppTeam ? `${oppTeam} offense runs it` : "Opponent"].map((h) => el("th", { text: h })))),
    el("tbody", null, meta.map((m) => {
      const a = A[m.key] || {};
      const o = od && od.actions ? od.actions[m.key] : null;
      return el("tr", null,
        el("td", null, el("div", { class: "primary", text: m.label }), el("div", { class: "secondary small", text: m.how })),
        el("td", { class: "num", "data-label": `Opponents run it vs ${t}` }, `${a.freq ?? "–"} / 100`, el("div", { class: "secondary small", text: rankText(a.freq_rank) })),
        el("td", { class: "num", "data-label": "Points per shot allowed" },
          el("span", { class: m.trust_pps === "mostly noise" ? "" : rankClass(a.pps_rank), text: a.pps == null ? "–" : a.pps.toFixed(2) }),
          el("span", { class: "secondary", text: a.pps_vs == null ? "" : ` (${signed(100 * a.pps_vs, 0)}%)` }),
          el("div", { class: "secondary small" }, rankText(a.pps_rank), " · ", trustTag(m.trust_pps))),
        el("td", { class: "num", "data-label": oppTeam ? `${oppTeam} offense runs it` : "Opponent" }, o ? `${o.off_freq} / 100` : "–", o ? el("div", { class: "secondary small", text: rankText(o.off_rank) }) : null));
    }))));
}

function renderMatchups() {
  const f = filters();
  const games = (S.board.games || []).filter((g) => (f.live || !g.live) && (!f.day || dayKey(g.time) === f.day) && (!f.game || g.label === f.game));
  const M = S.board.matchups || {};
  const teams = [...new Set(games.flatMap((g) => [g.away, g.home]))].filter((t) => M[t]);
  if (!teams.includes(S.mTeam)) S.mTeam = teams[0];
  const sel = el("select", { id: "m-team", onchange: (e) => { S.mTeam = e.target.value; renderMatchups(); } },
    games.map((g) => el("optgroup", { label: g.label }, [g.away, g.home].filter((t) => M[t]).map((t) => el("option", { value: t, selected: t === S.mTeam ? "" : null, text: `${t} defense (vs ${t === g.away ? g.home : g.away})` })))));
  const t = S.mTeam, d = M[t];
  if (!d) { $("view-matchups").replaceChildren(el("div", { class: "table-wrap empty", text: "No games match these filters." })); return; }
  const cell = (x) => el("td", { class: "num " + rankClass(x?.rank), title: x ? `${signed(100 * x.vs_avg, 0)}% vs average per possession` : "" }, x ? `${x.per_game} ` : "–", x ? el("span", { class: "secondary", text: `(${rankText(x.rank)})` }) : null);
  const dvpTable = el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
    el("thead", null, el("tr", null, ["Position", "Points", "Rebounds", "Assists", "Threes"].map((h) => el("th", { text: h })))),
    el("tbody", null, POS_ORDER.filter((p) => d.dvp[p]).map((p) => el("tr", null, el("td", { text: p }), ...["pts", "reb", "ast", "fg3m"].map((s) => cell(d.dvp[p][s])))))));
  const shotTable = el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
    el("thead", null, el("tr", null, ["Shot type", "Allowed per game", "vs average", "NBA rank"].map((h) => el("th", { text: h })))),
    el("tbody", null, SHOT_ROWS.map(([k, label]) => { const a = d.allowed[k]; return el("tr", null, el("td", { text: label }),
      el("td", { class: "num", text: a.per_game }), el("td", { class: "num " + rankClass(a.rank), text: signed(100 * a.vs_avg, 0) + "%" }), el("td", { class: "num", text: rankText(a.rank) })); }))));
  const opp = games.find((g) => g.away === t || g.home === t);
  const oppTeam = opp ? (opp.away === t ? opp.home : opp.away) : null;
  const od = oppTeam ? M[oppTeam] : null;
  const vp = d.vs_pnr;
  $("view-matchups").replaceChildren(
    el("label", { class: "inline" }, "Team ", sel),
    el("p", { class: "secondary", text: `What ${t}'s opponents have put up this season (${d.games} games). Per game is raw; "vs average" and rank are per possession, so pace doesn't make a defense look soft. Rank: "1st most" = the most generous defense in the NBA. Green = top 5 most allowed (good for overs), red = top 5 fewest.` }),
    el("h3", { text: `${t} defense vs. position` }), dvpTable,
    el("p", { class: "secondary", text: "Positions split guards into PG/SG by assist rate and forwards into SF/PF by rebound rate. In backtests these position splits did not beat the team-wide numbers (samples are small), so the projections use team-level opponent rates; this table is for context." }),
    el("h3", { text: `${t} defense vs. shot type` }), shotTable,
    el("h3", { text: `How ${t} defends each action` }),
    actionTable(t, d, oppTeam, od),
    el("p", { class: "secondary small", text: "ESPN doesn't tag play types (only NBA.com's tracking does, and it can't be reached from this site), so each action is estimated from ESPN's shot labels, distances and the game clock (the gray text under each action). \"Opponents run it\" = shots per 100 possessions that end in that action against this defense; \"Points per shot\" = how efficiently opponents score on it, shrunk toward league average early on. Rank: \"1st most\" = the most allowed in the NBA. The trust tags come from a first-half vs second-half test: offenses' habits are steady, and defensive efficiency is real for cuts, transition, pick-and-roll and isolation but mostly noise for post-ups, spot-ups and putbacks (spot-up shooting against a defense is largely luck)." }));
  $("summary").replaceChildren();
}

function openGame(o) {
  const same = (S.board.game_opportunities || []).filter((x) => x.game === o.game && x.kind === o.kind && x.team === o.team)
    .sort((a, b) => (a.line ?? 0) - (b.line ?? 0));
  const [away, home] = o.game.split(" @ ");
  const injTable = (team) => {
    const d = (o.injury_detail || {})[team] || [];
    if (!d.length) return el("p", { class: "secondary", text: `${team}: no significant availability changes.` });
    return el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, ["Player", "P(plays)", "Usual share", "Impact (pts)", "Effect"].map((h) => el("th", { text: h })))),
      el("tbody", null, d.map((r) => el("tr", null, el("td", { text: r.player }), el("td", { class: "num", text: pct(r.p_play) }),
        el("td", { class: "num", text: pct(r.season_share) }), el("td", { class: "num", text: r.impact.toFixed(1) }),
        el("td", { class: "num " + (r.effect < 0 ? "neg" : "pos"), text: signed(r.effect) }))))));
  };
  openDrawer(
    el("h2", { text: o.title }),
    el("div", { class: "meta", text: `${o.game} · ${timeShort(o.game_time)} · fair value from ${o.basis}` }),
    kv([
      ["Best bet", `${o.side} @ ${price(o.price)}`], ["Fair P(YES)", pct(o.fair_prob, 1)], ["Model-only P(YES)", pct(o.model_prob, 1)], ["EV per $1", cents(o.ev)],
      ["Vegas spread (home)", o.vegas_spread_home == null ? "–" : signed(o.vegas_spread_home)], ["Vegas total", o.vegas_total ?? "–"],
      ["Model margin (home)", signed(o.model_margin_home)], ["Model total", o.model_total.toFixed(1)],
      ["Rest (days)", `${away} ${o.rest_away ?? "–"} · ${home} ${o.rest_home ?? "–"}`],
      ["Situational", `${signed(o.situational_margin)} margin · ${signed(o.situational_total)} total`],
    ]),
    o.notes.length ? el("div", { class: "chips", style: "margin-top:12px" }, o.notes.map((n) => el("span", { class: "chip", text: n }))) : null,
    Bets.trackButton(o, "game"),
    el("h3", { text: "Availability vs. the games the ratings were built on" }), injTable(away), injTable(home),
    same.length > 1 ? el("h3", { text: "Ladder" }) : null,
    same.length > 1 ? el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
      el("thead", null, el("tr", null, ["Market", "Fair", "Bid", "Ask", "Best", "EV"].map((h) => el("th", { text: h })))),
      el("tbody", null, same.map((r) => el("tr", null, el("td", { text: r.title }), el("td", { class: "num", text: pct(r.fair_prob, 1) }),
        el("td", { class: "num", text: price(r.yes_bid) }), el("td", { class: "num", text: price(r.yes_ask) }),
        el("td", { text: `${r.side} ${price(r.price)}` }), el("td", { class: "num " + (r.ev > 0 ? "pos" : "neg"), text: cents(r.ev) })))))) : null,
  );
}

/* ---------- wiring ---------- */
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  if (S.minEv[S.tab] !== undefined) S.minEv[S.tab] = $("f-ev").value;
  S.tab = b.dataset.tab;
  if (S.minEv[S.tab] !== undefined) $("f-ev").value = S.minEv[S.tab];
  document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); });
  try { localStorage.setItem("tab", S.tab); } catch {}
  render();
}));
$("f-day").addEventListener("change", () => { S.dayChosen = true; fillGameFilter(); render(); });
["f-game", "f-stat", "f-kind", "f-ev", "f-grade", "f-side", "f-inj", "f-live"].forEach((id) => $(id).addEventListener("change", render));
$("f-live").addEventListener("change", () => { if (!S.dayChosen) { fillDayFilter(); fillGameFilter(); render(); } });
$("f-q").addEventListener("input", render);
/* ---------- alert sign-up ---------- */
function loadQR() {
  if (window.QRCode) return Promise.resolve(true);
  return new Promise((res) => {
    const sc = document.createElement("script");
    sc.src = "https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js";
    sc.onload = () => res(true); sc.onerror = () => res(false);
    document.head.append(sc);
  });
}

async function openAlerts() {
  let cfg = null;
  try { cfg = await (await fetch("/api/alerts")).json(); } catch { /* shown below */ }
  if (!cfg || !cfg.enabled) {
    openDrawer(el("h2", { text: "Phone alerts" }),
      el("p", { text: "Alerts aren't switched on for this site yet. The site owner needs to set NTFY_TOPIC in the server's environment settings (on Render: the service's Environment tab). See the README." }));
    return;
  }
  const url = `${cfg.server}/${cfg.topic}`;
  const host = cfg.server.replace(/^https?:\/\//, "");
  const status = el("p", { class: "secondary" });
  const copyBtn = el("button", { class: "btn", type: "button", text: "Copy" });
  copyBtn.addEventListener("click", async () => { try { await navigator.clipboard.writeText(cfg.topic); copyBtn.textContent = "Copied"; } catch { copyBtn.textContent = "Select and copy"; } });
  const testBtn = el("button", { class: "btn", type: "button", text: "Send a test alert" });
  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true; status.textContent = "Sending…";
    try {
      const r = await fetch("/api/test-alert", { method: "POST" }); const j = await r.json();
      status.textContent = j.ok ? "Sent. It should arrive within a few seconds." : (j.error || "Couldn't send.");
    } catch { status.textContent = "Couldn't reach the server."; }
    setTimeout(() => { testBtn.disabled = false; }, 60000);
  });
  const qrBox = el("div", { class: "qr" });
  const grades = cfg.grades.join(" and ");
  openDrawer(
    el("h2", { text: "Get phone alerts" }),
    el("p", { text: `You'll get a notification when a pregame Kalshi market reaches ${Math.round(cfg.min_ev * 100)}¢+ EV per $1 contract (grades ${grades}). Tap it to open the market on Kalshi. Alerts are free and use the ntfy app; no account or email needed.` }),
    el("div", { class: "signup" },
      el("h3", { text: "1. Install ntfy" }),
      el("div", { class: "actions" },
        el("a", { class: "btn", href: "https://apps.apple.com/app/ntfy/id1625396347", target: "_blank", rel: "noopener", text: "iPhone (App Store)" }),
        el("a", { class: "btn", href: "https://play.google.com/store/apps/details?id=io.heckel.ntfy", target: "_blank", rel: "noopener", text: "Android (Google Play)" })),
      el("h3", { text: "2. Subscribe to this site's topic" }),
      el("ol", null,
        el("li", { text: "Open ntfy and tap +" }),
        el("li", { text: "Type this topic name, then tap Subscribe:" })),
      el("div", { class: "topic" }, el("code", { text: cfg.topic }), copyBtn),
      host !== "ntfy.sh" ? el("p", { class: "secondary", text: `Use server ${cfg.server} (turn on "Use another server").` }) : null,
      el("div", { class: "actions" },
        el("a", { class: "btn primary", href: `ntfy://${host}/${cfg.topic}`, text: "Open in ntfy app" }),
        el("a", { class: "btn", href: url, target: "_blank", rel: "noopener", text: "Or get them in this browser" })),
      el("p", { class: "secondary", text: "\"Open in ntfy app\" works on Android once the app is installed. On iPhone, add the topic by hand as above. The browser option opens ntfy's web page, where you can allow desktop notifications." }),
      el("h3", { text: "On a computer? Scan with your phone" }), qrBox,
      el("h3", { text: "3. Check it works" }),
      el("div", { class: "actions" }, testBtn), status,
      el("p", { class: "secondary", text: "Unsubscribe any time by removing the topic in the ntfy app. Anyone with this topic name receives the same alerts." })));
  if (await loadQR()) new window.QRCode(qrBox, { text: url, width: 160, height: 160 });
  else qrBox.replaceWith(el("p", { class: "secondary", text: url }));
}
$("alerts-btn").addEventListener("click", openAlerts);

$("refresh").addEventListener("click", async () => { $("status-text").textContent = "Refreshing…"; await fetch("/api/refresh", { method: "POST" }); setTimeout(load, 8000); });
$("drawer-close").addEventListener("click", closeDrawer);
$("scrim").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
function openThemes() {
  const st = Themes.get();
  const modeBtn = (v, label) => {
    const b = el("button", { type: "button", "aria-pressed": String((st.mode || "auto") === v), text: label });
    b.addEventListener("click", () => { Themes.set({ mode: v }); openThemes(); });
    return b;
  };
  const swatch = (skin, name, sub, colors) => {
    const b = el("button", { class: "sw", type: "button", "aria-pressed": String((st.skin || "classic") === skin), title: name },
      el("span", { class: "dot", style: `background: linear-gradient(135deg, ${colors[0]} 0 50%, ${colors[1]} 50% 100%)` }),
      el("span", null, el("span", { text: name }), sub ? el("small", { text: sub }) : null));
    b.addEventListener("click", () => { Themes.set({ skin }); openThemes(); });
    return b;
  };
  const snowBox = el("input", { type: "checkbox", id: "snow-toggle" }); snowBox.checked = st.snow !== false;
  snowBox.addEventListener("change", () => Themes.set({ snow: snowBox.checked }));
  const scroll = $("drawer").scrollTop;
  openDrawer(
    el("h2", { text: "Theme" }),
    el("div", { class: "theme-picker" },
      el("h3", { text: "Mode" }),
      el("div", { class: "modes" }, modeBtn("auto", "Auto"), modeBtn("light", "Light"), modeBtn("dark", "Dark")),
      el("h3", { text: "Seasonal" }),
      el("div", { class: "grid" },
        swatch("classic", "Classic", "Default colors", ["#257de0", "#f47230"]),
        swatch("winter", "Winter", "Icy blues", ["#7fb3e0", "#eef4fa"])),
      st.skin === "winter" ? el("label", { class: "check" }, snowBox, "Falling snow") : null,
      el("h3", { text: "NBA teams" }),
      el("div", { class: "grid" }, Themes.TEAMS.map(([code, name, p, s2]) => ((m) => swatch(code, m[2], m[1], [p, s2]))(name.match(/^(.*?) (Trail Blazers|\S+)$/)))),
      el("p", { class: "secondary", style: "margin-top:14px", text: "Team themes use each team's colors only. Your choice is saved in this browser." })));
  $("drawer").scrollTop = scroll;
}
$("theme").addEventListener("click", openThemes);
window.addEventListener("themechange", () => render());
try {
  const tb = localStorage.getItem("tab"); if (tb) document.querySelector(`.tab[data-tab="${tb}"]`)?.click();
} catch {}
showSnapshot();
load();
if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
setInterval(load, 30000);
