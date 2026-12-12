# -*- coding: utf-8 -*-
"""Narrative Lens / Pattern 的文件型注册表。

先用文件而不是数据库：Lens 是低频、需要人工审阅的配置，JSON 足够；
后续要进 DB 时，只需替换本模块的 load/save，调用方不变。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from app.eval.schemas import NarrativeLens, NarrativePattern

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "narrative_lenses.json"


class LensRegistry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._lenses: list[NarrativeLens] = []
        self._patterns: list[NarrativePattern] = []
        self._loaded = False

    # ---------- 读写 ----------
    def load(self) -> "LensRegistry":
        if self._loaded:
            return self
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            self._lenses = [
                NarrativeLens.from_dict(item)
                for item in (data.get("lenses") or [])
                if isinstance(item, dict)
            ]
            self._patterns = [
                NarrativePattern.from_dict(item)
                for item in (data.get("patterns") or [])
                if isinstance(item, dict)
            ]
        self._loaded = True
        return self

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "lenses": [item.to_dict() for item in self._lenses],
            "patterns": [item.to_dict() for item in self._patterns],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    # ---------- 查询 ----------
    @property
    def lenses(self) -> list[NarrativeLens]:
        self.load()
        return list(self._lenses)

    @property
    def patterns(self) -> list[NarrativePattern]:
        self.load()
        return list(self._patterns)

    def active_lenses(self) -> list[NarrativeLens]:
        return [item for item in self.lenses if item.status == "active"]

    def candidate_lenses(self) -> list[NarrativeLens]:
        return [item for item in self.lenses if item.status == "candidate"]

    def find_lens(self, name: str) -> NarrativeLens | None:
        name = str(name or "").strip()
        for item in self.lenses:
            if item.name == name or item.id == name:
                return item
        return None

    def find_pattern(self, name: str) -> NarrativePattern | None:
        name = str(name or "").strip()
        for item in self.patterns:
            if item.name == name or item.id == name:
                return item
        return None

    # ---------- 写入 ----------
    def upsert_lens(self, lens: NarrativeLens) -> NarrativeLens:
        self.load()
        existing = self.find_lens(lens.name)
        if existing:
            lens.id = existing.id
            lens.created_at = existing.created_at
            index = self._lenses.index(existing)
            self._lenses[index] = lens
        else:
            self._lenses.append(lens)
        return lens

    def upsert_pattern(self, pattern: NarrativePattern) -> NarrativePattern:
        self.load()
        existing = self.find_pattern(pattern.name)
        if existing:
            pattern.id = existing.id
            pattern.created_at = existing.created_at
            index = self._patterns.index(existing)
            self._patterns[index] = pattern
        else:
            self._patterns.append(pattern)
        return pattern

    def retire_lens(self, name: str) -> bool:
        self.load()
        target = self.find_lens(name)
        if target is None:
            return False
        target.status = "retired"
        return True

    def promote_lens(self, name: str) -> bool:
        self.load()
        target = self.find_lens(name)
        if target is None:
            return False
        target.status = "active"
        return True
