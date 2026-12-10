"""Typed contract between coding/review actions and the workflow runner."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ArtifactDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    data: dict[str, Any] = Field(default_factory=dict)
    uri: str | None = None
    parent_ids: list[str] | None = None


class ActionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[ArtifactDraft] = Field(default_factory=list)
