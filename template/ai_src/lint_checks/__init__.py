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

    def options(self, check_name: str | None = None) -> dict[str, Any]:
        opts = dict(self.config.get("options", {}))
        if check_name and isinstance(opts.get(check_name), dict):
            merged = dict(opts)
            merged.update(opts[check_name])
            return merged
        return opts


def resolve_path(root: Path, path: Path) -> Path:
    return path if path.is_absolute() else (root / path)
