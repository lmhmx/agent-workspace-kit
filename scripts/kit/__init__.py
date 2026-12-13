#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向后兼容薄垫片包：重导出顶层核心包 `awkit`。"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

__all__ = [
    "common",
    "plugins",
    "migrations",
    "creator",
    "upgrade_support",
    "upgrader",
    "cli",
]
