"""Regression tests for redaction and bounded persistence."""

from __future__ import annotations

from ai_orchestrator.privacy.redact import bound_text, find_secret_patterns, redact

SECRET_KEY = "sk-" + "abcdefghijklmnopqrstuvwxyz123456"


def test_redact_masks_secret_values_and_preserves_secret_refs():
    payload = {
        "text": f"use {SECRET_KEY}",
        "authorization": "Bearer " + "x" * 20,
        "note": "api_key=supersecretvalue12345",
        "secret_refs": ["env:OPENAI_API_KEY"],
    }
    cleaned = redact(payload)
    assert SECRET_KEY not in str(cleaned)
    assert "supersecretvalue12345" not in str(cleaned)
    assert cleaned["secret_refs"] == ["env:OPENAI_API_KEY"]
    assert "[REDACTED]" in cleaned["text"]


def test_find_secret_patterns_never_returns_values():
    patterns = find_secret_patterns({"token": SECRET_KEY, "secret_refs": ["env:X"]})
    assert patterns == ["openai_key"]


def test_bound_text_respects_utf8_byte_budget():
    text = "é" * 100
    bounded, truncated = bound_text(text, 25)
    assert truncated is True
    assert len(bounded.encode("utf-8")) <= 25
    assert bounded.endswith("…[truncated]")


def test_bound_text_leaves_short_values_unchanged():
    assert bound_text("ok", 10) == ("ok", False)
    assert bound_text("anything", 0) == ("", True)
