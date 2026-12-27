# -*- coding: utf-8 -*-
"""引擎工坊 HTTP 请求体（StrictRequest；未知字段 422）。"""
from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from app.schemas import StrictRequest


class CreateProposalBody(StrictRequest):
    task_type: Literal["runtime_primitive", "mode_ui", "state_type"]
    title: str = Field(min_length=2, max_length=60)
    request: str = Field(min_length=4, max_length=1200)
    target_file: str | None = Field(default=None, max_length=160)
    runner_mode: Literal["agent", "demo"] = "agent"

    @field_validator("title", "request")
    @classmethod
    def _trim_text(cls, value: str, info) -> str:
        text = str(value or "").strip()
        minimum = 2 if info.field_name == "title" else 4
        if len(text) < minimum:
            raise ValueError(f"{info.field_name} 至少 {minimum} 个字符")
        return text

    @field_validator("target_file")
    @classmethod
    def _trim_target(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None


class RevisionBody(StrictRequest):
    revision: int = Field(ge=1)


class ApproveBody(RevisionBody):
    note: str = Field(default="", max_length=400)


class RejectBody(RevisionBody):
    reason: str = Field(min_length=2, max_length=500)


class AbandonBody(RevisionBody):
    pass


__all__ = ["CreateProposalBody", "RevisionBody", "ApproveBody", "RejectBody", "AbandonBody"]
