# -*- coding: utf-8 -*-
"""模式工坊 / 模式包局 HTTP 请求体（StrictRequest → 拼错字段直接 422）。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator

from app.mode_packs.schema import PACK_ID_PATTERN
from app.schemas import StrictRequest

_REQUEST_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"


class GenerateBody(StrictRequest):
    prompt: str = Field(min_length=2, max_length=1600)
    pack_id: str | None = Field(default=None, pattern=PACK_ID_PATTERN, max_length=48)
    base_revision: int | None = Field(default=None, ge=1)
    simulate_runs: int = Field(default=12, ge=4, le=40)
    max_attempts: int = Field(default=3, ge=1, le=4)

    @field_validator("prompt")
    @classmethod
    def _trim_prompt(cls, value: str) -> str:
        text = str(value).strip()
        if len(text) < 2:
            raise ValueError("prompt 至少 2 个字符")
        return text


class ValidateBody(StrictRequest):
    simulate_runs: int = Field(default=6, ge=4, le=20)


class SimulateBody(StrictRequest):
    runs: int = Field(default=24, ge=1, le=80)
    strategy: Literal["mixed", "random", "ambitious"] = "mixed"


class EnableBody(StrictRequest):
    revision: int | None = Field(default=None, ge=1)
    simulate_runs: int = Field(default=24, ge=4, le=60)


class DisableBody(StrictRequest):
    pass


class ImportBody(StrictRequest):
    """导入模式包：payload 为导出信封（mode-pack-export.v1）或裸 ModePack JSON。"""

    payload: dict[str, Any]
    simulate_runs: int = Field(default=12, ge=4, le=40)


class CreateSessionBody(StrictRequest):
    pack_id: str = Field(pattern=PACK_ID_PATTERN, max_length=48)
    request_id: str = Field(pattern=_REQUEST_PATTERN)
    title: str | None = Field(default=None, max_length=80)


class ActionBody(StrictRequest):
    action_id: str = Field(min_length=1, max_length=40)
    request_id: str = Field(pattern=_REQUEST_PATTERN)


__all__ = [
    "GenerateBody", "ValidateBody", "SimulateBody", "EnableBody", "DisableBody",
    "ImportBody", "CreateSessionBody", "ActionBody",
]
