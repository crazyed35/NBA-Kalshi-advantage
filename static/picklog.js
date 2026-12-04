/* Pick record: every Solid pick and Deep shot the Our picks tab shows is logged in this browser the first time it
   appears (price, our win probability, EV at that moment), then graded automatically from Kalshi's final result.
   The free server forgets everything when it sleeps, so the history lives here (localStorage), like My bets.
   A pick that later drops off the list still counts: it was recommended. */
const PickLog = (function () {
  const KEY = "picklog.v1";
  const SETTLED = ["finalized", "settled", "determined"];
  let log = load();
  let lastCheck = 0;

  function load() { try { return JSON.parse(localStorage.getItem(KEY) || "[]"); } catch { return []; } }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(log)); } catch {} }
  const fee = (p) => Math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100;          // one contract
  const pnl = (r) => r.status === "won" ? 1 - r.price - fee(r.price) : r.status === "lost" ? -r.price - fee(r.price) : 0;

  function record(board) {
    const have = new Set(log.map((r) => r.key));
    const games = Object.fromEntries((board.games || []).map((g) => [g.label, g]));
    let added = 0;
    for (const [label, pk] of Object.entries(board.picks || {})) {
      const g = games[label];
      if (!g || g.live) continue;
      for (const [type, lst] of [["solid", pk.favorites || []], ["hr", pk.home_runs || []]]) {
        for (const p of lst) {
          const key = `${p.ticker}|${p.side}`;
          if (have.has(key)) continue;
          have.add(key); added++;
          log.unshift({ key, ticker: p.ticker, side: p.side, type, player: p.player, team: p.team,
            label: p.side === "YES" ? `${p.player} over: ${p.threshold}+ ${p.stat_label}` : `${p.player} under: fewer than ${p.threshold} ${p.stat_label}`,
            game: label, game_time: g.time, price: p.price, win_prob: p.win_prob, ev: p.ev, grade: p.grade,
            first_seen: new Date().toISOString(), status: "open" });
        }
      }
    }
    // game-line picks (Game picks tab)
    for (const day of Object.values(board.game_picks || {})) {
      for (const [type, lst] of [["gsolid", day.solid || []], ["ghr", day.hr || []]]) {
        for (const p of lst) {
          const key = `${p.ticker}|${p.side}`;
          if (have.has(key) || !(Date.parse(p.game_time) > Date.now())) continue;
          have.add(key); added++;
          log.unshift({ key, ticker: p.ticker, side: p.side, type, label: p.label, game: p.game, game_time: p.game_time,
            price: p.price, win_prob: p.win_prob, ev: p.ev, grade: p.grade, first_seen: new Date().toISOString(), status: "open" });
        }
      }
    }
    if (added) save();
    return added;
  }

  async function check(force) {
    // only look up picks whose game should be over (tip + 3h)
    const due = log.filter((r) => r.status === "open" && Date.parse(r.game_time) + 3 * 3600e3 < Date.now());
    if (!due.length || (!force && Date.now() - lastCheck < 120000)) return false;
    lastCheck = Date.now();
    const tickers = [...new Set(due.map((r) => r.ticker))];
    const markets = {};
    for (let i = 0; i < tickers.length; i += 150) {
      try {
        const r = await fetch("/api/markets?tickers=" + encodeURIComponent(tickers.slice(i, i + 150).join(",")));
        Object.assign(markets, (await r.json()).markets || {});
      } catch { return false; }
    }
    let changed = false;
    for (const r of due) {
      const m = markets[r.ticker];
      if (!m || !SETTLED.includes(m.status)) continue;
      r.status = m.result === "yes" || m.result === "no" ? ((m.result === "yes") === (r.side === "YES") ? "won" : "lost") : "void";
      r.settled_at = new Date().toISOString();
      changed = true;
    }
    if (changed) save();
    return changed;
  }

  function stats(type, days) {
    const since = days ? Date.now() - days * 86400e3 : 0;
    const done = log.filter((r) => r.type === type && (r.status === "won" || r.status === "lost") && Date.parse(r.game_time) >= since);
    const n = done.length, hits = done.filter((r) => r.status === "won").length;
    const exp = n ? done.reduce((s, r) => s + (r.win_prob ?? 0), 0) / n : null;
    const cost = done.reduce((s, r) => s + r.price + fee(r.price), 0);
    const profit = done.reduce((s, r) => s + pnl(r), 0);
    return { n, hits, rate: n ? hits / n : null, expected: exp, profit, roi: cost ? profit / cost : null,
             open: log.filter((r) => r.type === type && r.status === "open").length };
  }

  const TYPE_NAME = { solid: "Solid", hr: "Deep shot", gsolid: "Solid", ghr: "Deep shot" };
  function section(opts) {
    const types = (opts && opts.types) || [["solid", "Solid picks"], ["hr", "Deep shots"]];
    const mine = new Set(types.map((t) => t[0]));
    const pct = (x) => x == null ? "–" : Math.round(100 * x) + "%";
    const money = (x) => (x >= 0 ? "+$" : "−$") + Math.abs(x).toFixed(2);
    const box = el("section", { class: "inj-card pick-record" });
    let days = +(sessionStorage.getItem("picklog.days") || 0);
    const title = (opts && opts.title) || "Our pick record";
    const draw = () => {
      const tile = (title, s) => el("div", { class: "tile" },
        el("div", { class: "k", text: title }),
        el("div", { class: "v", text: s.n ? `${pct(s.rate)} hit` : "–" }),
        el("div", { class: "d", text: s.n ? `${s.hits} of ${s.n} settled · we expected ${pct(s.expected)}` : `no settled picks yet${s.open ? ` · ${s.open} waiting` : ""}` }),
        s.n ? el("div", { class: "d " + (s.profit >= 0 ? "pos" : "neg"), text: `${money(s.profit)} on $1 a pick (${s.roi >= 0 ? "+" : ""}${Math.round(100 * s.roi)}% ROI, after fees)` + (s.open ? ` · ${s.open} open` : "") }) : null);
      const recent = log.filter((r) => mine.has(r.type) && (r.status === "won" || r.status === "lost")).slice(0, 12);
      const range = el("select", { onchange: (e) => { days = +e.target.value; try { sessionStorage.setItem("picklog.days", days); } catch {} draw(); } },
        [[0, "All time"], [7, "Last 7 days"], [30, "Last 30 days"]].map(([v, t]) => el("option", { value: v, selected: v === days ? "" : null, text: t })));
      box.replaceChildren(...[
        el("div", { class: "record-head" },
          el("h3", null, title + " ", el("span", { class: "secondary", text: "(this browser)" })),
          el("label", { class: "inline" }, "Show ", range)),
        legend(),
        el("div", { class: "summary-tiles" }, types.map(([t, name]) => tile(name, stats(t, days)))),
        el("p", { class: "secondary small", text: "Each pick is logged the first time it appears, at that price, and graded from Kalshi's result. Hitting near \"we expected\" means our odds are honest. Judge deep shots on profit, not hit rate; give it a few hundred picks." }),
        recent.length ? el("details", null, el("summary", { text: "Recent results" }),
          el("div", { class: "table-wrap" }, el("table", { class: "small-table" },
            el("thead", null, el("tr", null, ["Game", "Pick", "Type", "Price", "Our %", "Result"].map((h) => el("th", { text: h })))),
            el("tbody", null, recent.map((r) => el("tr", null, el("td", { text: r.game }), el("td", { text: r.label }),
              el("td", { text: TYPE_NAME[r.type] || r.type }), el("td", { class: "num", text: Math.round(100 * r.price) + "¢" }),
              el("td", { class: "num", text: pct(r.win_prob) }),
              el("td", { class: r.status === "won" ? "pos" : "neg", text: r.status === "won" ? "Hit" : "Missed" }))))))) : null,
        el("div", { class: "links", style: "margin-top:6px" },
          el("button", { class: "btn small", type: "button", onclick: exportCSV }, "Export CSV"),
          el("button", { class: "btn small ghost", type: "button", onclick: () => { if (confirm("Clear this pick record in this browser?")) { log = log.filter((r) => !mine.has(r.type)); save(); draw(); } } }, "Reset"))].filter(Boolean));
    };
    draw();
    return box;
  }

  // shot-rating legend (SHOTS comes from app.js): each badge with the chance-to-hit range it stands for
  function legend() {
    if (typeof SHOTS === "undefined") return null;
    return el("div", { class: "shot-legend", "aria-label": "Shot rating legend" },
      el("span", { class: "secondary", text: "Shot ratings:" }),
      SHOTS.map(([min, label, cls, icon], i) => {
        const hi = i ? SHOTS[i - 1][0] : null;
        const range = hi == null ? `${Math.round(100 * min)}%+` : min === 0 ? `under ${Math.round(100 * hi)}%` : `${Math.round(100 * min)}–${Math.round(100 * hi)}%`;
        return el("span", { class: "shot " + cls }, `${icon} ${label} · ${range}`);
      }));
  }

  function exportCSV() {
    const cols = ["first_seen", "game", "game_time", "type", "label", "side", "price", "win_prob", "ev", "grade", "status", "ticker"];
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = [cols.join(","), ...log.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "pick-record.csv"; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  return { record, check, stats, section, _log: () => log };
})();
