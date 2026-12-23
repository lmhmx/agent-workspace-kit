#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模块化质检上下文与路径辅助（纯标准库，仅暴露公开质检契约）。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["LintContext", "resolve_path"]


@dataclass
class LintContext:
    root: Path
    config: dict[str, Any] = field(default_factory=dict)
    args: argparse.Namespace = field(default_factory=argparse.Namespace)
    agents_path: Path | None = None
    skipped: list[dict[str, str]] = field(default_factory=list)
    check_plugins: dict[str, str] = field(default_factory=dict)
    plugin_default_options: dict[str, dict[str, Any]] = field(default_factory=dict)

    def options(self, check_name: str | None = None) -> dict[str, Any]:
        """合并检查选项：插件 default_options < config.options < config.options[check_name]。"""
        opts: dict[str, Any] = {}
        pid = self.check_plugins.get(check_name) if check_name else None
        if pid and isinstance(self.plugin_default_options.get(pid), dict):
            opts.update(self.plugin_default_options[pid])
        raw_options = self.config.get("options")
        if isinstance(raw_options, dict):
            for k, v in raw_options.items():
                if not isinstance(v, dict):
                    opts[k] = v
                elif k not in self.check_plugins and k != "governance":
                    opts[k] = v
            if check_name and isinstance(raw_options.get(check_name), dict):
                opts.update(raw_options[check_name])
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
