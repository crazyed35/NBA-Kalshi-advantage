"""Build the full edge board: markets -> games -> players -> projections -> edges."""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
import json
import math
import os
import time
from collections import defaultdict
from typing import Optional

from . import context, dvp, espn, games as G, kalshi, lineups, pbpstats, situational, sportsbook, teammates
from .config import CURRENT_SEASON
from .edge import best_side, find_ladder_arbs, monotonic_violations
from .model import GameContext, matchup_context, project
from .names import last_first_initial, norm

STAT_ABBR = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "3PM"}


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


INJURY_RISK = {"Out": 3, "Doubtful": 2, "Questionable": 1, "Day-To-Day": 1}


def _match(player: str, team_code: str, rosters: dict[str, list[espn.RosterPlayer]]) -> Optional[espn.RosterPlayer]:
    order = [team_code] + [t for t in rosters if t != team_code] if team_code in rosters else list(rosters)
    n, lfi = norm(player), last_first_initial(player)
    for exact in (True, False):
        for t in order:
            for rp in rosters[t]:
                if (exact and norm(rp.name) == n) or (not exact and last_first_initial(rp.name) == lfi):
                    return rp
    return None


def _confidence(proj, injury: Optional[str], spread_ok: bool, market) -> tuple[str, list[str]]:
    notes, score = [], 0
    if proj.games_used >= 12:
        score += 2
    elif proj.games_used >= 6:
        score += 1
    else:
        notes.append(f"only {proj.games_used} games this season")
    if proj.minutes_cv < 0.15:
        score += 1
    elif proj.minutes_cv > 0.3:
        score -= 1
        notes.append("volatile minutes")
    if injury:
        score -= INJURY_RISK.get(injury, 1)
    if not spread_ok:
        notes.append("no Vegas line yet")
    if (market.yes_ask or 1) - (market.yes_bid or 0) > 0.15:
        notes.append("wide spread")
    grade = "A" if score >= 3 else "B" if score >= 2 else "C"
    return grade, notes


def load_book_weight() -> float:
    try:
        with open(os.path.join(os.path.dirname(__file__), "book.json")) as fh:
            return float(json.load(fh)["weight"])
    except (OSError, ValueError, KeyError):
        return 0.9


def _book_prob(bl, proj, k: int) -> Optional[float]:
    """DraftKings' fair P(stat >= k): their milestone ladder where it covers k, else the model's distribution
    rescaled to match their over/under line."""
    p = bl.fair_prob(k)
    if p is not None:
        return p
    if proj is None or bl.p_over is None or bl.line is None:
        return None
    return sportsbook.sf(sportsbook.anchored_mean(proj.mean, proj.dispersion, bl.line, bl.p_over), proj.dispersion, k)


def _median_line(points: list[tuple[float, float]]) -> Optional[float]:
    """The over/under line where P(over) = 50%, from (line, P(over)) points (rung "k+" is the over on k - 0.5),
    interpolated in log-odds. None if every point is on one side of 50%."""
    pts = sorted((x, min(max(p, 0.001), 0.999)) for x, p in points if p is not None)
    lg = lambda p: math.log(p / (1 - p))
    for (xa, pa), (xb, pb) in zip(pts, pts[1:]):
        if pa >= 0.5 >= pb and pa != pb:
            return xa + lg(pa) / (lg(pa) - lg(pb)) * (xb - xa)
    if len(pts) == 1 and abs(pts[0][1] - 0.5) < 0.08:
        return pts[0][0]
    return None


def _line_gaps(ladders, meta, opportunities) -> list[dict]:
    """Where Kalshi's ladder sets the 50/50 point compared with DraftKings' line, per player and stat. If Kalshi's
    line is higher than DraftKings', Kalshi expects more, so its NO side tends to be cheap, and vice versa."""
    best = {}       # (ladder key, side) -> best Kalshi bet on that side
    for o in opportunities:
        k = (o["ladder_key"], o["side"])
        if k not in best or o["ev"] > best[k]["ev"]:
            best[k] = o
    out = []
    for key, ladder in ladders.items():
        m = meta.get(key)
        bl = m and m["book"]
        if not bl:
            continue
        kalshi_pts = [(r["threshold"] - 0.5, (r["yes_bid"] + r["yes_ask"]) / 2) for r in ladder
                      if r["yes_bid"] is not None and r["yes_ask"] is not None and r["yes_ask"] - r["yes_bid"] <= 0.15]
        dk_pts = [(k - 0.5, p) for k, p in bl.fair.items()]
        k_line, d_line = _median_line(kalshi_pts), _median_line(dk_pts)
        if d_line is None and bl.line is not None and bl.p_over is not None and abs(bl.p_over - 0.5) < 0.08:
            d_line = bl.line
        if k_line is None or d_line is None:
            continue
        gap = k_line - d_line
        b = best.get((f"{key[0]}|{key[1]}|{key[2]}", "NO" if gap > 0 else "YES"))
        out.append({**{x: m[x] for x in ("player", "player_id", "team", "opp", "home", "stat", "stat_label", "game",
                                         "game_time", "live", "proj_mean")},
                    "ladder_key": f"{key[0]}|{key[1]}|{key[2]}", "kalshi_line": k_line, "dk_line": d_line,
                    "dk_posted": bl.line, "dk_over": bl.over_price, "dk_under": bl.under_price, "gap": gap,
                    "gap_pct": gap / max(d_line, 1.0), "lean": "NO" if gap > 0 else "YES",
                    "best": None if not b else {k: b[k] for k in ("ticker", "threshold", "side", "price", "ev", "grade")},
                    "rungs": len(ladder)})
    out.sort(key=lambda r: -abs(r["gap_pct"]))
    return out


STATUS_SHORT = {"Out": "OUT", "Doubtful": "DOUBTFUL", "Questionable": "QUESTIONABLE", "Day-To-Day": "DAY-TO-DAY",
                "Probable": "PROBABLE", "Suspension": "SUSPENDED", "GTD": "GTD"}


def _status_label(r: Optional[dict]) -> str:
    """A player's designation in plain words: ESPN's status, else RotoWire's tag/percentage."""
    if not r:
        return "?"
    if r.get("status"):
        return STATUS_SHORT.get(r["status"], r["status"].upper())
    tag = (r.get("rotowire_status") or "").upper()
    tag = {"QUES": "QUESTIONABLE", "PROB": "PROBABLE", "DOUBT": "DOUBTFUL"}.get(tag, tag)
    return tag or (f"{r['rotowire_pct']}% (RotoWire)" if r.get("rotowire_pct") is not None else "LISTED")


def _lineup_info(lp) -> Optional[dict]:
    if not lp:
        return None
    return {"play_pct": lp.play_pct, "starter": lp.starter, "confirmed": lp.confirmed, "status": lp.status}


async def build_board() -> dict:
    t0 = time.time()
    markets, game_markets, (hist_cur, hist_prior) = await asyncio.gather(
        kalshi.fetch_all_props(), G.fetch_game_markets(), context.load_history())

    games_needed = {(m.game_date, m.away, m.home) for m in markets if m.game_date}
    games_needed |= {(m.game_date, m.away, m.home) for m in game_markets}
    dates = {g[0] for g in games_needed}
    boards = await asyncio.gather(*(espn.scoreboard(dt.date.fromisoformat(d)) for d in dates))
    espn_games: dict[tuple, espn.Game] = {}
    for d, games in zip(dates, boards):
        for g in games:
            espn_games[(d, g.away, g.home)] = g

    # rosters + team scoring for every team in a game with markets
    team_ids = {}
    for key in games_needed:
        g = espn_games.get(key)
        if g:
            team_ids[g.home], team_ids[g.away] = g.home_id, g.away_id
    rosters_list, ppg_list = await asyncio.gather(
        asyncio.gather(*(espn.roster(tid, ab) for ab, tid in team_ids.items())),
        asyncio.gather(*(espn.team_ppg(tid) for tid in team_ids.values())),
    )
    rosters = dict(zip(team_ids.keys(), rosters_list))
    sched_games = [g for g in {espn_games[k].id: espn_games[k] for k in games_needed if k in espn_games}.values()]
    league, lineup_data, book_list = await asyncio.gather(
        pbpstats.league_table(), lineups.fetch(),
        asyncio.gather(*(sportsbook.event_props(g.id) for g in sched_games), return_exceptions=True))
    books = {}
    for g, b in zip(sched_games, book_list):
        if isinstance(b, dict):
            books.update(b)
    book_w = load_book_weight()
    ppg = dict(zip(team_ids.keys(), ppg_list))
    game_dates = {}
    for d, away, home in sorted(games_needed):
        for t in (away, home):
            game_dates.setdefault(t, dt.date.fromisoformat(d))
    tonight, inj_report = context.availability(rosters, hist_cur, lineup_data, hist_prior, game_dates)
    report_by_id = {r["id"]: r for lst in inj_report.values() for r in lst}
    affected = defaultdict(dict)       # injured player id -> {teammate name: usage change}
    team_hist = defaultdict(list)
    for hg in hist_cur:
        team_hist[hg.home].append(hg); team_hist[hg.away].append(hg)
    shares = {t: teammates.team_shares(team_hist[t], t) for t in rosters}
    names = {p.id: p.name for hg in hist_cur for p in hg.players}
    for lst in rosters.values():
        for rp_ in lst:
            names.setdefault(rp_.id, rp_.name)
    live_dvp = dvp.build_live(hist_cur, hist_prior)
    beta = teammates.load_beta()

    # match Kalshi players to ESPN athletes
    matched: dict[str, espn.RosterPlayer] = {}
    unmatched = set()
    for m in markets:
        g = espn_games.get((m.game_date, m.away, m.home))
        if not g:
            unmatched.add((m.player, "game not found"))
            continue
        key = f"{m.game_date}|{m.player}"
        if key in matched:
            continue
        rp = _match(m.player, m.team_code, {g.home: rosters.get(g.home, []), g.away: rosters.get(g.away, [])})
        if rp:
            matched[key] = rp
        else:
            unmatched.add((m.player, "not on roster"))

    athletes = {rp.id: rp for rp in matched.values()}
    logs_cur, logs_prior = await asyncio.gather(
        asyncio.gather(*(espn.gamelog(aid, CURRENT_SEASON) for aid in athletes)),
        asyncio.gather(*(espn.gamelog(aid, CURRENT_SEASON - 1) for aid in athletes)),
    )
    logs = {aid: (c, p) for aid, c, p in zip(athletes, logs_cur, logs_prior)}

    opportunities, ladders, proj_cache, ladder_meta = [], defaultdict(list), {}, {}
    players_out = {}
    for m in markets:
        g = espn_games.get((m.game_date, m.away, m.home))
        rp = matched.get(f"{m.game_date}|{m.player}")
        if not g or not rp:
            continue
        cur, prior = logs[rp.id]
        is_home = rp.team == g.home
        spread = None if g.spread_home is None else (g.spread_home if is_home else -g.spread_home)
        ctx = GameContext(team=rp.team, opp=g.away if is_home else g.home, home=is_home, spread=spread,
                          total=g.total, team_ppg=ppg.get(rp.team), opp_ppg=ppg.get(g.away if is_home else g.home))
        ctx.pace_factor, ctx.matchup = matchup_context(rp.team, ctx.opp, league)
        position = live_dvp.position_of(rp.id, rp.position)
        if live_dvp.config["variant"] in ("dvp3", "dvp5") and position:
            # position-specific opponent rates replace the team-level ones (pace stays separate)
            ctx.matchup = {**ctx.matchup, **live_dvp.matchup(ctx.opp, position)}
        elif live_dvp.config["variant"] == "none":
            ctx.matchup = {}
        delta, missing = teammates.missing_delta(rp.id, rp.team, team_hist[rp.team], tonight.get(rp.team, {}),
                                                 shares.get(rp.team))
        ctx.usage = teammates.component_multipliers(delta, beta)
        pkey = (rp.id, m.stat, m.game_date)
        if pkey not in proj_cache:
            proj_cache[pkey] = project(m.stat, cur, prior, ctx)
        proj = proj_cache[pkey]
        live = g.status != "STATUS_SCHEDULED"

        bl = books.get(rp.id, {}).get(m.stat)
        book_p = _book_prob(bl, proj, m.threshold) if bl else None
        ladders[(rp.id, m.stat, m.game_date)].append({
            "ticker": m.ticker, "threshold": m.threshold, "yes_bid": m.yes_bid, "yes_ask": m.yes_ask,
            "no_bid": m.no_bid, "no_ask": m.no_ask,
            "model": proj.prob_at_least(m.threshold) if proj else None, "book": book_p,
        })
        lk = (rp.id, m.stat, m.game_date)
        if lk not in ladder_meta:
            ladder_meta[lk] = {"player": rp.name, "player_id": rp.id, "team": rp.team, "opp": ctx.opp, "home": is_home,
                               "stat": m.stat, "stat_label": m.stat_label, "game": f"{g.away} @ {g.home}",
                               "game_time": g.date, "live": live, "book": bl, "proj_mean": proj.mean if proj else None}
        if rp.id not in players_out:
            players_out[rp.id] = {
                "id": rp.id, "name": rp.name, "team": rp.team, "position": rp.position, "injury": rp.injury,
                "log": [r.__dict__ for r in cur[:15]],
                "lineup": _lineup_info(lineups.lookup(lineup_data, rp.team, rp.name)),
            }
        if not proj:
            continue
        model_p = proj.prob_at_least(m.threshold)
        # fair value leans on DraftKings (backtest: their lines beat the model on every stat; see backtest_book)
        p = book_w * book_p + (1 - book_w) * model_p if book_p is not None else model_p
        # a resting NO ask isn't always published; the complement of the YES bid is the same price
        no_ask = m.no_ask if m.no_ask is not None else (1 - m.yes_bid if m.yes_bid is not None else None)
        sides = best_side(p, m.yes_ask, no_ask, m.yes_ask_size, m.yes_bid_size)
        if not sides:
            continue
        best = max(sides, key=lambda s: s.ev)
        grade, notes = _confidence(proj, rp.injury, g.total is not None, m)
        if book_p is None:
            # the model alone is the weakest signal (backtest_book), and a missing line often means news
            notes.insert(0, "no DraftKings line: model only")
            grade = "C"
        else:
            model_side_p = model_p if best.side == "YES" else 1 - model_p
            if model_side_p < best.price:
                notes.append(f"model alone disagrees (model {model_p:.0%}, DraftKings {book_p:.0%})")
            elif grade != "A" and model_side_p > best.price + 0.03:
                notes.append("model and DraftKings agree")
            if bl.line is not None and bl.open_line is not None and bl.line != bl.open_line:
                notes.append(f"DraftKings line moved {bl.open_line:g} → {bl.line:g}")
        lp = lineups.lookup(lineup_data, rp.team, rp.name)
        if lp:
            if lp.play_pct < 100:
                notes.insert(0, f"RotoWire: {lp.play_pct}% to play" + (f" ({lp.status})" if lp.status else ""))
            elif lp.starter and lp.confirmed:
                notes.append("confirmed starter")
            elif not lp.starter and lp.confirmed:
                notes.append("not in confirmed starting five")
        if position and m.stat in dvp.STATS and live_dvp.config["variant"] in ("dvp3", "dvp5"):
            d = live_dvp.describe(ctx.opp, position)[m.stat]
            if abs(d["factor"] - 1) >= 0.08 and d["rank"]:
                soft = d["factor"] > 1
                notes.append(f"{ctx.opp} allows {d['factor'] - 1:+.0%} {STAT_ABBR[m.stat]} to {position}s "
                             f"({_ordinal(d['rank'] if soft else 31 - d['rank'])} {'softest' if soft else 'toughest'})")
        if abs(best.edge) > 0.15:
            # big disagreements are more often missing information (lineups, minutes news) than free money
            notes.insert(0, "far from market price: verify lineup/minutes news")
            grade = {"A": "B", "B": "C"}.get(grade, "C")
        # --- injury status: the player's own, and edges that hinge on an uncertain teammate
        own = report_by_id.get(rp.id)
        if own and own["p_play"] < 0.95:
            notes.insert(0, f"{_status_label(own)}: our call {own['p_play']:.0%} to play ({own['call']})")
            if own["p_play"] < 0.6:
                grade = "C"
            else:
                grade = {"A": "B", "B": "C"}.get(grade, grade)
        depends = []
        uncertain = {pid: q for pid, q in tonight.get(rp.team, {}).items() if 0.05 < q < 0.95 and pid != rp.id}
        if uncertain:
            def _scenario(val):
                av = {**tonight.get(rp.team, {}), **{pid: val for pid in uncertain}}
                d2, _ = teammates.missing_delta(rp.id, rp.team, team_hist[rp.team], av, shares.get(rp.team))
                c2 = copy.copy(ctx); c2.usage = teammates.component_multipliers(d2, beta)
                pr2 = project(m.stat, cur, prior, c2)
                if pr2 is None:
                    return None
                mp2 = pr2.prob_at_least(m.threshold)
                f2 = book_w * book_p + (1 - book_w) * mp2 if book_p is not None else mp2
                return (f2 if best.side == "YES" else 1 - f2) - best.price - best.fee
            ev_play, ev_sit = _scenario(1.0), _scenario(0.0)
            who = ", ".join(f"{names.get(pid, pid)} ({_status_label(report_by_id.get(pid))}, {q:.0%} to play)"
                            for pid, q in sorted(uncertain.items(), key=lambda x: x[1]))
            if best.ev > 0 and ev_play is not None and ev_play < 0.005 and abs(ev_play - best.ev) > 0.005:
                notes.insert(0, f"edge needs {who} to sit: if they play, EV {ev_play * 100:+.1f}¢")
                depends.append("sit"); grade = "C"
            elif best.ev > 0 and ev_sit is not None and ev_sit < 0.005 and abs(ev_sit - best.ev) > 0.005:
                notes.insert(0, f"edge needs {who} to play: if they sit, EV {ev_sit * 100:+.1f}¢")
                depends.append("play"); grade = "C"
            depend_info = {"who": [{"id": pid, "name": names.get(pid, pid), "p_play": q,
                                    "status": _status_label(report_by_id.get(pid))} for pid, q in uncertain.items()],
                           "ev_if_play": ev_play, "ev_if_sit": ev_sit, "needs": depends[0] if depends else None}
        else:
            depend_info = None
        usage_boost = sum(proj_rate_share(m.stat, c) * (ctx.usage.get(c, 1.0) - 1) for c in teammates.BASE_STATS)
        if abs(usage_boost) >= 0.03:
            for x in missing:
                affected[x["id"]][rp.name] = round(usage_boost, 3)
        if abs(usage_boost) >= 0.03:
            who = ", ".join(names.get(x["id"], x["id"]) for x in missing[:3])
            notes.append(f"teammates out ({who}): {usage_boost:+.0%} usage" if who else f"rotation change: {usage_boost:+.0%}")
        opportunities.append({
            "ticker": m.ticker, "player": rp.name, "player_id": rp.id, "ladder_key": f"{rp.id}|{m.stat}|{m.game_date}", "team": rp.team, "opp": ctx.opp,
            "home": is_home, "stat": m.stat, "stat_label": m.stat_label, "threshold": m.threshold,
            "game": f"{g.away} @ {g.home}", "game_time": g.date, "game_status": g.status_detail, "live": live,
            "spread": spread, "total": g.total,
            "yes_bid": m.yes_bid, "yes_ask": m.yes_ask, "no_ask": no_ask,
            "market_mid": (m.yes_bid + m.yes_ask) / 2 if m.yes_bid and m.yes_ask else None,
            "model_prob": model_p, "fair_prob": p, "book_prob": book_p, "book_weight": book_w if book_p is not None else 0,
            "book_line": bl.line if bl else None, "book_open_line": bl.open_line if bl else None,
            "book_over": bl.over_price if bl else None, "book_under": bl.under_price if bl else None,
            "lineup": _lineup_info(lp), "proj_mean": proj.mean, "proj_minutes": proj.minutes, "proj_median": proj.quantile(0.5),
            "env_mult": proj.env_mult, "pace_factor": ctx.pace_factor, "usage_mult": usage_boost,
            "position": position, "dvp": live_dvp.describe(ctx.opp, position) if position else None,
            "dvp_variant": live_dvp.config["variant"], "dispersion": proj.dispersion, "games": proj.games_used,
            "hit_l10": proj.hit_rate(m.threshold, 10), "hit_season": proj.hit_rate(m.threshold),
            "recent": proj.recent,
            "side": best.side, "price": best.price, "fee": best.fee, "edge": best.edge, "ev": best.ev,
            "roi": best.roi, "kelly": best.kelly, "size": best.size, "volume": m.volume,
            "grade": grade, "notes": notes, "injury": rp.injury,
            "status": None if not own else {"label": _status_label(own), "p_play": own["p_play"], "call": own["call"],
                                            "reasons": own["reasons"]},
            "depends": depend_info,
            "kalshi_url": f"https://kalshi.com/markets/{m.series.lower()}",
        })

    arbs, mono = [], []
    for (pid, stat, date), ladder in ladders.items():
        name = players_out.get(pid, {}).get("name", pid)
        for a in find_ladder_arbs(ladder):
            arbs.append({"player": name, "stat": stat, "date": date, **a})
        for v in monotonic_violations(ladder):
            mono.append({"player": name, "stat": stat, "date": date, **v})

    line_gaps = _line_gaps(ladders, ladder_meta, opportunities)
    game_opps = _game_board(game_markets, espn_games, hist_cur, hist_prior, tonight)
    arbs.extend(_game_arbs(game_markets))

    games_out = []
    for key in sorted(games_needed):
        g = espn_games.get(key)
        if g:
            inj = {}
            for t in (g.away, g.home):
                inj[t] = [{**r, "label": _status_label(r),
                           "affects": sorted(affected.get(r["id"], {}).items(), key=lambda x: -abs(x[1]))[:6]}
                          for r in inj_report.get(t, [])]
            games_out.append({"label": f"{g.away} @ {g.home}", "time": g.date, "status": g.status_detail,
                              "live": g.status != "STATUS_SCHEDULED", "spread_home": g.spread_home, "total": g.total,
                              "away": g.away, "home": g.home, "injuries": inj})

    opportunities.sort(key=lambda o: o["ev"], reverse=True)
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "build_seconds": round(time.time() - t0, 2),
        "market_count": len(markets),
        "games": games_out,
        "opportunities": opportunities,
        "game_opportunities": game_opps,
        "ladders": {f"{pid}|{stat}|{date}": sorted(l, key=lambda r: r["threshold"]) for (pid, stat, date), l in ladders.items()},
        "arbs": sorted(arbs, key=lambda a: -a["locked_profit"]),
        "line_gaps": line_gaps,
        "monotonic_violations": mono,
        "players": players_out,
        "unmatched": sorted({u[0] for u in unmatched}),
    }


def proj_rate_share(stat: str, comp: str) -> float:
    """Rough share of a combo stat contributed by each component, for describing the usage boost."""
    from .model import STATS
    comps = STATS[stat][0]
    if comp not in comps:
        return 0.0
    typical = {"pts": 18, "reb": 7, "ast": 5, "fg3m": 2.5}
    return typical[comp] / sum(typical[c] for c in comps)


def _game_board(game_markets, espn_games, hist_cur, hist_prior, tonight) -> list[dict]:
    """Winner / spread / total edges. Fair value = sportsbook line (devigged moneyline for winners) with the
    ratings + situational model as fallback before lines post and as a disagreement signal."""
    ratings = G.ratings_from_history(hist_cur, hist_prior)
    values = situational.player_values(hist_cur, hist_prior)
    coefs = situational.load_coefs()
    out, proj_cache = [], {}
    for m in game_markets:
        g = espn_games.get((m.game_date, m.away, m.home))
        if not g or ratings is None:
            continue
        key = (m.game_date, m.away, m.home)
        if key not in proj_cache:
            date = dt.date.fromisoformat(m.game_date)
            sit = situational.situation(g.home, g.away, date, [h for h in hist_cur if h.date < date], values, tonight)
            proj_cache[key] = (G.project_game(ratings, g.home, g.away, g.spread_home, g.total, sit=sit, coefs=coefs), sit)
        gp, sit = proj_cache[key]
        if gp is None:
            continue
        if m.kind == "winner" and g.p_home_ml() is not None:
            ph = g.p_home_ml()
            p = ph if m.team == g.home else 1 - ph
            basis = "DraftKings moneyline (no-vig)"
        else:
            p = G.model_prob(gp, m)
            basis = "sportsbook line" if gp.source == "vegas" else "model (no line yet)"
        sides = best_side(p, m.yes_ask, m.no_ask, m.yes_ask_size, m.yes_bid_size)
        if not sides:
            continue
        best = max(sides, key=lambda x: x.ev)
        model_only = G.GameProjection(gp.home, gp.away, gp.model_margin, gp.model_total, None, None,
                                      gp.model_margin, gp.model_total, "model")
        notes = sit.labels()
        for team, det in sit.injury_detail.items():
            outs = [d["player"] for d in det if d["effect"] <= -1.0]
            if outs:
                notes.append(f"{team} missing: " + ", ".join(outs[:3]))
        disagreement = None
        if gp.vegas_margin is not None:
            disagreement = gp.model_margin - gp.vegas_margin if m.kind != "total" else gp.model_total - (gp.vegas_total or gp.model_total)
            if abs(disagreement) >= 4:
                notes.append(f"model differs from line by {disagreement:+.1f} pts - check for late injury news")
        out.append({
            "ticker": m.ticker, "kalshi_url": f"https://kalshi.com/markets/{m.ticker.split('-')[0].lower()}", "kind": m.kind, "title": m.title, "team": m.team, "line": m.line,
            "game": f"{g.away} @ {g.home}", "game_time": g.date, "game_status": g.status_detail,
            "live": g.status != "STATUS_SCHEDULED",
            "vegas_spread_home": g.spread_home, "vegas_total": g.total, "ml_home": g.ml_home, "ml_away": g.ml_away,
            "model_margin_home": gp.model_margin, "model_total": gp.model_total,
            "situational_margin": gp.situational_margin, "situational_total": gp.situational_total,
            "rest_home": sit.rest_home, "rest_away": sit.rest_away,
            "injury_home": sit.injury_home, "injury_away": sit.injury_away, "injury_detail": sit.injury_detail,
            "fair_prob": p, "model_prob": G.model_prob(model_only, m), "basis": basis,
            "yes_bid": m.yes_bid, "yes_ask": m.yes_ask, "no_ask": m.no_ask, "volume": m.volume,
            "side": best.side, "price": best.price, "fee": best.fee, "edge": best.edge, "ev": best.ev,
            "roi": best.roi, "kelly": best.kelly, "size": best.size, "notes": notes, "disagreement": disagreement,
            "grade": "A" if basis != "model (no line yet)" else "C",
        })
    out.sort(key=lambda o: o["ev"], reverse=True)
    return out


def _game_arbs(game_markets) -> list[dict]:
    """Locks across game markets: both teams' YES under $1, and spread/total ladders priced out of order."""
    from .edge import taker_fee
    out = []
    by_event = defaultdict(list)
    for m in game_markets:
        by_event[(m.game_date, m.away, m.home, m.kind, m.team if m.kind == "spread" else None)].append(m)
    for (date, away, home, kind, team), ms in by_event.items():
        label = f"{away} @ {home}"
        if kind == "winner":
            ys = [m for m in ms if m.yes_ask is not None]
            if len(ys) == 2:
                cost = sum(m.yes_ask + taker_fee(m.yes_ask) for m in ys)
                if cost < 1:
                    out.append({"player": label, "stat": "winner", "date": date,
                                "buy_yes": ys[0].ticker, "yes_threshold": ys[0].team, "yes_ask": ys[0].yes_ask,
                                "buy_no": ys[1].ticker + " (YES)", "no_threshold": ys[1].team, "no_ask": ys[1].yes_ask,
                                "cost": round(cost, 4), "locked_profit": round(1 - cost, 4)})
            continue
        ladder = [{"ticker": m.ticker, "threshold": m.line, "yes_ask": m.yes_ask, "no_ask": m.no_ask,
                   "yes_bid": m.yes_bid} for m in ms if m.line is not None]
        for a in find_ladder_arbs(ladder):
            out.append({"player": label + (f" {team}" if team else ""), "stat": kind, "date": date, **a})
    return out
