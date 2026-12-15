#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VS Code Dev Containers 缺失本机覆写文件静态检查器（纯标准库，只读零子进程）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from lint_checks import LintContext

NAME = "devcontainer"
DESCRIPTION = "检查 .devcontainer/devcontainer.json 引用的本机 Docker 覆写文件是否已初始化"

_LOCAL_OVERRIDE_NAMES = frozenset(
    {
        "compose.override.yml",
        "compose.local.yml",
        "docker-compose.override.yml",
    }
)


def _extract_compose_files(devc_path: Path) -> list[str]:
    try:
        raw = devc_path.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # 兼容带注释的 JSONC：仅轻量提取明显引用的本机覆写文件名
        found = re.findall(r'"([^"]*(?:compose\.override\.yml|compose\.local\.yml|docker-compose\.override\.yml))"', raw)
        return list(dict.fromkeys(found))
    if not isinstance(data, dict):
        return []
    dcf = data.get("dockerComposeFile")
    if isinstance(dcf, str) and dcf.strip():
        return [dcf.strip()]
    if isinstance(dcf, list):
        return [str(item).strip() for item in dcf if isinstance(item, str) and item.strip()]
    return []


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    devc_path = ctx.root / ".devcontainer" / "devcontainer.json"
    if not devc_path.is_file():
        return [], []

    warnings: list[str] = []
    compose_files = _extract_compose_files(devc_path)
    for rel in compose_files:
        norm_rel = rel.replace("\\", "/")
        resolved = (devc_path.parent / Path(*norm_rel.split("/"))).resolve()
        if resolved.is_file():
            continue
        if resolved.name in _LOCAL_OVERRIDE_NAMES:
            try:
                disp = resolved.relative_to(ctx.root.resolve()).as_posix()
            except ValueError:
                disp = norm_rel
            warnings.append(
                f".devcontainer/devcontainer.json 引用了缺失的本机覆写文件 {disp}"
                "（直接点击 Reopen in Container 将报错）；请先在宿主机运行："
                "python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py"
            )
    return [], warnings
