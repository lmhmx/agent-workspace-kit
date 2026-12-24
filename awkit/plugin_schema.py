#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin Contract v1 契约校验、混合发现与冲突检测（纯标准库，Level 2 支撑层）。

核心职责与不变量：
- 严格白名单契约校验：`validate_plugin_dir()` 强制路径防穿越（`safe_rel_posix` / `resolve_within_dir`），
  顶层、`contributions`、`tools[]`、`requirements` 全部校验白名单键，防止拼写错误静默失效。
- 3 项环境无关扩展点：`tools`（脚本工具）、`requirements`（python / apt / commands）、`init_files`。
- 混合发现与单文件覆写：`discover_active_plugins()` 合并内置插件与 `.awkit/plugins/<id>/`
  本地插件（禁止抢注未启用内置 ID）；`resolve_plugin_file()` 优先命中本地单文件覆写。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .common import PLUGINS_DIR, parse_semver, read_project_config, validate_project_config

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")

_ALLOWED_TOP_KEYS: frozenset[str] = frozenset(
    {"schema_version", "id", "name", "version", "description", "when", "skill", "contributions"}
)
_ALLOWED_CONTRIBUTION_KEYS: frozenset[str] = frozenset({"tools", "requirements", "init_files"})
_ALLOWED_TOOL_KEYS: frozenset[str] = frozenset({"script", "summary", "name", "usage"})
_ALLOWED_REQUIREMENTS_KEYS: frozenset[str] = frozenset({"python", "apt", "commands"})


def safe_rel_posix(raw: Any, field_name: str) -> tuple[str | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, f"{field_name} 必须为非空相对路径字符串"
    s = raw.strip().replace("\\", "/")
    if "\x00" in s or s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        return None, f"{field_name} 禁止绝对路径或非法字符: {raw!r}"
    raw_parts = [p for p in s.split("/") if p]
    if not raw_parts or any(p == ".." for p in raw_parts):
        return None, f"{field_name} 禁止 '..' 路径穿越: {raw!r}"
    parts = [p for p in raw_parts if p != "."]
    if not parts:
        return None, f"{field_name} 不能为空路径: {raw!r}"
    return "/".join(parts), None


def resolve_within_dir(base_dir: Path, raw: Any, field_name: str) -> tuple[Path | None, str | None]:
    norm_rel, err = safe_rel_posix(raw, field_name)
    if err or not norm_rel:
        return None, err
    base_res = base_dir.resolve()
    target = (base_res / Path(*norm_rel.split("/"))).resolve()
    try:
        target.relative_to(base_res)
    except ValueError:
        return None, f"{field_name} 解析结果越界出插件目录: {raw!r}"
    if target == base_res:
        return None, f"{field_name} 不能指向插件根目录本身: {raw!r}"
    return target, None


def validate_plugin_dir(plugin_dir: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """按 Plugin Contract v1（零 Docker 严格白名单契约）校验插件目录与 plugin.json。"""
    errs: list[str] = []
    if not plugin_dir.is_dir():
        return None, [f"插件目录不存在: {plugin_dir}"]
    manifest_path = plugin_dir / "plugin.json"
    if not manifest_path.is_file():
        return None, ["缺少 plugin.json"]
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"plugin.json 解析失败: {exc}"]
    if not isinstance(data, dict):
        return None, ["plugin.json 根节点必须为 JSON 对象"]

    unknown_top = sorted(k for k in data.keys() if k not in _ALLOWED_TOP_KEYS)
    if unknown_top:
        errs.append(f"plugin.json 顶层包含未知字段: {unknown_top}")

    sv = data.get("schema_version")
    if type(sv) is not int or sv != 1:
        errs.append(f"schema_version 必须为整数 1（当前: {sv!r}）")

    pid = data.get("id")
    if not isinstance(pid, str) or not PLUGIN_ID_RE.match(pid):
        errs.append(f"id 非法（须匹配 {PLUGIN_ID_RE.pattern}）: {pid!r}")
    elif pid != plugin_dir.name:
        errs.append(f"id ({pid!r}) 必须与目录名 ({plugin_dir.name!r}) 一致")

    for req_str in ("name", "version", "description"):
        val = data.get(req_str)
        if not isinstance(val, str) or not val.strip():
            errs.append(f"缺少非空字符串字段 {req_str}")

    if isinstance(data.get("version"), str) and data["version"].strip():
        if parse_semver(data["version"]) is None:
            errs.append(f"version 须采用 X.Y.Z 语义化版本格式: {data['version']!r}")

    if "when" in data and data["when"] is not None:
        if not isinstance(data["when"], str) or not data["when"].strip():
            errs.append("when 必须为非空字符串")

    raw_skill = data.get("skill")
    skill_rel = "SKILL.md" if raw_skill is None else raw_skill
    skill_target, skill_err = resolve_within_dir(plugin_dir, skill_rel, "skill")
    if skill_err:
        errs.append(skill_err)
    elif skill_target is None or not skill_target.is_file():
        errs.append(f"skill 文件不存在: {skill_rel!r}")

    contributions = data.get("contributions")
    if contributions is not None:
        if not isinstance(contributions, dict):
            errs.append("contributions 必须为 JSON 对象")
        else:
            _validate_contributions(plugin_dir, contributions, errs)

    return data, errs


def _validate_tools_contribution(plugin_dir: Path, tools: Any, errs: list[str]) -> None:
    if not isinstance(tools, list):
        errs.append("contributions.tools 必须为数组")
        return
    seen_names: dict[str, str] = {}
    for idx, item in enumerate(tools):
        if not isinstance(item, dict):
            errs.append(f"contributions.tools[{idx}] 必须为 JSON 对象")
            continue
        unknown_tool = sorted(k for k in item.keys() if k not in _ALLOWED_TOOL_KEYS)
        if unknown_tool:
            errs.append(f"contributions.tools[{idx}] 包含未知字段: {unknown_tool}")
        summary = item.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            errs.append(f"contributions.tools[{idx}].summary 必须为非空字符串")
        if "usage" in item and item["usage"] is not None:
            if not isinstance(item["usage"], str) or not item["usage"].strip():
                errs.append(f"contributions.tools[{idx}].usage 必须为非空字符串")
        if "name" in item and item["name"] is not None:
            tname = item["name"]
            if not isinstance(tname, str) or not TOOL_NAME_RE.match(tname.strip()):
                errs.append(f"contributions.tools[{idx}].name 非法: {tname!r}")

        starget, serr = resolve_within_dir(
            plugin_dir, item.get("script"), f"contributions.tools[{idx}].script"
        )
        if serr:
            errs.append(serr)
        elif starget is None or not starget.is_file():
            errs.append(f"contributions.tools[{idx}].script 文件不存在: {item.get('script')!r}")
        else:
            eff_name = (
                str(item["name"]).strip()
                if isinstance(item.get("name"), str) and item["name"].strip()
                else starget.stem
            )
            if eff_name in seen_names:
                errs.append(
                    f"contributions.tools 存在重复的工具名 {eff_name!r}: {seen_names[eff_name]!r} vs {item.get('script')!r}"
                )
            else:
                seen_names[eff_name] = str(item.get("script"))


def _validate_requirements_contribution(plugin_dir: Path, req_cfg: Any, errs: list[str]) -> None:
    if not isinstance(req_cfg, dict):
        errs.append("contributions.requirements 必须为 JSON 对象")
        return
    unknown_req = sorted(k for k in req_cfg.keys() if k not in _ALLOWED_REQUIREMENTS_KEYS)
    if unknown_req:
        errs.append(f"contributions.requirements 包含未知字段: {unknown_req}")
    for fkey in ("python", "apt"):
        if fkey not in req_cfg or req_cfg[fkey] is None:
            continue
        ftarget, ferr = resolve_within_dir(plugin_dir, req_cfg[fkey], f"contributions.requirements.{fkey}")
        if ferr:
            errs.append(ferr)
        elif ftarget is None or not ftarget.is_file():
            errs.append(f"contributions.requirements.{fkey} 文件不存在: {req_cfg[fkey]!r}")
    if "commands" in req_cfg and req_cfg["commands"] is not None:
        cmds = req_cfg["commands"]
        if not isinstance(cmds, list):
            errs.append("contributions.requirements.commands 必须为字符串数组")
        else:
            for idx, cmd in enumerate(cmds):
                if (
                    not isinstance(cmd, str)
                    or not cmd.strip()
                    or any(ch.isspace() or ord(ch) < 32 for ch in cmd)
                ):
                    errs.append(f"contributions.requirements.commands[{idx}] 必须为无空白的有效命令名: {cmd!r}")


def _validate_init_files_contribution(plugin_dir: Path, init_files: Any, errs: list[str]) -> None:
    if not isinstance(init_files, dict):
        errs.append("contributions.init_files 必须为 JSON 对象")
        return
    for src_rel, dst_rel in init_files.items():
        starget, serr = resolve_within_dir(plugin_dir, src_rel, f"contributions.init_files[{src_rel!r}]")
        if serr:
            errs.append(serr)
        elif starget is None or not starget.is_file():
            errs.append(f"contributions.init_files 源文件不存在: {src_rel!r}")
        norm_dst, derr = safe_rel_posix(dst_rel, f"contributions.init_files target ({src_rel!r})")
        if derr:
            errs.append(derr)
        elif norm_dst and (norm_dst == ".git" or norm_dst.startswith(".git/")):
            errs.append(f"contributions.init_files 禁止写入受保护路径: {dst_rel!r}")


def _validate_contributions(plugin_dir: Path, contributions: dict[str, Any], errs: list[str]) -> None:
    if "checks" in contributions and contributions["checks"] is not None:
        errs.append("contributions.checks 已移除，请将检查功能作为工具脚本声明在 contributions.tools 中")
    if "docker" in contributions and contributions["docker"] is not None:
        errs.append("contributions.docker 已移除，请将依赖声明在 contributions.requirements（python / apt / commands）中")
    unknown_keys = sorted(
        k for k in contributions.keys() if k not in _ALLOWED_CONTRIBUTION_KEYS and k not in ("checks", "docker")
    )
    if unknown_keys:
        errs.append(f"contributions 包含未知扩展点: {unknown_keys}（仅支持: tools, requirements, init_files）")
    if contributions.get("tools") is not None:
        _validate_tools_contribution(plugin_dir, contributions["tools"], errs)
    if contributions.get("requirements") is not None:
        _validate_requirements_contribution(plugin_dir, contributions["requirements"], errs)
    if contributions.get("init_files") is not None:
        _validate_init_files_contribution(plugin_dir, contributions["init_files"], errs)


def resolve_plugin_file(root: Path, plugin_id: str, plugin_dir: Path, rel_path: str) -> Path | None:
    """解析插件内文件：优先查找项目 .awkit/plugins/<id>/<rel_path> 单文件覆写，缺失回退插件源目录。"""
    norm_rel, err = safe_rel_posix(rel_path, "plugin_file")
    if err or not norm_rel:
        return None
    override_dir = root / ".awkit" / "plugins" / plugin_id
    if override_dir.is_dir():
        ov_target, ov_err = resolve_within_dir(override_dir, norm_rel, "override_file")
        if not ov_err and ov_target is not None and ov_target.is_file():
            return ov_target
    base_target, base_err = resolve_within_dir(plugin_dir, norm_rel, "plugin_file")
    if not base_err and base_target is not None and base_target.is_file():
        return base_target
    return None


def discover_active_plugins(
    root: Path,
    builtin_plugins_dir: Path | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, tuple[Path, dict[str, Any], str]], dict[str, list[str]]]:
    """混合模式插件发现：读取 .awkit/config.json plugins（内置）+ 扫描 .awkit/plugins/*（自定义 Drop-in）。"""
    valid: dict[str, tuple[Path, dict[str, Any], str]] = {}
    errors: dict[str, list[str]] = {}

    b_dir = builtin_plugins_dir or PLUGINS_DIR
    all_builtin_ids: set[str] = set()
    if b_dir.is_dir():
        for b_entry in b_dir.iterdir():
            if b_entry.is_dir() and not b_entry.name.startswith(".") and (b_entry / "plugin.json").is_file():
                all_builtin_ids.add(b_entry.name)

    enabled_ids: list[str] = []
    cfg_obj: dict[str, Any] = {}
    if config is not None:
        cfg_obj = config
    else:
        try:
            cfg_obj = read_project_config(root, strict=True)
        except ValueError as exc:
            errors["_config"] = [str(exc)]
            cfg_obj = {}

    if cfg_obj and "_config" not in errors:
        cfg_errs, _ = validate_project_config(cfg_obj)
        if cfg_errs:
            errors["_config"] = cfg_errs
        else:
            raw_enabled = cfg_obj.get("plugins")
            if isinstance(raw_enabled, list):
                enabled_ids = [str(x).strip() for x in raw_enabled if isinstance(x, str) and str(x).strip()]

    for pid in sorted(dict.fromkeys(enabled_ids)):
        pdir = b_dir / pid
        if not pdir.is_dir():
            errors[pid] = [f"未知内置插件: {pid!r}"]
            continue
        data, errs = validate_plugin_dir(pdir)
        if errs or data is None:
            errors[pid] = errs or ["未知内置插件校验错误"]
        else:
            valid[data["id"]] = (pdir, data, "builtin")

    local_plugins_dir = root / ".awkit" / "plugins"
    if local_plugins_dir.is_dir():
        for entry in sorted(local_plugins_dir.iterdir(), key=lambda p: p.name):
            if entry.name.startswith(".") or entry.name == "__pycache__" or entry.name.endswith(".new"):
                continue
            if not entry.is_dir():
                continue
            pj = entry / "plugin.json"
            if not pj.is_file():
                if entry.name in valid or entry.name in all_builtin_ids:
                    continue
                errors[entry.name] = ["缺少 plugin.json（若为内置插件单文件覆写，请确认目录名与内置插件 ID 一致）"]
                continue
            data, errs = validate_plugin_dir(entry)
            if errs or data is None:
                errors[entry.name] = errs or ["未知插件校验错误"]
            elif data["id"] in all_builtin_ids:
                errors[entry.name] = [
                    f"自定义插件 id 与内置插件重名: {data['id']}（内置插件单文件定制请直接写入 .awkit/plugins/<id>/<file>（可用 awkit plugin show <id> <file> 查看原文），勿创建 plugin.json）"
                ]
            elif data["id"] != entry.name:
                errors[entry.name] = [
                    f"自定义插件目录名 ({entry.name!r}) 必须与 plugin.json 中的 id ({data['id']!r}) 一致"
                ]
            elif data["id"] in valid:
                errors[entry.name] = [f"自定义插件 id 重复: {data['id']}"]
            else:
                valid[data["id"]] = (entry, data, "local")
    return valid, errors


def check_plugin_conflicts(
    plugins: list[tuple[str, Path, dict[str, Any]]],
    *,
    root: Path | None = None,
) -> list[str]:
    """检测多插件间的 id 与 init_files 目标路径冲突。"""
    errs: list[str] = []
    seen_ids: set[str] = set()
    seen_init_files: dict[str, str] = {}

    for pid, _pdir, pdata in plugins:
        if pid in seen_ids:
            errs.append(f"插件 id 重复: {pid}")
        else:
            seen_ids.add(pid)

        contrib = pdata.get("contributions") or {}
        for dst_rel in (contrib.get("init_files") or {}).values():
            if isinstance(dst_rel, str) and dst_rel.strip():
                norm_dst, derr = safe_rel_posix(dst_rel, "init_files")
                if not derr and norm_dst:
                    if norm_dst in seen_init_files:
                        errs.append(f"插件初始文件目标路径冲突 ({norm_dst}): {seen_init_files[norm_dst]} vs {pid}")
                    else:
                        seen_init_files[norm_dst] = pid

    return errs
