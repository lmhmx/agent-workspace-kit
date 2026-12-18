#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""升级引擎共享数据结构、存量反推、Unified Diff 渲染与异常自动回滚守卫（纯标准库）。"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import common
from .common import BRIDGE_SPECS, COMPOSE_REL, DEVCONTAINER_REL, NAME_RE, splice_agents_managed
from .plugins import PROJECT_PLUGINS_REL


class PlanError(RuntimeError):
    """升级规划阶段的校验或准备错误（不触碰目标目录）。"""


@dataclass
class EnvPlan:
    """机器本地 .docker/.env 的就地同步计划（保留注释与自定义键，绝不删除文件）。"""

    action: str = "noop"  # "noop" | "write"
    content: str = ""
    fonts_dir: str | None = None
    remove_fonts_dir: bool = False
    uid_gid: tuple[int, int] | None = None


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
    use_docker: bool
    enable_docker_now: bool
    staged_docker_seeds: dict[str, bytes]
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
            or self.enable_docker_now
            or self.plugin_sync_needed
            or self.manifest.get("upgrade_status") == "pending_merge"
            or self.manifest.get("kit_version") != self.tpl_version
        )


def _infer_legacy_project(dest: Path, builtin_plugins: dict[str, tuple[Path, dict]]) -> dict:
    agents_path = dest / "AGENTS.md"
    if not agents_path.is_file():
        raise FileNotFoundError(f"无法在目标目录找到 AGENTS.md: {dest}")
    agents_txt = agents_path.read_text(encoding="utf-8-sig")

    m_name = re.search(r"\*\*项目名称\*\*：`([^`]+)`（([^）]+)）", agents_txt)
    m_desc = re.search(r"\*\*项目介绍\*\*：([^\n]+)", agents_txt)
    readme_path = dest / "README.md"
    readme_txt = readme_path.read_text(encoding="utf-8-sig") if readme_path.is_file() else ""
    if not m_name and readme_txt:
        m_rname = re.search(r"\*\*项目名称\*\*：`([^`]+)`", readme_txt)
        m_rtitle = re.search(r"^#\s+(.+)$", readme_txt, re.MULTILINE)
        raw_name = m_rname.group(1).strip() if m_rname else dest.name
        title = m_rtitle.group(1).strip() if m_rtitle else raw_name
    else:
        raw_name = m_name.group(1) if m_name else dest.name
        title = m_name.group(2) if m_name else raw_name
    name = (
        raw_name
        if NAME_RE.match(raw_name)
        else (re.sub(r"[^a-z0-9_-]+", "-", raw_name.lower()).strip("-_") or "adopted_proj")
    )

    if not m_desc and readme_txt:
        m_rdesc = re.search(r"^>\s+(.+)$", readme_txt, re.MULTILINE)
        desc = m_rdesc.group(1).strip() if m_rdesc else "待补充项目一句话介绍。"
    else:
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

    has_docker = (dest / COMPOSE_REL).is_file()
    return {
        "schema_version": 2,
        "kit_version": inferred_ver,
        "kit_commit": "adopted",
        "docker": has_docker,
        "project": {
            "name": name,
            "title": title,
            "desc": desc,
            "base_image": common.parse_base_image() if has_docker else "",
        },
        "plugins": inferred_plugins,
        "bridges": [],
        "devcontainer": (dest / DEVCONTAINER_REL).is_file(),
        "applied_migrations": [],
        "part_a": {"sha256": "", "sec0_sha256": "", "override": None},
        "managed": {},
        "resolved_conflicts": {},
    }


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
            target_agents = splice_agents_managed(plan.cur_agents, plan.new_agents, plan.new_pa, plan.cur_pa)
            d = _format_unified_diff(plan.cur_agents, target_agents, "a/AGENTS.md", "b/AGENTS.md", to_note)
        else:
            m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", plan.cur_agents, re.DOTALL) or re.search(
                r"(# Part A.*)\Z", plan.cur_agents, re.DOTALL
            )
            if m_legacy:
                target_agents = splice_agents_managed(
                    plan.cur_agents,
                    plan.new_agents,
                    plan.new_pa,
                    (m_legacy.group(1), m_legacy.start(1), m_legacy.end(1)),
                )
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
            new_txt = plan.staged_managed_bytes[rel].decode("utf-8-sig")
            old_txt = "" if mode == "copy" else dst_fp.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            chunks.append(f"Binary files a/{rel} and b/{rel} differ ({mode})\n")
            continue
        from_label = "/dev/null" if mode == "copy" else f"a/{rel}"
        d = _format_unified_diff(old_txt, new_txt, from_label, f"b/{rel}", to_note)
        if d:
            chunks.append(d)

    if plan.enable_docker_now:
        for rel, raw_bytes in plan.staged_docker_seeds.items():
            try:
                new_txt = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                chunks.append(f"Binary files /dev/null and b/{rel} differ (copy)\n")
                continue
            d = _format_unified_diff("", new_txt, "/dev/null", f"b/{rel}")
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
