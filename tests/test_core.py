import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.edge import best_side, find_ladder_arbs, taker_fee
from app.espn import Game
from app.kalshi import parse_event
from app.model import prob_at_least
from app.teammates import multiplier


def test_fee_rounds_up_to_cent():
    assert taker_fee(0.50) == 0.02   # 0.07*0.25 = 0.0175 -> 0.02
    assert taker_fee(0.05) == 0.01   # 0.003325 -> 0.01
    assert taker_fee(0.99) == 0.01


def test_parse_event_handles_long_codes():
    assert parse_event("KXNBAPTS-26DEC02MINLAC") == (dt.date(2026, 12, 2), "MIN", "LAC")
    assert parse_event("KXNBAGAME-26DEC07GSWNOP") == (dt.date(2026, 12, 7), "GS", "NO")
    assert parse_event("KXNBAGAME-26DEC03UTAPOR") == (dt.date(2026, 12, 3), "UTAH", "POR")


def test_probabilities_monotone_and_sane():
    ps = [prob_at_least(20.0, 2.5, k) for k in (10, 15, 20, 25, 30)]
    assert all(a > b for a, b in zip(ps, ps[1:]))
    assert 0.4 < prob_at_least(20.0, 2.5, 20) < 0.6
    assert prob_at_least(5.0, 1.0, 0) == 1.0


def test_best_side_ev_includes_fee():
    sides = {s.side: s for s in best_side(0.60, 0.50, 0.52, 10, 10)}
    assert abs(sides["YES"].ev - (0.60 - 0.50 - 0.02)) < 1e-9
    assert sides["NO"].ev < 0


def test_ladder_arb_detected_only_when_cheap():
    ladder = [{"ticker": "a", "threshold": 20, "yes_ask": 0.40, "no_ask": 0.62},
              {"ticker": "b", "threshold": 25, "yes_ask": 0.45, "no_ask": 0.50}]
    arbs = find_ladder_arbs(ladder)   # YES 20+ @.40 + NO 25+ @.50 + fees .04 = .94 < 1
    assert len(arbs) == 1 and arbs[0]["locked_profit"] > 0
    ladder[1]["no_ask"] = 0.58
    assert find_ladder_arbs(ladder) == []


def test_moneyline_devig():
    g = Game("1", "", "STATUS_SCHEDULED", "", "MIA", "WSH", "14", "27", -10.5, 231.5, ml_home=-478, ml_away=360)
    p = g.p_home_ml()
    assert 0.78 < p < 0.82


def test_usage_multiplier():
    assert multiplier(0.0, 0.66) == 1.0
    assert abs(multiplier(0.2, 0.66) - (1 + 0.66 * 0.25)) < 1e-9
    assert multiplier(-0.1, 0.66) < 1.0


def test_dvp_factor_direction_and_shrink():
    from app.dvp import DvPAccumulator
    from app.history import HistGame, PlayerLine

    def line(pid, team, reb, pos):
        return PlayerLine(pid, pid, team, True, 30, 10, reb, 1, reb - 1, 3, 1, 0, 2, 2, 4, 10, 1, 2, 2, 0, pos)

    acc = DvPAccumulator({"c1": "C", "c2": "C", "c3": "C", "g1": "PG"})
    for i in range(10):
        # team B's center grabs 15 boards vs team A; A's center grabs 8 vs B
        g = HistGame(str(i), dt.date(2026, 11, 1 + i), "", "A", "B", 100, 100, None, None,
                     [line("c1", "A", 8, "C"), line("c2", "B", 15, "C"), line("g1", "A", 4, "PG"), line("c3", "B", 4, "C")])
        acc.add(g)
    loose, tight = acc.snapshot(shrink=0.0), acc.snapshot(shrink=1000.0)
    assert loose.factor("A", "C", "reb") > 1.0 > loose.factor("B", "C", "reb")   # A allows more boards to centers
    assert abs(tight.factor("A", "C", "reb") - 1.0) < 0.02                        # heavy shrink -> near average


def test_sportsbook_devig_and_ladder():
    from app import sportsbook as S

    def item(aid, name, american, total=None, target=None):
        it = {"athlete": {"$ref": f"x/athletes/{aid}?a"}, "type": {"name": name},
              "odds": {"american": {"value": american, "open": american}}}
        if total is not None:
            it["odds"]["total"] = {"value": str(total), "open": str(total)}
        if target is not None:
            it["current"] = {"target": {"value": target}}
        return it
    items = [item("1", "Total Points", "-124", 22.5), item("1", "Total Points", "-103", 22.5),
             item("1", "Points Milestones", "-125", target=23), item("1", "Points Milestones", "+344", target=30),
             item("1", "Points Milestones", "-315", target=15), item("1", "Points Milestones", "-182", target=20)]
    bl = S.parse(items)["1"]["pts"]
    assert abs(bl.p_over - 0.522) < 0.002
    assert abs(bl.fair_prob(23) - bl.p_over) < 1e-9
    assert bl.fair_prob(15) > bl.fair_prob(20) > bl.fair_prob(23) > bl.fair_prob(30)
    assert bl.fair_prob(30) < 0.226          # vig removed from the one-sided +344 price
    m = S.anchored_mean(20.0, 1.5, 22.5, 0.6)
    assert abs(S.sf(m, 1.5, 23) - 0.6) < 1e-6


def test_alerts_threshold_and_dedupe():
    from app import alerts
    alerts._sent.clear()
    opp = {"ticker": "T1", "side": "YES", "ev": 0.12, "grade": "A", "player": "X", "threshold": 10, "stat_label": "Points",
           "price": 0.4, "game": "A @ B", "model_prob": 0.5, "fair_prob": 0.55, "book_prob": 0.56, "live": False}
    low = {**opp, "ticker": "T2", "ev": 0.03}
    board = {"opportunities": [opp, low], "game_opportunities": []}
    got = alerts.pending(board)
    assert [c["key"] for c in got] == ["T1|YES"]
    alerts._sent["T1|YES"] = 0.12
    assert alerts.pending(board) == []
    opp["ev"] = 0.18
    assert len(alerts.pending(board)) == 1


def test_shot_kind_labels():
    from app.history import shot_kind
    assert shot_kind("Driving Layup Shot") == "drv"
    assert shot_kind("Alley Oop Dunk Shot") == "rim"
    assert shot_kind("Cutting Layup Shot") == "rim"
    assert shot_kind("Pullup Jump Shot") == "pu"
    assert shot_kind("Driving Floating Jump Shot") == "pu"
    assert shot_kind("Jump Shot") == "cs"
    assert shot_kind("Layup Shot Putback") == "pb"
    assert shot_kind("Free Throw - 1 of 2") is None


def test_style_adjust_rewards_matching_weakness():
    from app.playtypes import StyleTable, style_adjust
    share = {"pts": {"rim_p": .3, "drv_p": .2, "pu_p": .2, "cs_p": .25, "pb_p": .05},
             "ast": {"ast_rim": .45, "ast_3": .35, "ast_oth": .2}, "fg3m": {"pu3_m": .3, "cs3_m": .7}}
    t = StyleTable({"X": {"pu_p": 1.2, "cs_p": 0.9}}, {}, {}, {}, share)
    puller = {"pts": {"rim_p": .1, "drv_p": .1, "pu_p": .7, "cs_p": .1, "pb_p": 0}, "_ft_frac": {"x": 0.0}}
    spotter = {"pts": {"rim_p": .1, "drv_p": .0, "pu_p": .0, "cs_p": .9, "pb_p": 0}, "_ft_frac": {"x": 0.0}}
    assert style_adjust(t, "X", puller, "pts") > 1.05
    assert style_adjust(t, "X", spotter, "pts") < 0.95
    assert style_adjust(t, "Y", puller, "pts") == 1.0
    assert style_adjust(t, "X", puller, "reb") == 1.0


def test_picks_need_support_and_one_per_player():
    from app.pipeline import _picks
    base = {"game": "A @ B", "live": False, "grade": "A", "side": "YES", "price": 0.5, "threshold": 10, "stat_label": "Points",
            "team": "A", "opp": "B", "proj_mean": 14.0, "hit_l10": 0.8, "hit_season": 0.7, "fair_prob": 0.6, "ticker": "T",
            "dispersion": 1.2, "proj_minutes": 30.0, "recent_min": [30.0] * 10,
            "stat": "pts", "game_time": "2026-12-05T00:30Z"}
    good = {**base, "player": "P1", "player_id": "1", "ev": 0.06, "book_prob": 0.6, "model_prob": 0.62}
    dup = {**good, "threshold": 15, "ticker": "T2", "ev": 0.05}
    weak = {**base, "player": "P2", "player_id": "2", "ev": 0.08, "book_prob": None, "model_prob": 0.45, "hit_l10": 0.3, "hit_season": 0.4}
    out = _picks([good, dup, weak], [], [{"label": "A @ B", "live": False}])[0]["A @ B"]
    assert [f["player"] for f in out["favorites"]] == ["P1"]
    assert out["best_ev"][0]["ev"] == 0.08


def test_picks_split_solid_and_home_runs():
    from app.pipeline import _picks
    base = {"game": "A @ B", "live": False, "grade": "A", "side": "YES", "threshold": 10, "stat_label": "Points",
            "team": "A", "opp": "B", "proj_mean": 14.0, "hit_l10": 0.8, "hit_season": 0.7, "ticker": "T",
            "dispersion": 1.2, "proj_minutes": 30.0, "recent_min": [30.0] * 10,
            "stat": "pts", "game_time": "2026-12-05T00:30Z"}
    solid = {**base, "player": "P1", "player_id": "1", "price": 0.55, "fair_prob": 0.62, "ev": 0.05, "book_prob": 0.62, "model_prob": 0.64}
    longshot = {**base, "player": "P2", "player_id": "2", "price": 0.12, "fair_prob": 0.15, "ev": 0.02, "book_prob": 0.15,
                "model_prob": 0.16, "hit_l10": 0.1, "hit_season": 0.12, "threshold": 30}
    out = _picks([solid, longshot], [], [{"label": "A @ B", "live": False}])[0]["A @ B"]
    assert [p["player"] for p in out["favorites"]] == ["P1"]
    assert [p["player"] for p in out["home_runs"]] == ["P2"]
    assert out["home_runs"][0]["win_prob"] == 0.15 and out["home_runs"][0]["payout"] == 8.3


def test_streak_alone_is_not_a_solid_pick():
    from app.pipeline import _picks, _pick_reasons
    base = {"game": "A @ B", "live": False, "grade": "A", "side": "YES", "price": 0.6, "threshold": 10, "stat_label": "Points",
            "team": "A", "opp": "B", "ticker": "T", "player": "P", "player_id": "1", "ev": 0.03, "dispersion": 1.2,
            "book_prob": 0.66, "model_prob": 0.66, "fair_prob": 0.66, "hit_l10": 1.0, "hit_season": 0.7}
    # minutes about to drop: streak, DK and model all say yes, but the role check fails
    shrinking = {**base, "proj_mean": 12.0, "proj_minutes": 22.0, "recent_min": [32.0] * 10}
    assert _picks([shrinking], [], [{"label": "A @ B", "live": False}])[0]["A @ B"]["favorites"] == []
    # projection barely clears the line: no cushion
    thin = {**base, "proj_mean": 9.7, "proj_minutes": 30.0, "recent_min": [30.0] * 10}
    assert _picks([thin], [], [{"label": "A @ B", "live": False}])[0]["A @ B"]["favorites"] == []
    _, why, _ = _pick_reasons({**base, "proj_mean": 12.0, "proj_minutes": 30.0, "recent_min": [30.0] * 10})
    assert any("hot streak" in w for w in why)


def test_injury_impact_always_has_text():
    import datetime as dt
    from app.history import HistGame, PlayerLine
    from app.pipeline import _impact
    def line(pid, team, mins, pts):
        return PlayerLine(pid, pid, team, False, mins, pts, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    games = [HistGame(str(i), dt.date(2026, 11, i + 1), f"2026-11-{i + 1:02d}T00:00Z", "SA", "DAL", 110, 100, None, None,
                      [line("star", "SA", 34, 28), line("bench", "SA", 12, 4), line("x", "SA", 30, 78)]) for i in range(10)]
    low = _impact({"id": "bench", "name": "Bench Guy"}, "SA", games, [])
    assert low["level"] == "minimal" and "barely change" in low["text"]
    assert _impact({"id": "star", "name": "Star"}, "SA", games, [])["level"] == "major"
    assert "hasn't played" in _impact({"id": "new", "name": "New"}, "SA", games, [])["text"]


def test_picks_by_stat_one_or_two_per_stat():
    from app.pipeline import _picks
    base = {"game": "A @ B", "live": False, "grade": "A", "side": "YES", "threshold": 10, "stat_label": "Points",
            "team": "A", "opp": "B", "proj_mean": 16.0, "hit_l10": 0.8, "hit_season": 0.7, "dispersion": 1.2,
            "proj_minutes": 30.0, "recent_min": [30.0] * 10, "price": 0.6, "fair_prob": 0.7, "book_prob": 0.7,
            "model_prob": 0.72, "stat": "pts", "game_time": "2026-12-05T00:30Z"}
    opps = [{**base, "player": f"P{i}", "player_id": str(i), "ticker": f"T{i}", "ev": 0.03 + i / 100} for i in range(4)]
    _, by, top = _picks(opps, [], [{"label": "A @ B", "live": False}])
    assert [p["player"] for p in top["solid"]["2026-12-04"]] == ["P3", "P2", "P1"]
    day = by["solid"]["2026-12-04"]
    assert by["hr"] == {}
    assert [p["player"] for p in day["pts"]] == ["P3", "P2"]
    assert day["reb"] == []


def test_per_game_picks_grouped_by_stat_in_order():
    from app.pipeline import _picks, BY_STAT
    base = {"game": "A @ B", "live": False, "grade": "A", "side": "YES", "threshold": 10, "stat_label": "Points",
            "team": "A", "opp": "B", "proj_mean": 16.0, "hit_l10": 0.8, "hit_season": 0.7, "dispersion": 1.2,
            "proj_minutes": 30.0, "recent_min": [30.0] * 10, "price": 0.6, "fair_prob": 0.7, "book_prob": 0.7,
            "model_prob": 0.72, "game_time": "2026-12-05T00:30Z"}
    opps = [{**base, "player": f"P{i}", "player_id": str(i), "ticker": f"T{i}", "ev": 0.03 + i / 100, "stat": st}
            for i, st in enumerate(["reb", "pts", "pts", "pts", "pr"])]
    g = _picks(opps, [], [{"label": "A @ B", "live": False}])[0]["A @ B"]
    assert list(g["solid_by_stat"]) == list(BY_STAT) == ["pts", "reb", "ast", "fg3m", "pra"]
    assert [p["player"] for p in g["solid_by_stat"]["pts"]] == ["P3", "P2"]          # top 2 per stat
    assert [p["stat"] for p in g["favorites"]] == ["pts", "pts", "reb"]              # flat list follows the order, no PR


def test_action_kind_labels():
    from app.history import action_kind
    assert action_kind("Cutting Dunk Shot", "X makes cutting dunk") == "cut"
    assert action_kind("Turnaround Hook Shot", "X makes 8-foot hook") == "post"
    assert action_kind("Step Back Jump Shot", "X misses 25-foot step back jumpshot") == "iso"
    assert action_kind("Fade Away Jump Shot", "X misses 18-foot fadeaway") == "iso"
    assert action_kind("Turnaround Fade Away Jump Shot", "X makes 9-foot turnaround fadeaway") == "post"
    assert action_kind("Pullup Jump Shot", "X misses 14-foot pullup") is None


def test_game_picks_rules():
    from app.pipeline import _game_picks, game_pick_label
    base = {"game": "BOS @ DET", "game_time": "2026-12-06T00:30Z", "live": False, "grade": "A", "notes": ["DET missing: X", "home on back-to-back"],
            "vegas_spread_home": 2.5, "vegas_total": 207.5, "model_margin_home": -2.7, "model_total": 209.0, "rest_home": 0, "rest_away": 3,
            "disagreement": -0.2, "kalshi_url": None}
    solid = {**base, "ticker": "T1", "kind": "spread", "team": "DET", "line": 5.5, "title": "Detroit wins by over 5.5 points",
             "side": "NO", "price": 0.68, "fair_prob": 0.28, "model_prob": 0.30, "ev": 0.019}
    dup = {**solid, "ticker": "T2", "line": 3.5, "price": 0.6, "fair_prob": 0.35, "ev": 0.01}        # same game + kind
    deep = {**base, "ticker": "T3", "kind": "total", "team": None, "line": 220.5, "title": "Over 220.5", "side": "YES",
            "price": 0.2, "fair_prob": 0.24, "model_prob": 0.25, "ev": 0.03}
    no_model = {**deep, "ticker": "T4", "kind": "winner", "team": "BOS", "line": None, "model_prob": 0.05}  # model argues against
    no_line = {**solid, "ticker": "T5", "game": "A @ B", "grade": "C"}
    out = _game_picks([solid, dup, deep, no_model, no_line])
    day = out["2026-12-05"]
    assert [p["ticker"] for p in day["solid"]] == ["T1"]
    assert [p["ticker"] for p in day["hr"]] == ["T3"]
    assert day["solid"][0]["label"] == "BOS +5.5 (DET doesn't win by 6+)"
    assert any("DET on back-to-back" in r for r in day["solid"][0]["reasons"])
    assert game_pick_label({**deep, "side": "NO"}) == "Under 220.5 total points"
    assert game_pick_label({**no_model, "side": "YES"}) == "BOS wins"


def test_weekly_steps_are_small():
    from app.weekly import _grid_step, _step
    assert _grid_step([0.0, 0.25, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0], 0.9, 0.0) == 0.8      # one notch toward the candidate
    assert _grid_step([0.5, 1.0], 1.0, 1.0) == 1.0
    assert abs(_step(0.66, 0.30, 0.1) - 0.56) < 1e-9
    assert abs(_step(0.66, 0.70, 0.1) - 0.70) < 1e-9
