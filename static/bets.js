"use strict";
/* Bet tracker. Bets are stored in this browser (localStorage); use Export to back them up or move devices.
   Open bets are checked against Kalshi (/api/markets) and settle automatically when Kalshi finalises them. */

const Bets = (() => {
  const KEY = "bets.v1", PKEY = "parlays.v1";
  let bets = [];
  let parlays = [];         // {id, created, legs:[bet id], stake, payout, note, status?, manual?}
  const picked = new Set(); // bets ticked in the table, to combine into a parlay
  let live = {};            // ticker -> latest Kalshi status/prices
  let lastCheck = 0;
  const sort = { key: "created", asc: false };

  const load = () => {
    try { bets = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch { bets = []; }
    try { parlays = JSON.parse(localStorage.getItem(PKEY) || "[]"); } catch { parlays = []; }
  };
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(bets)); localStorage.setItem(PKEY, JSON.stringify(parlays)); } catch { alert("Couldn't save: this browser is blocking storage."); } };
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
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

  function add(rec) { bets.unshift({ id: newId(), created: new Date().toISOString(), status: "open", ...rec }); save(); }
  function update(id, patch) { const b = bets.find((x) => x.id === id); if (b) { Object.assign(b, patch); save(); } }
  function remove(id) {
    bets = bets.filter((x) => x.id !== id); picked.delete(id);
    for (const p of parlays) p.legs = p.legs.filter((l) => l !== id);
    save();
  }

  /* ---------- parlays ---------- */
  // A parlay groups bets you already track. "Leg only" bets were placed only inside a parlay, so their own
  // price/contracts don't count as money in the totals; the parlay's stake and payout do.
  const betById = (id) => bets.find((b) => b.id === id);
  const legsOf = (p) => p.legs.map(betById).filter(Boolean);
  const inParlays = (b) => parlays.filter((p) => p.legs.includes(b.id));
  const counts = (b) => !b.leg_only;                       // does this bet's own money count?
  function parlayStatus(p) {
    if (p.manual && p.status) return p.status;
    const legs = legsOf(p);
    if (!legs.length) return "void";
    if (legs.some((b) => b.status === "lost")) return "lost";
    if (legs.some((b) => b.status === "open")) return "open";
    return legs.some((b) => b.status === "won") ? "won" : "void";
  }
  const parlayPnl = (p) => { const st = parlayStatus(p); return st === "won" ? p.payout - p.stake : st === "lost" ? -p.stake : st === "void" ? 0 : null; };
  const legFair = (b) => b.fair_at_entry;
  const product = (xs) => xs.some((x) => x == null) ? null : xs.reduce((a, x) => a * x, 1);
  function parlayChanceNow(p) {      // market's chance now: won legs count as 1, open legs at today's Kalshi mid
    const xs = legsOf(p).map((b) => b.status === "won" || b.status === "void" ? 1 : b.status === "lost" ? 0 : sidePrice(live[b.ticker], b.side));
    return product(xs);
  }
  const american = (stake, payout) => {
    const dec = payout / stake;
    if (!(dec > 1)) return "–";
    return dec >= 2 ? "+" + Math.round(100 * (dec - 1)) : "−" + Math.round(100 / (dec - 1));
  };
  const sameGame = (legs) => { const g = legs.map((b) => b.game).filter(Boolean); return new Set(g).size < g.length; };

  function parlayForm(p) {
    const editing = !!p;
    const legs = editing ? legsOf(p) : [...picked].map(betById).filter(Boolean);
    const fair = product(legs.map(legFair));
    const mktOdds = product(legs.map((b) => b.price));                 // what the legs cost on their own
    const stakeIn = el("input", { type: "number", min: "0.01", step: "0.01", value: editing ? p.stake.toFixed(2) : "10.00" });
    const payIn = el("input", { type: "number", min: "0.01", step: "0.01", value: editing ? p.payout.toFixed(2) : (mktOdds ? (10 / mktOdds).toFixed(2) : "") });
    const legOnly = el("input", { type: "checkbox", checked: editing ? legs.every((b) => b.leg_only) : true });
    const noteIn = el("input", { type: "text", placeholder: "optional (e.g. Kalshi combo, FanDuel)", maxlength: "120", value: editing ? p.note || "" : "" });
    const st = el("select", null, [["auto", "Automatic (from the legs)"], ["open", "Open"], ["won", "Won"], ["lost", "Lost"], ["void", "Void"]].map(([v, t]) => el("option", { value: v, text: t })));
    st.value = editing && p.manual ? p.status : "auto";
    let payTouched = editing;
    payIn.addEventListener("input", () => { payTouched = true; refresh(); });
    stakeIn.addEventListener("input", () => { if (!payTouched && mktOdds) payIn.value = ((+stakeIn.value || 0) / mktOdds).toFixed(2); refresh(); });
    const summary = el("div", { class: "kv" });
    function refresh() {
      const stake = +stakeIn.value || 0, pay = +payIn.value || 0;
      const ev = fair == null || !stake ? null : fair * pay - stake;
      summary.replaceChildren(...[["Odds", stake && pay ? american(stake, pay) : "–"], ["Profit if it hits", stake && pay ? `$${(pay - stake).toFixed(2)}` : "–"],
        ["Payout implies", stake && pay ? pct(stake / pay, 1) : "–"], ["Our chance", pct(fair, 1)],
        ["Expected profit", ev == null ? "–" : `${ev >= 0 ? "+" : "−"}$${Math.abs(ev).toFixed(2)}`]]
        .map(([k, v]) => el("div", null, el("div", { class: "k", text: k }), el("div", { class: "v", text: v }))));
    }
    const saveBtn = el("button", { class: "btn primary", type: "button", text: editing ? "Save parlay" : "Save parlay", onclick: () => {
      const stake = +stakeIn.value, pay = +payIn.value;
      if (!(stake > 0) || !(pay > stake)) { alert("Enter what you staked and the total payout if it hits (more than the stake)."); return; }
      const rec = { stake, payout: pay, note: noteIn.value.trim(), manual: st.value !== "auto", status: st.value === "auto" ? null : st.value,
                    fair_at_entry: editing ? p.fair_at_entry : fair };
      if (editing) Object.assign(p, rec); else parlays.unshift({ id: newId(), created: new Date().toISOString(), legs: legs.map((b) => b.id), ...rec });
      for (const b of legs) b.leg_only = legOnly.checked;
      picked.clear(); save(); closeDrawer(); render();
    } });
    const del = editing ? el("button", { class: "btn", type: "button", text: "Delete parlay", onclick: () => {
      if (!confirm("Delete this parlay? Its legs stay in your bet list as separate bets.")) return;
      parlays = parlays.filter((x) => x !== p);
      for (const b of legs) if (!inParlays(b).length) b.leg_only = false;
      save(); closeDrawer(); render();
    } }) : null;
    openDrawer(
      el("h2", { text: editing ? `${legs.length}-leg parlay` : `Combine ${legs.length} bets into a parlay` }),
      el("div", { class: "meta", text: editing ? `placed ${new Date(p.created).toLocaleString()}` : "Enter what you actually staked and what it pays." }),
      el("ol", { class: "parlay-legs" }, legs.map((b) => el("li", null, legIcon(b), " ", el("b", { text: b.title }), " ",
        el("span", { class: "side " + b.side, text: b.kind === "prop" ? (b.side === "YES" ? "OVER" : "UNDER") : b.side }),
        el("span", { class: "secondary", text: ` @ ${price(b.price)} · our ${pct(b.fair_at_entry)} · ${b.game || ""}` })))),
      sameGame(legs) ? el("p", { class: "warn-box small", text: "Some legs are from the same game. Their results are linked, so the real chance can be quite different from our number, which treats each leg as independent." }) : null,
      el("div", { class: "form" },
        el("label", null, "Stake ($)", stakeIn), el("label", null, "Total payout if it hits ($)", payIn),
        editing ? el("label", null, "Status", st) : null,
        el("label", { class: "wide" }, "Note", noteIn),
        el("label", { class: "wide check-row" }, legOnly, " I only bet these legs inside the parlay (don't count them as separate bets in my record or profit)")),
      el("p", { class: "secondary small", text: mktOdds ? `Payout is pre-filled from the legs' Kalshi prices (${american(1, 1 / mktOdds)} with no fees). Change it to what you actually got.` : "" }),
      summary,
      el("div", { style: "margin-top:16px;display:flex;gap:8px;flex-wrap:wrap" }, saveBtn, del));
    refresh();
  }
  const legIcon = (b) => el("span", { class: "leg-icon " + b.status, title: b.status, text: { won: "✓", lost: "✕", void: "–", open: "•" }[b.status] || "•" });

  function parlayCard(p) {
    const legs = legsOf(p), stt = parlayStatus(p), pl = parlayPnl(p), now = stt === "open" ? parlayChanceNow(p) : null;
    const left = legs.filter((b) => b.status === "open").length;
    return el("div", { class: "parlay-card " + stt, tabindex: "0", onclick: () => parlayForm(p), onkeydown: (e) => { if (e.key === "Enter") parlayForm(p); } },
      el("div", { class: "parlay-top" },
        el("div", null, el("div", { class: "primary", text: `${legs.length}-leg parlay · ${american(p.stake, p.payout)}` }),
          el("div", { class: "secondary", text: `$${p.stake.toFixed(2)} to pay $${p.payout.toFixed(2)} · ${new Date(p.created).toLocaleDateString([], { month: "short", day: "numeric" })}${p.note ? " · " + p.note : ""}` })),
        el("div", { class: "parlay-right" }, el("span", { class: "bet-status " + stt, text: stt === "open" ? (left < legs.length ? `${legs.length - left}/${legs.length} hit` : "Open") : stt[0].toUpperCase() + stt.slice(1) }),
          el("div", { class: "num " + (pl > 0 ? "pos" : pl < 0 ? "neg" : "secondary"), text: pl != null ? money(pl) : now != null ? `${pct(now)} live` : "" }))),
      el("ul", { class: "parlay-leglist" }, legs.map((b) => el("li", null, legIcon(b),
        el("span", { text: b.title }), " ",
        el("span", { class: "side " + b.side, text: b.kind === "prop" ? (b.side === "YES" ? "OVER" : "UNDER") : b.side }),
        el("span", { class: "secondary", text: " " + (b.game || "") })))),
      el("div", { class: "secondary small", text: `Our chance when placed ${pct(p.fair_at_entry)}` + (now != null ? ` · market chance now ${pct(now)}` : "") }));
  }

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
    const rows = bets.map((b) => cols.map((c) => esc(c === "pnl" ? (b.leg_only ? "" : pnl(b)?.toFixed(2)) : c === "note" ? [b.note, b.leg_only ? "parlay leg only" : ""].filter(Boolean).join(" · ") : b[c])).join(","));
    for (const p of parlays) {
      const legs = legsOf(p);
      const rec = { created: p.created, title: `${legs.length}-leg parlay: ` + legs.map((b) => `${b.title} ${b.side}`).join(" + "), game: [...new Set(legs.map((b) => b.game))].join(" / "),
        side: "PARLAY", price: (p.stake / p.payout).toFixed(4), contracts: "", fee: "", status: parlayStatus(p), pnl: parlayPnl(p)?.toFixed(2),
        fair_at_entry: p.fair_at_entry, stake: p.stake, note: `stake $${p.stake.toFixed(2)} pays $${p.payout.toFixed(2)}` + (p.note ? " · " + p.note : "") };
      rows.push(cols.map((c) => esc(rec[c])).join(","));
    }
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
        const data = JSON.parse(fr.result);
        const arr = Array.isArray(data) ? data : data && Array.isArray(data.bets) ? data.bets : null;
        if (!arr) throw new Error("not a list");
        const pids = new Set(parlays.map((p) => p.id));
        const padd = (Array.isArray(data.parlays) ? data.parlays : []).filter((p) => p && p.id && Array.isArray(p.legs) && !pids.has(p.id));
        parlays = [...padd, ...parlays];
        const ids = new Set(bets.map((b) => b.id));
        const added = arr.filter((b) => b && b.id && b.ticker && !ids.has(b.id));
        bets = [...added, ...bets].sort((a, b) => (b.created || "").localeCompare(a.created || "")); save();
        alert(`Imported ${added.length} bet(s)` + (padd.length ? ` and ${padd.length} parlay(s).` : ".")); render();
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
      inParlays(b).length ? el("p", { class: "secondary", text: `🔗 In ${inParlays(b).length} parlay${inParlays(b).length > 1 ? "s" : ""}` + (b.leg_only ? ", placed only as a parlay leg." : ".") + " Deleting this bet removes it from the parlay." }) : null,
      m ? el("p", { class: "secondary", text: `Kalshi: ${m.status}${m.result ? ", result " + m.result.toUpperCase() : ""}${m.final_value ? ` (final ${m.final_value})` : ""}` }) : null,
      el("div", { class: "form" }, el("label", null, "Status", st), el("label", null, "Price (¢)", pr), el("label", null, "Contracts", n),
        el("label", null, "Fee ($)", f), el("label", { class: "wide" }, "Note", note)),
      el("div", { style: "margin-top:16px;display:flex;gap:8px" }, saveBtn, del,
        b.url ? el("a", { class: "btn", href: b.url, target: "_blank", rel: "noopener", text: "Kalshi" }) : null));
  }

  function renderTab(view, summaryEl) {
    const own = bets.filter(counts);
    const pst = parlays.map((p) => ({ p, st: parlayStatus(p) }));
    const settled = own.filter((b) => b.status !== "open");
    const psettled = pst.filter((x) => x.st !== "open");
    const won = own.filter((b) => b.status === "won").length + pst.filter((x) => x.st === "won").length;
    const lost = own.filter((b) => b.status === "lost").length + pst.filter((x) => x.st === "lost").length;
    const open = own.filter((b) => b.status === "open");
    const popen = pst.filter((x) => x.st === "open");
    const staked = settled.reduce((s, b) => s + cost(b), 0) + psettled.reduce((s, x) => s + x.p.stake, 0);
    const profit = settled.reduce((s, b) => s + (pnl(b) || 0), 0) + psettled.reduce((s, x) => s + parlayPnl(x.p), 0);
    const pprofit = psettled.reduce((s, x) => s + parlayPnl(x.p), 0);
    const expected = settled.filter((b) => b.ev_at_entry != null).reduce((s, b) => s + b.ev_at_entry * b.contracts, 0)
      + psettled.filter((x) => x.p.fair_at_entry != null).reduce((s, x) => s + x.p.fair_at_entry * x.p.payout - x.p.stake, 0);
    const nSettled = settled.length + psettled.length;
    const tile = (k, v, d, cls) => el("div", { class: "tile" }, el("div", { class: "k", text: k }), el("div", { class: "v " + (cls || ""), text: v }), d ? el("div", { class: "d", text: d }) : null);
    summaryEl.replaceChildren(
      tile("Record", `${won}–${lost}`, `${open.length + popen.length} open · ${own.filter((b) => b.status === "void").length + pst.filter((x) => x.st === "void").length} void` + (parlays.length ? " · parlays count once" : "")),
      tile("Profit / loss", money(nSettled ? profit : null), nSettled ? `ROI ${staked ? (100 * profit / staked).toFixed(1) : 0}% on $${staked.toFixed(2)}` : "no settled bets yet", profit > 0 ? "pos" : profit < 0 ? "neg" : ""),
      tile("Expected profit", money(nSettled ? expected : null), "what the site's EV predicted for settled bets"),
      tile("Open exposure", `$${(open.reduce((s, b) => s + cost(b), 0) + popen.reduce((s, x) => s + x.p.stake, 0)).toFixed(2)}`, `${open.length + popen.length} waiting to settle`),
      parlays.length ? tile("Parlays", `${pst.filter((x) => x.st === "won").length}–${pst.filter((x) => x.st === "lost").length}`, psettled.length ? `${money(pprofit)} · ${popen.length} open` : `${popen.length} open`, pprofit > 0 ? "pos" : pprofit < 0 ? "neg" : "") : null);

    const rows = bets.map((b) => {
      const now = b.status === "open" ? sidePrice(live[b.ticker], b.side) : null;
      return { ...b, cost: cost(b), pnl: pnl(b), now, clv: now == null ? null : now - b.price, mtm: now == null ? null : b.contracts * (now - b.price) - b.fee };
    });
    const badge = (s) => el("span", { class: "bet-status " + s, text: s === "open" ? "Open" : s[0].toUpperCase() + s.slice(1) });
    const box = (r) => el("input", { type: "checkbox", class: "pick-box", "aria-label": "Select for a parlay", checked: picked.has(r.id),
      onclick: (e) => { e.stopPropagation(); e.target.checked ? picked.add(r.id) : picked.delete(r.id); drawBar(); } });
    const cols = [
      { label: "", key: null, render: box },
      { label: "Placed", key: "created", hideSm: true, render: (r) => el("div", null, el("div", { text: new Date(r.created).toLocaleDateString([], { month: "short", day: "numeric" }) }), el("div", { class: "secondary", text: timeShort(r.game_time) })) },
      { label: "Bet", key: "title", render: (r) => el("div", null, el("div", { class: "primary", text: r.title }), el("div", { class: "secondary" }, (r.game || "") + (r.note ? ` · ${r.note}` : ""),
          inParlays(r).length ? el("span", { class: "leg-tag", text: r.leg_only ? "🔗 parlay leg only" : `🔗 also in ${inParlays(r).length} parlay${inParlays(r).length > 1 ? "s" : ""}` }) : null)) },
      { label: "Side", key: "side", render: (r) => el("span", null, el("span", { class: "side " + r.side, text: r.kind === "prop" ? (r.side === "YES" ? "OVER" : "UNDER") : r.side }),
          el("span", { class: "sm-only secondary", text: " @ " + price(r.price) })) },
      { label: "Price", key: "price", num: true, hideSm: true, render: (r) => price(r.price) },
      { label: "Qty", key: "contracts", num: true, hideSm: true, render: (r) => String(r.contracts) },
      { label: "Cost", key: "cost", num: true, hideSm: true, render: (r) => "$" + r.cost.toFixed(2) },
      { label: "EV at entry", key: "ev_at_entry", num: true, hideSm: true, render: (r) => cents(r.ev_at_entry) },
      { label: "Now", key: "now", num: true, hideSm: true, title: "Current Kalshi mid for your side (open bets). Above your price = the market moved your way", render: (r) => r.now == null ? "–" : el("span", { class: r.clv > 0 ? "pos" : r.clv < 0 ? "neg" : "" }, price(r.now)) },
      { label: "Status", key: "status", render: (r) => badge(r.status) },
      { label: "P/L", key: "pnl", num: true, render: (r) => r.leg_only ? el("span", { class: "secondary", title: "Counted in the parlay instead", text: "in parlay" }) : r.pnl != null ? el("span", { class: r.pnl > 0 ? "pos" : r.pnl < 0 ? "neg" : "", text: money(r.pnl) })
          : r.mtm != null ? el("span", { class: "secondary", title: "Mark-to-market at the current mid", text: money(r.mtm) + "*" }) : "–" },
    ];
    const fileIn = el("input", { type: "file", accept: "application/json,.json", hidden: true, onchange: (e) => e.target.files[0] && importJSON(e.target.files[0]) });
    const refreshBtn = el("button", { class: "btn", type: "button", text: "Check results now", onclick: async () => { await check(true); render(); } });
    const bar = el("div", { class: "parlay-bar" });
    function drawBar() {
      const n = picked.size;
      bar.hidden = !n;
      bar.replaceChildren(el("span", { text: `${n} bet${n === 1 ? "" : "s"} selected` }),
        el("button", { class: "btn primary", type: "button", disabled: n < 2, text: n < 2 ? "Pick at least 2 to make a parlay" : `🔗 Combine ${n} into a parlay`, onclick: () => parlayForm(null) }),
        el("button", { class: "btn ghost", type: "button", text: "Clear", onclick: () => { picked.clear(); renderTab(view, summaryEl); } }));
    }
    drawBar();
    const plist = parlays.slice().sort((a, b) => (parlayStatus(b) === "open") - (parlayStatus(a) === "open") || (b.created || "").localeCompare(a.created || ""));
    view.replaceChildren(...[
      el("div", { class: "bets-bar" },
        el("p", { class: "secondary", text: "Track bets with the ＋ Track this bet button in any prop or game view. Open bets settle automatically from Kalshi's results. Saved in this browser only: export a backup to keep them safe or move them to another device. * = value at today's Kalshi price." }),
        el("div", { class: "bets-actions" }, refreshBtn,
          el("button", { class: "btn", type: "button", text: "Export CSV", onclick: exportCSV }),
          el("button", { class: "btn", type: "button", text: "Backup", onclick: () => download("kalshi-bets-backup.json", JSON.stringify({ bets, parlays }, null, 1), "application/json") }),
          el("button", { class: "btn", type: "button", text: "Restore", onclick: () => fileIn.click() }), fileIn)),
      parlays.length ? el("section", { class: "parlays" }, el("h3", null, "Parlays ", el("span", { class: "secondary", text: `${popen.length} open` })),
        el("div", { class: "parlay-grid" }, plist.map(parlayCard))) : null,
      rows.length ? el("div", { class: "bets-head" }, el("h3", null, "Bets"),
        el("span", { class: "secondary small", text: "Tick 2 or more bets, then Combine to track them as a parlay." })) : null,
      rows.length ? table(cols, sortRows(rows, sort), sort, editForm) : null,
      bar,
      rows.length ? null
        : el("div", { class: "table-wrap empty", text: "No bets tracked yet. Open any prop or game and press ＋ Track this bet after you place it on Kalshi." })].filter(Boolean));
    check(false).then((did) => { if (did && S.tab === "bets") renderTab(view, summaryEl); });
  }

  return { trackButton, renderTab, check,
           count: () => bets.filter((b) => b.status === "open" && counts(b)).length + parlays.filter((p) => parlayStatus(p) === "open").length };
})();
