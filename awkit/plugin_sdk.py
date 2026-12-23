#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""插件脚本共享极薄 SDK（纯标准库，Level 2 支撑层，仅依赖 awkit.common）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import common

_ROOT_MARKERS = (".awkit", ".docker", "docs")


def configure_stdio() -> None:
    """强制标准输出/错误流使用 UTF-8，避免 Windows 控制台输出 Unicode 崩溃。"""
    common.configure_stdio()


def _is_project_root(cand: Path) -> bool:
    return (cand / "AGENTS.md").is_file() and any((cand / m).is_dir() for m in _ROOT_MARKERS)


def get_project_root(
    explicit: Path | str | None = None,
    *,
    script_file: str | Path | None = None,
    hint_path: Path | None = None,
) -> Path:
    """解析项目根目录：explicit > hint_path > AWKIT_PROJECT_ROOT > script_file > CWD 向上寻根。"""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()

    fallback_agents: Path | None = None
    if hint_path is not None:
        resolved_hint = Path(hint_path).expanduser().resolve()
        cur = resolved_hint if resolved_hint.is_dir() else resolved_hint.parent
        for cand in (cur, *cur.parents):
            if _is_project_root(cand):
                return cand
            if (cand / "AGENTS.md").is_file() and fallback_agents is None:
                fallback_agents = cand

    env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
    if env_root and Path(env_root).is_dir():
        return Path(env_root).resolve()

    if script_file is not None:
        sp = Path(script_file).resolve()
        if (
            len(sp.parents) >= 5
            and sp.parent.name == "scripts"
            and sp.parents[2].name == "plugins"
            and sp.parents[3].name == ".awkit"
        ):
            cand = sp.parents[4]
            if (cand / common.AWKIT_DIR_REL).is_dir() or (cand / "AGENTS.md").is_file():
                return cand

    cwd = Path.cwd().resolve()
    for cand in (cwd, *cwd.parents):
        if (cand / common.AWKIT_DIR_REL).is_dir() or (cand / ".git").exists() or _is_project_root(cand):
            return cand
        if (cand / "AGENTS.md").is_file() and fallback_agents is None:
            fallback_agents = cand

    if fallback_agents is not None:
        return fallback_agents
    return cwd


def load_plugin_config(env_var: str = "AWKIT_PLUGIN_CONFIG_JSON") -> dict[str, Any]:
    """读取 awkit run 注入的项目级插件默认配置（plugins.<id>）。"""
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def read_docker_env(root: Path) -> dict[str, str]:
    """读取项目 .docker/.env 中的键值对。"""
    return common.read_docker_env(root)


def resolve_option(
    cli_value: Any,
    config: dict[str, Any],
    *keys: str,
    default: Any = None,
) -> Any:
    """按 CLI 显式参数 > plugins.<id> 配置 > 默认值 的优先级解析参数。"""
    if cli_value is not None:
        return cli_value
    for key in keys:
        if key in config and config[key] is not None:
            return config[key]
    return default
