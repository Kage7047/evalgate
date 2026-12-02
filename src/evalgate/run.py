"""Load a suite and run it: every case x sample, replayed from recordings or recorded live."""

from __future__ import annotations

import hashlib
import json
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Any

from evalgate.graders import grade

Create = Callable[..., Any]  # client.messages.create, or a fake in tests


class MissingRecordings(Exception):
    pass


@dataclass
class Suite:
    path: Path
    request: dict[str, Any]
    samples: int
    grader: dict[str, Any]
    price_in: float  # $ per million input tokens
    price_out: float  # $ per million output tokens
    cases: list[dict[str, Any]]

    @property
    def recordings(self) -> Path:
        return self.path.parent / "recordings"


def load(path: str | Path) -> Suite:
    path = Path(path)
    cfg = tomllib.loads(path.read_text())
    run = cfg.get("run", {})
    request = dict(cfg["request"])
    if "system_file" in run:
        request["system"] = (path.parent / run["system_file"]).read_text()
    lines = (path.parent / run.get("cases", "cases.jsonl")).read_text().splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: duplicate case ids")
    return Suite(
        path=path,
        request=request,
        samples=int(run.get("samples", 1)),
        grader=cfg["grader"],
        price_in=float(cfg["price"]["input_per_mtok"]),
        price_out=float(cfg["price"]["output_per_mtok"]),
        cases=cases,
    )


def request_for(suite: Suite, case: dict[str, Any]) -> dict[str, Any]:
    return {**suite.request, "messages": [{"role": "user", "content": case["input"]}]}


def key(request: dict[str, Any], sample: int) -> str:
    # The whole request is hashed: any change to model, prompt or params needs new recordings.
    blob = json.dumps({"request": request, "sample": sample}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def call(create: Create, request: dict[str, Any]) -> dict[str, Any]:
    started = time.monotonic()
    msg = create(**request)
    return {
        "text": "".join(b.text for b in msg.content if b.type == "text"),
        "stop_reason": msg.stop_reason,
        "model": msg.model,
        # shortcut: prompt-cache tokens are not priced, add them when a suite uses caching
        "usage": {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens},
        "request_id": getattr(msg, "_request_id", None),
        "latency_s": round(time.monotonic() - started, 3),
    }


def run(suite: Suite, create: Create | None = None) -> dict[str, Any]:
    """Score every case. Without `create`, every response must already be recorded."""
    jobs = [(case, s, request_for(suite, case)) for case in suite.cases for s in range(suite.samples)]
    files = {(case["id"], s): suite.recordings / f"{key(req, s)}.json" for case, s, req in jobs}
    missing = [(case, s, req) for case, s, req in jobs if not files[case["id"], s].exists()]
    if missing and create is None:
        raise MissingRecordings(
            f"{len(missing)} of {len(jobs)} responses are not recorded: "
            f"run `evalgate run {suite.path} --record` with an API key and commit {suite.recordings.name}/"
        )
    if create is not None:
        suite.recordings.mkdir(exist_ok=True)

        def record(job: tuple[dict[str, Any], int, dict[str, Any]]) -> None:
            case, s, req = job
            body = {"case": case["id"], "sample": s, "request": req, "response": call(create, req)}
            # one file per response: a crash mid-run keeps everything recorded so far
            files[case["id"], s].write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n")

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(record, missing))
        current = set(files.values())
        for stale in suite.recordings.glob("*.json"):
            if stale not in current:
                stale.unlink()

    cases: dict[str, Any] = {}
    for case in suite.cases:
        responses = [json.loads(files[case["id"], s].read_text())["response"] for s in range(suite.samples)]
        passes = [r["stop_reason"] != "refusal" and grade(suite.grader, r["text"], case["expect"]) for r in responses]
        cost = [
            (r["usage"]["input_tokens"] * suite.price_in + r["usage"]["output_tokens"] * suite.price_out) / 1e6
            for r in responses
        ]
        cases[case["id"]] = {
            "score": sum(passes) / len(passes),
            "critical": bool(case.get("critical")),
            "cost": fmean(cost),
            "latency_s": fmean(r["latency_s"] for r in responses),
            "refusals": sum(r["stop_reason"] == "refusal" for r in responses),
        }
    return {"suite": str(suite.path), "model": suite.request.get("model"), "samples": suite.samples, "cases": cases}
