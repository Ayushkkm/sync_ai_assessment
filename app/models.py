"""Strict Pydantic request and response models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictInt, field_validator, model_validator


class EventIn(BaseModel):
    """Single document feed event payload."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    document_id: str
    revision: StrictInt
    operation: Literal["upsert", "withdraw"]
    supplier: str | None = None
    visibility: Literal["operations", "finance"] | None = None
    excerpt: str | None = None

    @field_validator("event_id", "document_id")
    @classmethod
    def _non_empty_id(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @field_validator("revision")
    @classmethod
    def _positive_revision(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("revision must be a positive integer")
        return value

    @model_validator(mode="after")
    def _validate_operation_fields(self) -> EventIn:
        if self.operation == "upsert":
            if not self.supplier or not self.supplier.strip():
                raise ValueError("supplier is required and must be non-empty on upsert")
            if self.visibility is None:
                raise ValueError("visibility is required on upsert")
            if self.excerpt is None:
                raise ValueError("excerpt is required on upsert")
        elif self.operation == "withdraw":
            forbidden = [
                field
                for field in ("supplier", "visibility", "excerpt")
                if field in self.model_fields_set
            ]
            if forbidden:
                raise ValueError(
                    f"fields {', '.join(forbidden)} must be omitted on withdraw"
                )
        return self


class EventOut(BaseModel):
    """Machine-readable response for POST /events."""

    status: Literal["applied", "stale", "retry", "duplicate_revision"]
    event_id: str
    document_id: str
    revision: int


class AnswerRequest(BaseModel):
    """Structured procurement question request."""

    model_config = ConfigDict(extra="forbid")

    supplier: str
    question: str

    @field_validator("supplier", "question")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must be a non-empty string")
        return value


class Citation(BaseModel):
    """Exact document evidence supporting an answer."""

    document_id: str
    revision: int
    supporting_line: str


class AnswerOut(BaseModel):
    """Structured procurement answer response."""

    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    net_days: int | None = None
    citations: list[Citation] = []
