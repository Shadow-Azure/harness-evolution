"""Report-version feedback and the optional clustering input review."""

from typing import Literal, Self

from pydantic import Field, model_validator

from app.service.identity.schemas import IdentityModel

Direction = Literal["up", "down"]
Reason = Literal[
    "target_correct",
    "evidence_sufficient",
    "reasoning_clear",
    "wrong_target",
    "wrong_category",
    "unsupported_evidence",
    "faulty_reasoning",
]
UP_REASONS = {"target_correct", "evidence_sufficient", "reasoning_clear"}


class FeedbackNotes(IdentityModel):
    reasons: list[Reason] = Field(default_factory=list, max_length=7)
    expected: Literal["attributed", "non_target", "inconclusive"] | None = None
    category: Literal["model", "prompt", "error", "flow", "context"] | None = None
    comment: str = Field(default="", max_length=500)


class ReportFeedback(FeedbackNotes):
    vote: Direction | None = None
    version: int = 0


class FeedbackReceipt(ReportFeedback):
    """Personal feedback plus the outcome of an optional run-only change."""

    input_change: Literal["excluded", "locked"] | None = None


class FeedbackWrite(IdentityModel):
    bad_case_id: str = Field(min_length=1, max_length=64)
    attribution_id: str = Field(min_length=1)
    report_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["vote", "annotate", "withdraw"]
    vote: Direction
    version: int = Field(ge=0)
    notes: FeedbackNotes | None = None
    run_id: str | None = Field(default=None, max_length=36)
    exclude: bool = False
    review_version: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_action(self) -> Self:
        if (self.action == "annotate") != (self.notes is not None):
            raise ValueError("notes belong to an annotation")
        if self.exclude and (
            self.action != "annotate"
            or self.vote != "down"
            or not self.run_id
            or self.review_version is None
        ):
            raise ValueError("exclusion requires an annotated downvote in a versioned run review")
        if self.notes:
            if self.notes.category and self.notes.expected != "attributed":
                raise ValueError("a category requires an attributed expected verdict")
            if self.vote == "up" and self.notes.expected:
                raise ValueError("expected verdict belongs to a downvote")
            if any((reason in UP_REASONS) != (self.vote == "up") for reason in self.notes.reasons):
                raise ValueError("reason does not match the vote")
            self.notes.reasons = list(dict.fromkeys(self.notes.reasons))
        return self


class AttributionReview(IdentityModel):
    phase: Literal["preparing", "review", "frozen", "empty"]
    version: int = 0
    included: int = 0
    excluded: int = 0


class ReviewWrite(IdentityModel):
    action: Literal["confirm", "restore"]
    version: int = Field(ge=0)
    report_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def check_revision(self) -> Self:
        if (self.action == "restore") != bool(self.report_revision):
            raise ValueError("restore requires one report revision")
        return self
