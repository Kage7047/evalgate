"""Controls: prove the gate on simulated models whose true quality is known.

Each case has a true pass probability; a run draws `samples` Bernoulli trials per case.
A noise-only change (same model, recorded again) must almost never block; a real
regression must almost always block; and the naive gate ("block if the score fell")
must show why a significance test is needed.

Run `python tests/test_controls.py` to print the table in the README.
"""

from __future__ import annotations

import random
from typing import Any

from evalgate.gate import compare

TRIALS = 2000


def world(rng: random.Random, n: int) -> list[float]:
    # most cases are easy, some flaky, a few hard: like the triage suite
    return [rng.choice([0.98] * 6 + [0.8] * 3 + [0.4]) for _ in range(n)]


def regress(p: list[float], share: float, by: float) -> list[float]:
    return [max(0.0, x - by) if i < share * len(p) else x for i, x in enumerate(p)]


def draw(rng: random.Random, p: list[float], samples: int) -> dict[str, Any]:
    cases = {
        f"c{i}": {
            "score": sum(rng.random() < x for _ in range(samples)) / samples,
            "critical": False,
            "cost": 1.0,
            "latency_s": 1.0,
            "refusals": 0,
        }
        for i, x in enumerate(p)
    }
    return {"cases": cases}


def naive(base: dict[str, Any], head: dict[str, Any]) -> bool:
    mean = lambda r: sum(c["score"] for c in r["cases"].values())  # noqa: E731
    return mean(head) >= mean(base)


def block_rate(gate: Any, share: float, by: float, n: int = 30, samples: int = 3) -> float:
    rng = random.Random(0)
    blocked = 0
    for _ in range(TRIALS):
        p = world(rng, n)
        blocked += not gate(draw(rng, p, samples), draw(rng, regress(p, share, by), samples))
    return blocked / TRIALS


def evalgate(base: dict[str, Any], head: dict[str, Any]) -> bool:
    return compare(base, head)[0]


def test_noise_rarely_blocks() -> None:
    assert block_rate(evalgate, 0, 0.0) <= 0.05
    assert block_rate(evalgate, 0, 0.0, n=100) <= 0.05


def test_naive_gate_blocks_noise_often() -> None:
    assert block_rate(naive, 0, 0.0) >= 0.3


def test_a_real_regression_is_caught_more_often_with_a_bigger_suite() -> None:
    # a quarter of the cases get 50 points worse: a broken prompt section, not noise
    small, big = block_rate(evalgate, 0.25, 0.5), block_rate(evalgate, 0.25, 0.5, n=100)
    assert small >= 0.6
    assert big >= 0.95


if __name__ == "__main__":
    rows = [
        ("noise only (same model, recorded again)", 0.0, 0.0),
        ("1 case in 8 drops 50 pts", 0.125, 0.5),
        ("1 case in 4 drops 50 pts", 0.25, 0.5),
        ("every case drops 10 pts", 1.0, 0.1),
    ]
    print(f"Share of {TRIALS} simulated PRs blocked\n")
    print("| change | naive gate, 30 cases | evalgate, 30 cases x 3 | evalgate, 30 x 5 | evalgate, 100 x 3 |")
    print("|---|---|---|---|---|")
    for name, share, by in rows:
        cells = [
            block_rate(naive, share, by),
            block_rate(evalgate, share, by),
            block_rate(evalgate, share, by, samples=5),
            block_rate(evalgate, share, by, n=100),
        ]
        print(f"| {name} | " + " | ".join(f"{x:.1%}" for x in cells) + " |")
