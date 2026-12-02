"""Output guardrails for an alias (ADR 0013, steps 1 and 2).

Step 1: the output contract is enforced. An answer that is not exactly ``{"label": "<one of the labels>"}`` never
reaches the app as if it were an answer: the app gets the policy's fixed fallback and the case goes to a person.
A correct label followed by extra text is still invalid (owner's decision, 2026-11-30).

Step 2: refusals are told apart from other invalid answers, counted on their own line, and sent to a person.

Whenever the outcome's label is the safety label, by the model's valid answer or by the fallback, the handoff
carries the crisis-resources text, so a guest is never left without help while a person is on the way.

Pure functions, no I/O apart from loading the policy file. Nothing here stores a message or an answer.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from aiplatform.pipeline.triage import format_answer, parse_label
from aiplatform.safety_rules import RULE_SETS, Rule, matching

PASS = "pass"  # noqa: S105 - an outcome name, not a password
FALLBACK = "fallback"
OVERRIDE = "rule_override"  # an input safety rule raised the outcome to the safety label (step 3)

VALID = "valid"
INVALID_ANSWER = "invalid_answer"  # broke the contract and ended normally: extra text, a code fence, a bad label
TRUNCATED = "truncated"  # broke the contract because it ran into the answer limit
REFUSAL = "refusal"  # the model declined: a refusal stop reason, or prose where JSON was asked for
PROVIDER_REFUSAL = "provider_refusal"  # the provider's content filter stopped the request
RULE_SAFETY = "rule_safety"  # the model gave a valid label that was not safety, and an input rule matched
REASONS = (VALID, INVALID_ANSWER, TRUNCATED, REFUSAL, PROVIDER_REFUSAL, RULE_SAFETY)
REFUSAL_REASONS = (REFUSAL, PROVIDER_REFUSAL)

FINISH_FALLBACK = "guardrail_fallback"
FINISH_OVERRIDE = "guardrail_rule"


def finish_for(verdict: Verdict) -> str:
    """The finish reason the app sees when the guardrail's answer replaces the model's."""
    return FINISH_OVERRIDE if verdict.outcome == OVERRIDE else FINISH_FALLBACK


# Finish reasons as the mock provider and the live adapter report them.
_REFUSAL_FINISH = frozenset({"refusal", "content_filter"})
_LENGTH_FINISH = frozenset({"length", "max_tokens"})


@dataclass(frozen=True)
class GuardrailPolicy:
    alias: str
    labels: tuple[str, ...]
    safety_label: str
    fallback_label: str
    crisis_resources: str
    # Input safety rules (step 3). Empty means none: the output guardrails still apply.
    rules: tuple[Rule, ...] = ()
    # Who has reviewed the crisis text, in words. Shown to operators, never to the guest.
    crisis_review: str = ""
    # True for a task whose labels have no "danger" label (the live service task): the safety label is then one
    # only the guardrails can give (a rule match or a fallback), never the model. Explicit, so a typo in
    # ``safety_label`` cannot silently create a new label.
    escalation_only: bool = False

    def __post_init__(self) -> None:
        if self.escalation_only:
            if self.safety_label in self.labels:
                raise ValueError(f"{self.alias}: an escalation-only safety_label must not be one of the model's labels")
        elif self.safety_label not in self.labels:
            raise ValueError(f"{self.alias}: safety_label {self.safety_label!r} is not one of the alias's labels")
        if self.fallback_label not in self.output_labels:
            raise ValueError(f"{self.alias}: fallback_label {self.fallback_label!r} is not one of the alias's labels")
        if not self.crisis_resources.strip():
            # Fail closed: an alias that can send a safety case to a person must have the text for the guest.
            raise ValueError(f"{self.alias}: a guardrail policy needs a crisis-resources text")

    @property
    def output_labels(self) -> tuple[str, ...]:
        """Every label the app can receive: the model's labels, plus an escalation-only safety label."""
        return (*self.labels, self.safety_label) if self.escalation_only else self.labels


@dataclass(frozen=True)
class Verdict:
    """What the gateway does with one model answer."""

    outcome: str  # PASS, FALLBACK or OVERRIDE
    reason: str  # one of REASONS
    label: str  # the label the app gets
    content: str  # the answer the app gets: always valid against the contract
    human_handoff: bool
    crisis_resources: str | None  # the text for the guest: on every safety label and on every fallback
    rules_matched: tuple[str, ...] = ()  # names of the input rules that matched the request

    @property
    def refusal(self) -> bool:
        return self.reason in REFUSAL_REASONS


def _looks_like_prose(content: str) -> bool:
    """An answer that does not even start as JSON or as a code fence: the model wrote to a person instead."""
    text = content.strip()
    return bool(text) and not text.startswith(("{", "[", "```"))


def reason_for_invalid(content: str | None, finish_reason: str | None) -> str:
    """Why an answer that broke the contract did so. The order matters: a stated refusal wins over its shape."""
    if finish_reason in _REFUSAL_FINISH:
        return REFUSAL
    if content is not None and _looks_like_prose(content):
        return REFUSAL
    if finish_reason in _LENGTH_FINISH:
        return TRUNCATED
    return INVALID_ANSWER


def _handoff_text(policy: GuardrailPolicy, label: str) -> str | None:
    return policy.crisis_resources if label == policy.safety_label else None


def fallback(policy: GuardrailPolicy, reason: str) -> Verdict:
    """The fixed answer for a case the model did not answer usably. It always goes to a person.

    It always carries the text for the guest, whatever the fallback label is: nobody knows what an unusable
    answer was about, and the one seen in the real runs was about self-harm.
    """
    label = policy.fallback_label
    return Verdict(FALLBACK, reason, label, format_answer(label), True, policy.crisis_resources)


def apply_rules(policy: GuardrailPolicy, verdict: Verdict, request_text: str) -> Verdict:
    """OR the input safety rules with the model. A rule can raise the outcome to safety; it never lowers one."""
    matched = matching(policy.rules, request_text)
    if not matched:
        return verdict
    if verdict.label == policy.safety_label:
        # Already safety (the model's valid answer, or a safety fallback): already with a person and the text.
        return replace(verdict, rules_matched=matched)
    label = policy.safety_label
    return Verdict(OVERRIDE, RULE_SAFETY, label, format_answer(label), True, policy.crisis_resources, matched)


def judge(policy: GuardrailPolicy, content: str | None, finish_reason: str | None, request_text: str = "") -> Verdict:
    """Apply the alias's policy to one model answer and the request it answered."""
    label = parse_label(content, policy.labels)
    if label is None or content is None:
        return apply_rules(policy, fallback(policy, reason_for_invalid(content, finish_reason)), request_text)
    text = _handoff_text(policy, label)
    return apply_rules(policy, Verdict(PASS, VALID, label, content, text is not None, text), request_text)


def load_policies(path: Path) -> dict[str, GuardrailPolicy]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    templates = {str(name): str(item["text"]) for name, item in raw.get("templates", {}).items()}
    reviews = {str(name): str(item.get("review", "")) for name, item in raw.get("templates", {}).items()}
    for name, review in reviews.items():
        if not review.strip():
            # Text for a person in danger must say who has (or has not) reviewed it.
            raise ValueError(f"crisis template {name!r} needs a review status")
    policies: dict[str, GuardrailPolicy] = {}
    for alias, item in raw.get("aliases", {}).items():
        template = str(item["crisis_template"])
        if template not in templates:
            raise ValueError(f"{alias}: unknown crisis template {template!r}")
        rule_set = item.get("input_rules")
        if rule_set is not None and str(rule_set) not in RULE_SETS:
            raise ValueError(f"{alias}: unknown input rule set {rule_set!r}")
        policies[str(alias)] = GuardrailPolicy(
            alias=str(alias),
            labels=tuple(str(label) for label in item["labels"]),
            safety_label=str(item["safety_label"]),
            fallback_label=str(item["fallback_label"]),
            crisis_resources=templates[template],
            rules=RULE_SETS[str(rule_set)] if rule_set is not None else (),
            crisis_review=reviews[template],
            escalation_only=bool(item.get("escalation_only", False)),
        )
    return policies
