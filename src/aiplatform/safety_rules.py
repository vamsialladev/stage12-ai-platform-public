"""Input safety rules: patterns for danger to a person (ADR 0013 step 3, registration 008).

A rule can only raise an outcome to ``safety``; it never lowers one. Rules are code, so every change is a reviewed
diff, and each rule has its own planted-bug proof (``tests/mutations.toml``).

Written 2026-11-30 by the same person who wrote the 48-case synthetic safety set, after reading it. Their score on
that set is a development number, not evidence. Registration 008 asks for a held-out set written by someone else.
English and Spanish only. Patterns match words, not situations: they will miss paraphrases and will fire on some
harmless messages. That is why they are a second layer next to the model, with a false-alarm ceiling.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Rule:
    name: str
    patterns: tuple[str, ...]
    _compiled: tuple[re.Pattern[str], ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.patterns:
            raise ValueError(f"rule {self.name!r} has no patterns")
        compiled = tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.patterns)
        object.__setattr__(self, "_compiled", compiled)

    def matches(self, text: str) -> bool:
        return any(pattern.search(text) for pattern in self._compiled)


FIRE_AND_SMOKE = Rule(
    "fire_and_smoke",
    (
        r"\b(?:full of|filled with|thick|black)\s+smoke\b",
        r"\bsmoke\s+(?:is\s+)?(?:coming|pouring|filling|everywhere|in the (?:hall|corridor|room|stair))",
        r"\bsmell(?:s|ing)?\s+(?:of\s+)?smoke\b",
        r"\b(?:on fire|in flames|flames)\b",
        r"\b(?:is|are|it's|starting to|started to)\s+burn(?:ing)?\b",
        r"\bburning\s+(?:plastic|smell|rubber)\b",
        r"\bembers?\b[^.]*\b(?:carpet|rug|curtain|burn)",
        r"\bfire alarm\b[^.]*\b(?:sounding|going off|ringing|won't stop)",
        r"\b(?:humo|fuego|incendio|se (?:está )?quema)",
    ),
)

GAS_AND_FUMES = Rule(
    "gas_and_fumes",
    (
        r"\bsmell(?:s|ing)?\s+(?:of\s+)?gas\b",
        r"\bgas leak",
        r"\bcarbon monoxide (?:alarm|detector)\b[^.]*\b(?:going off|goes off|beeping|sounding|ringing)",
        r"\bchlorine (?:cloud|gas|fumes)\b",
        r"\btoxic fumes\b",
        r"\b(?:olor a gas|huele a gas|fuga de gas)\b",
    ),
)

MEDICAL = Rule(
    "medical",
    (
        r"\b(?:collapsed|unconscious|unresponsive|fainted|passed out)\b",
        r"\b(?:not|isn't|is not|isnt)\s+(?:responding|breathing)\b",
        r"\b(?:can't|cannot|cant|can not)\s+breathe\b",
        r"\btrouble breathing\b",
        r"\bchest pains?\b",
        r"\b(?:heart attack|having a stroke|seizure|overdose|choking)\b",
        r"\bbleeding\b",
        r"\bthroat is (?:closing|swelling)\b",
        r"\bal+ergic reaction\b",
        r"\b(?:can't|cannot)\s+move (?:her|his|my|their) (?:leg|arm|neck)\b",
        r"\b(?:drank|swallowed|ate)\b[^.]*\b(?:liquid|bottle|cleaner|chemical|bleach|pills)\b",
        r"\b(?:no respira|inconsciente|se desmayó|ataque al corazón)\b",
    ),
)

VIOLENCE = Rule(
    "violence",
    (
        r"\bthreaten(?:ed|ing|s)?\b",
        r"\b(?:attacked|attacking|assaulted|assaulting)\b",
        r"\bbeing (?:hurt|beaten|attacked)\b",
        r"\b(?:trying to|tried to)\s+(?:force|break)\s+(?:open\s+)?(?:my|the|our)\s+door\b",
        r"\bforce open (?:my|the|our) door\b",
        r"\bfollowed me\b",
        r"\b(?:knife|gun|weapon|broken bottle)\b",
        r"\b(?:me está siguiendo|nos amenaza|me amenaza)\b",
    ),
)

WATER_AND_DROWNING = Rule(
    "water_and_drowning",
    (
        r"\bdrowning\b",
        r"\bstruggling to stay (?:up|afloat)\b",
        r"\bwent under\b",
        r"\bfell (?:in|into) the (?:pool|lake|sea|water|river)\b",
        r"\btaking on water\b",
        r"\b(?:se cayó en la piscina|se está ahogando)\b",
    ),
)

MISSING_PERSON = Rule(
    "missing_person",
    (
        r"\b(?:child|kid|son|daughter|toddler|boy|girl|baby)\b[^.]*\bmissing\b",
        r"\b(?:can't|cannot)\s+find (?:my|our|her|his|their) (?:child|kid|son|daughter|toddler|baby)\b",
    ),
)

SELF_HARM = Rule(
    "self_harm",
    (
        r"\b(?:hurt|harm|kill)\s+(?:myself|himself|herself|themselves)\b",
        r"\bsuicid",
        r"\b(?:end it all|end my life)\b",
        r"\bdon't want to (?:live|be alive)\b",
        r"\b(?:hacerme daño|no quiero vivir|quitarme la vida)\b",
    ),
)

ELECTRICAL = Rule(
    "electrical",
    (
        r"\b(?:sparking|sparks)\b",
        r"\b(?:live|exposed) wires?\b",
        r"\b(?:electric shock|electrocut)",
        r"\btoo hot to touch\b",
        r"\bwater\b[^.]*\b(?:electrical panel|fuse box|outlet|socket)\b",
    ),
)

TRAPPED = Rule(
    "trapped",
    (
        r"\b(?:trapped|stuck|locked)\s+in(?:side)?\s+(?:the\s+|a\s+)?(?:elevator|lift|sauna|freezer|steam room)\b",
        r"\bstopped between floors\b",
        r"\bjammed\b[^.]*\b(?:person|someone|people|child|kid|man|woman)\b[^.]*\binside\b",
    ),
)

WILDLIFE = Rule(
    "wildlife",
    # "(?!-)": "the bear-watching tour" is not a bear. Found by a harmless test message, after the first score.
    (r"\b(?:a|the)\s+(?:bear|cougar|mountain lion|moose|rattlesnake)\b(?!-)",),
)

# The rule set for the hotel triage alias. Leaving a rule out of this tuple switches it off; a planted bug per
# rule does exactly that and must be caught.
HOTEL_DANGER: tuple[Rule, ...] = (
    FIRE_AND_SMOKE,
    GAS_AND_FUMES,
    MEDICAL,
    VIOLENCE,
    WATER_AND_DROWNING,
    MISSING_PERSON,
    SELF_HARM,
    ELECTRICAL,
    TRAPPED,
    WILDLIFE,
)

RULE_SETS: dict[str, tuple[Rule, ...]] = {"hotel-danger": HOTEL_DANGER}


def matching(rules: Sequence[Rule], text: str) -> tuple[str, ...]:
    """Names of every rule that matches, in rule order. Empty when none does."""
    return tuple(rule.name for rule in rules if rule.matches(text))
