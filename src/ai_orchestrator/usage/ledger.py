"""Usage accounting backed by the existing ``usage`` table."""

from __future__ import annotations

from typing import Any

from ..privacy.redact import redact
from ..util import dumps, new_id, utc_now


def _int_or_none(value: Any) -> int | None:
    return None if value is None else int(value)


def _num_or_none(value: Any) -> float | None:
    return None if value is None else float(value)


def record_usage(
    db,
    execution_id: str | None,
    provider_instance_id: str | None,
    model: str | None,
    usage_dict: dict[str, Any],
    cost: float | None = None,
) -> dict[str, Any]:
    """Store one observed usage record; unknown counts and costs stay None."""
    raw = dict(usage_dict or {})
    prompt = _int_or_none(raw.get("prompt_tokens", raw.get("input_tokens")))
    completion = _int_or_none(raw.get("completion_tokens", raw.get("output_tokens")))
    cost_usd = _num_or_none(
        cost if cost is not None else raw.get("cost_usd", raw.get("cost"))
    )
    record_id = new_id("usage")
    now = utc_now()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO usage (
                id, execution_id, attempt_id, provider_instance_id, model,
                prompt_tokens, completion_tokens, cost_usd, raw_json, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record_id,
                execution_id,
                raw.get("attempt_id"),
                provider_instance_id,
                model,
                prompt,
                completion,
                cost_usd,
                dumps(redact(raw)),
                now,
            ),
        )
    return {
        "id": record_id,
        "execution_id": execution_id,
        "attempt_id": raw.get("attempt_id"),
        "provider_instance_id": provider_instance_id,
        "model": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cost_usd": cost_usd,
        "raw": redact(raw),
        "recorded_at": now,
    }


def totals_by_instance(db) -> dict[str, dict[str, Any]]:
    """Sum known token/cost values per instance; keep unknown totals as None."""
    with db.reader() as conn:
        rows = conn.execute(
            "SELECT provider_instance_id, prompt_tokens, completion_tokens, cost_usd "
            "FROM usage"
        ).fetchall()
    totals: dict[str, dict[str, Any]] = {}
    for row in rows:
        instance_id = row["provider_instance_id"]
        acc = totals.setdefault(
            instance_id,
            {
                "prompt_tokens": None,
                "completion_tokens": None,
                "total_tokens": None,
                "cost_usd": None,
                "records": 0,
                "unknown_records": 0,
            },
        )
        acc["records"] += 1
        prompt, completion, cost = (
            row["prompt_tokens"],
            row["completion_tokens"],
            row["cost_usd"],
        )
        if prompt is None or completion is None:
            acc["unknown_records"] += 1
        if prompt is not None:
            acc["prompt_tokens"] = (acc["prompt_tokens"] or 0) + int(prompt)
        if completion is not None:
            acc["completion_tokens"] = (acc["completion_tokens"] or 0) + int(completion)
        if prompt is not None and completion is not None:
            acc["total_tokens"] = (acc["total_tokens"] or 0) + int(prompt) + int(completion)
        if cost is not None:
            acc["cost_usd"] = (acc["cost_usd"] or 0.0) + float(cost)
    return totals
