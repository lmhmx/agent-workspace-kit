#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将已有派生项目安全升级至当前模板基线或接管无清单的存量项目（v0.6.0 Plan-Apply 单一真源，零第三方依赖）。

用法示例：
    python scripts/upgrade_project.py --dest ../my_proj --dry-run
    python scripts/upgrade_project.py --dest ../my_proj --diff
    python scripts/upgrade_project.py --dest ../my_proj --check
    python scripts/upgrade_project.py --dest ../legacy_proj --adopt
"""
from __future__ import annotations

import argparse
import contextlib
import difflib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from scripts.kit import common, creator, plugins
from scripts.kit.common import (
    BASE_MANAGED_FILES,
    BRIDGE_SPECS,
    COMPOSE_REL,
    DEVCONTAINER_REL,
    DOCKER_ENV_REL,
    MANIFEST_REL,
    NAME_RE,
    STANDARD_DIRS,
    _parse_semver,
    build_devcontainer_json,
    build_manifest,
    configure_stdio,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    extract_part_a,
    extract_sec0_normalized,
    extract_tools_managed,
    parse_bridges,
    read_docker_env,
    resolve_manifest_path,
    sanitize_git_remote,
    sha256_dir,
    sha256_file,
    sha256_managed_file,
    sha256_text,
    write_bridge_files,
    write_devcontainer_file,
    write_manifest,
)
from scripts.kit.migrations import MIGRATIONS
from scripts.kit.plugins import (
    PROJECT_PLUGINS_REL,
    apply_compose_plugins_include,
    inspect_plugins_health,
    sync_project_plugins,
    validate_plugin_dir,
)


class PlanError(RuntimeError):
    """升级规划阶段的校验或准备错误（不触碰目标目录）。"""


@dataclass
class EnvPlan:
    """机器本地 .docker/.env 的同步计划。"""

    action: str = "noop"  # "noop" | "write" | "delete"
    content: str = ""


@dataclass
class PluginPlan:
    """单个已安装插件目录的升级/保留计划。"""

    plugin_id: str
    mode: str  # "noop" | "synced" | "update" | "resolved" | "resolved_noop" | "conflict" | "preserve_local"
    source: str  # "builtin" | "local"
    current_version: str
    target_version: str
    upstream_dir: Path | None
    current_digest: str
    upstream_digest: str
    expected_digest: str


@dataclass
class UpgradePlan:
    """Plan-Apply 单一真源：plan_upgrade 一次性计算完毕，--dry-run/--diff/--check/apply_upgrade 共享消费。"""

    dest: Path
    manifest: dict
    manifest_path: Path | None
    adopted_now: bool
    old_kit_version: str
    tpl_version: str
    kit_commit: str
    kit_source: str
    project_name: str
    project_title: str
    project_desc: str
    target_base_image: str
    needs_host_fonts: bool
    extra_bridges: list[str]
    all_bridges: list[str]
    pending_bridges: list[str]
    use_devcontainer: bool
    add_devcontainer: bool
    planned_devcontainer: str
    cur_agents: str
    new_agents: str
    planned_agents: str
    planned_part_a_new: str | None
    cur_pa: tuple[str, int, int] | None
    new_pa: tuple[str, int, int]
    part_a_mode: str
    expected_pa_hash: str
    expected_sec0_hash: str
    new_pa_hash: str
    new_sec0_hash: str
    override_note: str | None
    tools_mode: str
    cur_tools: str
    planned_tools: str | None
    planned_tools_new: str | None
    update_dockerfile_from: bool
    cur_dockerfile: str
    planned_dockerfile: str
    file_plans: list[tuple[str, str]]
    staged_managed_bytes: dict[str, bytes]
    staged_managed_hashes: dict[str, str]
    remove_plans: list[tuple[str, str]]
    plugin_plans: list[PluginPlan]
    plugin_sync_needed: bool
    expected_compose_includes: list[str]
    pending_migrations: list[tuple[str, dict, Callable[..., str]]]
    final_applied_migrations: list[str]
    env_plan: EnvPlan
    actions: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    new_resolved: dict[str, dict] = field(default_factory=dict)
    info_messages: list[str] = field(default_factory=list)

    @property
    def out_of_sync(self) -> bool:
        return (
            bool(self.actions)
            or bool(self.conflicts)
            or self.adopted_now
            or self.plugin_sync_needed
            or self.manifest.get("upgrade_status") == "pending_merge"
            or self.manifest.get("kit_version") != self.tpl_version
        )


def _infer_legacy_project(dest: Path, builtin_plugins: dict[str, tuple[Path, dict]]) -> dict:
    agents_path = dest / "AGENTS.md"
    if not agents_path.is_file():
        raise FileNotFoundError(f"无法在目标目录找到 AGENTS.md: {dest}")
    agents_txt = agents_path.read_text(encoding="utf-8")

    m_name = re.search(r"\*\*项目名称\*\*：`([^`]+)`（([^）]+)）", agents_txt)
    raw_name = m_name.group(1) if m_name else dest.name
    name = (
        raw_name
        if NAME_RE.match(raw_name)
        else (re.sub(r"[^a-z0-9_-]+", "-", raw_name.lower()).strip("-_") or "adopted_proj")
    )
    title = m_name.group(2) if m_name else raw_name

    m_desc = re.search(r"\*\*项目介绍\*\*：([^\n]+)", agents_txt)
    desc = m_desc.group(1).strip() if m_desc else "待补充项目一句话介绍。"

    m_ver = re.search(r"\*\*模板基线\*\*[^`]*`v(\d+\.\d+\.\d+)`", agents_txt)
    inferred_ver = m_ver.group(1) if m_ver else "adopted"

    inferred_plugins: dict[str, dict[str, str]] = {}
    plugins_root = dest / PROJECT_PLUGINS_REL
    if plugins_root.is_dir():
        for entry in sorted(plugins_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name == "__pycache__" or entry.name.endswith(".new"):
                continue
            pj = entry / "plugin.json"
            if not pj.is_file():
                continue
            try:
                pdata = json.loads(pj.read_text(encoding="utf-8-sig"))
                pid = str(pdata.get("id") or entry.name)
                ver = str(pdata.get("version", "1.0.0"))
            except Exception:
                pid = entry.name
                ver = "1.0.0"
            src_kind = "builtin" if pid in builtin_plugins else "local"
            inferred_plugins[pid] = {
                "version": ver,
                "source": src_kind,
                "digest": "",
            }

    return {
        "schema_version": 2,
        "kit_version": inferred_ver,
        "kit_commit": "adopted",
        "project": {
            "name": name,
            "title": title,
            "desc": desc,
            "base_image": common.parse_base_image(),
        },
        "plugins": inferred_plugins,
        "bridges": [],
        "devcontainer": (dest / DEVCONTAINER_REL).is_file(),
        "applied_migrations": [],
        "part_a": {"sha256": "", "sec0_sha256": "", "override": None},
        "managed": {},
        "resolved_conflicts": {},
    }


def _stage_reference_project(
    stage_dir: Path,
    proj: dict,
    bridges: list[str],
) -> None:
    argv = [
        "--dest",
        str(stage_dir),
        "--name",
        proj["name"],
        f"--title={proj.get('title') or proj['name']}",
        f"--desc={proj.get('desc') or '待补充项目一句话介绍。'}",
        "--plugins",
        "none",
    ]
    if bridges:
        argv.extend(["--bridges", ",".join(bridges)])

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = creator.main(argv, configure_io=False, skip_log_render=True)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else 1
    if rc != 0:
        raise PlanError(f"预渲染新版本失败:\n{out_buf.getvalue()}\n{err_buf.getvalue()}")


def _compute_planned_agents(
    *,
    cur_agents: str,
    new_agents: str,
    new_pa: tuple[str, int, int],
    part_a_mode: str,
    header_ver: str,
    target_base_image: str,
    pending_migrations: list[tuple[str, dict, Callable[..., str]]],
) -> str:
    planned = cur_agents
    if part_a_mode == "update":
        live_pa = extract_part_a(planned)
        assert live_pa is not None
        planned = new_agents[: new_pa[2]] + planned[live_pa[2] :]
    elif part_a_mode == "legacy_replace":
        m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", planned, re.DOTALL)
        assert m_legacy is not None
        planned = new_agents[: new_pa[2]] + planned[m_legacy.end(1) :]

    new_header_line = f"> **模板基线** 🔒：`v{header_ver}`｜基础镜像：`{target_base_image}`"
    if re.search(r"^> \*\*模板基线\*\*.*$", planned, re.MULTILINE):
        planned = re.sub(r"^> \*\*模板基线\*\*.*$", new_header_line, planned, count=1, flags=re.MULTILINE)

    for _, mig_plan, _ in pending_migrations:
        transform = mig_plan.get("transform_agents")
        if callable(transform):
            planned = transform(planned)

    return planned


def _plan_env(dest: Path, *, needs_host_fonts: bool) -> EnvPlan:
    docker_env = read_docker_env(dest)
    env_data = dict(docker_env)
    env_modified = False

    uid_gid = detect_host_uid_gid()
    if needs_host_fonts and not env_data.get("HOST_FONTS_DIR"):
        detected = detect_host_fonts_dir()
        if detected:
            env_data["HOST_FONTS_DIR"] = detected
            env_modified = True

    if uid_gid != (0, 0) and (not env_data.get("HOST_UID") or not env_data.get("HOST_GID")):
        cur_uid = env_data.get("HOST_UID")
        cur_gid = env_data.get("HOST_GID")
        env_data["HOST_UID"] = cur_uid if (cur_uid and cur_uid.isdigit()) else str(uid_gid[0])
        env_data["HOST_GID"] = cur_gid if (cur_gid and cur_gid.isdigit()) else str(uid_gid[1])
        env_modified = True

    if not needs_host_fonts and "HOST_FONTS_DIR" in env_data and (dest / DOCKER_ENV_REL).is_file():
        env_data.pop("HOST_FONTS_DIR", None)
        only_zero_uid_gid = (
            env_data.get("HOST_UID", "0") == "0"
            and env_data.get("HOST_GID", "0") == "0"
            and set(env_data.keys()).issubset({"HOST_UID", "HOST_GID"})
        )
        if not env_data or only_zero_uid_gid:
            return EnvPlan(action="delete", content="")
        env_modified = True

    if env_modified:
        env_lines = ["# AUTO-GENERATED/UPDATED by awkit (machine-local, gitignored)"]
        env_lines.extend(f"{k}={v}" for k, v in env_data.items())
        return EnvPlan(action="write", content="\n".join(env_lines) + "\n")

    return EnvPlan(action="noop", content="")


def _collect_dir_files(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not root.is_dir():
        return out
    for fp in sorted(root.rglob("*")):
        if not fp.is_file():
            continue
        rel_parts = fp.relative_to(root).parts
        if "__pycache__" in rel_parts or fp.suffix.lower() in (".pyc", ".pyo"):
            continue
        out[fp.relative_to(root).as_posix()] = fp
    return out


def plan_upgrade(
    dest: Path,
    *,
    bridges_raw: str = "",
    devcontainer: bool = False,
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

    all_bridges = list(dict.fromkeys(list(manifest.get("bridges", [])) + extra_bridges))
    use_devcontainer = bool(manifest.get("devcontainer", False) or devcontainer)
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

    # 0. 规划已安装插件目录升级（内置插件按目录摘要对比，本地/第三方插件完整保留）
    old_plugins_meta: dict[str, dict] = manifest.get("plugins", {}) if isinstance(manifest.get("plugins"), dict) else {}
    plugin_plans: list[PluginPlan] = []
    expected_compose_includes: list[str] = []
    needs_host_fonts = False

    plugins_root = dest / PROJECT_PLUGINS_REL
    if plugins_root.is_dir():
        for entry in sorted(plugins_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name == "__pycache__" or entry.name.endswith(".new"):
                continue
            pdata, _ = validate_plugin_dir(entry, kit_version=tpl_version)
            pid = pdata["id"] if pdata else entry.name
            cur_ver = str(pdata.get("version", "1.0.0")) if pdata else "unknown"
            cur_digest = sha256_dir(entry)

            meta = old_plugins_meta.get(pid, {}) if isinstance(old_plugins_meta.get(pid), dict) else {}
            if meta.get("source") in ("builtin", "local"):
                source_kind = str(meta["source"])
            elif adopted_now and pid in builtin_plugins:
                source_kind = "builtin"
            else:
                source_kind = "local"

            if source_kind != "builtin" or pid not in builtin_plugins:
                plugin_plans.append(
                    PluginPlan(
                        plugin_id=pid,
                        mode="preserve_local",
                        source="local" if source_kind != "builtin" else "builtin",
                        current_version=cur_ver,
                        target_version=cur_ver,
                        upstream_dir=None,
                        current_digest=cur_digest,
                        upstream_digest=cur_digest,
                        expected_digest=str(meta.get("digest", "")),
                    )
                )
                eff_pdata = pdata
            else:
                up_dir, up_data = builtin_plugins[pid]
                up_ver = str(up_data.get("version", "1.0.0"))
                up_digest = sha256_dir(up_dir)
                exp_digest = str(meta.get("digest", ""))
                p_key = f"{PROJECT_PLUGINS_REL}/{pid}"
                p_res = old_resolved.get(p_key)
                has_new_dir = (plugins_root / f"{pid}.new").exists()

                if cur_digest == up_digest:
                    pmode = "synced" if (has_new_dir or exp_digest != cur_digest) else "noop"
                elif force or (exp_digest and cur_digest == exp_digest):
                    pmode = "update"
                    actions.append(f"更新内置插件: {p_key} (v{cur_ver} -> v{up_ver})")
                elif p_res and p_res.get("upstream_sha256") == up_digest and p_res.get("merged_sha256") == cur_digest:
                    pmode = "resolved_noop"
                    new_resolved[p_key] = p_res
                elif resolve:
                    pmode = "resolved"
                    new_resolved[p_key] = {"upstream_sha256": up_digest, "merged_sha256": cur_digest}
                    actions.append(f"确认合并插件冲突基线: {p_key}")
                else:
                    pmode = "conflict"
                    conflicts.append(f"内置插件有本地改动: {p_key} -> 生成 {p_key}.new")

                plugin_plans.append(
                    PluginPlan(
                        plugin_id=pid,
                        mode=pmode,
                        source="builtin",
                        current_version=cur_ver,
                        target_version=up_ver if pmode == "update" else cur_ver,
                        upstream_dir=up_dir,
                        current_digest=cur_digest,
                        upstream_digest=up_digest,
                        expected_digest=exp_digest,
                    )
                )
                eff_pdata = up_data if pmode == "update" else pdata

            if isinstance(eff_pdata, dict):
                docker_cfg = (eff_pdata.get("contributions") or {}).get("docker") or {}
                if docker_cfg.get("compose_file"):
                    norm_cf = str(docker_cfg["compose_file"]).strip().replace("\\", "/")
                    while norm_cf.startswith("./"):
                        norm_cf = norm_cf[2:]
                    expected_compose_includes.append(f"../{PROJECT_PLUGINS_REL}/{pid}/{norm_cf}")
                if docker_cfg.get("needs_host_fonts"):
                    needs_host_fonts = True

    expected_compose_includes = sorted(dict.fromkeys(expected_compose_includes))
    sync_status = inspect_plugins_health(dest, kit_version=tpl_version)
    plugin_sync_needed = not sync_status["ok"]
    if sync_status["out_of_sync"]:
        actions.append(f"同步插件技能存根与 {COMPOSE_REL} include 配置")

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        _stage_reference_project(stage, proj, all_bridges)

        # 1. Part A 检查与升级
        cur_agents = agents_path.read_text(encoding="utf-8")
        new_agents = (stage / "AGENTS.md").read_text(encoding="utf-8")
        new_pa = extract_part_a(new_agents)
        assert new_pa is not None
        cur_pa = extract_part_a(cur_agents)
        expected_pa_hash = manifest.get("part_a", {}).get("sha256", "")
        expected_sec0_hash = manifest.get("part_a", {}).get("sec0_sha256", "")
        override_note = manifest.get("part_a", {}).get("override")

        new_sec0_norm = extract_sec0_normalized(new_agents)
        cur_sec0_norm = extract_sec0_normalized(cur_agents)
        new_sec0_hash = sha256_text(new_sec0_norm)
        cur_sec0_hash = sha256_text(cur_sec0_norm)
        new_pa_hash = sha256_text(new_pa[0])

        part_a_mode = "update"
        if cur_pa is None:
            pa_res = old_resolved.get("AGENTS.md")
            pa_upstream_key = f"{new_sec0_hash}:{new_pa_hash}"
            pa_merged_key = sha256_text(cur_agents)
            if force:
                m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", cur_agents, re.DOTALL)
                part_a_mode = "legacy_replace" if m_legacy else "conflict"
            elif pa_res and pa_res.get("upstream_sha256") == pa_upstream_key and pa_res.get("merged_sha256") == pa_merged_key:
                part_a_mode = "resolved_noop"
                new_resolved["AGENTS.md"] = pa_res
            elif resolve:
                part_a_mode = "resolved"
                override_note = override_note or "manual-resolve"
                new_resolved["AGENTS.md"] = {"upstream_sha256": pa_upstream_key, "merged_sha256": pa_merged_key}
            else:
                part_a_mode = "conflict"
        else:
            cur_pa_hash = sha256_text(cur_pa[0])
            pa_matches_new = (cur_pa_hash == new_pa_hash) and (cur_sec0_norm == new_sec0_norm)
            pa_unmodified = (
                bool(expected_pa_hash)
                and (cur_pa_hash == expected_pa_hash)
                and (not expected_sec0_hash or cur_sec0_hash == expected_sec0_hash)
                and not override_note
            )
            pa_res = old_resolved.get("AGENTS.md")
            pa_upstream_key = f"{new_sec0_hash}:{new_pa_hash}"
            pa_merged_key = f"{cur_sec0_hash}:{cur_pa_hash}"
            if pa_matches_new:
                part_a_mode = "noop"
                if force:
                    override_note = None
            elif force or pa_unmodified:
                part_a_mode = "update"
                if force:
                    override_note = None
            elif pa_res and pa_res.get("upstream_sha256") == pa_upstream_key and pa_res.get("merged_sha256") == pa_merged_key:
                part_a_mode = "resolved_noop"
                new_resolved["AGENTS.md"] = pa_res
            elif resolve:
                part_a_mode = "resolved"
                override_note = override_note or "manual-resolve"
                new_resolved["AGENTS.md"] = {"upstream_sha256": pa_upstream_key, "merged_sha256": pa_merged_key}
            else:
                part_a_mode = "conflict"

        if part_a_mode in ("update", "legacy_replace"):
            actions.append("更新 AGENTS.md 文首基线与 Part A 🔒（严格保留 Part B ✏️）")
        elif part_a_mode == "resolved":
            actions.append("确认已人工合并 AGENTS.md Part A 冲突并同步基线")
        elif part_a_mode == "conflict":
            conflicts.append("AGENTS.md Part A 🔒 存在本地修改或标记缺失 -> 已生成 AGENTS.md.part-a.new")

        planned_part_a_new = (new_pa[0] + "\n") if part_a_mode == "conflict" else None

        # 2. 基础受管文件对比（.docker/compose.yml 归一 # KIT:PLUGINS-INCLUDE 区块并保留项目 include 列表）
        old_managed = manifest.get("managed", {})
        file_plans: list[tuple[str, str]] = []
        staged_managed_bytes: dict[str, bytes] = {}
        staged_managed_hashes: dict[str, str] = {}
        for rel in BASE_MANAGED_FILES:
            src_fp = stage / rel
            if not src_fp.is_file():
                continue
            dst_fp = dest / rel
            stage_h = sha256_managed_file(src_fp, rel)
            staged_managed_hashes[rel] = stage_h
            if rel == COMPOSE_REL:
                rendered_compose = apply_compose_plugins_include(
                    src_fp.read_text(encoding="utf-8"),
                    expected_compose_includes,
                )
                target_bytes = rendered_compose.encode("utf-8")
            else:
                target_bytes = src_fp.read_bytes()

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

        # 2b. TOOLS.md 受管区局部升级（保留项目自定义工具区）
        tools_mode = "none"
        tools_dst = dest / "ai_src" / "TOOLS.md"
        tools_stage = stage / "ai_src" / "TOOLS.md"
        cur_tools = ""
        new_tools = tools_stage.read_text(encoding="utf-8")
        new_tm = extract_tools_managed(new_tools)
        planned_tools: str | None = None
        planned_tools_new: str | None = None
        if not tools_dst.is_file():
            tools_mode = "copy"
            planned_tools = new_tools
            actions.append("新增工具索引: ai_src/TOOLS.md")
        else:
            cur_tools = tools_dst.read_text(encoding="utf-8")
            cur_tm = extract_tools_managed(cur_tools)
            if cur_tm is None:
                t_res = old_resolved.get("ai_src/TOOLS.md")
                t_up_h = sha256_text(new_tools)
                t_cur_h = sha256_text(cur_tools)
                if force:
                    tools_mode = "overwrite"
                    planned_tools = new_tools
                    actions.append("更新工具索引受管区: ai_src/TOOLS.md")
                elif t_res and t_res.get("upstream_sha256") == t_up_h and t_res.get("merged_sha256") == t_cur_h:
                    tools_mode = "resolved_noop"
                    new_resolved["ai_src/TOOLS.md"] = t_res
                elif resolve:
                    tools_mode = "resolved"
                    new_resolved["ai_src/TOOLS.md"] = {"upstream_sha256": t_up_h, "merged_sha256": t_cur_h}
                    actions.append("确认合并工具索引冲突基线: ai_src/TOOLS.md")
                else:
                    tools_mode = "conflict"
                    planned_tools_new = new_tools
                    conflicts.append("ai_src/TOOLS.md 缺少 KIT:TOOLS-MANAGED 标记 -> 生成 ai_src/TOOLS.md.new")
            elif new_tm is not None and cur_tm[0] != new_tm[0]:
                tools_mode = "patch"
                planned_tools = cur_tools[: cur_tm[1]] + new_tm[0] + cur_tools[cur_tm[2] :]
                actions.append("更新 ai_src/TOOLS.md 受管工具表（保留项目自定义工具区）")

        # 3. 清理已退役基础受管文件
        remaining_managed_set = set(BASE_MANAGED_FILES)
        remove_plans: list[tuple[str, str]] = []
        for rel, exp_h in old_managed.items():
            if rel in remaining_managed_set:
                continue
            fp = dest / rel
            if not fp.is_file():
                continue
            if force or (exp_h and sha256_file(fp) == exp_h):
                remove_plans.append((rel, "delete"))
                actions.append(f"清理已退役受管文件: {rel}")
            else:
                remove_plans.append((rel, "keep_modified"))

        for _, mig_plan, _ in pending_migrations:
            actions.extend(mig_plan.get("actions", []))

        # 4. 检查 .docker/Dockerfile FROM 基线镜像是否需要同步
        dockerfile_path = dest / ".docker" / "Dockerfile"
        update_dockerfile_from = False
        cur_dockerfile = ""
        planned_dockerfile = ""
        if dockerfile_path.is_file():
            cur_dockerfile = dockerfile_path.read_text(encoding="utf-8")
            m_from = re.search(r"^FROM\s+(common-ai-[a-z0-9-]+:\S+)", cur_dockerfile, re.MULTILINE)
            if m_from and m_from.group(1) != target_base_image:
                update_dockerfile_from = True
                planned_dockerfile = re.sub(
                    r"^FROM\s+common-ai-[a-z0-9-]+:\S+",
                    f"FROM {target_base_image}",
                    cur_dockerfile,
                    count=1,
                    flags=re.MULTILINE,
                )
                actions.append(f"更新 .docker/Dockerfile FROM 基线镜像: {m_from.group(1)} -> {target_base_image}")

        # 5. 检查待新增桥接文件与 Dev Container
        pending_bridges: list[str] = []
        for bk in extra_bridges:
            brel = BRIDGE_SPECS[bk][0]
            if not (dest / brel).is_file():
                pending_bridges.append(bk)
                actions.append(f"新增工具桥接文件: {brel}")

        if add_devcontainer:
            actions.append(f"生成 Dev Container 桥接: {DEVCONTAINER_REL}")

        # 6. 单一真源计算 planned_agents
        header_ver = old_kit_version if (conflicts and old_kit_version) else tpl_version
        planned_agents = _compute_planned_agents(
            cur_agents=cur_agents,
            new_agents=new_agents,
            new_pa=new_pa,
            part_a_mode=part_a_mode,
            header_ver=header_ver,
            target_base_image=target_base_image,
            pending_migrations=pending_migrations,
        )
        if planned_agents != cur_agents and not any("AGENTS.md" in a for a in actions):
            actions.append("更新 AGENTS.md 文首基线或 Part A 内容")

        # 7. 规划 .docker/.env 与最终 applied_migrations
        env_plan = _plan_env(dest, needs_host_fonts=needs_host_fonts)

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
        needs_host_fonts=needs_host_fonts,
        extra_bridges=extra_bridges,
        all_bridges=all_bridges,
        pending_bridges=pending_bridges,
        use_devcontainer=use_devcontainer,
        add_devcontainer=add_devcontainer,
        planned_devcontainer=planned_devcontainer,
        cur_agents=cur_agents,
        new_agents=new_agents,
        planned_agents=planned_agents,
        planned_part_a_new=planned_part_a_new,
        cur_pa=cur_pa,
        new_pa=new_pa,
        part_a_mode=part_a_mode,
        expected_pa_hash=expected_pa_hash,
        expected_sec0_hash=expected_sec0_hash,
        new_pa_hash=new_pa_hash,
        new_sec0_hash=new_sec0_hash,
        override_note=override_note,
        tools_mode=tools_mode,
        cur_tools=cur_tools,
        planned_tools=planned_tools,
        planned_tools_new=planned_tools_new,
        update_dockerfile_from=update_dockerfile_from,
        cur_dockerfile=cur_dockerfile,
        planned_dockerfile=planned_dockerfile,
        file_plans=file_plans,
        staged_managed_bytes=staged_managed_bytes,
        staged_managed_hashes=staged_managed_hashes,
        remove_plans=remove_plans,
        plugin_plans=plugin_plans,
        plugin_sync_needed=plugin_sync_needed,
        expected_compose_includes=expected_compose_includes,
        pending_migrations=pending_migrations,
        final_applied_migrations=final_applied_migrations,
        env_plan=env_plan,
        actions=actions,
        conflicts=conflicts,
        new_resolved=new_resolved,
        info_messages=info_messages,
    )


def _format_unified_diff(
    old_text: str,
    new_text: str,
    fromfile: str,
    tofile: str,
    tofiledate: str = "",
) -> str:
    old_lines = old_text.replace("\r\n", "\n").splitlines()
    new_lines = new_text.replace("\r\n", "\n").splitlines()
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=fromfile,
            tofile=tofile,
            tofiledate=tofiledate,
            lineterm="",
        )
    )
    if not diff_lines:
        return ""
    return "\n".join(diff_lines) + "\n"


def format_upgrade_diffs(plan: UpgradePlan) -> list[str]:
    """基于 UpgradePlan 生成与 apply_upgrade 完全一致的 unified diff 列表。"""
    chunks: list[str] = []

    if plan.part_a_mode == "conflict":
        d_direct = _format_unified_diff(plan.cur_agents, plan.planned_agents, "a/AGENTS.md", "b/AGENTS.md")
        if d_direct:
            chunks.append(d_direct)
        to_note = "[conflict -> AGENTS.md.part-a.new]"
        if plan.cur_pa is not None:
            target_agents = plan.new_agents[: plan.new_pa[2]] + plan.cur_agents[plan.cur_pa[2] :]
            d = _format_unified_diff(plan.cur_agents, target_agents, "a/AGENTS.md", "b/AGENTS.md", to_note)
        else:
            m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", plan.cur_agents, re.DOTALL)
            if m_legacy:
                target_agents = plan.new_agents[: plan.new_pa[2]] + plan.cur_agents[m_legacy.end(1) :]
                d = _format_unified_diff(plan.cur_agents, target_agents, "a/AGENTS.md", "b/AGENTS.md", to_note)
            else:
                d = _format_unified_diff(
                    plan.cur_agents,
                    plan.planned_part_a_new or (plan.new_pa[0] + "\n"),
                    "a/AGENTS.md",
                    "b/AGENTS.md.part-a.new",
                    to_note,
                )
        if d:
            chunks.append(d)
    else:
        d = _format_unified_diff(plan.cur_agents, plan.planned_agents, "a/AGENTS.md", "b/AGENTS.md")
        if d:
            chunks.append(d)

    if plan.tools_mode in ("copy", "overwrite", "patch") and plan.planned_tools is not None:
        from_label = "/dev/null" if plan.tools_mode == "copy" else "a/ai_src/TOOLS.md"
        old_t = "" if plan.tools_mode == "copy" else plan.cur_tools
        d = _format_unified_diff(old_t, plan.planned_tools, from_label, "b/ai_src/TOOLS.md")
        if d:
            chunks.append(d)
    elif plan.tools_mode == "conflict" and plan.planned_tools_new is not None:
        d = _format_unified_diff(
            plan.cur_tools,
            plan.planned_tools_new,
            "a/ai_src/TOOLS.md",
            "b/ai_src/TOOLS.md",
            "[conflict -> ai_src/TOOLS.md.new]",
        )
        if d:
            chunks.append(d)

    if plan.update_dockerfile_from:
        d = _format_unified_diff(
            plan.cur_dockerfile,
            plan.planned_dockerfile,
            "a/.docker/Dockerfile",
            "b/.docker/Dockerfile",
        )
        if d:
            chunks.append(d)

    for rel, mode in plan.file_plans:
        if mode not in ("copy", "overwrite", "conflict"):
            continue
        dst_fp = plan.dest / rel
        to_note = f"[conflict -> {rel}.new]" if mode == "conflict" else ""
        try:
            new_txt = plan.staged_managed_bytes[rel].decode("utf-8")
            old_txt = "" if mode == "copy" else dst_fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            chunks.append(f"Binary files a/{rel} and b/{rel} differ ({mode})\n")
            continue
        from_label = "/dev/null" if mode == "copy" else f"a/{rel}"
        d = _format_unified_diff(old_txt, new_txt, from_label, f"b/{rel}", to_note)
        if d:
            chunks.append(d)

    # 内置插件升级/冲突差异预览
    for pp in plan.plugin_plans:
        if pp.mode not in ("update", "conflict") or pp.upstream_dir is None:
            continue
        cur_pdir = plan.dest / PROJECT_PLUGINS_REL / pp.plugin_id
        cur_files = _collect_dir_files(cur_pdir)
        up_files = _collect_dir_files(pp.upstream_dir)
        to_note = f"[conflict -> {PROJECT_PLUGINS_REL}/{pp.plugin_id}.new]" if pp.mode == "conflict" else ""
        for rel in sorted(set(cur_files) | set(up_files)):
            full_rel = f"{PROJECT_PLUGINS_REL}/{pp.plugin_id}/{rel}"
            try:
                old_txt = cur_files[rel].read_text(encoding="utf-8") if rel in cur_files else ""
                new_txt = up_files[rel].read_text(encoding="utf-8") if rel in up_files else ""
            except UnicodeDecodeError:
                chunks.append(f"Binary files a/{full_rel} and b/{full_rel} differ ({pp.mode})\n")
                continue
            from_label = "/dev/null" if rel not in cur_files else f"a/{full_rel}"
            to_label = "/dev/null" if rel not in up_files else f"b/{full_rel}"
            d = _format_unified_diff(old_txt, new_txt, from_label, to_label, to_note)
            if d:
                chunks.append(d)

    for bk in plan.pending_bridges:
        brel, bcontent = BRIDGE_SPECS[bk]
        d = _format_unified_diff("", bcontent, "/dev/null", f"b/{brel}")
        if d:
            chunks.append(d)

    if plan.add_devcontainer:
        d = _format_unified_diff("", plan.planned_devcontainer, "/dev/null", f"b/{DEVCONTAINER_REL}")
        if d:
            chunks.append(d)

    for rel, mode in plan.remove_plans:
        if mode == "delete":
            chunks.append(f"[DELETE] 将移除已退役受管文件: {rel}\n")
        elif mode == "keep_modified":
            chunks.append(f"[KEEP] 保留本地修改过的已退役受管文件: {rel}\n")

    return chunks


class _RollbackGuard:
    """在写入目标项目前备份原文件与目录树，异常中断时自动完整回滚。"""

    def __init__(self, dest: Path) -> None:
        self.dest = dest
        self._saved: dict[Path, bytes | None] = {}
        self._saved_trees: dict[Path, Path | None] = {}
        self._created_dirs: list[Path] = []
        self._removed_dirs: list[tuple[Path, Path]] = []
        self._backup_tmp = tempfile.TemporaryDirectory(prefix="kit_rollback_")

    def snapshot(self, path: Path) -> None:
        if path in self._saved:
            return
        self._saved[path] = path.read_bytes() if path.is_file() else None

    def snapshot_tree(self, dir_path: Path) -> None:
        if dir_path in self._saved_trees:
            return
        if dir_path.is_dir():
            bk = Path(self._backup_tmp.name) / f"tree_{len(self._saved_trees)}"
            shutil.copytree(dir_path, bk)
            self._saved_trees[dir_path] = bk
        else:
            self._saved_trees[dir_path] = None

    def snapshot_dir_create(self, dir_path: Path) -> None:
        if not dir_path.exists():
            self._created_dirs.append(dir_path)

    def ensure_parent(self, file_path: Path) -> None:
        missing: list[Path] = []
        cur = file_path.parent
        while cur != self.dest and not cur.exists():
            missing.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
        for d in reversed(missing):
            if d not in self._created_dirs:
                self._created_dirs.append(d)
        file_path.parent.mkdir(parents=True, exist_ok=True)

    def snapshot_dir_remove(self, dir_path: Path) -> None:
        if dir_path.is_dir():
            bk = Path(self._backup_tmp.name) / f"dir_{len(self._removed_dirs)}"
            shutil.copytree(dir_path, bk)
            self._removed_dirs.append((dir_path, bk))

    def rollback(self) -> None:
        for orig_dir, bk_dir in reversed(list(self._saved_trees.items())):
            if orig_dir.exists():
                shutil.rmtree(orig_dir, ignore_errors=True)
            if bk_dir is not None and bk_dir.is_dir():
                orig_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(bk_dir, orig_dir)
        for path, data in reversed(list(self._saved.items())):
            if data is None:
                if path.is_file():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        for d in reversed(self._created_dirs):
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
        for orig_dir, bk_dir in reversed(self._removed_dirs):
            if not orig_dir.exists() and bk_dir.is_dir():
                shutil.copytree(bk_dir, orig_dir)
        self._backup_tmp.cleanup()

    def cleanup(self) -> None:
        self._backup_tmp.cleanup()


def apply_upgrade(plan: UpgradePlan) -> int:
    """将 UpgradePlan 原子化落盘（带 _RollbackGuard 异常自动回滚）。"""
    dest = plan.dest
    guard = _RollbackGuard(dest)
    try:
        pending_conflict_paths: list[str] = []

        # 1. AGENTS.md 与 .part-a.new（严格消费 plan.planned_agents，零重复逻辑）
        pa_new_path = dest / "AGENTS.md.part-a.new"
        if plan.part_a_mode == "conflict":
            guard.snapshot(pa_new_path)
            pa_new_path.write_text(plan.planned_part_a_new or (plan.new_pa[0] + "\n"), encoding="utf-8", newline="\n")
            pending_conflict_paths.append("AGENTS.md")
        elif pa_new_path.is_file():
            guard.snapshot(pa_new_path)
            pa_new_path.unlink()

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

        # 4. ai_src/TOOLS.md
        tools_dst = dest / "ai_src" / "TOOLS.md"
        tools_new = dest / "ai_src" / "TOOLS.md.new"
        if plan.tools_mode in ("copy", "overwrite", "patch") and plan.planned_tools is not None:
            guard.snapshot(tools_dst)
            guard.ensure_parent(tools_dst)
            tools_dst.write_text(plan.planned_tools, encoding="utf-8", newline="\n")
        elif plan.tools_mode == "conflict" and plan.planned_tools_new is not None:
            guard.snapshot(tools_new)
            guard.ensure_parent(tools_new)
            tools_new.write_text(plan.planned_tools_new, encoding="utf-8", newline="\n")
            pending_conflict_paths.append("ai_src/TOOLS.md")

        if plan.tools_mode != "conflict" and tools_new.is_file():
            guard.snapshot(tools_new)
            tools_new.unlink()

        # 5. 基础受管文件落盘 / .new 生成与清理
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

        # 6. 内置插件原子升级 / 冲突 .new（本地/第三方插件完整保留）
        plugins_meta: dict[str, dict[str, str]] = {}
        for pp in plan.plugin_plans:
            dst_pdir = dest / PROJECT_PLUGINS_REL / pp.plugin_id
            new_pdir = dest / PROJECT_PLUGINS_REL / f"{pp.plugin_id}.new"
            p_key = f"{PROJECT_PLUGINS_REL}/{pp.plugin_id}"

            if pp.mode == "update" and pp.upstream_dir is not None:
                guard.snapshot_tree(dst_pdir)
                if dst_pdir.exists():
                    shutil.rmtree(dst_pdir)
                shutil.copytree(
                    pp.upstream_dir,
                    dst_pdir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )
                if new_pdir.exists():
                    guard.snapshot_tree(new_pdir)
                    shutil.rmtree(new_pdir)
                plugins_meta[pp.plugin_id] = {
                    "version": pp.target_version,
                    "source": pp.source,
                    "digest": sha256_dir(dst_pdir),
                }
            elif pp.mode == "conflict" and pp.upstream_dir is not None:
                guard.snapshot_tree(new_pdir)
                if new_pdir.exists():
                    shutil.rmtree(new_pdir)
                shutil.copytree(
                    pp.upstream_dir,
                    new_pdir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )
                pending_conflict_paths.append(p_key)
                plugins_meta[pp.plugin_id] = {
                    "version": pp.current_version,
                    "source": pp.source,
                    "digest": pp.expected_digest,
                }
            elif pp.mode in ("resolved", "resolved_noop"):
                if new_pdir.exists():
                    guard.snapshot_tree(new_pdir)
                    shutil.rmtree(new_pdir)
                plugins_meta[pp.plugin_id] = {
                    "version": pp.current_version,
                    "source": pp.source,
                    "digest": pp.upstream_digest,
                }
            else:
                if pp.mode == "synced" and new_pdir.exists():
                    guard.snapshot_tree(new_pdir)
                    shutil.rmtree(new_pdir)
                plugins_meta[pp.plugin_id] = {
                    "version": pp.current_version,
                    "source": pp.source,
                    "digest": sha256_dir(dst_pdir),
                }

        # 7. 移除已退役受管文件并裁剪空父目录
        protected_prune_dirs: set[Path] = {
            dest,
            dest / ".docker",
            dest / ".docker" / "base",
            dest / "ai_src",
            dest / "ai_src" / "lint_checks",
            dest / "ai_docs",
            dest / PROJECT_PLUGINS_REL,
        }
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

        # 9. .docker/.env 统一落盘/清理
        env_fp = dest / DOCKER_ENV_REL
        if plan.env_plan.action == "write":
            guard.snapshot(env_fp)
            guard.ensure_parent(env_fp)
            env_fp.write_text(plan.env_plan.content, encoding="utf-8", newline="\n")
        elif plan.env_plan.action == "delete" and env_fp.is_file():
            guard.snapshot(env_fp)
            env_fp.unlink()

        # 10. 重新同步插件宿主资产（技能存根 + .docker/compose.yml include + 缺失种子/log_tags + .docker/.env）
        guard.snapshot_tree(dest / ".agents")
        guard.snapshot(dest / COMPOSE_REL)
        guard.snapshot(dest / DOCKER_ENV_REL)
        guard.snapshot(dest / "ai_docs" / "log_schema.json")
        for _, pdata in plugins.discover_project_plugins(dest).values():
            for dst_rel in ((pdata.get("contributions") or {}).get("workspace_seeds") or {}).values():
                guard.snapshot(dest / dst_rel)
        sync_project_plugins(dest)

        # 11. 生成并写入最新清单 (schema_version: 2)
        new_manifest = build_manifest(
            dest=dest,
            kit_version=plan.tpl_version,
            kit_commit=plan.kit_commit,
            project_name=plan.project_name,
            project_title=plan.project_title,
            project_desc=plan.project_desc,
            base_image=plan.target_base_image,
            plugins_meta=plugins_meta,
            bridges=plan.all_bridges,
            part_a_override=plan.override_note,
            resolved_conflicts=plan.new_resolved,
            devcontainer=plan.use_devcontainer,
            applied_migrations=plan.final_applied_migrations,
            kit_source=plan.kit_source or None,
        )
        if plan.part_a_mode == "conflict":
            new_manifest["part_a"]["sha256"] = plan.expected_pa_hash
            new_manifest["part_a"]["sec0_sha256"] = plan.expected_sec0_hash
        elif plan.part_a_mode in ("resolved", "resolved_noop"):
            new_manifest["part_a"]["sha256"] = plan.new_pa_hash
            new_manifest["part_a"]["sec0_sha256"] = plan.new_sec0_hash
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

    installed_ids = [pp.plugin_id for pp in plan.plugin_plans]
    print(f"[OK] 升级完成: {dest} -> v{plan.tpl_version} (plugins={installed_ids or ['none']})")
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
    kit_ver = str(raw_manifest.get("kit_version", ""))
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
        "kit_version": plan.old_kit_version,
        "baseline_version": plan.tpl_version,
        "plugins": sorted(pp.plugin_id for pp in plan.plugin_plans),
        "upgrade_status": upgrade_status,
        "sync_status": sync_status,
        "ok": sync_status == "ok",
        "actions": list(plan.actions),
        "conflicts": list(plan.conflicts),
        "pending_conflicts": pending_conflicts,
        "error": None,
    }


def build_parser(prog: str | None = None, *, default_dest: Path | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    if default_dest is None:
        ap.add_argument("--dest", required=True, type=Path, help="目标派生项目目录")
    else:
        ap.add_argument("--dest", default=default_dest, type=Path, help=f"目标派生项目目录（默认 {default_dest}）")
    ap.add_argument(
        "--bridges",
        default="",
        help="可选：补充生成工具桥接文件（现代主流客户端已原生读取 AGENTS.md；可选 claude,gemini 供旧版或串联 CLAUDE.local.md，copilot 仅旧版兼容，亦可传 all）",
    )
    ap.add_argument(
        "--devcontainer",
        action="store_true",
        help="可选：补充生成 .devcontainer/devcontainer.json 复用 .docker/compose.yml",
    )
    ap.add_argument("--adopt", action="store_true", help="接管无 .kit-manifest.json 的存量派生项目")
    ap.add_argument("--allow-dirty", action="store_true", help="允许目标项目在存在未提交 Git 改动时继续升级")
    ap.add_argument("--resolve", action="store_true", help="确认已人工合并 .new / Part A 冲突，将当前合并结果登记为已解决基线并清理 .new")
    ap.add_argument("--force", action="store_true", help="强制覆盖存在本地修改的 Part A、受管文件与内置插件")
    ap.add_argument("--dry-run", action="store_true", help="仅预演变更与冲突，不实际写入目标目录")
    ap.add_argument("--diff", action="store_true", help="输出待更新的 Part A、TOOLS.md、受管文件与内置插件的 unified diff，不写入磁盘")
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

    try:
        plan = plan_upgrade(
            args.dest,
            bridges_raw=args.bridges,
            devcontainer=args.devcontainer,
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
