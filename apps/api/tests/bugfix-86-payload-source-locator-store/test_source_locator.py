"""Strict ``SourceLocator`` validation: shapes, origins, and credentials."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.service.acquisition.payload_store import (
    LocalFileLocator,
    ReportUrlLocator,
    SessionQueryLocator,
    TrajectoryApiLocator,
    UnresolvedLocator,
    parse_source_locator,
)


def test_accepts_all_five_kinds() -> None:
    assert LocalFileLocator(path="/data/tmp/a.jsonl").kind == "local_file"
    assert (
        TrajectoryApiLocator(
            baseUrl="https://up.test",
            sessionId="root-1",
            agentId="agent-1",
        ).kind
        == "trajectory_api"
    )
    assert (
        SessionQueryLocator(baseUrl="https://query.test", sessionId="agent-a").kind
        == "session_query"
    )
    assert (
        ReportUrlLocator(template="https://report.test/s/{sessionId}", runtime="claude-code").kind
        == "report_url"
    )
    assert UnresolvedLocator().kind == "unresolved"


def test_rejects_non_http_base_url() -> None:
    with pytest.raises(ValidationError):
        TrajectoryApiLocator(baseUrl="ftp://up.test", sessionId="r", agentId="a")
    with pytest.raises(ValidationError):
        SessionQueryLocator(baseUrl="file:///etc", sessionId="r")


def test_rejects_base_url_with_path_query_or_userinfo() -> None:
    with pytest.raises(ValidationError):
        TrajectoryApiLocator(baseUrl="https://up.test/api", sessionId="r", agentId="a")
    with pytest.raises(ValidationError):
        SessionQueryLocator(baseUrl="https://query.test/?x=1", sessionId="r")
    with pytest.raises(ValidationError):
        SessionQueryLocator(baseUrl="https://user:pw@query.test", sessionId="r")


def test_rejects_template_without_or_with_extra_placeholder() -> None:
    with pytest.raises(ValidationError):
        ReportUrlLocator(template="https://report.test/s/abc", runtime="claude-code")
    with pytest.raises(ValidationError):
        ReportUrlLocator(
            template="https://report.test/{sessionId}/{sessionId}",
            runtime="claude-code",
        )


def test_rejects_overlong_template() -> None:
    template = "https://report.test/s/{sessionId}/" + "a" * 2048
    with pytest.raises(ValidationError):
        ReportUrlLocator(template=template, runtime="claude-code")


def test_rejects_credential_fields() -> None:
    with pytest.raises(ValidationError):
        parse_source_locator(
            {
                "kind": "session_query",
                "baseUrl": "https://query.test",
                "sessionId": "r",
                "token": "secret",
            },
        )
    with pytest.raises(ValidationError):
        parse_source_locator(
            {
                "kind": "session_query",
                "baseUrl": "https://query.test",
                "sessionId": "r",
                "headers": {"Authorization": "Bearer x"},
            },
        )
    with pytest.raises(ValidationError):
        parse_source_locator(
            {
                "kind": "report_url",
                "template": "https://report.test/s/{sessionId}?sig=x",
                "runtime": "claude-code",
                "token": "secret",
            },
        )
    with pytest.raises(ValidationError):
        ReportUrlLocator(
            template="https://user:pw@report.test/s/{sessionId}?sig=x",
            runtime="claude-code",
        )


def test_accepts_signed_report_url_template_and_preserves_query() -> None:
    """The eval platform's signed report template is a valid locator."""
    template = (
        "https://eval.example.com/api/v1/self-evolution/sessions/{sessionId}"
        "?run=01M0RUN&exp=1796225000&sig=" + "a" * 64
    )
    locator = ReportUrlLocator(template=template, runtime="claude-code")
    assert locator.kind == "report_url"
    document = locator.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert document == {
        "kind": "report_url",
        "template": template,
        "runtime": "claude-code",
    }
    parsed = parse_source_locator(document)
    assert isinstance(parsed, ReportUrlLocator)
    assert parsed.template == template


def test_rejects_unknown_kind_and_extra_fields() -> None:
    # Unknown kinds are rejected before model dispatch, so they raise the
    # ValueError base class rather than a pydantic ValidationError.
    with pytest.raises(ValueError):
        parse_source_locator({"kind": "carrier_pigeon"})
    with pytest.raises(ValidationError):
        parse_source_locator(
            {
                "kind": "unresolved",
                "note": "extra",
            },
        )


def test_roundtrip_uses_camel_case_documents() -> None:
    locator = TrajectoryApiLocator(baseUrl="https://up.test", sessionId="root-1", agentId="a1")
    document = locator.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert document == {
        "kind": "trajectory_api",
        "baseUrl": "https://up.test",
        "sessionId": "root-1",
        "agentId": "a1",
    }
    assert isinstance(parse_source_locator(document), TrajectoryApiLocator)
