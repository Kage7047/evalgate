"""Graders: does one response pass one case."""

from __future__ import annotations

import json
import re
from typing import Any


def grade(spec: dict[str, Any], text: str, expect: Any) -> bool:
    kind = spec["type"]
    if kind == "exact":
        return text.strip() == str(expect)
    if kind == "contains":
        return str(expect).lower() in text.lower()
    if kind == "regex":
        return re.search(str(expect), text) is not None
    if kind == "json_fields":
        # every key in `expect` must match; the model may wrap the JSON in prose or a code fence
        try:
            got = json.loads(text[text.index("{") : text.rindex("}") + 1])
        except ValueError:
            return False
        return isinstance(got, dict) and all(got.get(k) == v for k, v in expect.items())
    raise ValueError(f"unknown grader type {kind!r}")
