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
