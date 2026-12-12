#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模块化质检上下文、路径辅助与 v0.6.0 自包含插件运行时重导出（纯标准库）。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lint_checks._plugin_runtime import (  # noqa: F401
    BOX_BASE_IMAGE_BEGIN,
    BOX_BASE_IMAGE_END,
    BOX_BASE_IMAGE_RE,
    BOX_VOLUMES_BEGIN,
    BOX_VOLUMES_END,
    BOX_VOLUMES_RE,
    COMPOSE_REL,
    DOCKER_ENV_AUTO_MARKER,
    DOCKER_ENV_REL,
    DOCKER_ENV_TEMPLATE,
    GITIGNORE_PLUGINS_BEGIN,
    GITIGNORE_PLUGINS_END,
    GITIGNORE_PLUGINS_RE,
    HOOK_EVENTS,
    LOG_TAG_RE,
    PLUGIN_ID_RE,
    PLUGIN_SKILL_MARKER,
    PLUGIN_SKILL_MARKER_PREFIX,
    PLUGINS_INCLUDE_BEGIN,
    PLUGINS_INCLUDE_END,
    PLUGINS_INCLUDE_RE,
    RESERVED_COMPOSE_SERVICES,
    apply_compose_plugin_blocks,
    apply_compose_plugins_include,
    apply_gitignore_plugins_block,
    check_compose_plugin_markers,
    check_plugin_conflicts,
    check_plugins_sync_status,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    discover_installed_plugins,
    expected_box_base_image,
    expected_box_volumes,
    expected_plugin_compose_includes,
    extract_compose_service_names,
    normalize_compose_for_hash,
    parse_default_base_image_from_compose,
    parse_env_text,
    parse_kit_version_from_agents,
    parse_semver,
    read_docker_env,
    render_compose_plugins_include,
    render_docker_env_text,
    render_gitignore_plugins_block,
    render_plugin_skill_stub,
    resolve_within_dir,
    safe_rel_posix,
    sha256_dir,
    sha256_file,
    sha256_norm,
    static_check_name,
    sync_plugins,
    validate_plugin_dir,
    write_docker_env,
)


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
        opts: dict[str, Any] = {}
        pid = self.check_plugins.get(check_name) if check_name else None
        if pid and isinstance(self.plugin_default_options.get(pid), dict):
            opts.update(self.plugin_default_options[pid])
        opts.update(self.config.get("options", {}))
        if check_name:
            plugins_cfg = self.config.get("plugins", {})
            if pid and isinstance(plugins_cfg, dict) and isinstance(plugins_cfg.get(pid), dict):
                opts.update(plugins_cfg[pid])
            if isinstance(opts.get(check_name), dict):
                opts.update(opts[check_name])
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
