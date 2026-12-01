"""Guard: cache-key isolation. A key changes with tenant, model, model version and prompt version."""

from __future__ import annotations

from typing import Any

import pytest

from aiplatform.cache import AnswerCache, CachedAnswer, cosine, embed, exact_key, semantic_namespace
from aiplatform.clock import ManualClock
from aiplatform.providers.base import Message
from tests.helpers import START, make_world

MESSAGES = (Message("system", "Answer briefly."), Message("user", "What time is breakfast?"))
BASE: dict[str, Any] = {
    "tenant_id": "kitchen",
    "model_id": "m-main",
    "model_version": "1",
    "prompt_version": "faq@1",
    "max_tokens": 50,
    "messages": MESSAGES,
}
CHANGES: list[tuple[str, Any]] = [
    ("tenant_id", "desk"),
    ("model_id", "m-next"),
    ("model_version", "2"),
    ("prompt_version", "faq@2"),
    ("max_tokens", 51),
]


@pytest.mark.parametrize(("field", "value"), CHANGES)
def test_exact_key_changes_with_every_scope_field(field: str, value: Any) -> None:
    assert exact_key(**BASE) != exact_key(**{**BASE, field: value})


@pytest.mark.parametrize(("field", "value"), CHANGES)
def test_semantic_namespace_changes_with_every_scope_field(field: str, value: Any) -> None:
    assert semantic_namespace(**BASE) != semantic_namespace(**{**BASE, field: value})


def test_keys_are_stable_and_depend_on_the_messages() -> None:
    assert exact_key(**BASE) == exact_key(**BASE)
    other_question = (MESSAGES[0], Message("user", "What time is dinner?"))
    assert exact_key(**BASE) != exact_key(**{**BASE, "messages": other_question})
    # The semantic namespace ignores the user text (that is what similarity is for) but not the system prompt.
    assert semantic_namespace(**BASE) == semantic_namespace(**{**BASE, "messages": other_question})
    other_system = (Message("system", "Answer at length."), MESSAGES[1])
    assert semantic_namespace(**BASE) != semantic_namespace(**{**BASE, "messages": other_system})


def test_field_boundaries_cannot_be_blurred() -> None:
    # "ab" + "c" and "a" + "bc" must not collide: fields are encoded separately, not concatenated.
    left = exact_key(**{**BASE, "tenant_id": "ab", "model_id": "c"})
    right = exact_key(**{**BASE, "tenant_id": "a", "model_id": "bc"})
    assert left != right


# --- end to end through the gateway -----------------------------------------------------------------------


def test_caches_are_off_unless_the_caller_asks() -> None:
    world = make_world()
    first = world.chat("kitchen").json()
    second = world.chat("kitchen").json()
    assert (first["cache"]["status"], second["cache"]["status"]) == ("off", "off")
    assert world.provider_a.calls == 2


def test_the_same_tenant_gets_an_exact_hit_at_zero_cost() -> None:
    world = make_world()
    miss = world.chat("kitchen", cache="exact").json()
    hit = world.chat("kitchen", cache="exact").json()
    assert miss["cache"]["status"] == "miss"
    assert hit["cache"]["status"] == "hit_exact"
    assert hit["content"] == miss["content"]
    assert hit["usage"] == {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "cost_micro_usd": 0}
    assert world.provider_a.calls == 1


def test_another_tenant_never_gets_a_cached_answer() -> None:
    world = make_world()
    world.chat("kitchen", text="What is the wifi password policy?", cache="exact")
    calls_before = world.provider_a.calls
    other = world.chat("desk", text="What is the wifi password policy?", cache="exact").json()
    assert other["cache"]["status"] == "miss"
    assert world.provider_a.calls == calls_before + 1


def test_another_tenant_never_gets_a_semantic_hit() -> None:
    world = make_world()
    world.chat("kitchen", text="What time does the breakfast buffet open?", cache="semantic")
    calls_before = world.provider_a.calls
    other = world.chat("desk", text="What time does the breakfast buffet open?", cache="semantic").json()
    assert other["cache"]["status"] == "miss"
    assert world.provider_a.calls == calls_before + 1


def test_a_new_prompt_version_is_a_miss() -> None:
    world = make_world()
    world.chat("kitchen", cache="exact", prompt_version="faq@1")
    assert world.chat("kitchen", cache="exact", prompt_version="faq@2").json()["cache"]["status"] == "miss"
    assert world.chat("kitchen", cache="exact", prompt_version="faq@1").json()["cache"]["status"] == "hit_exact"


def test_a_model_change_behind_the_alias_is_a_miss() -> None:
    world = make_world()
    assert world.chat("kitchen", cache="exact").json()["model"] == "m-main"
    world.registry.promote("assist", "m-next")
    after = world.chat("kitchen", cache="exact").json()
    assert after["cache"]["status"] == "miss"
    assert (after["model"], after["model_version"]) == ("m-next", "2")


def test_a_tenant_that_has_not_enabled_the_cache_gets_a_bypass_and_a_warning() -> None:
    world = make_world(tenant_overrides={"desk": {"allow_exact_cache": False, "allow_semantic_cache": False}})
    for mode in ("exact", "semantic"):
        first = world.chat("desk", cache=mode).json()
        second = world.chat("desk", cache=mode).json()
        assert (first["cache"]["status"], second["cache"]["status"]) == ("bypass", "bypass")
        assert any("not enabled" in warning for warning in second["warnings"])
    assert world.provider_a.calls == 4


def test_semantic_hit_for_a_near_duplicate_and_miss_below_the_threshold() -> None:
    world = make_world(tenant_overrides={"kitchen": {"semantic_threshold": 0.80}})
    world.chat("kitchen", text="What time does the breakfast buffet open?", cache="semantic")
    near = world.chat("kitchen", text="what time does the breakfast buffet open", cache="semantic").json()
    assert near["cache"]["status"] == "hit_semantic"
    far = world.chat("kitchen", text="Is the spa open on Sunday?", cache="semantic").json()
    assert far["cache"]["status"] == "miss"


def test_semantic_cache_is_scoped_by_the_system_prompt() -> None:
    world = make_world(tenant_overrides={"kitchen": {"semantic_threshold": 0.80}})
    question = "What time does the breakfast buffet open?"
    world.chat("kitchen", text=question, cache="semantic", system="You answer for Beach Resort.")
    other = world.chat("kitchen", text=question, cache="semantic", system="You answer for Mountain Lodge.").json()
    assert other["cache"]["status"] == "miss"


def test_entries_expire() -> None:
    world = make_world()
    world.chat("kitchen", cache="exact")
    world.clock.advance(899)
    assert world.chat("kitchen", cache="exact").json()["cache"]["status"] == "hit_exact"
    world.clock.advance(2)
    assert world.chat("kitchen", cache="exact").json()["cache"]["status"] == "miss"


def test_truncated_and_failed_over_answers_are_not_cached() -> None:
    world = make_world()
    assert world.chat("kitchen", cache="exact", max_tokens=2).json()["finish_reason"] == "length"
    assert world.chat("kitchen", cache="exact", max_tokens=2).json()["cache"]["status"] == "miss"
    world.provider_a.set_outage(True)
    assert world.chat("kitchen", text="Is parking free?", cache="exact").json()["route"]["failover"] is True
    world.provider_a.set_outage(False)
    world.clock.advance(60)
    assert world.chat("kitchen", text="Is parking free?", cache="exact").json()["cache"]["status"] == "miss"


def test_provider_prompt_caching_lowers_cost_and_is_scoped_per_tenant() -> None:
    world = make_world()
    first = world.chat("kitchen", text="Question one here").json()
    second = world.chat("kitchen", text="Question two here").json()
    assert first["usage"]["cached_input_tokens"] == 0
    assert second["usage"]["cached_input_tokens"] == 7  # the 7-token system prompt was read from the provider cache
    assert second["usage"]["cost_micro_usd"] < first["usage"]["cost_micro_usd"]
    # Another tenant sending the same system prompt does not read kitchen's cached prefix.
    assert world.chat("desk", text="Question three here").json()["usage"]["cached_input_tokens"] == 0


# --- the cache object itself ------------------------------------------------------------------------------


def test_embed_and_cosine() -> None:
    assert embed("") == {}
    same = cosine(embed("pool opening hours"), embed("Pool opening hours!"))
    assert same == pytest.approx(1.0)
    assert cosine(embed("pool opening hours"), embed("late checkout fee")) == 0.0


def test_semantic_cache_ignores_empty_text_and_returns_the_best_match() -> None:
    cache = AnswerCache(ManualClock(START))
    answer_a = CachedAnswer("a", "stop", "m", "1", "p")
    answer_b = CachedAnswer("b", "stop", "m", "1", "p")
    cache.put_semantic("ns", "", answer_a)
    assert cache.get_semantic("ns", "", 0.5) is None
    cache.put_semantic("ns", "pool opening hours today", answer_a)
    cache.put_semantic("ns", "pool opening hours", answer_b)
    assert cache.get_semantic("ns", "pool opening hours", 0.5) == answer_b
    assert cache.get_semantic("other-ns", "pool opening hours", 0.5) is None


def test_the_cache_evicts_the_oldest_entry_when_full() -> None:
    cache = AnswerCache(ManualClock(START), max_entries=2)
    answer = CachedAnswer("a", "stop", "m", "1", "p")
    for key in ("k1", "k2", "k3"):
        cache.put_exact(key, answer)
    assert cache.get_exact("k1") is None
    assert cache.get_exact("k3") == answer
    for text in ("one two", "three four", "five six"):
        cache.put_semantic("ns", text, answer)
    assert cache.get_semantic("ns", "one two", 0.99) is None
    assert cache.get_semantic("ns", "five six", 0.99) == answer
