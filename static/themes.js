/* Themes: a light/dark mode plus a "skin" (Classic, Winter, or any NBA team's colours).
   Skins only set colour tokens; every accent is checked for readable contrast and nudged if needed.
   Team colours only (no logos). Saved per browser. */
(function () {
  const TEAMS = [
    ["ATL", "Atlanta Hawks", "#E03A3E", "#26282A"], ["BOS", "Boston Celtics", "#007A33", "#BA9653"],
    ["BKN", "Brooklyn Nets", "#000000", "#A1A1A4"], ["CHA", "Charlotte Hornets", "#1D1160", "#00788C"],
    ["CHI", "Chicago Bulls", "#CE1141", "#000000"], ["CLE", "Cleveland Cavaliers", "#860038", "#FDBB30"],
    ["DAL", "Dallas Mavericks", "#00538C", "#B8C4CA"], ["DEN", "Denver Nuggets", "#0E2240", "#FEC524"],
    ["DET", "Detroit Pistons", "#C8102E", "#1D42BA"], ["GSW", "Golden State Warriors", "#1D428A", "#FFC72C"],
    ["HOU", "Houston Rockets", "#CE1141", "#C4CED4"], ["IND", "Indiana Pacers", "#002D62", "#FDBB30"],
    ["LAC", "LA Clippers", "#C8102E", "#1D428A"], ["LAL", "Los Angeles Lakers", "#552583", "#FDB927"],
    ["MEM", "Memphis Grizzlies", "#5D76A9", "#12173F"], ["MIA", "Miami Heat", "#98002E", "#F9A01B"],
    ["MIL", "Milwaukee Bucks", "#00471B", "#EEE1C6"], ["MIN", "Minnesota Timberwolves", "#0C2340", "#78BE20"],
    ["NOP", "New Orleans Pelicans", "#0C2340", "#C8102E"], ["NYK", "New York Knicks", "#006BB6", "#F58426"],
    ["OKC", "Oklahoma City Thunder", "#007AC1", "#EF3B24"], ["ORL", "Orlando Magic", "#0077C0", "#C4CED4"],
    ["PHI", "Philadelphia 76ers", "#006BB6", "#ED174C"], ["PHX", "Phoenix Suns", "#1D1160", "#E56020"],
    ["POR", "Portland Trail Blazers", "#E03A3E", "#000000"], ["SAC", "Sacramento Kings", "#5A2D81", "#63727A"],
    ["SAS", "San Antonio Spurs", "#000000", "#C4CED4"], ["TOR", "Toronto Raptors", "#CE1141", "#000000"],
    ["UTA", "Utah Jazz", "#3E2680", "#F9A01B"], ["WAS", "Washington Wizards", "#002B5C", "#E31837"],
  ];
  const BASE = {
    light: { bg: "#f6f6f4", s1: "#ffffff", s2: "#f0f0ed", border: "#e2e2de", text: "#191919", text2: "#666666" },
    dark: { bg: "#111111", s1: "#191919", s2: "#222222", border: "#2e2e2e", text: "#efefef", text2: "#9c9c9c" },
  };
  const WINTER = {
    light: { bg: "#eef4fa", s1: "#ffffff", s2: "#e6eff8", border: "#d3e1ee", text: "#13263a", text2: "#55697f",
             accent: "#2468a8", c1: "#7fb3e0", c2: "#ffffff", chip: "#e3eef9" },
    dark: { bg: "#0b1622", s1: "#112030", s2: "#162a3d", border: "#21374d", text: "#e8f1fa", text2: "#93a9bf",
            accent: "#7cc0f5", c1: "#7cc0f5", c2: "#c9e4f8", chip: "#15304a" },
  };

  const hex = (h) => { h = h.replace("#", ""); return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)); };
  const toHex = (rgb) => "#" + rgb.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join("");
  const mix = (a, b, t) => { const x = hex(a), y = hex(b); return toHex(x.map((v, i) => v + (y[i] - v) * t)); };
  const lum = (h) => { const c = hex(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
  const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const readable = (color, bg, min) => {
    // nudge toward black (light bg) or white (dark bg) until it reaches the contrast target
    const toward = lum(bg) > 0.4 ? "#000000" : "#ffffff";
    let c = color;
    for (let t = 0.08; contrast(c, bg) < min && t <= 1; t += 0.08) c = mix(color, toward, t);
    return c;
  };

  const DEFAULT = { skin: "winter", mode: "dark", snow: true };
  function systemDark() { return matchMedia("(prefers-color-scheme: dark)").matches; }
  function load() {
    try {
      // theme3: choices made since the site started defaulting to dark Winter with snow
      const st = JSON.parse(localStorage.getItem("theme3") || "null");
      return st || { ...DEFAULT };
    } catch { return { ...DEFAULT }; }
  }
  function save(st) { try { localStorage.setItem("theme3", JSON.stringify(st)); } catch {} }

  function tokens(st) {
    const dark = st.mode === "dark" || (st.mode !== "light" && systemDark());
    const m = dark ? "dark" : "light";
    if (st.skin === "winter") {
      const w = WINTER[m];
      return { dark, bg: w.bg, s1: w.s1, s2: w.s2, border: w.border, text: w.text, text2: w.text2, accent: w.accent,
               chip: w.chip, c1: w.c1, c2: w.c2, hero: dark ? "linear-gradient(135deg,#0f2133,#173350)" : "linear-gradient(135deg,#ffffff,#dcebf8)" };
    }
    const team = TEAMS.find((t) => t[0] === st.skin);
    const b = BASE[m];
    if (!team) return { dark, ...b, accent: readable(readable(dark ? "#338ced" : "#257de0", b.s1, 4.5), b.bg, 4.5), chip: dark ? "#1d2a3a" : "#eef3fb", c1: null, c2: null, hero: "transparent" };
    const [, , p, s] = team;
    // pick whichever team colour reads better on cards, then make sure it is readable
    const first = contrast(p, b.s1) >= contrast(s, b.s1) ? p : s;
    // must read on cards and on the (tinted) page background, where the tabs sit
    const pageBg = mix(b.bg, p, dark ? 0.06 : 0.04);
    const accent = readable(readable(first, b.s1, 4.5), pageBg, 4.5);
    return {
      dark, accent,
      bg: mix(b.bg, p, dark ? 0.06 : 0.04), s1: b.s1, s2: mix(b.s2, p, dark ? 0.1 : 0.06), border: mix(b.border, p, dark ? 0.22 : 0.14),
      text: b.text, text2: b.text2, chip: mix(b.s1, accent, dark ? 0.2 : 0.1), c1: p, c2: s,
      hero: dark ? `linear-gradient(135deg, ${mix("#111111", p, 0.35)}, ${mix("#111111", s, 0.2)})`
                 : `linear-gradient(135deg, ${mix("#ffffff", p, 0.12)}, ${mix("#ffffff", s, 0.12)})`,
    };
  }

  function apply(st) {
    const t = tokens(st), r = document.documentElement;
    r.dataset.theme = t.dark ? "dark" : "light";
    r.dataset.skin = st.skin || "classic";
    const set = (k, v) => r.style.setProperty(k, v);
    set("--bg", t.bg); set("--surface-1", t.s1); set("--surface-2", t.s2); set("--border", t.border);
    set("--text-primary", t.text); set("--text-secondary", t.text2); set("--accent", t.accent); set("--chip", t.chip);
    set("--on-accent", contrast("#ffffff", t.accent) >= 4.5 ? "#ffffff" : "#111111");
    set("--hero", t.hero);
    set("--stripe", t.c1 ? `linear-gradient(90deg, ${t.c1} 0 60%, ${t.c2} 60% 100%)` : "transparent");
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t.bg);
    snow(st.skin === "winter" && st.snow !== false);
  }

  let flakes = null;
  function snow(on) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) on = false;
    if (!on) { flakes?.remove(); flakes = null; return; }
    if (flakes) return;
    if (!document.body) return;            // too early (script runs in <head>); DOMContentLoaded applies again
    flakes = document.createElement("div");
    flakes.className = "snow"; flakes.setAttribute("aria-hidden", "true");
    for (let i = 0; i < 40; i++) {
      const f = document.createElement("i");
      f.style.left = Math.random() * 100 + "vw";
      f.style.animationDuration = 8 + Math.random() * 10 + "s";
      f.style.animationDelay = -Math.random() * 18 + "s";
      f.style.opacity = 0.35 + Math.random() * 0.5;
      f.style.transform = `scale(${0.5 + Math.random()})`;
      flakes.append(f);
    }
    document.body.append(flakes);
  }

  let state = load();
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => { if (!state.mode || state.mode === "auto") { apply(state); window.dispatchEvent(new Event("themechange")); } });
  document.addEventListener("DOMContentLoaded", () => apply(state));
  apply(state);

  window.Themes = {
    TEAMS, get: () => ({ ...state }),
    set(patch) { state = { ...state, ...patch }; save(state); apply(state); window.dispatchEvent(new Event("themechange")); },
    preview: (skin) => tokens({ ...state, skin }),
  };
})();
