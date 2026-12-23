"""Project request and response schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import ProjectStatus

_KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _clean_text(value: str) -> str:
    return " ".join(value.split())


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    key: str | None = Field(default=None, max_length=60)
    description: str = Field(default="", max_length=4000)
    repository_url: str | None = Field(default=None, max_length=500)
    local_path: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=25)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = _clean_text(value)
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned

    @field_validator("key")
    @classmethod
    def _validate_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip().lower()
        if not _KEY_PATTERN.match(candidate):
            raise ValueError("key must be lowercase alphanumeric words separated by hyphens")
        return candidate

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return value.strip()

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for tag in value:
            cleaned = tag.strip().lower()
            if not cleaned:
                raise ValueError("tags must not be blank")
            if len(cleaned) > 40:
                raise ValueError("each tag must be 40 characters or fewer")
            if cleaned not in seen:
                seen.append(cleaned)
        return seen


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    repository_url: str | None = Field(default=None, max_length=500)
    local_path: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = Field(default=None, max_length=25)
    metadata: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return ProjectCreate._validate_tags(value)


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    key: str
    name: str
    description: str
    status: ProjectStatus
    repository_url: str | None
    local_path: str | None
    tags: list[str]
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class ProjectDetail(ProjectRead):
    task_counts: dict[str, int]
    open_task_count: int
