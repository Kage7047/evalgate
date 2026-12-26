"""Compare a head run with a base run and decide: pass or block."""

from __future__ import annotations

from statistics import NormalDist, fmean
from typing import Any


def signed_rank_p(deltas: list[float]) -> float:
    """One-sided Wilcoxon signed-rank test (normal approximation, tie-corrected): small p = head is worse."""
    d = sorted((abs(x), x > 0) for x in deltas if x)
    n = len(d)
    if n == 0:
        return 1.0
    ranks, ties, i = [], 0.0, 0
    while i < n:
        j = i
        while j < n and d[j][0] == d[i][0]:
            j += 1
        ranks += [(i + j + 1) / 2] * (j - i)  # tied |deltas| share the average rank
        ties += (j - i) ** 3 - (j - i)
        i = j
    w_plus = sum(r for r, (_, up) in zip(ranks, d, strict=True) if up)
    var = n * (n + 1) * (2 * n + 1) / 24 - ties / 48
    return NormalDist().cdf((w_plus - n * (n + 1) / 4) / var**0.5) if var else 1.0


def compare(
    base: dict[str, Any],
    head: dict[str, Any],
    alpha: float = 0.05,
    min_drop: float = 0.02,
    max_cost_increase: float = 0.10,
) -> tuple[bool, str]:
    b, h = base["cases"], head["cases"]
    shared = sorted(set(b) & set(h))
    removed = sorted(set(b) - set(h))
    added = sorted(set(h) - set(b))
    if not shared:
        return False, "## evalgate: ❌ blocked\n\nNo cases in common between base and head.\n"

    deltas = {c: h[c]["score"] - b[c]["score"] for c in shared}
    worse = sum(d < 0 for d in deltas.values())
    better = sum(d > 0 for d in deltas.values())
    p = signed_rank_p(list(deltas.values()))
    base_score = fmean(b[c]["score"] for c in shared)
    head_score = fmean(h[c]["score"] for c in shared)
    base_cost = fmean(b[c]["cost"] for c in shared)
    head_cost = fmean(h[c]["cost"] for c in shared)
    # the base's flag counts too: un-marking a failing case must not get it past the gate
    critical = sorted(
        c for c in shared + added if (h[c]["critical"] or b.get(c, {}).get("critical")) and h[c]["score"] < 1
    )

    # not a failure of this PR, but main is already broken there and nobody else would see it
    base_critical = sorted(c for c in shared if b[c]["critical"] and b[c]["score"] < 1)

    failures = []
    if removed:
        failures.append(f"{len(removed)} case(s) removed from the suite: {', '.join(removed)}")
    if p < alpha and base_score - head_score >= min_drop:
        failures.append(
            f"quality dropped {(base_score - head_score) * 100:.1f} points ({worse} cases worse, {better} better, "
            f"signed-rank p = {p:.3f} < {alpha})"
        )
    if critical:
        failures.append(f"critical case(s) not passing every sample: {', '.join(critical)}")
    if base_cost and head_cost > base_cost * (1 + max_cost_increase):
        failures.append(f"cost per case up {head_cost / base_cost - 1:.0%} (limit {max_cost_increase:.0%})")

    ok = not failures
    lines = [
        f"## evalgate: {'✅ pass' if ok else '❌ blocked'}",
        "",
        "| | base | head |",
        "|---|---|---|",
        f"| model | `{base.get('model')}` | `{head.get('model')}` |",
        f"| score ({len(shared)} shared cases) | {base_score:.1%} | {head_score:.1%} |",
        f"| cases worse / better | | {worse} / {better} (p = {p:.3f}) |",
        f"| cost per case | ${base_cost:.5f} | ${head_cost:.5f} |",
        f"| mean latency | {fmean(b[c]['latency_s'] for c in shared):.2f} s "
        f"| {fmean(h[c]['latency_s'] for c in shared):.2f} s |",
        f"| refusals | {sum(b[c]['refusals'] for c in shared)} | {sum(h[c]['refusals'] for c in shared)} |",
        "",
    ]
    if added:
        lines += [f"{len(added)} new case(s), not in the comparison: {', '.join(added)}", ""]
    lines += [f"- {f}" for f in failures]
    if base_critical:
        lines += [f"- note: critical case(s) already failing on base: {', '.join(base_critical)}"]
    regressed = sorted((d, c) for c, d in deltas.items() if d < 0)[:10]
    if regressed:
        lines += ["", "Worst regressions:", ""]
        lines += [f"- `{c}`: {b[c]['score']:.0%} → {h[c]['score']:.0%}" for _, c in regressed]
    return ok, "\n".join(lines) + "\n"
