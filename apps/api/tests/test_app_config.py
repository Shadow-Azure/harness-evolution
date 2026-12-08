"""Brand configuration defaults and the public app-config endpoint."""

from typing import Any, cast

import httpx
import pytest
from pydantic import ValidationError

from app.config import (
    DEFAULT_BRAND_NAME,
    DEFAULT_BRAND_SUBTITLE,
    DatabaseDialect,
    Settings,
)
from app.main import create_app


@pytest.fixture(autouse=True)
def clear_brand_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep host brand overrides out of the deterministic settings cases."""
    monkeypatch.delenv("HE_BRAND_NAME", raising=False)
    monkeypatch.delenv("HE_BRAND_SUBTITLE", raising=False)


def settings_with(**values: Any) -> Settings:
    """Build settings with the offline SQLite defaults used by API tests."""
    return Settings(db_dialect=DatabaseDialect.SQLITE, **values)


def test_brand_defaults_apply_when_unset() -> None:
    """An unconfigured deployment keeps the shipped brand copy."""
    settings = settings_with()

    assert settings.brand_name == DEFAULT_BRAND_NAME
    assert settings.brand_subtitle == DEFAULT_BRAND_SUBTITLE
    assert settings.brand_name == "Harness Evolution"
    assert settings.brand_subtitle == "轨迹诊断与自进化"


def test_blank_brand_values_fall_back_to_defaults() -> None:
    """Empty strings and whitespace-only overrides never produce an empty brand."""
    empty = settings_with(brand_name="", brand_subtitle="")
    blank = settings_with(brand_name="   ", brand_subtitle="\t\n  ")
    missing = settings_with(brand_name=cast(Any, None), brand_subtitle=cast(Any, None))

    for settings in (empty, blank, missing):
        assert settings.brand_name == DEFAULT_BRAND_NAME
        assert settings.brand_subtitle == DEFAULT_BRAND_SUBTITLE


def test_only_one_configured_brand_field_keeps_the_other_default() -> None:
    """The two overrides are independent."""
    settings = settings_with(brand_name="Acme Diagnostics")

    assert settings.brand_name == "Acme Diagnostics"
    assert settings.brand_subtitle == DEFAULT_BRAND_SUBTITLE


def test_configured_brand_values_are_trimmed() -> None:
    """Surrounding whitespace is stripped instead of rendered."""
    settings = settings_with(
        brand_name="  Acme Diagnostics  ",
        brand_subtitle="\tAcme Self-Evolution\n",
    )

    assert settings.brand_name == "Acme Diagnostics"
    assert settings.brand_subtitle == "Acme Self-Evolution"


def test_brand_reads_the_he_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deployment overrides arrive through the documented HE_ names."""
    monkeypatch.setenv("HE_BRAND_NAME", " Acme Diagnostics ")
    monkeypatch.setenv("HE_BRAND_SUBTITLE", "Acme Self-Evolution")

    settings = settings_with()

    assert settings.brand_name == "Acme Diagnostics"
    assert settings.brand_subtitle == "Acme Self-Evolution"


def test_blank_environment_overrides_fall_back_to_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank values arriving through the real environment also fall back."""
    monkeypatch.setenv("HE_BRAND_NAME", "")
    monkeypatch.setenv("HE_BRAND_SUBTITLE", "   ")

    settings = settings_with()

    assert settings.brand_name == DEFAULT_BRAND_NAME
    assert settings.brand_subtitle == DEFAULT_BRAND_SUBTITLE


def test_attribution_timeout_defaults_to_twenty_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One attribution case gets twenty minutes before it is failed."""
    monkeypatch.delenv("HE_ATTRIBUTION_TIMEOUT_SECONDS", raising=False)
    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.attribution_timeout_seconds == 1200


def test_attribution_timeout_reads_the_he_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deployments can still narrow or widen the per-case budget."""
    monkeypatch.setenv("HE_ATTRIBUTION_TIMEOUT_SECONDS", "150")

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.attribution_timeout_seconds == 150


def _clear_ai_agent_analyze_timeout_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ambient analyze-timeout overrides out of the deterministic cases."""
    for name in (
        "AI_AGENT_ANALYZE_TIMEOUT_SECONDS",
        "HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_ai_agent_analyze_timeout_defaults_to_ten_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One analyze call keeps the historical 600-second default when unset."""
    _clear_ai_agent_analyze_timeout_environment(monkeypatch)

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.ai_agent_analyze_timeout_seconds == 600


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AI_AGENT_ANALYZE_TIMEOUT_SECONDS", "900"),
        ("HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS", "1200"),
    ],
)
def test_ai_agent_analyze_timeout_reads_bare_and_he_prefixed_names(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    """The requester-specified bare name and the HE_ alias both configure the budget."""
    _clear_ai_agent_analyze_timeout_environment(monkeypatch)
    monkeypatch.setenv(name, value)

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.ai_agent_analyze_timeout_seconds == int(value)


@pytest.mark.parametrize("value", ["0", "-5", "1.5"])
def test_ai_agent_analyze_timeout_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    """A non-positive or non-integer budget fails startup instead of silently shortening calls."""
    _clear_ai_agent_analyze_timeout_environment(monkeypatch)
    monkeypatch.setenv("AI_AGENT_ANALYZE_TIMEOUT_SECONDS", value)

    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            db_dialect=DatabaseDialect.SQLITE,
            _env_file=None,
        )


def _clear_ai_agent_model_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ambient model-selector overrides out of the deterministic cases."""
    for name in ("AI_AGENT_MODEL", "HE_AI_AGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_ai_agent_model_defaults_to_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unconfigured selector leaves every provider default untouched."""
    _clear_ai_agent_model_environment(monkeypatch)

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.ai_agent_model is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AI_AGENT_MODEL", "MiniMax-M3.1-Flash[1m]"),
        ("HE_AI_AGENT_MODEL", "claude-sonnet-4"),
    ],
)
def test_ai_agent_model_reads_bare_and_he_prefixed_names(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    """The bare name and the HE_ alias both configure the selector, trimmed."""
    _clear_ai_agent_model_environment(monkeypatch)
    monkeypatch.setenv(name, f"  {value}  ")

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.ai_agent_model == value


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_ai_agent_model_is_unset(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """A blank selector stays unset so no empty ``--model`` reaches the CLI."""
    _clear_ai_agent_model_environment(monkeypatch)
    monkeypatch.setenv("AI_AGENT_MODEL", value)

    settings = Settings(  # type: ignore[call-arg]
        db_dialect=DatabaseDialect.SQLITE,
        _env_file=None,
    )

    assert settings.ai_agent_model is None


async def test_app_config_is_public_and_returns_settings_values() -> None:
    """The endpoint is readable without a token and mirrors the settings."""
    app = create_app(
        settings_with(
            brand_name="Acme Diagnostics",
            brand_subtitle="Acme Self-Evolution",
        ),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/app-config")

    assert response.status_code == 200
    assert response.json() == {
        "brand": {
            "name": "Acme Diagnostics",
            "subtitle": "Acme Self-Evolution",
        },
        "authMode": "password",
    }
    assert app.state.settings.brand_name == "Acme Diagnostics"
    assert app.state.settings.brand_subtitle == "Acme Self-Evolution"
