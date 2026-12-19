#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plan-Apply 单一真源升级引擎（纯标准库，配合 `upgrade_support.py` 与 `migrations.py`）。

核心设计不变量：
- 纯内存规划：`plan_upgrade()` 在内存中渲染最新 `template/`，分 4 个子阶段（Part B 三方比对、
  受管文件与 `--docker/--no-docker` 模式切换、退役文件清理、Dockerfile 底座对齐）生成唯一
  `UpgradePlan`；`--check`、`--dry-run`、`--diff` 与 `apply_upgrade()` 共享消费，杜绝预演与实写分叉。
- 事务安全与 fail-closed：损坏插件在规划阶段即抛 `PlanError` 阻断；本地冲突默认返回退出码 `2`
  （需显式 `--resolve` 或 `--force`）；落盘全程由 `_RollbackGuard` 托管，异常按逆序回滚。
- 存量接管：`--adopt` 通过 `_infer_legacy_project()` 反推无清单旧项目元数据并纳入受管体系。
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import common, plugin_runtime, plugins
from .common import (
    BASE_MANAGED_FILES,
    BRIDGE_SPECS,
    COMPOSE_REL,
    DEVCONTAINER_REL,
    DOCKER_ENV_REL,
    DOCKER_SEED_FILES,
    MANIFEST_REL,
    NAME_RE,
    STANDARD_DIRS,
    _parse_semver,
    build_devcontainer_json,
    build_manifest,
    configure_stdio,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    extract_part_b,
    extract_sec0_normalized,
    is_in_container,
    managed_files_for_project,
    parse_bridges,
    parse_env_text,
    render_docker_env_text,
    resolve_manifest_path,
    sanitize_git_remote,
    sha256_file,
    sha256_managed_file,
    sha256_text,
    splice_agents_managed,
    write_bridge_files,
    write_devcontainer_file,
    write_docker_env,
    write_manifest,
)
from .migrations import MIGRATIONS
from .plugins import (
    PROJECT_PLUGINS_REL,
    apply_compose_plugin_blocks,
    inspect_plugins_health,
    sync_project_plugins,
)
from .upgrade_support import (
    EnvPlan,
    PlanError,
    UpgradePlan,
    _RollbackGuard,
    _infer_legacy_project,
    format_upgrade_diffs,
)


def _render_template_reference(
    proj: dict,
    tpl_version: str,
    *,
    include_docker_files: bool = True,
) -> dict[str, str]:
    """在内存中直接渲染模板受管参考文件与种子文本（零临时目录与磁盘拷贝开销）。"""
    template_dir = common.TEMPLATE_DIR
    if not template_dir.is_dir():
        raise PlanError(f"未找到模板目录: {template_dir}")
    title = proj.get("title") or proj["name"]
    desc = proj.get("desc") or "待补充项目一句话介绍。"
    today = datetime.now(common.get_tz()).strftime("%Y-%m-%d")
    replacements = {
        "{{PROJECT_NAME}}": str(proj["name"]),
        "{{PROJECT_TITLE}}": str(title),
        "{{PROJECT_DESC}}": str(desc),
        "{{INIT_DATE}}": today,
        "{{KIT_VERSION}}": tpl_version,
    }
    rels: list[str] = ["AGENTS.md"]
    if include_docker_files:
        rels.extend(BASE_MANAGED_FILES)
        rels.extend(DOCKER_SEED_FILES)
    rendered: dict[str, str] = {}
    for rel in dict.fromkeys(rels):
        src_fp = template_dir / rel
        if not src_fp.is_file():
            continue
        txt = src_fp.read_text(encoding="utf-8").replace("\r\n", "\n")
        for k, v in replacements.items():
            txt = txt.replace(k, v)
        rendered[rel] = txt
    return rendered


def _compute_planned_agents(
    *,
    cur_agents: str,
    new_agents: str,
    new_pb: tuple[str, int, int],
    part_b_mode: str,
    header_ver: str,
    pending_migrations: list[tuple[str, dict, Callable[..., str]]],
) -> str:
    planned = cur_agents
    if part_b_mode == "update":
        live_pb = extract_part_b(planned)
        assert live_pb is not None
        planned = splice_agents_managed(planned, new_agents, new_pb, live_pb)

    new_header_line = f"> **模板基线** 🔒：`v{header_ver}`"
    if re.search(r"^> \*\*模板基线\*\*.*$", planned, re.MULTILINE):
        planned = re.sub(r"^> \*\*模板基线\*\*.*$", new_header_line, planned, count=1, flags=re.MULTILINE)

    for _, mig_plan, _ in pending_migrations:
        transform = mig_plan.get("transform_agents")
        if callable(transform):
            planned = transform(planned)

    return planned


def _plan_env(dest: Path, *, needs_host_fonts: bool, allow_create: bool = False) -> EnvPlan:
    """基于单源 render_docker_env_text 规划 .docker/.env 就地更新（容器内跳过，永不删除文件或破坏注释/自定义键）。"""
    if is_in_container():
        return EnvPlan(action="noop", content="")
    if not allow_create and not (dest / ".docker").is_dir():
        return EnvPlan(action="noop", content="")
    env_fp = dest / DOCKER_ENV_REL
    existing_text = env_fp.read_text(encoding="utf-8-sig") if env_fp.is_file() else None
    existing_env = parse_env_text(existing_text) if existing_text is not None else {}

    fonts_dir: str | None = None
    remove_fonts_dir = not needs_host_fonts
    if needs_host_fonts and "HOST_FONTS_DIR" not in existing_env:
        detected = detect_host_fonts_dir()
        if detected:
            fonts_dir = detected

    host_uid_gid = detect_host_uid_gid()
    uid_gid_arg: tuple[int, int] | None = None
    if host_uid_gid != (0, 0) and ("HOST_UID" not in existing_env or "HOST_GID" not in existing_env):
        cur_uid = existing_env.get("HOST_UID")
        cur_gid = existing_env.get("HOST_GID")
        uid_gid_arg = (
            int(cur_uid) if (cur_uid and cur_uid.isdigit()) else host_uid_gid[0],
            int(cur_gid) if (cur_gid and cur_gid.isdigit()) else host_uid_gid[1],
        )

    rendered = render_docker_env_text(
        existing_text,
        fonts_dir=fonts_dir,
        remove_fonts_dir=remove_fonts_dir,
        uid_gid=uid_gid_arg,
    )
    if existing_text is None or existing_text.replace("\r\n", "\n") != rendered:
        return EnvPlan(
            action="write",
            content=rendered,
            fonts_dir=fonts_dir,
            remove_fonts_dir=remove_fonts_dir,
            uid_gid=uid_gid_arg,
        )
    return EnvPlan(action="noop", content="")


def _plan_part_b_upgrade(
    cur_agents: str,
    new_agents: str,
    manifest: dict[str, Any],
    old_resolved: dict[str, dict],
    new_resolved: dict[str, dict],
    *,
    force: bool,
    resolve: bool,
    actions: list[str],
    conflicts: list[str],
) -> tuple[str, tuple[str, int, int], tuple[str, int, int] | None, str, str, str, str, Any, str | None]:
    """规划 AGENTS.md 文首基线与 Part B 🔒 升级模式，返回计算好的哈希与模式元组。"""
    new_pb = extract_part_b(new_agents)
    assert new_pb is not None
    cur_pb = extract_part_b(cur_agents)
    expected_pb_hash = manifest.get("part_b", {}).get("sha256", "")
    expected_sec0_hash = manifest.get("part_b", {}).get("sec0_sha256", "")
    override_note = manifest.get("part_b", {}).get("override")

    new_sec0_norm = extract_sec0_normalized(new_agents)
    cur_sec0_norm = extract_sec0_normalized(cur_agents)
    new_sec0_hash = sha256_text(new_sec0_norm)
    cur_sec0_hash = sha256_text(cur_sec0_norm)
    new_pb_hash = sha256_text(new_pb[0])

    part_b_mode = "update"
    if cur_pb is None:
        pb_res = old_resolved.get("AGENTS.md")
        pb_upstream_key = f"{new_sec0_hash}:{new_pb_hash}"
        pb_merged_key = sha256_text(cur_agents)
        if pb_res and pb_res.get("upstream_sha256") == pb_upstream_key and pb_res.get("merged_sha256") == pb_merged_key:
            part_b_mode = "resolved_noop"
            new_resolved["AGENTS.md"] = pb_res
        elif resolve:
            part_b_mode = "resolved"
            override_note = override_note or "manual-resolve"
            new_resolved["AGENTS.md"] = {"upstream_sha256": pb_upstream_key, "merged_sha256": pb_merged_key}
        else:
            part_b_mode = "conflict"
    else:
        cur_pb_hash = sha256_text(cur_pb[0])
        pb_matches_new = (cur_pb_hash == new_pb_hash) and (cur_sec0_norm == new_sec0_norm)
        pb_unmodified = (
            bool(expected_pb_hash)
            and (cur_pb_hash == expected_pb_hash)
            and (not expected_sec0_hash or cur_sec0_hash == expected_sec0_hash)
            and not override_note
        )
        pb_res = old_resolved.get("AGENTS.md")
        pb_upstream_key = f"{new_sec0_hash}:{new_pb_hash}"
        pb_merged_key = f"{cur_sec0_hash}:{cur_pb_hash}"
        if pb_matches_new:
            part_b_mode = "noop"
            if force:
                override_note = None
        elif force or pb_unmodified:
            part_b_mode = "update"
            if force:
                override_note = None
        elif pb_res and pb_res.get("upstream_sha256") == pb_upstream_key and pb_res.get("merged_sha256") == pb_merged_key:
            part_b_mode = "resolved_noop"
            new_resolved["AGENTS.md"] = pb_res
        elif resolve:
            part_b_mode = "resolved"
            override_note = override_note or "manual-resolve"
            new_resolved["AGENTS.md"] = {"upstream_sha256": pb_upstream_key, "merged_sha256": pb_merged_key}
        else:
            part_b_mode = "conflict"

    if part_b_mode == "update":
        actions.append("更新 AGENTS.md 文首基线与 Part B 🔒（严格保留 Part A ✏️）")
    elif part_b_mode == "resolved":
        actions.append("确认已人工合并 AGENTS.md Part B 冲突并同步基线")
    elif part_b_mode == "conflict":
        conflicts.append("AGENTS.md Part B 🔒 存在本地修改或标记缺失 -> 已生成 AGENTS.md.part-b.new")

    planned_part_b_new = (new_pb[0] + "\n") if part_b_mode == "conflict" else None
    return (
        part_b_mode,
        new_pb,
        cur_pb,
        expected_pb_hash,
        expected_sec0_hash,
        new_pb_hash,
        new_sec0_hash,
        override_note,
        planned_part_b_new,
    )


def _plan_managed_files_upgrade(
    dest: Path,
    ref_texts: dict[str, str],
    old_managed: dict[str, str],
    old_resolved: dict[str, dict],
    new_resolved: dict[str, dict],
    planned_plugins_map: dict[str, tuple[Path, dict]],
    *,
    use_docker: bool,
    enable_docker_now: bool,
    target_base_image: str,
    force: bool,
    resolve: bool,
    actions: list[str],
    conflicts: list[str],
) -> tuple[list[tuple[str, str]], dict[str, bytes], dict[str, str], dict[str, bytes]]:
    """对比受管文件与上游模板摘要，规划新增/覆盖/冲突/冲突已合入及容器种子文件。"""
    managed_files = managed_files_for_project(use_docker)
    file_plans: list[tuple[str, str]] = []
    staged_managed_bytes: dict[str, bytes] = {}
    staged_managed_hashes: dict[str, str] = {}
    for rel in managed_files:
        if rel not in ref_texts:
            continue
        src_txt = ref_texts[rel]
        dst_fp = dest / rel
        stage_h = (
            sha256_text(common.normalize_compose_for_hash(src_txt))
            if rel == COMPOSE_REL
            else sha256_text(src_txt)
        )
        staged_managed_hashes[rel] = stage_h
        if rel == COMPOSE_REL:
            rendered_compose = apply_compose_plugin_blocks(
                src_txt,
                planned_plugins_map,
                default_base_image=target_base_image,
            )
            target_bytes = rendered_compose.encode("utf-8")
        else:
            target_bytes = src_txt.encode("utf-8")

        if not dst_fp.is_file():
            file_plans.append((rel, "copy"))
            staged_managed_bytes[rel] = target_bytes
            actions.append(f"新增受管文件: {rel}")
            continue
        cur_h = sha256_managed_file(dst_fp, rel)
        exp_h = old_managed.get(rel)
        f_res = old_resolved.get(rel)
        if cur_h == stage_h:
            if (dest / f"{rel}.new").is_file() or exp_h != cur_h:
                file_plans.append((rel, "synced"))
        elif force or (exp_h and cur_h == exp_h):
            file_plans.append((rel, "overwrite"))
            staged_managed_bytes[rel] = target_bytes
            actions.append(f"更新受管文件: {rel}")
        elif f_res and f_res.get("upstream_sha256") == stage_h and f_res.get("merged_sha256") == cur_h:
            file_plans.append((rel, "resolved_noop"))
            new_resolved[rel] = f_res
        elif resolve:
            file_plans.append((rel, "resolved"))
            new_resolved[rel] = {"upstream_sha256": stage_h, "merged_sha256": cur_h}
            actions.append(f"确认合并冲突基线: {rel}")
        else:
            file_plans.append((rel, "conflict"))
            staged_managed_bytes[rel] = target_bytes
            conflicts.append(f"受管文件有本地改动: {rel} -> 生成 {rel}.new")

    staged_docker_seeds: dict[str, bytes] = {}
    if enable_docker_now:
        for rel in DOCKER_SEED_FILES:
            dst_fp = dest / rel
            if not dst_fp.is_file() and rel in ref_texts:
                staged_docker_seeds[rel] = ref_texts[rel].encode("utf-8")
                actions.append(f"新增容器模板文件: {rel}")

    return file_plans, staged_managed_bytes, staged_managed_hashes, staged_docker_seeds


def _plan_retired_files_cleanup(
    dest: Path,
    ref_texts: dict[str, str],
    old_managed: dict[str, str],
    *,
    use_docker: bool,
    disable_docker_now: bool,
    project_title: str,
    force: bool,
    actions: list[str],
) -> list[tuple[str, str]]:
    """规划已退役受管文件及 --no-docker 切换时未改动容器种子/配置的安全清理。"""
    remaining_managed_set = set(managed_files_for_project(use_docker))
    remove_plans: list[tuple[str, str]] = []
    for rel, exp_h in old_managed.items():
        if rel in remaining_managed_set:
            continue
        fp = dest / rel
        if not fp.is_file():
            continue
        actual_h = sha256_managed_file(fp, rel)
        if force or (exp_h and actual_h == exp_h):
            remove_plans.append((rel, "delete"))
            actions.append(f"清理已退役受管文件: {rel}")
        else:
            remove_plans.append((rel, "keep_modified"))

    if not disable_docker_now:
        return remove_plans

    for rel in DOCKER_SEED_FILES:
        fp = dest / rel
        if not fp.is_file():
            continue
        ref_seed = ref_texts.get(rel, "")
        cur_seed = fp.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        if rel in (".docker/requirements.txt", ".docker/apt-packages.txt"):
            cur_norm = plugin_runtime.apply_dep_file_plugin_block(cur_seed, [])
            ref_norm = plugin_runtime.apply_dep_file_plugin_block(ref_seed, [])
        else:
            cur_norm = cur_seed
            ref_norm = ref_seed
        if force or cur_norm == ref_norm:
            remove_plans.append((rel, "delete"))
            actions.append(f"移除默认容器种子文件: {rel}")
        else:
            remove_plans.append((rel, "keep_modified"))

    env_fp = dest / DOCKER_ENV_REL
    if env_fp.is_file():
        env_keys = set(parse_env_text(env_fp.read_text(encoding="utf-8-sig")).keys())
        if force or env_keys <= {"HOST_UID", "HOST_GID", "HOST_FONTS_DIR"}:
            remove_plans.append((DOCKER_ENV_REL, "delete"))
            actions.append(f"清理本机自动生成容器配置: {DOCKER_ENV_REL}")
        else:
            remove_plans.append((DOCKER_ENV_REL, "keep_modified"))

    dc_fp = dest / DEVCONTAINER_REL
    if dc_fp.is_file():
        cur_dc = dc_fp.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        exp_dc = build_devcontainer_json(project_title).replace("\r\n", "\n")
        if force or cur_dc == exp_dc:
            remove_plans.append((DEVCONTAINER_REL, "delete"))
            actions.append(f"清理默认 Dev Container 配置: {DEVCONTAINER_REL}")
        else:
            remove_plans.append((DEVCONTAINER_REL, "keep_modified"))
    return remove_plans


def _plan_dockerfile_base_image(
    dest: Path,
    *,
    use_docker: bool,
    target_base_image: str,
    compose_in_conflict: bool,
    actions: list[str],
) -> tuple[bool, str, str]:
    """检查并规划 .docker/Dockerfile 的 ARG BASE_IMAGE / 旧版 FROM 同步更新。"""
    dockerfile_path = dest / ".docker" / "Dockerfile"
    if not (use_docker and dockerfile_path.is_file()):
        return False, "", ""

    cur_dockerfile = dockerfile_path.read_text(encoding="utf-8-sig")
    m_arg = re.search(r"^ARG\s+BASE_IMAGE=(common-ai-[a-z0-9-]+:\S+)", cur_dockerfile, re.MULTILINE)
    m_from = re.search(r"^FROM\s+(common-ai-[a-z0-9-]+:\S+)", cur_dockerfile, re.MULTILINE)
    if m_arg:
        if m_arg.group(1) != target_base_image and not compose_in_conflict:
            planned = re.sub(
                r"^ARG\s+BASE_IMAGE=common-ai-[a-z0-9-]+:\S+",
                lambda _m: f"ARG BASE_IMAGE={target_base_image}",
                cur_dockerfile,
                count=1,
                flags=re.MULTILINE,
            )
            actions.append(f"更新 .docker/Dockerfile 默认基础镜像: {m_arg.group(1)} -> {target_base_image}")
            return True, cur_dockerfile, planned
    elif m_from:
        migrated_base_img = m_from.group(1) if compose_in_conflict else target_base_image
        planned = re.sub(
            r"^FROM\s+common-ai-[a-z0-9-]+:\S+",
            lambda _m: f"ARG BASE_IMAGE={migrated_base_img}\nFROM ${{BASE_IMAGE}}",
            cur_dockerfile,
            count=1,
            flags=re.MULTILINE,
        )
        actions.append(
            f"升级 .docker/Dockerfile 支持动态 BASE_IMAGE: {m_from.group(1)} -> ARG BASE_IMAGE={migrated_base_img}"
        )
        return True, cur_dockerfile, planned
    return False, cur_dockerfile, ""


def plan_upgrade(
    dest: Path,
    *,
    bridges_raw: str = "",
    devcontainer: bool = False,
    enable_docker: bool = False,
    disable_docker: bool = False,
    adopt: bool = False,
    resolve: bool = False,
    force: bool = False,
) -> UpgradePlan:
    """一次性计算全部升级产物与操作，不向目标目录写入任何内容。"""
    dest = dest.resolve()
    if not dest.is_dir():
        raise PlanError(f"目标项目目录不存在: {dest}")

    builtin_plugins = plugins.discover_builtin_plugins()
    manifest_path = resolve_manifest_path(dest)
    adopted_now = False
    if manifest_path is not None:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            raise PlanError(f"清单解析失败 ({manifest_path}): {exc}") from exc
    elif adopt:
        try:
            manifest = _infer_legacy_project(dest, builtin_plugins)
            adopted_now = True
        except Exception as exc:
            raise PlanError(f"--adopt 解析失败: {exc}") from exc
    else:
        raise PlanError(f"目标目录缺少 {MANIFEST_REL}（若为无清单的存量派生项目，请追加 --adopt 参数）")

    try:
        extra_bridges = parse_bridges(bridges_raw)
    except ValueError as exc:
        raise PlanError(str(exc)) from exc

    proj = manifest["project"]
    old_kit_version = str(manifest.get("kit_version", ""))
    old_ver = _parse_semver(old_kit_version)
    tpl_version = common.parse_kit_version()
    kit_commit = common.get_kit_commit()
    kit_source = common.get_kit_source() or sanitize_git_remote(str(manifest.get("kit_source", "")))

    new_ver = _parse_semver(tpl_version)
    if old_ver and new_ver and new_ver < old_ver and not force:
        raise PlanError(
            f"拒绝降级升级（目标项目当前为 v{old_kit_version}，当前模板为 v{tpl_version}；如需强制降级请传 --force）"
        )

    applied_migrations: list[str] = list(dict.fromkeys(manifest.get("applied_migrations", [])))
    pending_migrations: list[tuple[str, dict, Callable[..., str]]] = []
    for mig_ver, mig_id, plan_fn, apply_fn in MIGRATIONS:
        if mig_id in applied_migrations:
            continue
        if old_ver is not None and old_ver < mig_ver:
            m_plan = plan_fn(dest=dest, manifest=manifest, adopted_now=adopted_now)
            pending_migrations.append((mig_id, m_plan, apply_fn))

    if enable_docker and disable_docker:
        raise PlanError("--docker 与 --no-docker 不能同时使用")
    if disable_docker and devcontainer:
        raise PlanError("--devcontainer 依赖 Docker 容器编排，不能与 --no-docker 同时使用")
    prev_docker = bool(manifest.get("docker", True))
    if devcontainer and not (prev_docker or enable_docker):
        raise PlanError("--devcontainer 依赖 Docker 容器编排，请同时追加 --docker 启用容器支持")
    use_docker = False if disable_docker else bool(prev_docker or enable_docker)
    enable_docker_now = bool(enable_docker and not prev_docker)
    disable_docker_now = bool(disable_docker and prev_docker)

    all_bridges = list(dict.fromkeys(list(manifest.get("bridges", [])) + extra_bridges))
    use_devcontainer = False if disable_docker_now else bool(manifest.get("devcontainer", False) or devcontainer)
    add_devcontainer = bool(devcontainer and not (dest / DEVCONTAINER_REL).is_file())
    project_title = proj.get("title") or proj["name"]
    planned_devcontainer = build_devcontainer_json(project_title) if add_devcontainer else ""
    target_base_image = common.parse_base_image()

    actions: list[str] = []
    conflicts: list[str] = []
    info_messages: list[str] = []

    agents_path = dest / "AGENTS.md"
    if not agents_path.is_file():
        raise PlanError(f"目标项目缺少 AGENTS.md: {dest}")

    old_resolved: dict[str, dict] = dict(manifest.get("resolved_conflicts", {}))
    new_resolved: dict[str, dict] = {}

    # 0. 规划活跃插件（混合模式：内置插件不复制进项目，仅本地插件与覆盖文件留在 .awkit/plugins/）
    active_plugins, plugin_errors = plugin_runtime.discover_active_plugins(dest, kit_version=tpl_version)
    if plugin_errors:
        err_lines = [f"  - {k}: {'; '.join(v)}" for k, v in sorted(plugin_errors.items())]
        raise PlanError("目标项目存在契约错误或不兼容插件，已中止升级（fail-closed）:\n" + "\n".join(err_lines))
    conflict_errs = plugin_runtime.check_plugin_conflicts(
        [(pid, pdir, pdata) for pid, (pdir, pdata, _) in sorted(active_plugins.items())],
        root=dest,
    )
    if conflict_errs:
        raise PlanError("目标项目已启用插件存在冲突，已中止升级（fail-closed）:\n" + "\n".join(f"  - {e}" for e in conflict_errs))

    planned_plugins_map: dict[str, tuple[Path, dict]] = {
        pid: (pdir, pdata) for pid, (pdir, pdata, _) in active_plugins.items()
    }
    planned_plugins_meta = common.build_plugins_manifest_map(dest, active_plugins)
    enabled_plugins = sorted(active_plugins.keys())
    needs_host_fonts = any(
        bool(((pdata.get("contributions") or {}).get("docker") or {}).get("needs_host_fonts"))
        for _, pdata in planned_plugins_map.values()
    )

    sync_status = inspect_plugins_health(dest, kit_version=tpl_version)
    plugin_sync_needed = not sync_status["ok"] if use_docker else bool(sync_status["errors"])
    if use_docker and sync_status["out_of_sync"]:
        actions.append(f"同步插件依赖、{COMPOSE_REL} 插件编排区块与工作区种子")

    old_ep = sorted(str(x) for x in (manifest.get("enabled_plugins") or []) if isinstance(x, str))
    old_pmeta = manifest.get("plugins")
    plugins_manifest_drifted = old_ep != enabled_plugins or not isinstance(old_pmeta, dict) or sorted(old_pmeta.keys()) != enabled_plugins
    if not plugins_manifest_drifted and isinstance(old_pmeta, dict):
        for pid, meta in planned_plugins_meta.items():
            prev_m = old_pmeta.get(pid)
            if not isinstance(prev_m, dict):
                plugins_manifest_drifted = True
                break
            if meta.get("source") == "builtin":
                if any(prev_m.get(k) != meta.get(k) for k in ("version", "source", "digest")):
                    plugins_manifest_drifted = True
                    break
            elif prev_m != meta:
                plugins_manifest_drifted = True
                break
    if plugins_manifest_drifted and not adopted_now:
        actions.append("刷新受管清单插件摘要记录（可执行 awkit plugin sync）")

    # 1. 纯内存渲染上游模板并规划 Part B、受管文件与退役文件清理
    ref_texts = _render_template_reference(proj, tpl_version, include_docker_files=(use_docker or disable_docker_now))
    cur_agents = agents_path.read_text(encoding="utf-8-sig")
    new_agents = ref_texts["AGENTS.md"]
    (
        part_b_mode,
        new_pb,
        cur_pb,
        expected_pb_hash,
        expected_sec0_hash,
        new_pb_hash,
        new_sec0_hash,
        override_note,
        planned_part_b_new,
    ) = _plan_part_b_upgrade(
        cur_agents,
        new_agents,
        manifest,
        old_resolved,
        new_resolved,
        force=force,
        resolve=resolve,
        actions=actions,
        conflicts=conflicts,
    )

    old_managed = manifest.get("managed", {})
    file_plans, staged_managed_bytes, staged_managed_hashes, staged_docker_seeds = _plan_managed_files_upgrade(
        dest,
        ref_texts,
        old_managed,
        old_resolved,
        new_resolved,
        planned_plugins_map,
        use_docker=use_docker,
        enable_docker_now=enable_docker_now,
        target_base_image=target_base_image,
        force=force,
        resolve=resolve,
        actions=actions,
        conflicts=conflicts,
    )
    remove_plans = _plan_retired_files_cleanup(
        dest,
        ref_texts,
        old_managed,
        use_docker=use_docker,
        disable_docker_now=disable_docker_now,
        project_title=project_title,
        force=force,
        actions=actions,
    )

    for _, mig_plan, _ in pending_migrations:
        actions.extend(mig_plan.get("actions", []))

    # 2. 规划 .docker/Dockerfile 基础镜像、桥接文件、AGENTS.md 终态与 .docker/.env
    compose_in_conflict = any(rel == COMPOSE_REL and mode == "conflict" for rel, mode in file_plans)
    update_dockerfile_from, cur_dockerfile, planned_dockerfile = _plan_dockerfile_base_image(
        dest,
        use_docker=use_docker,
        target_base_image=target_base_image,
        compose_in_conflict=compose_in_conflict,
        actions=actions,
    )

    pending_bridges: list[str] = []
    for bk in extra_bridges:
        brel = BRIDGE_SPECS[bk][0]
        if not (dest / brel).is_file():
            pending_bridges.append(bk)
            actions.append(f"新增工具桥接文件: {brel}")

    if add_devcontainer:
        actions.append(f"生成 Dev Container 桥接: {DEVCONTAINER_REL}")

    header_ver = old_kit_version if (conflicts and old_kit_version) else tpl_version
    planned_agents = _compute_planned_agents(
        cur_agents=cur_agents,
        new_agents=new_agents,
        new_pb=new_pb,
        part_b_mode=part_b_mode,
        header_ver=header_ver,
        pending_migrations=pending_migrations,
    )
    if planned_agents != cur_agents and not any("AGENTS.md" in a for a in actions):
        actions.append("更新 AGENTS.md 文首基线或 Part B 内容")

    env_plan = (
        _plan_env(dest, needs_host_fonts=needs_host_fonts, allow_create=enable_docker_now)
        if use_docker
        else EnvPlan(action="noop", content="")
    )

    final_applied_migrations = list(applied_migrations)
    for mig_id, _, _ in pending_migrations:
        if mig_id not in final_applied_migrations:
            final_applied_migrations.append(mig_id)
    for mig_ver, mig_id, _, _ in MIGRATIONS:
        if mig_id not in final_applied_migrations:
            if (old_ver is not None and old_ver >= mig_ver) or (
                not conflicts and new_ver is not None and new_ver >= mig_ver
            ):
                final_applied_migrations.append(mig_id)

    return UpgradePlan(
        dest=dest,
        manifest=manifest,
        manifest_path=manifest_path,
        adopted_now=adopted_now,
        old_kit_version=old_kit_version,
        tpl_version=tpl_version,
        kit_commit=kit_commit,
        kit_source=kit_source,
        project_name=proj["name"],
        project_title=project_title,
        project_desc=proj.get("desc") or "",
        target_base_image=target_base_image,
        use_docker=use_docker,
        enable_docker_now=enable_docker_now,
        disable_docker_now=disable_docker_now,
        staged_docker_seeds=staged_docker_seeds,
        needs_host_fonts=needs_host_fonts,
        enabled_plugins=enabled_plugins,
        planned_plugins_meta=planned_plugins_meta,
        extra_bridges=extra_bridges,
        all_bridges=all_bridges,
        pending_bridges=pending_bridges,
        use_devcontainer=use_devcontainer,
        add_devcontainer=add_devcontainer,
        planned_devcontainer=planned_devcontainer,
        cur_agents=cur_agents,
        new_agents=new_agents,
        planned_agents=planned_agents,
        planned_part_b_new=planned_part_b_new,
        cur_pb=cur_pb,
        new_pb=new_pb,
        part_b_mode=part_b_mode,
        expected_pb_hash=expected_pb_hash,
        expected_sec0_hash=expected_sec0_hash,
        new_pb_hash=new_pb_hash,
        new_sec0_hash=new_sec0_hash,
        override_note=override_note,
        update_dockerfile_from=update_dockerfile_from,
        cur_dockerfile=cur_dockerfile,
        planned_dockerfile=planned_dockerfile,
        file_plans=file_plans,
        staged_managed_bytes=staged_managed_bytes,
        staged_managed_hashes=staged_managed_hashes,
        remove_plans=remove_plans,
        plugin_sync_needed=plugin_sync_needed,
        pending_migrations=pending_migrations,
        final_applied_migrations=final_applied_migrations,
        env_plan=env_plan,
        actions=actions,
        conflicts=conflicts,
        new_resolved=new_resolved,
        info_messages=info_messages,
    )


def apply_upgrade(plan: UpgradePlan) -> int:
    """将 UpgradePlan 原子化落盘（带 _RollbackGuard 异常自动回滚）。"""
    dest = plan.dest
    guard = _RollbackGuard(dest)
    try:
        pending_conflict_paths: list[str] = []

        # 1. AGENTS.md 与 .part-b.new（严格消费 plan.planned_agents，零重复逻辑）
        pb_new_path = dest / "AGENTS.md.part-b.new"
        if plan.part_b_mode == "conflict":
            guard.snapshot(pb_new_path)
            pb_new_path.write_text(plan.planned_part_b_new or (plan.new_pb[0] + "\n"), encoding="utf-8", newline="\n")
            pending_conflict_paths.append("AGENTS.md")
        elif pb_new_path.is_file():
            guard.snapshot(pb_new_path)
            pb_new_path.unlink()

        guard.snapshot(dest / "AGENTS.md")
        (dest / "AGENTS.md").write_text(plan.planned_agents, encoding="utf-8", newline="\n")

        # 2. 执行后续版本声明式迁移
        for _, mig_plan, mig_apply_fn in plan.pending_migrations:
            mig_apply_fn(dest=dest, plan=mig_plan, guard=guard)

        # 3. .docker/Dockerfile FROM 基线同步
        if plan.update_dockerfile_from:
            dockerfile_path = dest / ".docker" / "Dockerfile"
            guard.snapshot(dockerfile_path)
            dockerfile_path.write_text(plan.planned_dockerfile, encoding="utf-8", newline="\n")

        # 4. 基础受管文件落盘 / .new 生成与清理
        old_managed = plan.manifest.get("managed", {})
        conflict_rels: set[str] = set()
        resolved_file_rels: set[str] = set()
        for rel, mode in plan.file_plans:
            dst_fp = dest / rel
            new_fp = dest / f"{rel}.new"
            if mode in ("copy", "overwrite"):
                guard.snapshot(dst_fp)
                guard.ensure_parent(dst_fp)
                dst_fp.write_bytes(plan.staged_managed_bytes[rel])
                if new_fp.is_file():
                    guard.snapshot(new_fp)
                    new_fp.unlink()
            elif mode in ("synced", "resolved", "resolved_noop"):
                if mode in ("resolved", "resolved_noop"):
                    resolved_file_rels.add(rel)
                if new_fp.is_file():
                    guard.snapshot(new_fp)
                    new_fp.unlink()
            else:
                conflict_rels.add(rel)
                pending_conflict_paths.append(rel)
                guard.snapshot(new_fp)
                guard.ensure_parent(new_fp)
                new_fp.write_bytes(plan.staged_managed_bytes[rel])

        # 5b. 启用 Docker 模式时补齐项目专属容器种子文件（.docker/Dockerfile / requirements.txt / apt-packages.txt）
        if plan.enable_docker_now:
            for rel, raw_bytes in plan.staged_docker_seeds.items():
                dst_fp = dest / rel
                guard.snapshot(dst_fp)
                guard.ensure_parent(dst_fp)
                dst_fp.write_bytes(raw_bytes)

        # 6. 移除已退役受管文件并裁剪空父目录
        protected_prune_dirs: set[Path] = {
            dest,
            dest / ".awkit",
            dest / PROJECT_PLUGINS_REL,
        }
        if plan.use_docker:
            protected_prune_dirs.add(dest / ".docker")
        for sd in STANDARD_DIRS:
            cur_sd = dest / sd
            while cur_sd != dest and cur_sd.parent != cur_sd:
                protected_prune_dirs.add(cur_sd)
                cur_sd = cur_sd.parent

        deleted_files: list[Path] = []
        for rel, mode in plan.remove_plans:
            fp = dest / rel
            if mode == "delete" and fp.is_file():
                guard.snapshot(fp)
                fp.unlink()
                deleted_files.append(fp)
            elif mode == "keep_modified":
                print(f"[WARN] 保留本地修改过的已退役受管文件: {rel}")

        for fp in deleted_files:
            parent = fp.parent
            while parent != dest and parent.parent != parent:
                if dest not in parent.parents or parent in protected_prune_dirs:
                    break
                if not parent.is_dir() or any(parent.iterdir()):
                    break
                guard.snapshot_dir_remove(parent)
                parent.rmdir()
                parent = parent.parent

        # 8. 工具桥接与 Dev Container
        if plan.extra_bridges:
            for bk in plan.extra_bridges:
                bfp = dest / BRIDGE_SPECS[bk][0]
                guard.snapshot(bfp)
                guard.ensure_parent(bfp)
            write_bridge_files(dest, plan.extra_bridges)

        if plan.add_devcontainer:
            dc_fp = dest / DEVCONTAINER_REL
            guard.snapshot(dc_fp)
            guard.ensure_parent(dc_fp)
            write_devcontainer_file(dest, plan.project_title)

        # 9. .docker/.env 就地更新（通过单源 write_docker_env，绝不删除文件或破坏用户注释与自定义键）
        env_fp = dest / DOCKER_ENV_REL
        if plan.env_plan.action == "write":
            guard.snapshot(env_fp)
            guard.ensure_parent(env_fp)
            write_docker_env(
                dest,
                fonts_dir=plan.env_plan.fonts_dir,
                uid_gid=plan.env_plan.uid_gid,
                remove_fonts_dir=plan.env_plan.remove_fonts_dir,
            )

        # 10. 重新同步插件宿主资产（.docker/ 依赖与 compose 编排 + 缺失种子/log_tags + .docker/.env）
        guard.snapshot_tree(dest / ".agents")
        if plan.use_docker:
            guard.snapshot(dest / COMPOSE_REL)
            guard.snapshot(dest / DOCKER_ENV_REL)
        guard.snapshot(dest / ".awkit" / "log_schema.json")
        rt = plugin_runtime
        active_now, _ = rt.discover_active_plugins(dest, kit_version=plan.tpl_version)
        for _, pdata, _ in active_now.values():
            contrib = pdata.get("contributions")
            seeds = contrib.get("workspace_seeds") if isinstance(contrib, dict) else None
            if isinstance(seeds, dict):
                for dst_rel in seeds.values():
                    if isinstance(dst_rel, str) and dst_rel.strip():
                        norm_dst, derr = rt.safe_rel_posix(dst_rel, "workspace_seeds")
                        if not derr and norm_dst:
                            guard.snapshot(dest / Path(*norm_dst.split("/")))
        sync_res = sync_project_plugins(dest, kit_version=plan.tpl_version)
        if sync_res["errors"]:
            if plan.conflicts:
                for err in sync_res["errors"]:
                    print(f"[WARN] 插件宿主同步待收口: {err}")
            else:
                raise RuntimeError("插件宿主同步失败: " + "; ".join(sync_res["errors"]))

        # 11. 生成并写入最新清单 (schema_version: 3)
        new_manifest = build_manifest(
            dest=dest,
            kit_version=plan.tpl_version,
            kit_commit=plan.kit_commit,
            project_name=plan.project_name,
            project_title=plan.project_title,
            project_desc=plan.project_desc,
            base_image=plan.target_base_image if plan.use_docker else "",
            enabled_plugins=plan.enabled_plugins,
            bridges=plan.all_bridges,
            part_b_override=plan.override_note,
            resolved_conflicts=plan.new_resolved,
            devcontainer=plan.use_devcontainer,
            applied_migrations=plan.final_applied_migrations,
            kit_source=plan.kit_source or None,
            docker=plan.use_docker,
            plugins_meta=plan.planned_plugins_meta,
        )
        if plan.part_b_mode == "conflict":
            new_manifest["part_b"]["sha256"] = plan.expected_pb_hash
            new_manifest["part_b"]["sec0_sha256"] = plan.expected_sec0_hash
        elif plan.part_b_mode in ("resolved", "resolved_noop"):
            new_manifest["part_b"]["sha256"] = plan.new_pb_hash
            new_manifest["part_b"]["sec0_sha256"] = plan.new_sec0_hash
        for rel in resolved_file_rels:
            new_manifest["managed"][rel] = plan.staged_managed_hashes[rel]
        for rel in conflict_rels:
            if rel in old_managed:
                new_manifest["managed"][rel] = old_managed[rel]
            else:
                new_manifest["managed"].pop(rel, None)

        sorted_pending = sorted(dict.fromkeys(pending_conflict_paths))
        if plan.conflicts:
            new_manifest["kit_version"] = plan.old_kit_version or plan.tpl_version
            new_manifest["target_kit_version"] = plan.tpl_version
            new_manifest["upgrade_status"] = "pending_merge"
            new_manifest["pending_conflicts"] = sorted_pending
        else:
            new_manifest["upgrade_status"] = "complete"
            new_manifest["pending_conflicts"] = []

        new_manifest_path = dest / MANIFEST_REL
        guard.snapshot(new_manifest_path)
        guard.ensure_parent(new_manifest_path)
        write_manifest(dest, new_manifest)
        guard.cleanup()
    except BaseException as exc:
        guard.rollback()
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"[FAIL] 升级写入中途失败，已自动回滚变更: {exc}", file=sys.stderr)
        return 1

    if plan.conflicts:
        print(f"[WARN] 升级尚未完全完成（存在待合并冲突，退出码 2）: {dest} -> 目标 v{plan.tpl_version}")
        for c in plan.conflicts:
            print(f"  - {c}")
        print(
            "[INFO] 请人工合并上述 .new 文件或插件目录后重新运行 awkit upgrade"
            "（若保留本地定制请附加 --resolve，或使用 --force 覆盖）以完成基线同步。"
        )
        return 2

    print(f"[OK] 升级完成: {dest} -> v{plan.tpl_version} (plugins={plan.enabled_plugins or ['none']})")
    if plan.disable_docker_now:
        print("[INFO] 已切换至 --no-docker 本机无容器模式（如需插件 Python 依赖可执行 `awkit plugin deps --install`）。")
    elif plan.enable_docker_now:
        print(
            f"[INFO] 已启用 Docker 容器编排（{COMPOSE_REL}）；后续可执行：\n"
            f"  awkit docker build --dest . && docker compose -f {COMPOSE_REL} up -d --build"
        )
    elif plan.use_docker and not is_in_container():
        updated_rels = {rel for rel, mode in plan.file_plans if mode in ("copy", "overwrite")}
        if plan.old_kit_version and plan.old_kit_version != plan.tpl_version:
            print(
                f"[INFO] 模板版本已更新 (v{plan.old_kit_version} -> v{plan.tpl_version})；"
                "如需更新容器内底座环境，请在宿主机执行：\n"
                f"  awkit docker build --dest . --rebuild && docker compose -f {COMPOSE_REL} up -d --build"
            )
        elif COMPOSE_REL in updated_rels:
            print(
                f"[INFO] 检测到 {COMPOSE_REL} 已更新；可按需执行 `docker compose -f {COMPOSE_REL} up -d` 应用新编排。"
            )
    return 0


def check_project_sync(dest: Path) -> dict:
    """以编程方式检查派生项目同步状态（供 awkit scan / doctor 进程内直接调用，零额外 CLI 子进程）。"""
    resolved_dest = Path(dest).resolve()
    baseline_version = common.parse_kit_version()
    manifest_path = resolve_manifest_path(resolved_dest)
    if manifest_path is None:
        return {
            "dest": str(resolved_dest),
            "has_manifest": False,
            "manifest_path": None,
            "name": resolved_dest.name,
            "docker": (resolved_dest / COMPOSE_REL).is_file(),
            "kit_version": "",
            "baseline_version": baseline_version,
            "plugins": [],
            "upgrade_status": "missing_manifest",
            "sync_status": "missing_manifest",
            "ok": False,
            "actions": [],
            "conflicts": [],
            "pending_conflicts": [],
            "error": f"缺少 {MANIFEST_REL}",
        }

    try:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {
            "dest": str(resolved_dest),
            "has_manifest": True,
            "manifest_path": MANIFEST_REL,
            "name": resolved_dest.name,
            "docker": (resolved_dest / COMPOSE_REL).is_file(),
            "kit_version": "",
            "baseline_version": baseline_version,
            "plugins": [],
            "upgrade_status": "error",
            "sync_status": "out_of_sync",
            "ok": False,
            "actions": [],
            "conflicts": [],
            "pending_conflicts": [],
            "error": f"清单解析失败: {exc}",
        }

    proj = raw_manifest.get("project", {}) if isinstance(raw_manifest, dict) else {}
    proj_name = str(proj.get("name") or resolved_dest.name)
    docker_enabled = bool(raw_manifest.get("docker", True)) if isinstance(raw_manifest, dict) else True
    kit_ver = str(raw_manifest.get("kit_version", ""))
    raw_ep = raw_manifest.get("enabled_plugins")
    if isinstance(raw_ep, list):
        plugins_list = sorted(str(p) for p in raw_ep if isinstance(p, str))
    else:
        plugins_map = raw_manifest.get("plugins", {})
        plugins_list = sorted(plugins_map.keys()) if isinstance(plugins_map, dict) else []
    upgrade_status = str(raw_manifest.get("upgrade_status", "complete"))
    pending_conflicts = list(raw_manifest.get("pending_conflicts", []))

    try:
        plan = plan_upgrade(resolved_dest)
    except Exception as exc:
        sync_status = "pending_merge" if upgrade_status == "pending_merge" else "out_of_sync"
        return {
            "dest": str(resolved_dest),
            "has_manifest": True,
            "manifest_path": MANIFEST_REL,
            "name": proj_name,
            "docker": docker_enabled,
            "kit_version": kit_ver,
            "baseline_version": baseline_version,
            "plugins": plugins_list,
            "upgrade_status": upgrade_status,
            "sync_status": sync_status,
            "ok": False,
            "actions": [],
            "conflicts": [],
            "pending_conflicts": pending_conflicts,
            "error": str(exc),
        }

    if upgrade_status == "pending_merge":
        sync_status = "pending_merge"
    elif plan.out_of_sync:
        sync_status = "out_of_sync"
    else:
        sync_status = "ok"

    return {
        "dest": str(resolved_dest),
        "has_manifest": True,
        "manifest_path": MANIFEST_REL,
        "name": plan.project_name,
        "docker": bool(plan.use_docker),
        "kit_version": plan.old_kit_version,
        "baseline_version": plan.tpl_version,
        "plugins": list(plan.enabled_plugins),
        "upgrade_status": upgrade_status,
        "sync_status": sync_status,
        "ok": sync_status == "ok",
        "actions": list(plan.actions),
        "conflicts": list(plan.conflicts),
        "pending_conflicts": pending_conflicts,
        "error": None,
    }


def build_parser(prog: str | None = None, *, default_dest: Path | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    if default_dest is None:
        ap.add_argument("--dest", required=True, type=Path, help="目标派生项目目录")
    else:
        ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument(
        "--bridges",
        default="",
        help="可选：补充生成工具桥接文件（现代主流客户端已原生读取 AGENTS.md；可选 claude,gemini 供旧版或串联 CLAUDE.local.md，copilot 仅旧版兼容，亦可传 all）",
    )
    ap.add_argument(
        "--docker",
        action="store_true",
        help="可选：为未启用 Docker 的本机项目补装 .docker/ 容器编排并切换至 Docker 模式",
    )
    ap.add_argument(
        "--no-docker",
        action="store_true",
        help="可选：切换为纯本机无容器模式，清理未修改的默认 .docker/ 受管与种子文件",
    )
    ap.add_argument(
        "--devcontainer",
        action="store_true",
        help="可选：补充生成 .devcontainer/devcontainer.json 复用 .docker/compose.yml",
    )
    ap.add_argument("--adopt", action="store_true", help="接管无 .awkit/manifest.json 的存量派生项目")
    ap.add_argument("--allow-dirty", action="store_true", help="允许目标项目在存在未提交 Git 改动时继续升级")
    ap.add_argument("--resolve", action="store_true", help="确认已人工合并 .new / Part B 冲突，将当前合并结果登记为已解决基线并清理 .new")
    ap.add_argument("--force", action="store_true", help="强制覆盖存在本地修改的 Part B 与受管文件")
    ap.add_argument("--dry-run", action="store_true", help="仅预演变更与冲突，不实际写入目标目录")
    ap.add_argument("--diff", action="store_true", help="输出待更新的 Part B 与受管文件的 unified diff，不写入磁盘")
    ap.add_argument("--check", action="store_true", help="CI 检查模式：存在待升级、漂移或冲突时退出码返回 1，完全同步返回 0，不写入磁盘")
    return ap


def main(
    argv: list[str] | None = None,
    *,
    prog: str | None = None,
    default_dest: Path | None = None,
    configure_io: bool = True,
) -> int:
    if configure_io:
        configure_stdio()
    ap = build_parser(prog=prog, default_dest=default_dest)
    args = ap.parse_args(argv)

    eff_dest = common.resolve_default_dest(args.dest)
    try:
        plan = plan_upgrade(
            eff_dest,
            bridges_raw=args.bridges,
            devcontainer=args.devcontainer,
            enable_docker=args.docker,
            disable_docker=args.no_docker,
            adopt=args.adopt,
            resolve=args.resolve,
            force=args.force,
        )
    except PlanError as exc:
        for line in str(exc).splitlines():
            print(f"[FAIL] {line}", file=sys.stderr)
        return 1

    for msg in plan.info_messages:
        print(msg)

    if args.dry_run or args.diff or args.check:
        if args.dry_run:
            print(f"[DRY-RUN] 升级预演: {plan.dest} ({plan.old_kit_version} -> {plan.tpl_version})")
            if plan.adopted_now:
                print("  - [--adopt] 已反推存量项目基线")
            for a in plan.actions:
                print(f"  - {a}")
            for rel, mode in plan.remove_plans:
                if mode == "keep_modified":
                    print(f"  - [KEEP] 保留本地修改过的已退役受管文件: {rel}")
            for c in plan.conflicts:
                print(f"  - [CONFLICT] {c}")

        if args.diff:
            diff_chunks = format_upgrade_diffs(plan)
            if diff_chunks:
                sys.stdout.write("".join(diff_chunks))
            elif not args.check and not args.dry_run:
                print(f"[OK] 无待更新的文本差异 (v{plan.tpl_version})")

        if args.check:
            if plan.out_of_sync:
                print(
                    f"[OUT-OF-SYNC] 项目未与当前基线同步: {plan.dest} "
                    f"(当前 {plan.old_kit_version} -> 基线 v{plan.tpl_version})"
                )
                if plan.adopted_now:
                    print("  - [--adopt] 目标项目尚缺少受管清单")
                if plan.manifest.get("upgrade_status") == "pending_merge":
                    print("  - [PENDING] 存在未收口的待合并冲突 (upgrade_status=pending_merge)")
                for a in plan.actions:
                    print(f"  - {a}")
                for rel, mode in plan.remove_plans:
                    if mode == "keep_modified":
                        print(f"  - [KEEP] 保留本地修改过的已退役受管文件: {rel}")
                for c in plan.conflicts:
                    print(f"  - [CONFLICT] {c}")
                return 1
            print(f"[OK] 项目已是最新基线 (v{plan.tpl_version})")
            return 0

        return 0

    if (plan.dest / ".git").exists():
        try:
            gs = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(plan.dest),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            gs = None
        if gs is not None and gs.returncode == 0 and gs.stdout.strip():
            if not args.allow_dirty:
                print(
                    "[FAIL] 目标项目存在未提交改动，请先 git commit / stash，或追加 --allow-dirty 继续升级",
                    file=sys.stderr,
                )
                return 1
            print("[WARN] 检测到未提交改动，已按 --allow-dirty 继续升级。")

    return apply_upgrade(plan)


if __name__ == "__main__":
    raise SystemExit(main())
