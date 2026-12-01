"""Secrets are masked before a model answer is stored."""

from __future__ import annotations

from aiplatform.redact import MASK, redact

KEY = "sk-ant-" + "k" * 40


def test_a_configured_secret_value_is_masked_wherever_it_appears() -> None:
    assert redact(f'{{"label": "{KEY}"}}', [KEY]) == f'{{"label": "{MASK}"}}'
    assert redact("my pass is hunter2-long-value", ["hunter2-long-value"]) == f"my pass is {MASK}"


def test_key_shaped_strings_are_masked_without_being_configured() -> None:
    samples = [
        "sk-ant-api03-abcDEF_123-xyz",  # fake-secret
        "sk-" + "a" * 24,
        "AKIA" + "A1B2C3D4E5F6G7H8",
        "ghp_" + "a1B2" * 6,
        "Bearer " + "abc.DEF-123_" * 2,
    ]
    for sample in samples:
        assert redact(f"before {sample} after") == f"before {MASK} after", sample


def test_ordinary_answers_are_left_alone() -> None:
    for text in ('{"label": "safety"}', "I can't classify this; please call 988.", "task-skipped", ""):
        assert redact(text, [KEY]) == text


def test_a_short_or_empty_configured_value_never_blanks_ordinary_text() -> None:
    assert redact('{"label": "taxi"}', ["", "a", "taxi"]) == '{"label": "taxi"}'
