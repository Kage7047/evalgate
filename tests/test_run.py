import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from evalgate.graders import grade
from evalgate.run import MissingRecordings, load, run

SUITE = """
[request]
model = "claude-opus-5-5"
max_tokens = 100
[run]
system_file = "prompt.md"
samples = 2
[grader]
type = "json_fields"
[price]
input_per_mtok = 4.0
output_per_mtok = 20.0
"""


class FakeClaude:
    """Stands in for client.messages.create: answers 'billing' unless the ticket says 'refuse'."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **request: Any) -> SimpleNamespace:
        self.calls.append(request)
        text = request["messages"][0]["content"]
        refuse = "refuse" in text
        return SimpleNamespace(
            content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text='{"category": "billing"}'),
            ],
            stop_reason="refusal" if refuse else "end_turn",
            model=request["model"],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
        )


@pytest.fixture
def suite_path(tmp_path: Path) -> Path:
    (tmp_path / "suite.toml").write_text(SUITE)
    (tmp_path / "prompt.md").write_text("Triage.")
    cases = [
        {"id": "a", "input": "charged twice", "expect": {"category": "billing"}},
        {"id": "b", "input": "app crashes", "expect": {"category": "bug"}},
        {"id": "c", "input": "refuse this", "expect": {"category": "billing"}, "critical": True},
    ]
    (tmp_path / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
    return tmp_path / "suite.toml"


def test_record_then_replay_without_a_client(suite_path: Path) -> None:
    fake = FakeClaude()
    recorded = run(load(suite_path), fake)
    assert len(fake.calls) == 6  # 3 cases x 2 samples
    assert fake.calls[0]["system"] == "Triage."
    replayed = run(load(suite_path))  # no client: CI never needs a key
    assert replayed == recorded
    cases = replayed["cases"]
    assert cases["a"]["score"] == 1.0
    assert cases["b"]["score"] == 0.0
    assert cases["c"] == {**cases["c"], "score": 0.0, "refusals": 2, "critical": True}  # a refusal never passes
    assert cases["a"]["cost"] == pytest.approx((1000 * 4 + 100 * 20) / 1e6)


def test_recording_only_fills_gaps(suite_path: Path) -> None:
    run(load(suite_path), FakeClaude())
    fake = FakeClaude()
    run(load(suite_path), fake)
    assert fake.calls == []


def test_a_prompt_change_needs_new_recordings(suite_path: Path) -> None:
    run(load(suite_path), FakeClaude())
    (suite_path.parent / "prompt.md").write_text("Triage carefully.")
    with pytest.raises(MissingRecordings, match="6 of 6"):
        run(load(suite_path))
    run(load(suite_path), FakeClaude())
    assert len(list((suite_path.parent / "recordings").glob("*.json"))) == 6  # old prompt's files pruned


def test_duplicate_case_ids_are_rejected(suite_path: Path) -> None:
    (suite_path.parent / "cases.jsonl").write_text('{"id": "a", "input": "x", "expect": 1}\n' * 2)
    with pytest.raises(ValueError, match="duplicate"):
        load(suite_path)


@pytest.mark.parametrize(
    ("spec", "text", "expect", "ok"),
    [
        ({"type": "exact"}, " yes\n", "yes", True),
        ({"type": "contains"}, "The answer is PARIS.", "paris", True),
        ({"type": "regex"}, "total: 42", r"total: \d+", True),
        ({"type": "json_fields"}, 'Sure:\n```json\n{"a": 1, "b": 2}\n```', {"a": 1}, True),
        ({"type": "json_fields"}, '{"a": 2}', {"a": 1}, False),
        ({"type": "json_fields"}, "no json here", {"a": 1}, False),
        ({"type": "json_fields"}, "{broken", {"a": 1}, False),
        ({"type": "json_fields"}, "[1] {x}", {"a": 1}, False),
    ],
)
def test_graders(spec: dict[str, Any], text: str, expect: Any, ok: bool) -> None:
    assert grade(spec, text, expect) is ok
