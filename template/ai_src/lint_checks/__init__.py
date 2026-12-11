#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模块化质检上下文与路径辅助定义（领域无关插件接口）。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class LintContext:
    root: Path
    config: dict[str, Any] = field(default_factory=dict)
    args: argparse.Namespace = field(default_factory=argparse.Namespace)
    agents_path: Path | None = None
    skipped: list[dict[str, str]] = field(default_factory=list)

    def options(self, check_name: str | None = None) -> dict[str, Any]:
        opts = dict(self.config.get("options", {}))
        if check_name and isinstance(opts.get(check_name), dict):
            merged = dict(opts)
            merged.update(opts[check_name])
            return merged
        return opts

    def mark_skipped(self, check_name: str, reason: str) -> None:
        self.skipped.append({"check": check_name, "reason": reason})

    def targets(self, check_name: str) -> list[Path]:
        raw = self.config.get("targets", {}).get(check_name, [])
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return []
        resolved: list[Path] = []
        seen: set[Path] = set()
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                continue
            pat = item.strip()
            has_glob = any(ch in pat for ch in ("*", "?", "["))
            if has_glob and not Path(pat).is_absolute():
                matches = sorted(p for p in self.root.glob(pat) if p.is_file())
                if matches:
                    for m in matches:
                        if m not in seen:
                            seen.add(m)
                            resolved.append(m)
                    continue
            p = resolve_path(self.root, Path(pat))
            if p not in seen:
                seen.add(p)
                resolved.append(p)
        return resolved


def resolve_path(root: Path, path: Path) -> Path:
    return path if path.is_absolute() else (root / path)
