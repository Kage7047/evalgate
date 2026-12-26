# evalgate

[![ci](https://github.com/Kage7047/evalgate/actions/workflows/ci.yml/badge.svg)](https://github.com/Kage7047/evalgate/actions/workflows/ci.yml)

A CI gate for LLM prompts and models. A pull request that changes a prompt, a model or its parameters
gets a pass or a block, based on an eval suite. Three design choices set it apart:

- **CI never holds an API key.** Responses are recorded once on a developer's machine and committed.
  CI replays them, so a pull request from a fork has nothing to steal, and a run costs nothing.
- **Noise never blocks a PR.** The model is not deterministic. Record the same model twice and the score
  moves. A gate that blocks whenever the score falls blocks 44% of PRs that changed nothing. evalgate blocks
  only when a paired significance test says the drop is real.
- **The gate is tested like code.** Simulated models with known quality measure how often it blocks noise
  and how often it catches a real regression. Those numbers are below, and CI checks them.

## How it works

```
suite.toml + prompt.md + cases.jsonl
        │
        ├─ evalgate run suite.toml --record   (your laptop, API key)  → recordings/<sha256>.json
        │
        └─ evalgate run suite.toml            (CI, no key)            → results.json
                                                                           │
             evalgate compare base.json head.json  → pass / blocked + a Markdown report
```

- **The whole request is the cache key.** Model, system prompt, effort, `max_tokens` and the case input are
  hashed together with the sample number. Change any of them and replay fails until someone records again.
  So the PR diff shows the new recordings, and a reviewer sees exactly what was sent and what came back.
- **Each case is sampled several times** (`samples = 3`). A case's score is the share of samples that pass.
  A refusal never passes.
- **The base comes from the base branch, not from the PR.** CI checks out the target branch and replays its
  recordings. A PR cannot lower the bar by editing a stored baseline.

## The gate

`evalgate compare` blocks the PR if any of these hold:

| rule | why |
|---|---|
| a one-sided Wilcoxon signed-rank test over the per-case score changes gives p < 0.05, **and** the mean score fell at least 2 points | blocks real drops, not noise |
| a case marked `"critical": true` (in base or head) fails any sample | some answers must never be wrong, however good the average |
| a case was removed from the suite | deleting the cases that fail is the easiest way to pass |
| mean cost per case rose more than 10% | a cheaper-looking prompt can cost more in output tokens |

New cases are reported but not compared. Latency and refusals are reported, not gated. A critical case that already
fails on the base is reported as a note: it is not this PR's fault, but otherwise nobody would see that main is broken.

## Is the gate any good? The controls

`tests/test_controls.py` simulates suites whose cases have known pass rates. Most cases are easy, some are
flaky and a few are hard, like a real suite. It then measures how often each gate blocks
(2,000 simulated PRs per cell; run `python tests/test_controls.py`):

| change | naive gate, 30 cases | evalgate, 30 cases x 3 | evalgate, 30 x 5 | evalgate, 100 x 3 |
|---|---|---|---|---|
| noise only (same model, recorded again) | 44.4% | 4.7% | 4.8% | 4.9% |
| 1 case in 8 drops 50 pts | 91.3% | 27.9% | 34.4% | 68.1% |
| 1 case in 4 drops 50 pts | 99.7% | 70.9% | 84.4% | 99.4% |
| every case drops 10 pts | 97.5% | 64.0% | 75.9% | 97.4% |

The naive gate ("block if the score fell") looks sharp only because it blocks nearly everything,
including 44% of PRs that changed nothing. Teams learn to ignore it.

The controls changed the design twice:

1. The first version used a **sign test**. It counts how many cases got worse and ignores by how much,
   so it caught the "1 case in 4 drops 50 pts" regression only 48% of the time. The signed-rank test
   weighs big drops more and catches it 71% of the time, at the same false-alarm rate.
2. **30 cases is too few.** No test can separate a regression from noise without enough data. More samples
   help a little, and more cases help a lot: at 100 cases the same regression is caught 99% of the time.
   The example suite is small on purpose, so the table shows what that costs.

## Use it

```bash
uv pip install -e .
evalgate run examples/triage/suite.toml --record   # needs ANTHROPIC_API_KEY or `ant auth login`
git add examples/triage/recordings && git commit -m "Record triage suite"
evalgate run examples/triage/suite.toml -o head.json
evalgate compare base.json head.json               # exit 1 = blocked
```

A suite is a TOML file. `[request]` goes to `client.messages.create` as it is, and each case adds one user message:

```toml
[request]
model = "claude-opus-5-5"
max_tokens = 4000
output_config = { effort = "low" }

[run]
system_file = "prompt.md"
cases = "cases.jsonl"   # {"id": "t03", "input": "...", "expect": {...}, "critical": true}
samples = 3

[grader]
type = "json_fields"    # or exact, contains, regex

[price]                 # $ per million tokens
input_per_mtok = 4.0
output_per_mtok = 20.0
```

The example in `examples/triage/` holds 100 fictional support tickets for an invented invoicing app.
Each is labelled with a category and a priority. Nine of them are security incidents marked critical.

**Status:** recorded on 11 Dec 2026 with `claude-opus-5-5` (300 responses, mean score 94.7%). Growing the suite from
30 to 100 cases found a prompt bug the first 30 hid: Opus rated phishing attempts `normal`, failing a critical case in every
sample, because the prompt's `urgent` rule never mentioned phishing. The prompt now does. The workflow
below runs as [`evals.yml`](.github/workflows/evals.yml) on any PR that changes the suite, its prompt or its cases.

### In GitHub Actions

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, labeled, unlabeled]
permissions:
  contents: read            # no secrets: CI only replays
jobs:
  evalgate:
    # a reviewer can accept a known regression with the label; the decision stays visible on the PR
    if: ${{ !contains(github.event.pull_request.labels.*.name, 'evalgate:accept') }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with: { fetch-depth: 0 }
      - uses: astral-sh/setup-uv@v10.3.3
      - run: uv venv && uv pip install -e .
      - run: git worktree add /tmp/base "origin/$GITHUB_BASE_REF"
      - run: .venv/bin/evalgate run /tmp/base/examples/triage/suite.toml -o base.json
      - run: .venv/bin/evalgate run examples/triage/suite.toml -o head.json
      - run: .venv/bin/evalgate compare base.json head.json | tee -a "$GITHUB_STEP_SUMMARY"
        shell: bash         # -eo pipefail: a block still fails the step
```

## Limits

- **Recordings are evidence from the PR author.** CI trusts them as committed, so a hand-edited recording
  would pass. Review the diff. The next step is a scheduled job on `main` that holds a key and records a
  random sample again, to check that the committed responses are real.
- Prompt-cache tokens are not priced. Add them before you gate a suite that uses caching.
- The graders are deterministic: exact, contains, regex and JSON fields. There is no LLM judge yet,
  because a judge would also need recordings and its own controls.
- The signed-rank p-value uses the normal approximation. The controls show it holds at 5% for 30 and
  100 cases. For very small suites, check it with the controls first.

## Development

```bash
uv venv && uv pip install -e ".[dev]"
pytest -q && ruff check . && ruff format --check . && mypy
```
