"""Target-owned source rules and reporting-source read contracts."""

import hashlib
from datetime import datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from app.service.identity.schemas import IdentityModel

SourceKind = Literal["skill", "agent"]
ReportType = Literal["self", "discovery"]
SourceLabel = str | None
"""One report label; ``None`` stands for the unlabelled bucket."""


class SourceRule(IdentityModel):
    """One target-owned candidate source rule.

    ``labels=None`` keeps every label (including unlabelled), so policies
    written before the field existed keep their behavior. An explicit list
    narrows the rule to those exact labels; ``None`` elements mean unlabelled.
    An empty list is rejected because it would match nothing and is never a
    meaningful saved rule.
    """

    kind: SourceKind
    name: str = Field(min_length=1, max_length=128)
    types: list[ReportType] = Field(min_length=1, max_length=2)
    relation: Literal["any", "before", "after"]
    labels: list[SourceLabel] | None = Field(default=None, min_length=1)


class CandidatePolicy(IdentityModel):
    mode: Literal["default", "combined", "custom"] = "default"
    rules: list[SourceRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_rules(self) -> Self:
        if (self.mode == "default") != (not self.rules):
            raise ValueError("custom modes require sources and default mode takes none")
        return self


def policy_version(policy: CandidatePolicy | None) -> str:
    """Stable 16-character identity for persisted policy snapshots and cache keys."""
    if policy is None or policy.mode == "default":
        return "v1"
    # Excluding ``None`` keeps hashes of policies without label scoping stable
    # when the field is added, so existing attribution caches stay valid.
    return hashlib.sha256(policy.model_dump_json(exclude_none=True).encode()).hexdigest()[:16]


class SourceCount(IdentityModel):
    kind: SourceKind
    name: str
    self_count: int
    discovery_count: int


class SourceReport(IdentityModel):
    id: str
    title: str
    report_type: ReportType
    label: str | None
    created_at: datetime


class SourceLabelCount(IdentityModel):
    """One selectable report label and how many reports carry it."""

    label: str | None
    count: int


class SourceReportPage(IdentityModel):
    items: list[SourceReport]
    labels: list[str | None]
    label_counts: list[SourceLabelCount]
    total: int
    source_total: int
