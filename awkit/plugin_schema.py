#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin Contract v1 契约校验、混合发现与冲突检测（纯标准库，Level 2 支撑层）。

核心职责与不变量：
- 契约校验：`validate_plugin_dir()` 强制路径防穿越（`safe_rel_posix` / `resolve_within_dir`），
  按 4 类扩展点分治校验（`checks`/`tools`/`docker`/`init_files`）。
- 混合发现与单文件覆写：`discover_active_plugins()` 合并内置插件与 `.awkit/plugins/<id>/`
  本地插件（禁止抢注未启用内置 ID）；`resolve_plugin_file()` 优先命中本地单文件覆写。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .common import PLUGINS_DIR, parse_kit_version, parse_semver, read_project_config, validate_project_config

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
DOCKER_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,127}$")


def sha256_dir(plugin_dir: Path) -> str:
    """确定性目录摘要：按相对 POSIX 路径排序，排除 __pycache__/pyc/pyo，文本统一 LF。"""
    h = hashlib.sha256()
    root = plugin_dir.resolve()
    files: list[tuple[str, Path]] = []
    if root.is_dir():
        for fp in root.rglob("*"):
            if not fp.is_file():
                continue
            rel_parts = fp.relative_to(root).parts
            if "__pycache__" in rel_parts or fp.suffix.lower() in (".pyc", ".pyo"):
                continue
            files.append((fp.relative_to(root).as_posix(), fp))
    for rel, fp in sorted(files, key=lambda item: item[0]):
        h.update(f"{rel}\n".encode("utf-8"))
        raw = fp.read_bytes()
        try:
            content = raw.decode("utf-8").replace("\r\n", "\n").encode("utf-8")
        except UnicodeDecodeError:
            content = raw
        h.update(content)
        h.update(b"\0")
    return h.hexdigest()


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


def static_check_name(fp: Path) -> str:
    fallback = fp.stem.removeprefix("check_")
    try:
        tree = ast.parse(fp.read_text(encoding="utf-8-sig"), filename=str(fp))
    except (OSError, SyntaxError):
        return fallback
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "NAME":
                    if (
                        isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)
                        and node.value.value.strip()
                    ):
                        return node.value.value.strip()
    return fallback


def validate_plugin_dir(
    plugin_dir: Path,
    kit_version: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """按 Plugin Contract v1 校验插件目录与 plugin.json。"""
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

    req_kit = data.get("requires_kit")
    if not isinstance(req_kit, str) or not req_kit.strip():
        errs.append("缺少非空字符串字段 requires_kit")
    else:
        m_req = re.match(r"^(>=|>|==)\s*(.+)$", req_kit.strip())
        if not m_req:
            errs.append(f"requires_kit 格式非法: {req_kit!r}")
        else:
            op, ver_str = m_req.group(1), m_req.group(2).strip()
            req_ver = parse_semver(ver_str)
            if req_ver is None:
                errs.append(f"requires_kit 版本号非法: {req_kit!r}")
            elif kit_version:
                cur_ver = parse_semver(kit_version)
                if cur_ver is not None and (
                    (op == ">=" and cur_ver < req_ver)
                    or (op == ">" and cur_ver <= req_ver)
                    or (op == "==" and cur_ver != req_ver)
                ):
                    errs.append(f"要求模板版本 {req_kit}，当前基线为 v{kit_version}")

    activation = data.get("activation")
    if not isinstance(activation, dict):
        errs.append("缺少 activation 对象（须包含 when 与 skill）")
    else:
        when = activation.get("when")
        if not isinstance(when, str) or not when.strip():
            errs.append("activation.when 必须为非空字符串")
        skill_target, skill_err = resolve_within_dir(plugin_dir, activation.get("skill"), "activation.skill")
        if skill_err:
            errs.append(skill_err)
        elif skill_target is None or not skill_target.is_file():
            errs.append(f"activation.skill 文件不存在: {activation.get('skill')!r}")

    contributions = data.get("contributions")
    if contributions is not None:
        if not isinstance(contributions, dict):
            errs.append("contributions 必须为 JSON 对象")
        else:
            _validate_contributions(plugin_dir, contributions, errs)

    return data, errs


def _validate_checks_contribution(plugin_dir: Path, checks: Any, errs: list[str]) -> None:
    if not isinstance(checks, dict):
        errs.append("contributions.checks 必须为 JSON 对象")
        return
    has_check_lists = bool(checks.get("enable") or checks.get("on_demand"))
    if "dir" in checks and checks["dir"] is not None:
        cdir, cerr = resolve_within_dir(plugin_dir, checks["dir"], "contributions.checks.dir")
        if cerr:
            errs.append(cerr)
        elif cdir is None or not cdir.is_dir():
            errs.append(f"contributions.checks.dir 目录不存在: {checks['dir']!r}")
    elif has_check_lists:
        errs.append("contributions.checks 声明了 enable/on_demand 但缺少 dir")

    en_list: list[str] = []
    od_list: list[str] = []
    for key, target_list in (("enable", en_list), ("on_demand", od_list)):
        if key not in checks or checks[key] is None:
            continue
        raw_items = checks[key]
        if not isinstance(raw_items, list) or not all(isinstance(x, str) and x.strip() for x in raw_items):
            errs.append(f"contributions.checks.{key} 必须为非空字符串列表")
            continue
        cleaned = [x.strip() for x in raw_items]
        target_list.extend(cleaned)
        if "governance" in cleaned:
            errs.append(f"contributions.checks.{key} 禁止声明系统保留模块名 'governance'")

    overlap = sorted(set(en_list) & set(od_list))
    if overlap:
        errs.append(f"contributions.checks.enable 与 on_demand 存在重复检查名: {overlap}")
    if "default_options" in checks and checks["default_options"] is not None:
        if not isinstance(checks["default_options"], dict):
            errs.append("contributions.checks.default_options 必须为 JSON 对象")


def _validate_tools_contribution(plugin_dir: Path, tools: Any, errs: list[str]) -> None:
    if not isinstance(tools, list):
        errs.append("contributions.tools 必须为数组")
        return
    seen_stems: dict[str, str] = {}
    for idx, item in enumerate(tools):
        if not isinstance(item, dict):
            errs.append(f"contributions.tools[{idx}] 必须为 JSON 对象")
            continue
        for k in ("scenario", "summary", "usage"):
            if not isinstance(item.get(k), str) or not item[k].strip():
                errs.append(f"contributions.tools[{idx}].{k} 必须为非空字符串")
        starget, serr = resolve_within_dir(
            plugin_dir, item.get("script"), f"contributions.tools[{idx}].script"
        )
        if serr:
            errs.append(serr)
        elif starget is None or not starget.is_file():
            errs.append(f"contributions.tools[{idx}].script 文件不存在: {item.get('script')!r}")
        else:
            stem = starget.stem
            if stem in seen_stems:
                errs.append(
                    f"contributions.tools 存在重复的工具名 {stem!r}: {seen_stems[stem]!r} vs {item.get('script')!r}"
                )
            else:
                seen_stems[stem] = str(item.get("script"))


def _validate_docker_contribution(plugin_dir: Path, docker_cfg: Any, errs: list[str]) -> None:
    if not isinstance(docker_cfg, dict):
        errs.append("contributions.docker 必须为 JSON 对象")
        return
    strict_files = (
        ("requirements_file", "requirements.txt"),
        ("apt_packages_file", "apt-packages.txt"),
    )
    for fkey, expected_rel in strict_files:
        if fkey not in docker_cfg or docker_cfg[fkey] is None:
            continue
        norm_rel, rerr = safe_rel_posix(docker_cfg[fkey], f"contributions.docker.{fkey}")
        if rerr:
            errs.append(rerr)
        elif norm_rel != expected_rel:
            errs.append(
                f"contributions.docker.{fkey} 必须固定为 {expected_rel!r}"
                f"（与 .docker/Dockerfile.dockerignore 及 .docker/Dockerfile 保持一致，当前: {docker_cfg[fkey]!r}）"
            )
        else:
            ftarget, ferr = resolve_within_dir(plugin_dir, norm_rel, f"contributions.docker.{fkey}")
            if ferr:
                errs.append(ferr)
            elif ftarget is None or not ftarget.is_file():
                errs.append(f"contributions.docker.{fkey} 文件不存在: {docker_cfg[fkey]!r}")

    if "base_image" in docker_cfg and docker_cfg["base_image"] is not None:
        bimg = docker_cfg["base_image"]
        if not isinstance(bimg, str) or not DOCKER_IMAGE_RE.match(bimg.strip()):
            errs.append(f"contributions.docker.base_image 必须为合法镜像标签名: {bimg!r}")

    if "base_from" in docker_cfg and docker_cfg["base_from"] is not None:
        bf = docker_cfg["base_from"]
        if not isinstance(bf, str) or not bf.strip():
            errs.append("contributions.docker.base_from 必须为非空字符串")

    if "base_dockerfile" in docker_cfg and docker_cfg["base_dockerfile"] is not None:
        ftarget, ferr = resolve_within_dir(
            plugin_dir, docker_cfg["base_dockerfile"], "contributions.docker.base_dockerfile"
        )
        if ferr:
            errs.append(ferr)
        elif ftarget is None or not ftarget.is_file():
            errs.append(f"contributions.docker.base_dockerfile 文件不存在: {docker_cfg['base_dockerfile']!r}")

    if "base_context" in docker_cfg and docker_cfg["base_context"] is not None:
        ctarget, cerr = resolve_within_dir(
            plugin_dir, docker_cfg["base_context"], "contributions.docker.base_context"
        )
        if cerr:
            errs.append(cerr)
        elif ctarget is None or not ctarget.is_dir():
            errs.append(f"contributions.docker.base_context 目录不存在: {docker_cfg['base_context']!r}")

    if "needs_host_fonts" in docker_cfg and not isinstance(docker_cfg["needs_host_fonts"], bool):
        errs.append("contributions.docker.needs_host_fonts 必须为布尔值")

    if "requires_docker" in docker_cfg and not isinstance(docker_cfg["requires_docker"], bool):
        errs.append("contributions.docker.requires_docker 必须为布尔值")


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
    if contributions.get("checks") is not None:
        _validate_checks_contribution(plugin_dir, contributions["checks"], errs)
    if contributions.get("tools") is not None:
        _validate_tools_contribution(plugin_dir, contributions["tools"], errs)
    if contributions.get("docker") is not None:
        _validate_docker_contribution(plugin_dir, contributions["docker"], errs)
    if contributions.get("init_files") is not None:
        _validate_init_files_contribution(plugin_dir, contributions["init_files"], errs)


def plugin_requires_docker(pdata: dict[str, Any]) -> bool:
    """判断插件是否声明依赖 .docker/ 容器编排（contributions.docker.requires_docker）。"""
    docker_cfg = (pdata.get("contributions") or {}).get("docker") or {}
    return isinstance(docker_cfg, dict) and docker_cfg.get("requires_docker") is True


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
    kit_version: str | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, tuple[Path, dict[str, Any], str]], dict[str, list[str]]]:
    """混合模式插件发现：读取 .awkit/config.json enabled_plugins（内置）+ 扫描 .awkit/plugins/*（自定义 Drop-in）。"""
    valid: dict[str, tuple[Path, dict[str, Any], str]] = {}
    errors: dict[str, list[str]] = {}
    eff_kit_ver = kit_version
    if eff_kit_ver is None:
        try:
            eff_kit_ver = parse_kit_version()
        except RuntimeError:
            eff_kit_ver = None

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
            raw_enabled = cfg_obj.get("enabled_plugins")
            if isinstance(raw_enabled, list):
                enabled_ids = [str(x).strip() for x in raw_enabled if isinstance(x, str) and str(x).strip()]

    for pid in sorted(dict.fromkeys(enabled_ids)):
        pdir = b_dir / pid
        if not pdir.is_dir():
            errors[pid] = [f"未知内置插件: {pid!r}"]
            continue
        data, errs = validate_plugin_dir(pdir, kit_version=eff_kit_ver)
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
            data, errs = validate_plugin_dir(entry, kit_version=eff_kit_ver)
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
    """检测多插件间的 id、质检模块名（含 AST NAME 与单文件覆写）、init_files 目标路径及 base_image 冲突。"""
    errs: list[str] = []
    seen_ids: set[str] = set()
    seen_checks: dict[str, str] = {}
    seen_init_files: dict[str, str] = {}
    image_nodes: dict[str, tuple[str, str]] = {}

    for pid, pdir, pdata in plugins:
        if pid in seen_ids:
            errs.append(f"插件 id 重复: {pid}")
        else:
            seen_ids.add(pid)

        contrib = pdata.get("contributions") or {}
        checks_cfg = contrib.get("checks") or {}
        declared_checks: list[str] = []
        cdir_rel = checks_cfg.get("dir")
        if isinstance(cdir_rel, str) and cdir_rel.strip():
            norm_cdir, cerr = safe_rel_posix(cdir_rel, "contributions.checks.dir")
            if not cerr and norm_cdir:
                cdir = pdir / Path(*norm_cdir.split("/"))
                seen_cfiles: set[str] = set()
                if cdir.is_dir():
                    for fp in sorted(cdir.glob("check_*.py")):
                        seen_cfiles.add(fp.name)
                        eff_fp = (
                            resolve_plugin_file(root, pid, pdir, f"{norm_cdir}/{fp.name}")
                            if root is not None
                            else fp
                        ) or fp
                        cname = static_check_name(eff_fp)
                        if cname not in declared_checks:
                            declared_checks.append(cname)
                if root is not None:
                    ov_cdir = root / ".awkit" / "plugins" / pid / Path(*norm_cdir.split("/"))
                    if ov_cdir.is_dir():
                        for fp in sorted(ov_cdir.glob("check_*.py")):
                            if fp.name in seen_cfiles:
                                continue
                            cname = static_check_name(fp)
                            if cname not in declared_checks:
                                declared_checks.append(cname)
        for en_name in list(checks_cfg.get("enable") or []) + list(checks_cfg.get("on_demand") or []):
            if isinstance(en_name, str) and en_name not in declared_checks:
                declared_checks.append(en_name)

        for cname in declared_checks:
            if cname == "governance":
                errs.append(f"插件 {pid} 声明了系统保留质检名 'governance'")
            elif cname in seen_checks:
                errs.append(f"插件质检模块名冲突 ({cname}): {seen_checks[cname]} vs {pid}")
            else:
                seen_checks[cname] = pid

        for dst_rel in (contrib.get("init_files") or {}).values():
            if isinstance(dst_rel, str) and dst_rel.strip():
                norm_dst, derr = safe_rel_posix(dst_rel, "init_files")
                if not derr and norm_dst:
                    if norm_dst in seen_init_files:
                        errs.append(f"插件初始文件目标路径冲突 ({norm_dst}): {seen_init_files[norm_dst]} vs {pid}")
                    else:
                        seen_init_files[norm_dst] = pid

        docker_cfg = contrib.get("docker") or {}
        bimg = docker_cfg.get("base_image")
        if isinstance(bimg, str) and bimg.strip():
            raw_from = docker_cfg.get("base_from")
            bfrom = raw_from.strip() if isinstance(raw_from, str) and raw_from.strip() else "base"
            image_nodes[pid] = (bimg.strip(), bfrom)

    if len(image_nodes) > 1:
        def _ancestors(start_pid: str) -> tuple[set[str], bool]:
            anc: set[str] = set()
            cur = start_pid
            while cur in image_nodes:
                if cur in anc:
                    return anc, True
                anc.add(cur)
                nxt = image_nodes[cur][1]
                if nxt == "base":
                    break
                cur = nxt
            return anc, False

        node_ancestors: dict[str, set[str]] = {}
        has_cycle = False
        for npid in sorted(image_nodes):
            anc, cyc = _ancestors(npid)
            if cyc:
                errs.append(f"插件基础镜像 base_from 存在循环依赖: {npid}")
                has_cycle = True
                break
            node_ancestors[npid] = anc

        if not has_cycle:
            pids_sorted = sorted(image_nodes)
            for i, p1 in enumerate(pids_sorted):
                for p2 in pids_sorted[i + 1 :]:
                    img1, _ = image_nodes[p1]
                    img2, _ = image_nodes[p2]
                    if img1 == img2:
                        continue
                    if p1 not in node_ancestors[p2] and p2 not in node_ancestors[p1]:
                        errs.append(f"插件基础镜像 base_image 冲突: {p1} ({img1}) vs {p2} ({img2})")
                        break
                else:
                    continue
                break

    return errs
