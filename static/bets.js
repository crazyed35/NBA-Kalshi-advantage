"use strict";
/* Bet tracker. Bets are stored in this browser (localStorage); use Export to back them up or move devices.
   Open bets are checked against Kalshi (/api/markets) and settle automatically when Kalshi finalises them. */

const Bets = (() => {
  const KEY = "bets.v1";
  let bets = [];
  let live = {};            // ticker -> latest Kalshi status/prices
  let lastCheck = 0;
  const sort = { key: "created", asc: false };

  const load = () => { try { bets = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch { bets = []; } };
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(bets)); } catch { alert("Couldn't save: this browser is blocking storage."); } };
  load();

  // Kalshi taker fee for the whole order: ceil(0.07 x C x P x (1-P)) to the cent
  const fee = (n, p) => Math.ceil(0.07 * n * p * (1 - p) * 100 - 1e-9) / 100;
  const cost = (b) => b.contracts * b.price + (b.fee || 0);
  const pnl = (b) => b.status === "won" ? b.contracts * (1 - b.price) - b.fee
    : b.status === "lost" ? -(b.contracts * b.price) - b.fee : b.status === "void" ? 0 : null;
  const sidePrice = (m, side) => {        // what the side is worth now (mid), for open bets
    if (!m) return null;
    const bid = side === "YES" ? m.yes_bid : m.no_bid ?? (m.yes_ask != null ? 1 - m.yes_ask : null);
    const ask = side === "YES" ? m.yes_ask : m.no_ask ?? (m.yes_bid != null ? 1 - m.yes_bid : null);
    return bid != null && ask != null ? (bid + ask) / 2 : (m.last != null ? (side === "YES" ? m.last : 1 - m.last) : null);
  };

  async function check(force) {
    const open = bets.filter((b) => b.status === "open");
    if (!open.length || (!force && Date.now() - lastCheck < 60000)) return false;
    lastCheck = Date.now();
    try {
      const r = await fetch("/api/markets?tickers=" + encodeURIComponent([...new Set(open.map((b) => b.ticker))].join(",")));
      const j = await r.json();
      live = { ...live, ...(j.markets || {}) };
    } catch { return false; }
    let changed = false;
    for (const b of open) {
      const m = live[b.ticker];
      if (!m || !["finalized", "settled", "determined"].includes(m.status)) continue;
      if (m.result === "yes" || m.result === "no") {
        b.status = (m.result === "yes") === (b.side === "YES") ? "won" : "lost";
      } else b.status = "void";
      b.result = m.result || "void"; b.final_value = m.final_value ?? null; b.settled_at = new Date().toISOString(); b.auto = true;
      changed = true;
    }
    if (changed) save();
    return true;
  }

  function add(rec) { bets.unshift({ id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), created: new Date().toISOString(), status: "open", ...rec }); save(); }
  function update(id, patch) { const b = bets.find((x) => x.id === id); if (b) { Object.assign(b, patch); save(); } }
  function remove(id) { bets = bets.filter((x) => x.id !== id); save(); }

  /* ---------- "Track this bet" form ---------- */
  function trackForm(o, kind) {
    const title = kind === "prop" ? `${o.player} ${o.threshold}+ ${STAT_LABEL[o.stat]}` : o.title;
    const fairYes = o.fair_prob ?? o.model_prob;
    const askFor = (side) => side === o.side ? o.price : (side === "YES" ? o.yes_ask : o.no_ask);
    const sideSel = el("select", null, ["YES", "NO"].map((s) => el("option", { value: s, text: kind === "prop" ? `${s} (${s === "YES" ? "over" : "under"})` : s })));
    sideSel.value = o.side;
    const priceIn = el("input", { type: "number", min: "1", max: "99", step: "1", value: Math.round(100 * (askFor(o.side) ?? 0.5)) });
    const nIn = el("input", { type: "number", min: "1", step: "1", value: "10" });
    const feeIn = el("input", { type: "number", min: "0", step: "0.01" });
    const noteIn = el("input", { type: "text", placeholder: "optional", maxlength: "120" });
    const summary = el("div", { class: "kv" });
    let feeTouched = false;
    feeIn.addEventListener("input", () => { feeTouched = true; refresh(); });
    function refresh() {
      const p = Math.min(Math.max(+priceIn.value || 0, 1), 99) / 100, n = Math.max(1, Math.round(+nIn.value || 1));
      if (!feeTouched) feeIn.value = fee(n, p).toFixed(2);
      const f = +feeIn.value || 0, side = sideSel.value;
      const pw = fairYes == null ? null : (side === "YES" ? fairYes : 1 - fairYes);
      summary.replaceChildren(...[["Cost", `$${(n * p + f).toFixed(2)}`], ["Pays if it wins", `$${n.toFixed(2)}`],
        ["Profit if it wins", `$${(n * (1 - p) - f).toFixed(2)}`], ["Fair chance (now)", pct(pw, 1)],
        ["Expected profit", pw == null ? "–" : `${pw * n - n * p - f >= 0 ? "+" : "−"}$${Math.abs(pw * n - n * p - f).toFixed(2)}`]]
        .map(([k, v]) => el("div", null, el("div", { class: "k", text: k }), el("div", { class: "v", text: v }))));
    }
    sideSel.addEventListener("change", () => { const a = askFor(sideSel.value); if (a != null) priceIn.value = Math.round(100 * a); feeTouched = false; refresh(); });
    priceIn.addEventListener("input", () => { feeTouched = false; refresh(); });
    nIn.addEventListener("input", () => { feeTouched = false; refresh(); });
    const saveBtn = el("button", { class: "btn primary", type: "button", text: "Save bet" });
    saveBtn.addEventListener("click", () => {
      const p = Math.min(Math.max(+priceIn.value || 0, 1), 99) / 100, n = Math.max(1, Math.round(+nIn.value || 1)), side = sideSel.value;
      const pw = fairYes == null ? null : (side === "YES" ? fairYes : 1 - fairYes);
      add({ ticker: o.ticker, kind, title, side, price: p, contracts: n, fee: +feeIn.value || 0, note: noteIn.value.trim(),
            game: o.game, game_time: o.game_time, stat: o.stat || null, threshold: o.threshold ?? null, player: o.player || null,
            fair_at_entry: pw, ev_at_entry: pw == null ? null : pw - p - (+feeIn.value || 0) / n, grade: o.grade || null,
            url: o.kalshi_url || null });
      closeDrawer();
      document.querySelector('.tab[data-tab="bets"]')?.click();
    });
    openDrawer(
      el("h2", { text: "Track this bet" }),
      el("div", { class: "meta", text: `${title} · ${o.game} · ${timeShort(o.game_time)}` }),
      el("p", { class: "secondary", text: "Place the bet on Kalshi first, then record what you actually got filled at. It settles here automatically when Kalshi settles the market." }),
      el("div", { class: "form" },
        el("label", null, "Side", sideSel), el("label", null, "Price paid (¢)", priceIn),
        el("label", null, "Contracts", nIn), el("label", null, "Fee ($)", feeIn), el("label", { class: "wide" }, "Note", noteIn)),
      summary,
      el("div", { class: "actions", style: "margin-top:16px;display:flex;gap:8px" }, saveBtn,
        o.kalshi_url ? el("a", { class: "btn", href: o.kalshi_url, target: "_blank", rel: "noopener", text: "Open on Kalshi" }) : null));
    refresh();
  }

  const trackButton = (o, kind) => el("button", { class: "btn primary", type: "button", style: "margin-top:12px", text: "＋ Track this bet", onclick: () => trackForm(o, kind) });

  /* ---------- My bets tab ---------- */
  const money = (x) => x == null ? "–" : `${x >= 0 ? "+" : "−"}$${Math.abs(x).toFixed(2)}`;

  function exportCSV() {
    const cols = ["created", "title", "game", "game_time", "side", "price", "contracts", "fee", "status", "pnl", "fair_at_entry", "ev_at_entry", "grade", "ticker", "note"];
    const esc = (v) => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const rows = bets.map((b) => cols.map((c) => esc(c === "pnl" ? pnl(b)?.toFixed(2) : b[c])).join(","));
    download("kalshi-bets.csv", [cols.join(","), ...rows].join("\n"), "text/csv");
  }
  function download(name, text, type) {
    const a = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
    document.body.append(a); a.click(); a.remove();
  }
  function importJSON(file) {
    const fr = new FileReader();
    fr.onload = () => {
      try {
        const arr = JSON.parse(fr.result);
        if (!Array.isArray(arr)) throw new Error("not a list");
        const ids = new Set(bets.map((b) => b.id));
        const added = arr.filter((b) => b && b.id && b.ticker && !ids.has(b.id));
        bets = [...added, ...bets].sort((a, b) => (b.created || "").localeCompare(a.created || "")); save();
        alert(`Imported ${added.length} bet(s).`); render();
      } catch (e) { alert("That file isn't a bet backup: " + e.message); }
    };
    fr.readAsText(file);
  }

  function editForm(b) {
    const st = el("select", null, ["open", "won", "lost", "void"].map((s) => el("option", { value: s, text: s[0].toUpperCase() + s.slice(1) })));
    st.value = b.status;
    const pr = el("input", { type: "number", min: "1", max: "99", step: "1", value: Math.round(b.price * 100) });
    const n = el("input", { type: "number", min: "1", step: "1", value: b.contracts });
    const f = el("input", { type: "number", min: "0", step: "0.01", value: (b.fee || 0).toFixed(2) });
    const note = el("input", { type: "text", value: b.note || "", maxlength: "120" });
    const saveBtn = el("button", { class: "btn primary", type: "button", text: "Save", onclick: () => {
      update(b.id, { status: st.value, price: Math.min(Math.max(+pr.value, 1), 99) / 100, contracts: Math.max(1, Math.round(+n.value)),
                     fee: +f.value || 0, note: note.value.trim(), auto: false });
      closeDrawer(); render();
    } });
    const del = el("button", { class: "btn", type: "button", text: "Delete bet", onclick: () => { if (confirm("Delete this bet?")) { remove(b.id); closeDrawer(); render(); } } });
    const m = live[b.ticker];
    openDrawer(el("h2", { text: b.title }),
      el("div", { class: "meta", text: `${b.side} · ${b.game || ""} · placed ${new Date(b.created).toLocaleString()}` }),
      m ? el("p", { class: "secondary", text: `Kalshi: ${m.status}${m.result ? ", result " + m.result.toUpperCase() : ""}${m.final_value ? ` (final ${m.final_value})` : ""}` }) : null,
      el("div", { class: "form" }, el("label", null, "Status", st), el("label", null, "Price (¢)", pr), el("label", null, "Contracts", n),
        el("label", null, "Fee ($)", f), el("label", { class: "wide" }, "Note", note)),
      el("div", { style: "margin-top:16px;display:flex;gap:8px" }, saveBtn, del,
        b.url ? el("a", { class: "btn", href: b.url, target: "_blank", rel: "noopener", text: "Kalshi" }) : null));
  }

  function renderTab(view, summaryEl) {
    const settled = bets.filter((b) => b.status !== "open");
    const won = bets.filter((b) => b.status === "won").length, lost = bets.filter((b) => b.status === "lost").length;
    const open = bets.filter((b) => b.status === "open");
    const staked = settled.reduce((s, b) => s + cost(b), 0);
    const profit = settled.reduce((s, b) => s + (pnl(b) || 0), 0);
    const expected = settled.filter((b) => b.ev_at_entry != null).reduce((s, b) => s + b.ev_at_entry * b.contracts, 0);
    const tile = (k, v, d, cls) => el("div", { class: "tile" }, el("div", { class: "k", text: k }), el("div", { class: "v " + (cls || ""), text: v }), d ? el("div", { class: "d", text: d }) : null);
    summaryEl.replaceChildren(
      tile("Record", `${won}–${lost}`, `${open.length} open · ${bets.filter((b) => b.status === "void").length} void`),
      tile("Profit / loss", money(settled.length ? profit : null), settled.length ? `ROI ${staked ? (100 * profit / staked).toFixed(1) : 0}% on $${staked.toFixed(2)}` : "no settled bets yet", profit > 0 ? "pos" : profit < 0 ? "neg" : ""),
      tile("Expected profit", money(settled.length ? expected : null), "what the site's EV predicted for settled bets"),
      tile("Open exposure", `$${open.reduce((s, b) => s + cost(b), 0).toFixed(2)}`, `${open.length} bet${open.length === 1 ? "" : "s"} waiting to settle`));

    const rows = bets.map((b) => {
      const now = b.status === "open" ? sidePrice(live[b.ticker], b.side) : null;
      return { ...b, cost: cost(b), pnl: pnl(b), now, clv: now == null ? null : now - b.price, mtm: now == null ? null : b.contracts * (now - b.price) - b.fee };
    });
    const badge = (s) => el("span", { class: "bet-status " + s, text: s === "open" ? "Open" : s[0].toUpperCase() + s.slice(1) });
    const cols = [
      { label: "Placed", key: "created", render: (r) => el("div", null, el("div", { text: new Date(r.created).toLocaleDateString([], { month: "short", day: "numeric" }) }), el("div", { class: "secondary", text: timeShort(r.game_time) })) },
      { label: "Bet", key: "title", render: (r) => el("div", null, el("div", { class: "primary", text: r.title }), el("div", { class: "secondary", text: (r.game || "") + (r.note ? ` · ${r.note}` : "") })) },
      { label: "Side", key: "side", render: (r) => el("span", { class: "side " + r.side, text: r.kind === "prop" ? (r.side === "YES" ? "OVER" : "UNDER") : r.side }) },
      { label: "Price", key: "price", num: true, render: (r) => price(r.price) },
      { label: "Qty", key: "contracts", num: true, hideSm: true, render: (r) => String(r.contracts) },
      { label: "Cost", key: "cost", num: true, hideSm: true, render: (r) => "$" + r.cost.toFixed(2) },
      { label: "EV at entry", key: "ev_at_entry", num: true, hideSm: true, render: (r) => cents(r.ev_at_entry) },
      { label: "Now", key: "now", num: true, hideSm: true, title: "Current Kalshi mid for your side (open bets). Above your price = the market moved your way", render: (r) => r.now == null ? "–" : el("span", { class: r.clv > 0 ? "pos" : r.clv < 0 ? "neg" : "" }, price(r.now)) },
      { label: "Status", key: "status", render: (r) => badge(r.status) },
      { label: "P/L", key: "pnl", num: true, render: (r) => r.pnl != null ? el("span", { class: r.pnl > 0 ? "pos" : r.pnl < 0 ? "neg" : "", text: money(r.pnl) })
          : r.mtm != null ? el("span", { class: "secondary", title: "Mark-to-market at the current mid", text: money(r.mtm) + "*" }) : "–" },
    ];
    const fileIn = el("input", { type: "file", accept: "application/json,.json", hidden: true, onchange: (e) => e.target.files[0] && importJSON(e.target.files[0]) });
    const refreshBtn = el("button", { class: "btn", type: "button", text: "Check results now", onclick: async () => { await check(true); render(); } });
    view.replaceChildren(
      el("div", { class: "bets-bar" },
        el("p", { class: "secondary", text: "Track bets with the ＋ Track this bet button in any prop or game view. Open bets settle automatically from Kalshi's results. Saved in this browser only: export a backup to keep them safe or move them to another device. * = value at today's Kalshi price." }),
        el("div", { class: "bets-actions" }, refreshBtn,
          el("button", { class: "btn", type: "button", text: "Export CSV", onclick: exportCSV }),
          el("button", { class: "btn", type: "button", text: "Backup", onclick: () => download("kalshi-bets-backup.json", JSON.stringify(bets, null, 1), "application/json") }),
          el("button", { class: "btn", type: "button", text: "Restore", onclick: () => fileIn.click() }), fileIn)),
      rows.length ? table(cols, sortRows(rows, sort), sort, editForm)
        : el("div", { class: "table-wrap empty", text: "No bets tracked yet. Open any prop or game and press ＋ Track this bet after you place it on Kalshi." }));
    check(false).then((did) => { if (did && S.tab === "bets") renderTab(view, summaryEl); });
  }

  return { trackButton, renderTab, count: () => bets.filter((b) => b.status === "open").length, check };
})();
