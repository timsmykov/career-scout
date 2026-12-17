"""Stateless, evidence-bound classification of a single collection page."""

import textwrap
from collections import Counter

from career_scout.agent_state import CommandError
from career_scout.common import digest

LABELS = ("core", "adjacent", "out", "unknown")


def prepare(document):
    cursor = None
    if isinstance(document, dict) and document.get("status") == "ok":
        page = document.get("result")
        if not isinstance(page, dict):
            raise CommandError("invalid_batch")
        cursor = page.get("next_cursor")
        document = page.get("items")
    if not isinstance(document, list) or not 1 <= len(document) <= 20:
        raise CommandError("invalid_batch")
    items = []
    seen = set()
    for row in document:
        if not isinstance(row, dict) or row.get("detail_status") != "full":
            raise CommandError("invalid_batch")
        source, key, text = (row.get(k) for k in ("source", "source_id", "description"))
        if not all(isinstance(s, str) and s.strip() for s in (source, key, text)):
            raise CommandError("invalid_batch")
        if (source, key) in seen:
            raise CommandError("invalid_batch")
        seen.add((source, key))
        lines = [
            part
            for line in text.splitlines()
            for part in textwrap.wrap(
                line, width=220, expand_tabs=False, replace_whitespace=False, break_on_hyphens=False
            )
            if part.strip()
        ]
        if not lines:
            raise CommandError("invalid_batch")
        items.append(
            {
                "source": source,
                "source_id": key,
                "lines": lines,
                "token": digest(["research-v1", source, key, text, lines])[:20],
            }
        )
    return {"items": items, "next_cursor": cursor}


def verify(document, answers):
    batch = prepare(document)
    expected = [x["token"] for x in batch["items"]]
    if not isinstance(answers, list) or not all(
        isinstance(row, list) and len(row) == 4 and isinstance(row[0], str) for row in answers
    ):
        raise CommandError("invalid_batch_answers")
    counts = Counter(row[0] for row in answers)
    if counts != Counter(expected):
        raise CommandError(
            "invalid_batch_answers",
            details={
                "retry_indices": [i for i, k in enumerate(expected) if counts[k] != 1],
                "unexpected": sum(n for k, n in counts.items() if k not in expected),
            },
        )
    by_token = {row[0]: row[1:] for row in answers}
    invalid = []
    results = []
    for idx, item in enumerate(batch["items"]):
        lines = item["lines"]
        label, duty, requirement = by_token[item["token"]]
        if (
            label not in LABELS
            or not all(type(v) is int and 0 <= v <= len(lines) for v in (duty, requirement))
            or (not duty and label != "unknown")
        ):
            invalid.append(idx)
            continue
        results.append(
            {
                "source": item["source"],
                "source_id": item["source_id"],
                "token": item["token"],
                "label": label,
                "duty": lines[duty - 1] if duty else None,
                "requirement": lines[requirement - 1] if requirement else None,
            }
        )
    if invalid:
        raise CommandError("invalid_batch_answers", details={"retry_indices": invalid})
    return {"items": results, "next_cursor": batch["next_cursor"]}
