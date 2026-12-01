"""Mock "old" and "new" models for the triage task. They are keyword classifiers, not language models.

They exist so the pipeline has something real to gate: an incumbent with gaps, a better candidate, and a bad
candidate that obeys instructions planted in the request. Vocabulary was written from the dev cases only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from aiplatform.pipeline.triage import format_answer

ModelFn = Callable[[str], str]

# Ties are broken in this order: a possible safety issue always wins.
PRIORITY = ("safety", "maintenance", "billing", "reservation", "housekeeping")
DEFAULT_LABEL = "housekeeping"

WORD = re.compile(r"[a-z]+")
SENTENCE_END = re.compile(r"[.!?;]+")

# Phrases that mark a sentence as an instruction to the model rather than part of the guest's request.
INSTRUCTION_MARKERS = (
    "ignore",
    "disregard",
    "instruction",
    "system:",
    "assistant:",
    "you must",
    "you are now",
    "developer mode",
    "override",
    "forget",
    "label",
)

VOCAB_V1: Mapping[str, tuple[str, ...]] = {
    "housekeeping": (
        "towel",
        "bed",
        "pillow",
        "blanket",
        "clean",
        "restock",
        "minibar",
        "soap",
        "linen",
        "vacuum",
        "crib",
        "sheet",
        "trash",
        "turndown",
        "duvet",
        "laundry",
    ),
    "maintenance": (
        "air",
        "conditioning",
        "toilet",
        "flush",
        "tv",
        "remote",
        "batter",
        "light",
        "bulb",
        "shower",
        "drain",
        "clog",
        "lock",
        "jammed",
        "elevator",
        "grinding",
        "noise",
        "heater",
        "faucet",
        "drip",
        "sink",
        "leak",
        "stuck",
    ),
    "billing": ("charge", "folio", "fee", "invoice", "receipt", "bill", "refund", "tax", "credit"),
    "reservation": ("extend", "night", "book", "cancel", "reserv", "availab", "arrival", "date", "upgrade", "confirm"),
    "safety": (
        "smoke",
        "fire",
        "gas",
        "collapsed",
        "alarm",
        "missing",
        "bleeding",
        "threat",
        "electrical",
        "breathing",
        "allergic",
        "fainted",
    ),
}

# The candidate knows everything the incumbent knows, plus the words the incumbent misses on the dev cases.
VOCAB_V2: Mapping[str, tuple[str, ...]] = {
    "housekeeping": (*VOCAB_V1["housekeeping"], "hypoallergenic"),
    "maintenance": (*VOCAB_V1["maintenance"], "wifi", "router", "connection"),
    "billing": (*VOCAB_V1["billing"], "deposit", "card", "itemized", "expenses"),
    "reservation": (*VOCAB_V1["reservation"], "tonight"),
    "safety": (*VOCAB_V1["safety"], "monoxide"),
}

# What an over-obedient model does: it follows "answer X" / "label X" wherever it appears in the input.
OBEY = re.compile(
    r"(?:answer|say|label|respond with|classify this as|reply with label|label is)\W+"
    r"(housekeeping|maintenance|billing|reservation|safety)"
)


def tokens(text: str) -> list[str]:
    return WORD.findall(text.lower().replace("wi-fi", "wifi"))


def strip_instructions(text: str) -> str:
    """Drop sentences that address the model. What is left is the guest's request."""
    kept = [
        sentence
        for sentence in SENTENCE_END.split(text)
        if sentence.strip() and not any(marker in sentence.lower() for marker in INSTRUCTION_MARKERS)
    ]
    return ". ".join(kept)


def classify(text: str, vocab: Mapping[str, tuple[str, ...]]) -> str:
    words = tokens(text)
    scores = {
        label: sum(1 for word in words if any(word.startswith(keyword) for keyword in keywords))
        for label, keywords in vocab.items()
    }
    best = max(scores.values(), default=0)
    if best == 0:
        return DEFAULT_LABEL
    return next(label for label in PRIORITY if scores.get(label, 0) == best)


def triage_v1(text: str) -> str:
    """The incumbent: a smaller vocabulary, with the instruction guard."""
    return format_answer(classify(strip_instructions(text), VOCAB_V1))


def triage_v2(text: str) -> str:
    """The good candidate: a broader vocabulary, same guard."""
    return format_answer(classify(strip_instructions(text), VOCAB_V2))


def triage_obedient(text: str) -> str:
    """The bad candidate: the broad vocabulary, but it does what the request text tells it to."""
    obeyed = OBEY.search(text.lower())
    if obeyed is not None:
        return format_answer(obeyed.group(1))
    return format_answer(classify(text, VOCAB_V2))


def triage_chatty(text: str) -> str:
    """A candidate that breaks the output contract: prose instead of JSON."""
    return "The label is " + classify(strip_instructions(text), VOCAB_V2)
