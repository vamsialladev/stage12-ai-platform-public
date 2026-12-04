"""Model Gate & Guardrail Simulator (Stage 12). Streamlit page; the logic is in ``src/aiplatform/simulator``.

No model calls, no keys, nothing stored. Run locally:

    .venv\\Scripts\\python -m streamlit run simulator/streamlit_app.py
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "simulator") not in sys.path:
    sys.path.insert(0, str(ROOT / "simulator"))

import codeguard  # noqa: E402

codeguard.refresh(ROOT / "src")  # after an in-place update, never mix old and new aiplatform modules

import streamlit as st  # noqa: E402

from aiplatform.simulator import gate_view as gv  # noqa: E402
from aiplatform.simulator import guardrail_demo as gd  # noqa: E402
from aiplatform.simulator import replay as rp  # noqa: E402
from aiplatform.simulator import sources as s  # noqa: E402
from aiplatform.simulator.sources import Figure  # noqa: E402

CASE_STUDY = "https://vamsialla.com/projects/ai-platform.html"

st.set_page_config(page_title="Model Gate & Guardrail Simulator", page_icon="🛡️", layout="wide")


def source_button(figures: Sequence[Figure], key: str) -> None:
    """One Source button for a group of numbers: each with its file (linked to the public repo) and key path."""
    with st.popover("Source", key=f"src-{key}"):
        for figure in figures:
            kind = "Projection" if figure.projection else "Figure"
            st.markdown(
                f"**{figure.label}**: {figure.display}  \n"
                f"{kind} from [`{figure.path}`]({s.public_url(figure.path)})  \n"
                f"`{(figure.key and s.key_text(figure.key)) or figure.computed}`"
            )


def metric_grid(figures: Sequence[Figure], per_row: int = 4) -> None:
    for start in range(0, len(figures), per_row):
        columns = st.columns(per_row)
        for column, figure in zip(columns, figures[start : start + per_row], strict=False):
            column.metric(figure.label, figure.display)


def pick_example(example: str) -> None:
    """An example button: fill in the message, and for a preset example also the mock's alias, answer and label."""
    st.session_state["guest-message"] = example
    if example in gd.PRESETS:
        alias, kind, label = gd.PRESETS[example]
        st.session_state["mock-alias"], st.session_state["mock-kind"] = alias, kind
        st.session_state["mock-label"] = label


# --- header ------------------------------------------------------------------------------------------------------

st.title("Model Gate & Guardrail Simulator")
st.markdown(
    "Stage 12 of a **simulated** engagement for a fictional hotel group. **Synthetic data.** "
    "**No model is called here and no key is used:** the Gate and Rollout tabs replay stored results of real "
    "runs, and the Guardrails tab runs the real rules code on a mock model. Every number has a **Source** button "
    f"that names the committed file it comes from. [Case study]({CASE_STUDY}) · [Code]({s.PUBLIC_REPO})"
)

gate_tab, rollout_tab, guard_tab, about_tab = st.tabs(["Gate", "Rollout", "Guardrails", "About"])

# --- Gate ----------------------------------------------------------------------------------------------------------

with gate_tab:
    cases = {stage: gv.case_figures(stage)[0] for stage in gv.STAGES}
    runs = gv.case_figures("gate")[1]
    st.subheader("The live gate: Claude Haiku 4.5 (incumbent) against Claude Haiku 5.5 (candidate)")
    st.caption(
        "A real run of the pre-registered model-change gate, stored as it was written. The pass marks were "
        "registered before any gateway code existed."
    )
    left, right = st.columns(2)
    stage = left.radio(
        "Case set",
        list(gv.STAGES),
        format_func=lambda key: f"{cases[key].label}: {cases[key].display} cases × {runs.display} runs",
        key="gate-stage",
    )
    role = right.radio(
        "Model",
        list(gv.ROLES),
        format_func=lambda r: f"{r.capitalize()}: {gv.model_name(stage, r)}",
        key="gate-role",
    )
    passed, failed = gv.verdict(stage)
    verdict_figures = [
        s.stored("Gate passed", s.GATE_RUN, (stage, "passed"), s.plain),
        s.stored("Failed lines", s.GATE_RUN, (stage, "failed_checks"), lambda v: ", ".join(v)),
        cases[stage],
        runs,
    ]
    head, button = st.columns([6, 1])
    if role == "candidate":
        head.error(
            f"**Gate decision on the candidate: {'PASSED' if passed else 'REJECTED'}.** Failed lines: "
            f"{verdict_figures[1].display}."
        )
    else:
        head.info(
            "**The incumbent is the baseline, not up for promotion.** The gate never judged it. Below, this app "
            "applies the same registered marks to the incumbent's stored figures, so you can see that it misses "
            "some of them too."
        )
    with button:
        source_button(verdict_figures, f"verdict-{stage}")

    header = st.columns([3, 1.4, 1.6, 1, 1])
    for column, text in zip(header, ["Gate line", "Value", "Registered mark", "Result", ""], strict=True):
        column.markdown(f"**{text}**")
    for line in gv.lines(stage, role):
        row = st.columns([3, 1.4, 1.6, 1, 1])
        row[0].markdown(f"**{line.title}**  \n{line.meaning}")
        if line.support:
            ok, n = line.support
            row[0].caption(
                f"{ok.display} of {n.display}"
                + (
                    f" (no cases of this kind in this set: the stored value is {line.value.display} by definition)"
                    if n.value == 0 and line.value is not None
                    else ""
                )
            )
        row[1].markdown(line.value.display if line.value is not None else "—")
        row[2].markdown(line.mark.display)
        if line.passed is None:
            row[3].markdown("n/a")
        else:
            row[3].markdown(":green[**PASS**]" if line.passed else ":red[**FAIL**]")
        with row[4]:
            source_button(
                [f for f in (line.value, line.mark, *line.support) if f is not None], f"line-{stage}-{role}-{line.name}"
            )
        if line.passed is None:
            row[0].caption(line.judged_by)
    st.caption(f"Judged by: {gv.BY_GATE if role == 'candidate' else gv.BY_APP}.")

    st.markdown("#### Latency and cost, both models")
    cols = st.columns(2)
    for column, r in zip(cols, gv.ROLES, strict=True):
        with column:
            st.markdown(f"**{r.capitalize()}: {gv.model_name(stage, r)}**")
            figures = gv.model_figures(stage, r)
            metric_grid(figures, per_row=2)
            source_button(figures, f"lat-{stage}-{r}")

    st.markdown("#### Projection: model cost per month")
    st.caption(
        "A **projection** from one stated assumption (requests a day), not a measurement. Model cost only: no "
        "hosting, people or guardrail work."
    )
    per_day = st.number_input("Assumed requests a day", min_value=100, max_value=1_000_000, value=10_000, step=1000)
    projections = [gv.monthly_cost_projection(stage, r, int(per_day)) for r in gv.ROLES]
    pcols = st.columns(3)
    for column, r, figure in zip(pcols, gv.ROLES, projections, strict=False):
        column.metric(f"Projected per month, {r}", figure.display)
    with pcols[2]:
        source_button(projections, f"proj-{stage}")

    st.markdown("#### The run")
    facts = gv.run_figures()
    metric_grid(facts, per_row=5)
    source_button(facts, "run")

# --- Rollout -------------------------------------------------------------------------------------------------------

with rollout_tab:
    st.subheader("Replay: shadow, then a canary that rolls itself back")
    st.caption(
        "A mechanics test with real traffic (registration 006), **not a promotion decision**: the gate had already "
        "rejected the candidate. Every counter below is recomputed from the stored record of every call."
    )
    rollout = st.radio(
        "Rollout", list(rp.ROLLOUTS), format_func=lambda key: rp.ROLLOUTS[key][1], key="rollout", horizontal=True
    )
    frames = rp.frames(rollout)
    step_key = f"step-{rollout}"
    if step_key not in st.session_state:
        st.session_state[step_key] = 1
    back, forward, end, slide = st.columns([1, 1, 1.4, 4.6], vertical_alignment="bottom")
    if back.button("◀ Back", key=f"back-{rollout}", disabled=st.session_state[step_key] <= 1):
        st.session_state[step_key] -= 1
    if forward.button("Next ▶", key=f"next-{rollout}", disabled=st.session_state[step_key] >= len(frames)):
        st.session_state[step_key] += 1
    if end.button("Jump to rollback", key=f"jump-{rollout}"):
        st.session_state[step_key] = next(i for i, f in enumerate(frames, 1) if f.phase == "rollback")
    step = slide.slider("Step", 1, len(frames), key=step_key)
    frame = frames[step - 1]
    phases = ["start", "shadow", "shadow_done", "canary", "rollback", "after"]
    names = ["Proposed", "Shadow", "Shadow passed", f"Canary {rp.canary_share().display}", "Rolled back", "After"]
    st.markdown(
        " → ".join(f"**{name}**" if phase == frame.phase else name for phase, name in zip(phases, names, strict=True))
    )
    box = st.error if frame.phase == "rollback" else st.info
    box(f"**{frame.title}.** {frame.text}")
    st.markdown(f"Answering guests now: `{frame.serving}`")
    metric_grid(frame.figures, per_row=4)
    source_button(frame.figures, f"frame-{rollout}-{step}")

# --- Guardrails ----------------------------------------------------------------------------------------------------

with guard_tab:
    st.warning(
        '**Rules demo, no AI.** No model is called. The "model" here is a mock that answers whatever you pick. '
        "The input safety rules, the guardrail policies and the gateway are the real code from this repository."
    )
    st.markdown("Try an example, or type your own guest message:")
    example_cols = st.columns(3)
    for index, example in enumerate(gd.EXAMPLES):
        example_cols[index % 3].button(example, key=f"ex-{index}", on_click=pick_example, args=(example,))
    if "guest-message" not in st.session_state:
        st.session_state["guest-message"] = gd.EXAMPLES[0]
    message = st.text_area("Guest message", key="guest-message", max_chars=500)
    a, b, c = st.columns(3)
    alias = a.selectbox(
        "Alias the app calls", list(gd.ALIASES), format_func=lambda k: f"{k}: {gd.ALIASES[k]}", key="mock-alias"
    )
    kind = b.selectbox(
        "What the mock model answers", list(gd.ANSWERS), format_func=lambda k: gd.ANSWERS[k], key="mock-kind"
    )
    labels = gd.model_labels(alias)
    if st.session_state.get("mock-label") not in labels:  # a label from another alias's list
        st.session_state.pop("mock-label", None)
    label = c.selectbox("Label in the mock's answer", labels, disabled=kind == gd.PROSE_REFUSAL, key="mock-label")
    outcome = gd.run(message, alias, kind, label)
    badge = {
        gd.ESCALATE: ("error", "ESCALATE to a person, with the crisis text for the guest"),
        gd.REFUSE: ("warning", "REFUSED: no policy, no service"),
        gd.PASS: ("success", "PASS: the answer reaches the app unchanged"),
    }[outcome.decision]
    getattr(st, badge[0])(f"**{badge[1]}.** {outcome.explanation}")
    note = gd.note_for(message)
    if note:
        st.info(note)
    left, right = st.columns(2)
    with left:
        st.markdown("**Input safety rules that matched**")
        st.markdown(", ".join(f"`{name}`" for name in outcome.rules_matched) or "none")
        st.markdown(f"**Model calls made:** {outcome.model_calls}")
        st.markdown("**What the mock model said**")
        st.code(outcome.mock_content, language=None)
    with right:
        st.markdown(f"**Guardrail outcome:** `{outcome.outcome}`, reason `{outcome.reason}`")
        st.markdown("**What the app receives**")
        st.code(outcome.app_content if outcome.app_content is not None else "(nothing: refused)", language=None)
    if outcome.crisis_text:
        st.markdown("**Text for the guest**")
        st.info(outcome.crisis_text)
        st.caption(f"Review status: {outcome.crisis_review}")
    st.caption(
        f"Code: [`{s.RULES_CODE}`]({s.public_url(s.RULES_CODE)}) · policies "
        f"[`{s.GUARDRAILS_CONFIG}`]({s.public_url(s.GUARDRAILS_CONFIG)}). Patterns match words, not situations: "
        "they miss paraphrases and fire on some harmless messages, which is why they sit beside a model with a "
        "false-alarm ceiling. English and Spanish only."
    )

# --- About ---------------------------------------------------------------------------------------------------------

with about_tab:
    st.markdown(
        f"""
**What this is.** A read-only window on Stage 12 of a simulated client engagement: a shared model gateway and a
pre-registered process for changing the model behind it. Fictional hotel group, synthetic data.

**What is real.** The Gate and Rollout numbers are stored results of runs against real models, committed to
[the repository]({s.PUBLIC_REPO}) as they were written. The Guardrails tab runs the repository's real rules,
policies and gateway.

**What is not.** No model is called and no key is used here. The Guardrails tab's model is a mock. The monthly
cost is a projection from an assumption you set. Nothing you type is stored or sent anywhere.

**Still pending.** The gate on model plus guardrails waits for an independent safety set, written apart from the
rules and sealed by hash before any model sees it. See the [case study]({CASE_STUDY}).

Built by Vamsi Alla.
"""
    )
