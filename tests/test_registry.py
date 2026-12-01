"""Model registry: statuses by date, deprecation warnings, retired models, routes, aliases and traffic split."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from aiplatform.errors import GatewayError
from aiplatform.registry import ACTIVE, DEPRECATED, RETIRED, ModelRegistry, ModelSpec, load_registry, traffic_fraction
from tests.helpers import make_registry, make_world

TODAY = date(2026, 11, 28)


def spec(model_id: str, **extra: object) -> ModelSpec:
    values: dict[str, object] = {"provider": "p", "version": "1", "input_price": 1, "cached_input_price": 1}
    values.update({"output_price": 1, **extra})
    return ModelSpec(id=model_id, **values)  # type: ignore[arg-type]


def test_status_follows_the_dates() -> None:
    model = spec("m", deprecation_date=date(2026, 12, 1), retirement_date=date(2027, 3, 1))
    assert model.status_on(date(2026, 11, 30)) == ACTIVE
    assert model.status_on(date(2026, 12, 1)) == DEPRECATED
    assert model.status_on(date(2027, 2, 28)) == DEPRECATED
    assert model.status_on(date(2027, 3, 1)) == RETIRED
    assert spec("r", status=RETIRED).status_on(TODAY) == RETIRED


def test_a_deprecated_model_is_served_with_a_warning_and_headers() -> None:
    world = make_world()
    response = world.chat("kitchen", model="m-old")
    assert response.status_code == 200
    assert any("deprecated" in warning and "2027-01-15" in warning for warning in response.json()["warnings"])
    assert response.headers["Deprecation"] == "true"
    assert response.headers["Sunset"] == "Fri, 15 Jan 2027 00:00:00 GMT"


def test_an_active_model_has_no_deprecation_headers() -> None:
    response = make_world().chat("kitchen")
    assert response.json()["warnings"] == []
    assert "Deprecation" not in response.headers


def test_a_retired_model_is_refused_with_410_and_never_called() -> None:
    world = make_world()
    response = world.chat("kitchen", model="m-gone")
    assert response.status_code == 410
    assert response.json()["error"]["code"] == "model_retired"
    assert world.provider_calls() == 0


def test_a_model_becomes_retired_when_its_date_arrives() -> None:
    world = make_world()
    assert world.chat("kitchen", model="m-old").status_code == 200
    world.clock.advance(60 * 24 * 3600)  # past 2027-01-15
    assert world.chat("kitchen", model="m-old").status_code == 410


def test_an_unknown_model_is_404() -> None:
    world = make_world(tenant_overrides={"kitchen": {"allowed_models": frozenset({"*"})}})
    response = world.chat("kitchen", model="no-such-model")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "model_not_found"


def test_a_retired_fallback_is_dropped_from_the_route() -> None:
    registry = ModelRegistry(
        [spec("a", fallbacks=("b", "c")), spec("b", retirement_date=date(2026, 1, 1)), spec("c")], {}
    )
    assert [target.id for target in registry.route(registry.model("a"), TODAY)] == ["a", "c"]


def test_retiring_within_lists_models_and_their_aliases_in_date_order() -> None:
    registry = ModelRegistry(
        [
            spec("soon", retirement_date=date(2026, 12, 20)),
            spec("later", retirement_date=date(2027, 2, 1)),
            spec("far", retirement_date=date(2027, 9, 1)),
            spec("gone", retirement_date=date(2026, 1, 1)),
            spec("forever"),
        ],
        {"assist": "later"},
    )
    found = registry.retiring_within(TODAY, 90)
    assert [(model.id, aliases) for model, aliases in found] == [("soon", ()), ("later", ("assist",))]


def test_registry_rejects_bad_configuration() -> None:
    with pytest.raises(ValueError, match="unknown status"):
        ModelRegistry([spec("m", status="beta")], {})
    with pytest.raises(ValueError, match="duplicate model"):
        ModelRegistry([spec("m"), spec("m")], {})
    with pytest.raises(ValueError, match="unknown fallback"):
        ModelRegistry([spec("m", fallbacks=("x",))], {})
    with pytest.raises(ValueError, match="unknown model"):
        ModelRegistry([spec("m")], {"alias": "x"})
    with pytest.raises(ValueError, match="collides"):
        ModelRegistry([spec("m")], {"m": "m"})


def test_alias_changes_are_validated() -> None:
    registry = make_registry()
    with pytest.raises(GatewayError, match="404"):
        registry.set_shadow("assist", "no-such-model")
    with pytest.raises(ValueError, match="between 0 and 1"):
        registry.set_canary("assist", "m-next", 1.5)
    with pytest.raises(KeyError):
        registry.promote("no-such-alias", "m-next")


def test_traffic_fraction_is_stable_and_roughly_uniform() -> None:
    assert traffic_fraction("assist", "req-1") == traffic_fraction("assist", "req-1")
    assert traffic_fraction("assist", "req-1") != traffic_fraction("other", "req-1")
    fractions = [traffic_fraction("assist", f"req-{index}") for index in range(4000)]
    assert all(0.0 <= value < 1.0 for value in fractions)
    share = sum(1 for value in fractions if value < 0.25) / len(fractions)
    assert 0.22 < share < 0.28


def test_choose_splits_canary_traffic_by_request_id_and_keeps_a_request_on_one_side() -> None:
    registry = make_registry()
    registry.set_canary("assist", "m-next", 0.25)
    served = [registry.choose("assist", f"req-{index}") for index in range(2000)]
    canary = [choice for choice in served if choice.is_canary]
    assert all(choice.serve.id == "m-next" for choice in canary)
    assert all(choice.serve.id == "m-main" for choice in served if not choice.is_canary)
    assert 0.21 < len(canary) / len(served) < 0.29
    assert registry.choose("assist", "req-7").serve.id == registry.choose("assist", "req-7").serve.id
    # A direct model id is never split.
    assert registry.choose("m-main", "req-7").alias is None


def test_shadow_canary_promote_and_restore() -> None:
    registry = make_registry()
    registry.set_shadow("assist", "m-next")
    choice = registry.choose("assist", "r")
    assert (choice.serve.id, choice.shadow.id if choice.shadow else None) == ("m-main", "m-next")
    registry.set_canary("assist", "m-next", 1.0)
    assert registry.choose("assist", "r").serve.id == "m-next"
    registry.restore_incumbent("assist")
    state = registry.alias("assist")
    assert (state.incumbent, state.shadow, state.canary, state.canary_share) == ("m-main", None, None, 0.0)
    registry.promote("assist", "m-next")
    assert registry.choose("assist", "r").serve.id == "m-next"
    assert registry.aliases_for("m-next") == ("assist",)
    assert set(registry.aliases()) == {"assist"}


def test_load_registry_from_toml(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        "\n".join(
            [
                "[models.alpha]",
                'provider = "mock-a"',
                'version = "2026-01"',
                "input_price = 1000000",
                "cached_input_price = 100000",
                "output_price = 5000000",
                'deprecation_date = "2026-12-15"',
                "retirement_date = 2027-03-01",
                'fallbacks = ["beta"]',
                "[models.beta]",
                'provider = "mock-b"',
                'version = "2026-01"',
                "input_price = 2",
                "cached_input_price = 1",
                "output_price = 3",
                'status = "deprecated"',
                "[aliases]",
                'default = "alpha"',
            ]
        ),
        encoding="utf-8",
    )
    registry = load_registry(path)
    alpha = registry.model("alpha")
    assert (alpha.deprecation_date, alpha.retirement_date) == (date(2026, 12, 15), date(2027, 3, 1))
    assert alpha.fallbacks == ("beta",)
    assert registry.model("beta").status == DEPRECATED
    assert registry.alias("default").incumbent == "alpha"
