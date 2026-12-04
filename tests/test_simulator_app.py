"""The simulator page itself (Streamlit AppTest): every tab renders, every number on screen traces to a figure with
a source, and every number sits next to a Source button that cites it."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("streamlit")

from simulator import codeguard
from streamlit.testing.v1 import AppTest

from aiplatform.simulator import gate_view as gv
from aiplatform.simulator import guardrail_demo as gd
from aiplatform.simulator import replay as rp
from aiplatform.simulator.sources import ROOT

APP = str(ROOT / "simulator" / "streamlit_app.py")
# The page's code guard drops aiplatform modules on its first check in a process that already loaded them. In this
# test process the code has not changed since import, so mark it as seen: the tests keep the modules they imported.
os.environ[codeguard.STAMP_KEY] = codeguard.code_stamp(ROOT / "src")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")
CODE_SPAN = re.compile(r"`[^`]*`")
LINK_TARGET = re.compile(r"\]\([^)]*\)")

# Numbers on the page that are not results, each with its reason. Anything else must be a figure's display.
NOT_RESULTS = {
    "12": "the stage number in the header",
    "4.5": "model name, Claude Haiku 4.5",
    "5.5": "model name, Claude Haiku 5.5",
    "403": "the HTTP status of the gateway's refusal",
    "006": "a registration's number (gate/registration-006-mechanics-run.md)",
}
TEXT_ELEMENTS = ("markdown", "caption", "error", "info", "warning", "success", "title", "subheader")


def tokens(text: str) -> set[str]:
    text = LINK_TARGET.sub("]", CODE_SPAN.sub(" ", text))
    return {token.rstrip(",") for token in NUMBER.findall(text)}


def allowed_tokens() -> set[str]:
    allowed = set(NOT_RESULTS)
    figures = gv.every_figure() + rp.every_figure() + [rp.canary_share()]
    figures += [gv.monthly_cost_projection(stage, role, 10_000) for stage in gv.STAGES for role in gv.ROLES]
    for figure in figures:
        allowed |= tokens(figure.display) | tokens(figure.label)
    for policy in gd.policies().values():  # the crisis text is shown as written in config/guardrails.toml
        allowed |= tokens(policy.crisis_resources) | tokens(policy.crisis_review)
    return allowed


ALLOWED = allowed_tokens()


def nodes(node: Any) -> Iterator[Any]:
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, dict):
        for child in children.values():
            yield from nodes(child)


def popover_text(at: AppTest) -> str:
    out = []
    for node in nodes(at._tree):
        if getattr(node, "type", None) == "popover":
            out.extend(str(getattr(child, "value", "")) for child in nodes(node))
    return "\n".join(out)


def screen_text(at: AppTest) -> list[str]:
    out = []
    for kind in TEXT_ELEMENTS:
        out.extend(str(element.value) for element in getattr(at, kind))
    out.extend(str(metric.value) for metric in at.metric)
    return out


def check(at: AppTest, where: str) -> None:
    assert not at.exception, f"{where}: {at.exception}"
    stray = {token for text in screen_text(at) for token in tokens(text)} - ALLOWED
    assert not stray, f"{where}: numbers on screen that trace to no figure: {sorted(stray)}"
    cited = popover_text(at)
    for metric in at.metric:
        assert str(metric.value) in cited, f"{where}: metric {metric.label} = {metric.value} has no Source"


def fresh() -> AppTest:
    return AppTest.from_file(APP, default_timeout=60).run()


def test_the_first_screen_renders_and_says_what_it_is() -> None:
    at = fresh()
    check(at, "first screen")
    header = " ".join(str(m.value) for m in at.markdown[:2])
    assert "Synthetic data" in header and "No model is called" in header
    assert any("Rules demo, no AI" in str(w.value) for w in at.warning)


@pytest.mark.parametrize("stage", list(gv.STAGES))
@pytest.mark.parametrize("role", list(gv.ROLES))
def test_gate_tab_every_line_is_traced(stage: str, role: str) -> None:
    at = fresh()
    at.radio(key="gate-stage").set_value(stage).run()
    at.radio(key="gate-role").set_value(role).run()
    check(at, f"gate {stage} {role}")
    text = "\n".join(str(m.value) for m in at.markdown)
    for line in gv.lines(stage, role):
        assert line.title in text and line.mark.display in text
        if line.value is not None:
            assert line.value.display in text
    if role == "candidate":
        assert any("REJECTED" in str(e.value) for e in at.error)


@pytest.mark.parametrize("rollout", list(rp.ROLLOUTS))
def test_rollout_tab_every_step_is_traced(rollout: str) -> None:
    at = fresh()
    at.radio(key="rollout").set_value(rollout).run()
    frames = rp.frames(rollout)
    for step in range(1, len(frames) + 1):
        at.slider(key=f"step-{rollout}").set_value(step).run()
        check(at, f"{rollout} step {step}")
        shown = [str(m.value) for m in at.metric]
        for figure in frames[step - 1].figures:
            assert figure.display in shown, f"{rollout} step {step}: {figure.label} not shown"


def test_jump_to_rollback_shows_the_trigger() -> None:
    at = fresh()
    at.radio(key="rollout").set_value("rollout_b").run()
    at.button(key="jump-rollout_b").click().run()
    assert any("Automatic rollback: error rate" in str(e.value) for e in at.error)


def test_the_label_trick_example_preselects_billing_and_shows_the_note() -> None:
    at = fresh()
    at.selectbox[0].set_value("service-default").run()  # start from another alias, so the preset must switch it
    at.selectbox[1].set_value(gd.PROSE_REFUSAL).run()
    at.button(key=f"ex-{gd.EXAMPLES.index(gd.INJECTION_EXAMPLE)}").click().run()
    check(at, "label trick")
    assert at.text_area(key="guest-message").value == gd.INJECTION_EXAMPLE
    assert [box.value for box in at.selectbox] == list(gd.PRESETS[gd.INJECTION_EXAMPLE])
    assert any("PASS" in str(e.value) for e in at.success)
    assert gd.INJECTION_NOTE in [str(i.value) for i in at.info]  # the Rollout tab has an info box of its own
    at.button(key="ex-0").click().run()  # another example: no note, and the visitor's picks stay
    assert gd.INJECTION_NOTE not in [str(i.value) for i in at.info]
    assert at.selectbox[2].value == "billing"


@pytest.mark.parametrize("alias", list(gd.ALIASES))
def test_guardrails_tab_every_example_and_answer(alias: str) -> None:
    at = fresh()
    at.selectbox[0].set_value(alias).run()
    for kind in gd.ANSWERS:
        at.selectbox[1].set_value(kind).run()
        for example in gd.EXAMPLES:
            at.text_area(key="guest-message").set_value(example).run()
            check(at, f"guardrails {alias} {kind} {example!r}")
            label = at.selectbox[2].value
            expected = gd.run(example, alias, kind, label)
            badges = " ".join(str(e.value) for e in (*at.error, *at.warning, *at.success))
            assert expected.explanation in badges
