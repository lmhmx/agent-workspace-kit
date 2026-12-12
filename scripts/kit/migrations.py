#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""声明式模板版本迁移表框架（v0.6.0 预发布洁净基线，供后续版本增量扩展）。"""
from __future__ import annotations

from typing import Callable

# 声明式有序版本迁移表：(目标语义版本, 迁移 ID, 规划函数, 执行函数)
MIGRATIONS: list[tuple[tuple[int, int, int], str, Callable[..., dict], Callable[..., str]]] = []


def all_migration_ids() -> list[str]:
    """返回声明式迁移表中的全部迁移 ID（用于新派生项目的 applied_migrations）。"""
    return [mig_id for _, mig_id, _, _ in MIGRATIONS]
