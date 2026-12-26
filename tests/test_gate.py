from typing import Any

from evalgate.gate import compare, signed_rank_p


def results(scores: dict[str, float], cost: float = 0.01, critical: tuple[str, ...] = ()) -> dict[str, Any]:
    cases = {
        c: {"score": s, "critical": c in critical, "cost": cost, "latency_s": 1.0, "refusals": 0}
        for c, s in scores.items()
    }
    return {"model": "m", "cases": cases}


BASE = {f"c{i:02}": 1.0 for i in range(30)}


def test_signed_rank_p() -> None:
    assert signed_rank_p([]) == signed_rank_p([0.0, 0.0]) == 1.0
    assert signed_rank_p([-1.0] * 10) < 0.01  # every case worse
    assert signed_rank_p([1.0] * 10) > 0.99  # every case better
    assert 0.3 < signed_rank_p([-1.0, 1.0, -0.5, 0.5]) < 0.7  # balanced
    # a few big drops outweigh many tiny gains: the sign test would call this an improvement
    assert signed_rank_p([-1.0] * 8 + [1 / 3] * 6) < 0.05


def test_identical_runs_pass() -> None:
    ok, report = compare(results(BASE), results(BASE))
    assert ok, report
    assert "✅ pass" in report


def test_a_broad_regression_blocks() -> None:
    head = {**BASE, **{f"c{i:02}": 0.0 for i in range(8)}}
    ok, report = compare(results(BASE), results(head))
    assert not ok
    assert "quality dropped 26.7 points" in report
    assert "`c00`: 100% → 0%" in report


def test_one_case_flipping_is_noise_not_a_regression() -> None:
    ok, _ = compare(results(BASE), results({**BASE, "c00": 0.0}))
    assert ok


def test_a_critical_case_must_pass_every_sample() -> None:
    ok, report = compare(results(BASE, critical=("c03",)), results({**BASE, "c03": 2 / 3}, critical=("c03",)))
    assert not ok
    assert "critical case(s) not passing every sample: c03" in report


def test_removing_cases_blocks() -> None:
    head = {c: s for c, s in BASE.items() if c != "c07"}
    ok, report = compare(results(BASE), results(head))
    assert not ok
    assert "removed from the suite: c07" in report


def test_new_cases_are_reported_not_compared() -> None:
    ok, report = compare(results(BASE), results({**BASE, "new": 0.0}))
    assert ok
    assert "1 new case(s)" in report


def test_cost_increase_blocks() -> None:
    ok, report = compare(results(BASE, cost=0.010), results(BASE, cost=0.012))
    assert not ok
    assert "cost per case up 20%" in report
    assert compare(results(BASE, cost=0.010), results(BASE, cost=0.0105))[0]


def test_no_shared_cases_blocks() -> None:
    assert not compare(results({"a": 1.0}), results({"b": 1.0}))[0]


def test_unmarking_a_critical_case_does_not_bypass_it() -> None:
    ok, report = compare(results(BASE, critical=("c03",)), results({**BASE, "c03": 0.0}))
    assert not ok
    assert "critical case(s) not passing every sample: c03" in report


def test_a_critical_case_failing_on_base_is_reported_but_does_not_block() -> None:
    ok, report = compare(results({**BASE, "c03": 0.0}, critical=("c03",)), results(BASE, critical=("c03",)))
    assert ok
    assert "critical case(s) already failing on base: c03" in report
