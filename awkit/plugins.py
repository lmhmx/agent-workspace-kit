#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VS Code 风格自包含插件目录管理与脚手架引擎（单源复用 template/ai_src/lint_checks/_plugin_runtime.py，纯标准库）。"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

from . import common
from .common import (
    COMPOSE_REL,
    DOCKER_ENV_REL,
    MANIFEST_REL,
    resolve_manifest_path,
    write_manifest,
)

# 加载单一真源 _plugin_runtime.py（零重复契约校验/哈希/同步实现）
_plugin_runtime: ModuleType = common.get_plugin_runtime()

_DEFAULT_PLUGINS_DIR = common.PLUGINS_DIR
PLUGINS_DIR = _DEFAULT_PLUGINS_DIR
PROJECT_PLUGINS_REL = "ai_plugins"

PLUGIN_ID_RE = _plugin_runtime.PLUGIN_ID_RE
HOOK_EVENTS = _plugin_runtime.HOOK_EVENTS
RESERVED_COMPOSE_SERVICES = _plugin_runtime.RESERVED_COMPOSE_SERVICES
SKILL_STUB_MARKER = _plugin_runtime.PLUGIN_SKILL_MARKER_PREFIX

# 直接委托单源运行时函数
sha256_dir = _plugin_runtime.sha256_dir
normalize_compose_for_hash = _plugin_runtime.normalize_compose_for_hash
discover_installed_plugins = _plugin_runtime.discover_installed_plugins
check_plugin_conflicts = _plugin_runtime.check_plugin_conflicts
render_plugin_skill_stub = _plugin_runtime.render_plugin_skill_stub
render_compose_plugins_include = _plugin_runtime.render_compose_plugins_include
apply_compose_plugins_include = _plugin_runtime.apply_compose_plugins_include
apply_compose_plugin_blocks = _plugin_runtime.apply_compose_plugin_blocks
expected_plugin_compose_includes = _plugin_runtime.expected_plugin_compose_includes
expected_box_base_image = _plugin_runtime.expected_box_base_image
expected_box_volumes = _plugin_runtime.expected_box_volumes
sync_plugins = _plugin_runtime.sync_plugins
check_plugins_sync_status = _plugin_runtime.check_plugins_sync_status


def _rt() -> ModuleType:
    return common.get_plugin_runtime()


def _resolve_project_kit_version(dest: Path) -> str | None:
    """优先从目标派生项目的 AGENTS.md 或 .kit-manifest.json 解析基线版本，杜绝跨版本校验错位。"""
    rt = _rt()
    agents_p = dest / "AGENTS.md"
    if agents_p.is_file():
        try:
            ver = rt.parse_kit_version_from_agents(agents_p.read_text(encoding="utf-8-sig"))
            if ver:
                return ver
        except OSError:
            pass
    mp = resolve_manifest_path(dest)
    if mp is not None:
        try:
            m_obj = json.loads(mp.read_text(encoding="utf-8-sig"))
            ver = str(m_obj.get("kit_version", "")).strip() if isinstance(m_obj, dict) else ""
            if ver and rt.parse_semver(ver) is not None:
                return ver
        except Exception:
            pass
    try:
        return common.parse_kit_version()
    except Exception:
        return None


def _effective_plugins_dir(plugins_dir: Path | None = None) -> Path:
    if plugins_dir is not None:
        return plugins_dir
    if PLUGINS_DIR != _DEFAULT_PLUGINS_DIR:
        return PLUGINS_DIR
    return common.PLUGINS_DIR


def validate_plugin_dir(
    plugin_dir: Path,
    kit_version: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """委托单源 _plugin_runtime.validate_plugin_dir，默认以当前模板基线校验 requires_kit。"""
    eff_ver = kit_version
    if eff_ver is None:
        try:
            eff_ver = common.parse_kit_version()
        except Exception:
            eff_ver = None
    pdata, errs = _rt().validate_plugin_dir(plugin_dir, kit_version=eff_ver)
    return (pdata if not errs else None), errs


def discover_builtin_plugins(plugins_dir: Path | None = None) -> dict[str, tuple[Path, dict]]:
    """扫描仓库内置 plugins/*/plugin.json 目录（跳过损坏或非对象清单，由校验器单独报告）。"""
    target = _effective_plugins_dir(plugins_dir)
    found: dict[str, tuple[Path, dict]] = {}
    if not target.is_dir():
        return found
    for manifest in sorted(target.glob("*/plugin.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        raw_id = data.get("id")
        pid = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else manifest.parent.name
        found[pid] = (manifest.parent, data)
    return found


def discover_project_plugins(dest: Path) -> dict[str, tuple[Path, dict]]:
    """扫描派生项目 ai_plugins/*/plugin.json 目录（跳过 .new 待合并目录与损坏清单）。"""
    target = dest / PROJECT_PLUGINS_REL
    found: dict[str, tuple[Path, dict]] = {}
    if not target.is_dir():
        return found
    for manifest in sorted(target.glob("*/plugin.json")):
        if manifest.parent.name.endswith(".new"):
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        raw_id = data.get("id")
        pid = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else manifest.parent.name
        found[pid] = (manifest.parent, data)
    return found


def format_plugins_list(
    builtin_plugins: dict[str, tuple[Path, dict]],
    installed_plugins: dict[str, tuple[Path, dict]] | None = None,
    installed_meta: dict[str, dict[str, str]] | None = None,
) -> str:
    lines: list[str] = []
    if installed_plugins is not None:
        lines.append("=== 当前项目已安装插件 (ai_plugins/) ===")
        if not installed_plugins:
            lines.append("  （暂无已安装插件）")
        for pid, (_, pdata) in installed_plugins.items():
            ver = pdata.get("version", "1.0.0")
            src = (installed_meta or {}).get(pid, {}).get("source", "builtin" if pid in builtin_plugins else "local")
            act = pdata.get("activation")
            when = act.get("when", "") if isinstance(act, dict) else ""
            lines.append(f"  - {pid} (v{ver}, {src}): {pdata.get('description', '')}")
            if when:
                lines.append(f"      触发条件: {when}")
        lines.append("")

    lines.append("=== 内置可用插件目录 (plugins/) ===")
    if not builtin_plugins:
        lines.append("  （暂无内置插件）")
    for pid, (_, pdata) in builtin_plugins.items():
        ver = pdata.get("version", "1.0.0")
        mark = " [已安装]" if (installed_plugins is not None and pid in installed_plugins) else ""
        lines.append(f"  - {pid} (v{ver}){mark}: {pdata.get('description', '')}")
    return "\n".join(lines)


def resolve_plugin_specs(
    raw_specs: list[str] | None,
    builtin_plugins: dict[str, tuple[Path, dict]],
) -> list[tuple[str, Path, dict, str]]:
    """解析 --plugins 选择：默认空；支持 none、all、逗号/多次传参、-id 排除、内置插件名与本地插件目录路径。"""
    if not raw_specs:
        return []
    tokens = [tok.strip() for item in raw_specs for tok in item.split(",") if tok.strip()]
    if not tokens:
        return []

    if "none" in tokens:
        if any(t != "none" for t in tokens):
            raise ValueError("不能将 none 与其他插件混用")
        return []

    positives: list[str] = []
    excludes: list[str] = []
    for tok in tokens:
        if tok.startswith("-") and not Path(tok).expanduser().is_dir():
            ex = tok[1:].strip()
            if not ex:
                raise ValueError("非法排除语法 '-'（请指定插件 ID）")
            excludes.append(ex)
        else:
            positives.append(tok)

    selected: list[tuple[str, Path, dict, str]] = []
    seen_ids: set[str] = set()

    def _add_entry(pid: str, pdir: Path, pdata: dict, source_kind: str) -> None:
        if pid in seen_ids:
            return
        seen_ids.add(pid)
        selected.append((pid, pdir, pdata, source_kind))

    if "all" in positives:
        for pid, (pdir, pdata) in builtin_plugins.items():
            _add_entry(pid, pdir, pdata, "builtin")

    for tok in positives:
        if tok == "all":
            continue
        if tok in builtin_plugins:
            pdir, pdata = builtin_plugins[tok]
            _add_entry(tok, pdir, pdata, "builtin")
            continue
        cand = Path(tok).expanduser()
        if cand.is_dir():
            pdata, errs = validate_plugin_dir(cand)
            if errs or pdata is None:
                raise ValueError(f"本地插件校验失败 ({cand}): " + "; ".join(errs))
            _add_entry(pdata["id"], cand.resolve(), pdata, "local")
            continue
        raise ValueError(f"未知插件或无效本地目录: {tok!r}（内置可用: {list(builtin_plugins)}）")

    unknown_ex = [ex for ex in excludes if ex not in builtin_plugins and ex not in seen_ids]
    if unknown_ex:
        raise ValueError(f"排除列表中存在未知插件: {sorted(set(unknown_ex))}")

    exclude_set = set(excludes)
    return [entry for entry in selected if entry[0] not in exclude_set]


def extract_compose_service_images(compose_path: Path) -> list[tuple[str, str]]:
    """从插件 compose_file 解析 (service_name, image) 列表（纯标准库，保留声明顺序）。"""
    if not compose_path.is_file():
        return []
    try:
        lines = compose_path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return []
    in_services = False
    services_indent = 0
    child_indent: int | None = None
    cur_svc: str | None = None
    svc_prop_indent: int | None = None
    results: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_services:
            if re.match(r"^\s*services\s*:\s*(?:#.*)?$", line):
                in_services = True
                services_indent = indent
                child_indent = None
                cur_svc = None
                svc_prop_indent = None
            continue
        if indent <= services_indent:
            in_services = False
            cur_svc = None
            svc_prop_indent = None
            continue
        if child_indent is None:
            child_indent = indent
        if indent == child_indent:
            m_svc = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*:", line)
            cur_svc = m_svc.group(1) if m_svc else None
            svc_prop_indent = None
            continue
        if cur_svc is None:
            continue
        if svc_prop_indent is None:
            svc_prop_indent = indent
        if indent == svc_prop_indent:
            m_img = re.match(r"^\s*image\s*:\s*([^\s#]+)", line)
            if m_img:
                img = m_img.group(1).strip().strip("'\"")
                if img and (cur_svc, img) not in seen_pairs:
                    seen_pairs.add((cur_svc, img))
                    results.append((cur_svc, img))
    return results


def extract_plugin_docker_info(plugin_dir: Path, pdata: dict[str, Any]) -> dict[str, Any]:
    """提取单个插件的容器相关元数据，供 CLI 与项目生成器输出精准构建和重启指引。"""
    docker_cfg = (pdata.get("contributions") or {}).get("docker") or {}
    if not isinstance(docker_cfg, dict):
        docker_cfg = {}
    raw_base = docker_cfg.get("base_image")
    base_image = raw_base.strip() if isinstance(raw_base, str) and raw_base.strip() else ""
    raw_cfile = docker_cfg.get("compose_file")
    compose_file = raw_cfile.strip().replace("\\", "/") if isinstance(raw_cfile, str) and raw_cfile.strip() else ""
    base_services: list[dict[str, str]] = []
    if compose_file:
        cpath, cerr = _rt().resolve_within_dir(plugin_dir, compose_file, "contributions.docker.compose_file")
        if not cerr and cpath is not None and cpath.is_file():
            for svc, img in extract_compose_service_images(cpath):
                base_services.append({"service": svc, "image": img})
    has_req = bool(isinstance(docker_cfg.get("requirements_file"), str) and docker_cfg["requirements_file"].strip())
    has_apt = bool(isinstance(docker_cfg.get("apt_packages_file"), str) and docker_cfg["apt_packages_file"].strip())
    needs_host_fonts = bool(docker_cfg.get("needs_host_fonts", False))
    affects_docker = bool(base_image or compose_file or has_req or has_apt or needs_host_fonts)
    return {
        "affects_docker": affects_docker,
        "base_image": base_image,
        "compose_file": compose_file,
        "base_services": base_services,
        "has_pkg_deps": has_req or has_apt,
        "needs_host_fonts": needs_host_fonts,
    }


class _PluginTxGuard:
    """插件安装/卸载轻量事务回滚守卫（独立于 upgrade_support，避免循环导入）。"""

    def __init__(self, dest: Path) -> None:
        self.dest = dest.resolve()
        self._tmp = tempfile.TemporaryDirectory(prefix="awkit_plugin_tx_")
        self._files: dict[Path, bytes | None] = {}
        self._trees: dict[Path, Path | None] = {}
        self._absent_dirs: list[Path] = []
        self._closed = False

    def _record_absent_parents(self, path: Path) -> None:
        cur = path.parent
        while cur != self.dest and self.dest in cur.parents:
            if not cur.exists() and cur not in self._absent_dirs:
                self._absent_dirs.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent

    def snapshot_file(self, path: Path) -> None:
        p = path.resolve()
        if p in self._files:
            return
        if p.is_file():
            self._files[p] = p.read_bytes()
        else:
            self._files[p] = None
            self._record_absent_parents(p)

    def snapshot_tree(self, dir_path: Path) -> None:
        p = dir_path.resolve()
        if p in self._trees:
            return
        if p.is_dir():
            bk = Path(self._tmp.name) / f"tree_{len(self._trees)}"
            shutil.copytree(p, bk)
            self._trees[p] = bk
        else:
            self._trees[p] = None
            self._record_absent_parents(p)

    def snapshot_host_state(self, seed_rels: list[str] | None = None) -> None:
        for rel in (
            COMPOSE_REL,
            DOCKER_ENV_REL,
            "ai_docs/log_schema.json",
            MANIFEST_REL,
        ):
            self.snapshot_file(self.dest / rel)
        self.snapshot_tree(self.dest / ".agents")
        rt = _rt()
        for dst_rel in seed_rels or []:
            norm_dst, err = rt.safe_rel_posix(dst_rel, "workspace_seeds")
            if not err and norm_dst:
                self.snapshot_file(self.dest / Path(*norm_dst.split("/")))

    def rollback(self) -> None:
        if self._closed:
            return
        try:
            for orig_dir, bk_dir in reversed(list(self._trees.items())):
                if orig_dir.exists():
                    shutil.rmtree(orig_dir, ignore_errors=True)
                if bk_dir is not None and bk_dir.is_dir():
                    orig_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(bk_dir, orig_dir)
            for fp, data in reversed(list(self._files.items())):
                if data is None:
                    if fp.is_file() or fp.is_symlink():
                        fp.unlink(missing_ok=True)
                else:
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_bytes(data)
            for d in sorted(self._absent_dirs, key=lambda x: len(x.parts), reverse=True):
                if d.is_dir():
                    try:
                        if not any(d.iterdir()):
                            d.rmdir()
                    except OSError:
                        pass
        finally:
            self.cleanup()

    def cleanup(self) -> None:
        if not self._closed:
            self._closed = True
            self._tmp.cleanup()

    def __enter__(self) -> _PluginTxGuard:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc_type is not None:
            self.rollback()
        else:
            self.cleanup()
        return False


def _collect_seed_targets(*pdata_items: dict[str, Any]) -> list[str]:
    targets: list[str] = []
    for pdata in pdata_items:
        if not isinstance(pdata, dict):
            continue
        seeds = (pdata.get("contributions") or {}).get("workspace_seeds") or {}
        if isinstance(seeds, dict):
            for dst_rel in seeds.values():
                if isinstance(dst_rel, str) and dst_rel.strip():
                    targets.append(dst_rel)
    return targets


def _flatten_runtime_errors(err_map: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for name, items in sorted(err_map.items()):
        if name.endswith(".new"):
            continue
        for item in items:
            if name.startswith("_") or item.startswith(name):
                out.append(item)
            else:
                out.append(f"{name}: {item}")
    return out


def inspect_plugins_health(dest: Path, *, kit_version: str | None = None) -> dict[str, Any]:
    """只读聚合项目插件契约、冲突与宿主同步状态（委托单源 _plugin_runtime，按目标项目版本校验）。"""
    rt = _rt()
    eff_ver = kit_version or _resolve_project_kit_version(dest)
    valid_map, err_map = rt.discover_installed_plugins(dest, kit_version=eff_ver)
    errors = _flatten_runtime_errors(err_map)
    errors.extend(rt.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in sorted(valid_map.items())]))
    out_of_sync = rt.check_plugins_sync_status(dest, kit_version=eff_ver)
    includes = rt.expected_plugin_compose_includes(valid_map)
    return {
        "ok": not errors and not out_of_sync,
        "plugins": sorted(valid_map.keys()),
        "errors": errors,
        "out_of_sync": out_of_sync,
        "compose_includes": includes,
    }


def sync_project_plugins(dest: Path, *, kit_version: str | None = None) -> dict[str, Any]:
    """委托单源 _plugin_runtime.sync_plugins 一次完成技能存根/.docker/compose.yml/种子/log_tags 与 .docker/.env 同步。"""
    dest = dest.resolve()
    rt = _rt()
    kit_ver = kit_version or _resolve_project_kit_version(dest)
    rt_res = rt.sync_plugins(dest, kit_version=kit_ver)
    valid_map, _ = rt.discover_installed_plugins(dest, kit_version=kit_ver)
    errors = _flatten_runtime_errors(rt_res.get("errors", {}))
    for ce in rt.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in sorted(valid_map.items())]):
        if ce not in errors:
            errors.append(ce)
    env_updated = bool(rt_res.get("docker_env_updated", False))
    return {
        "ok": not errors,
        "plugins": list(rt_res.get("plugins", [])),
        "errors": errors,
        "written_skills": list(rt_res.get("skills_written", [])),
        "removed_skills": list(rt_res.get("skills_removed", [])),
        "compose_updated": bool(rt_res.get("compose_updated", False)),
        "compose_includes": list(rt_res.get("compose_includes", [])),
        "box_base_image": str(rt_res.get("box_base_image", "")),
        "copied_seeds": list(rt_res.get("seeds_copied", [])),
        "log_tags_added": list(rt_res.get("log_tags_added", [])),
        "env_updated": env_updated,
        "docker_env_updated": env_updated,
    }


def _iter_plugin_files(root: Path) -> dict[str, Path]:
    """收集插件目录内所有有效文件（排除 __pycache__/pyc/pyo），返回 {rel_posix: abs_path}。"""
    files: dict[str, Path] = {}
    if not root.is_dir():
        return files
    for fp in root.rglob("*"):
        if not fp.is_file() and not fp.is_symlink():
            continue
        rel_parts = fp.relative_to(root).parts
        if "__pycache__" in rel_parts or fp.suffix.lower() in (".pyc", ".pyo"):
            continue
        files[fp.relative_to(root).as_posix()] = fp
    return files


def sync_plugin_dir_in_place(src_dir: Path, dst_dir: Path) -> None:
    """按文件级增量同步插件目录：未改动文件原样保留（避免 Windows CRLF->LF 产生 Git 假改动），仅更新变更/新增文件并清理废弃项。"""
    if not dst_dir.exists() or dst_dir.is_symlink() or not dst_dir.is_dir():
        if dst_dir.is_symlink() or dst_dir.is_file():
            dst_dir.unlink()
        shutil.copytree(
            src_dir,
            dst_dir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        return

    src_files = _iter_plugin_files(src_dir)
    dst_files = _iter_plugin_files(dst_dir)

    # 1. 清理上游已删除的废弃文件（含已失效符号链接）
    for rel, dst_fp in sorted(dst_files.items()):
        if rel not in src_files:
            dst_fp.unlink(missing_ok=True)

    # 2. 清理上游不再存在的空目录（从深到浅，忽略 __pycache__ 后裁剪）
    src_dirs: set[Path] = {dst_dir}
    for rel in src_files:
        cur = (dst_dir / Path(*rel.split("/"))).parent
        while cur != dst_dir and dst_dir in cur.parents:
            src_dirs.add(cur)
            cur = cur.parent
    existing_dirs = sorted(
        (d for d in dst_dir.rglob("*") if d.is_dir() and not d.is_symlink()),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    for d in existing_dirs:
        if d.name == "__pycache__":
            shutil.rmtree(d, ignore_errors=True)
            continue
        if d not in src_dirs:
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    # 3. 按归一内容摘要比对：内容一致则跳过不触碰磁盘文件；否则原地写入
    for rel, src_fp in sorted(src_files.items()):
        dst_fp = dst_dir / Path(*rel.split("/"))
        if dst_fp.exists() and not dst_fp.is_symlink() and dst_fp.is_file():
            if common.sha256_file(src_fp) == common.sha256_file(dst_fp):
                continue
        if dst_fp.is_dir() and not dst_fp.is_symlink():
            shutil.rmtree(dst_fp)
        elif dst_fp.is_symlink():
            dst_fp.unlink()
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_fp, dst_fp)


def _copy_plugin_dir(src_dir: Path, dst_dir: Path) -> None:
    sync_plugin_dir_in_place(src_dir, dst_dir)


def install_plugin(dest: Path, spec: str, *, force: bool = False) -> tuple[str, dict[str, Any]]:
    """原子安装内置插件或本地插件目录至 dest/ai_plugins/<id>/，同步技能/.docker/compose.yml 并更新清单。"""
    dest = dest.resolve()
    if not dest.is_dir():
        raise ValueError(f"目标项目目录不存在: {dest}")

    raw_spec = spec.strip()
    if not raw_spec or raw_spec in ("none", "all") or (raw_spec.startswith("-") and not Path(raw_spec).expanduser().is_dir()):
        raise ValueError(f"请指定单个内置插件名或本地插件目录路径: {spec!r}")

    builtin = discover_builtin_plugins()
    if raw_spec in builtin:
        src_dir, _ = builtin[raw_spec]
        source_kind = "builtin"
    else:
        cand = Path(raw_spec).expanduser()
        if not cand.is_dir():
            raise ValueError(f"未找到内置插件或本地目录: {raw_spec!r}（内置可用: {list(builtin)}）")
        src_dir = cand.resolve()
        source_kind = "local"

    proj_kit_ver = _resolve_project_kit_version(dest)
    pdata, errs = validate_plugin_dir(src_dir, kit_version=proj_kit_ver)
    if errs or pdata is None:
        raise ValueError("插件契约校验失败:\n" + "\n".join(f"  - {e}" for e in errs))

    pid = pdata["id"]
    target_dir = dest / PROJECT_PLUGINS_REL / pid
    src_resolved = src_dir.resolve()
    target_resolved = target_dir.resolve()
    if src_resolved == target_resolved:
        raise ValueError(
            f"源插件目录与目标安装目录相同，禁止原地覆盖重装 ({target_dir})；"
            f"如需重新同步已安装插件请使用 `awkit plugin sync --dest {dest}`"
        )
    if target_resolved in src_resolved.parents or src_resolved in target_resolved.parents:
        raise ValueError(f"源插件目录与目标安装目录存在包含关系，禁止安装: {src_resolved} <-> {target_resolved}")
    if target_dir.exists() and not force:
        raise ValueError(f"插件 {pid!r} 已存在于 {target_dir}（如需覆盖请追加 --force）")

    rt = _rt()
    existing_valid, existing_err_map = rt.discover_installed_plugins(dest, kit_version=proj_kit_ver)
    other_plugins = [(ep_id, ep_dir, ep_data) for ep_id, (ep_dir, ep_data) in sorted(existing_valid.items()) if ep_id != pid]
    conflict_errs = rt.check_plugin_conflicts([*other_plugins, (pid, src_dir, pdata)])
    if conflict_errs:
        raise ValueError("插件冲突检测失败:\n" + "\n".join(f"  - {e}" for e in conflict_errs))

    seed_rels = _collect_seed_targets(pdata, *(ep_data for _, _, ep_data in other_plugins))
    with _PluginTxGuard(dest) as tx:
        tx.snapshot_tree(target_dir)
        tx.snapshot_host_state(seed_rels=seed_rels)

        target_dir.parent.mkdir(parents=True, exist_ok=True)
        _copy_plugin_dir(src_dir, target_dir)

        sync_res = sync_project_plugins(dest, kit_version=proj_kit_ver)
        if sync_res["errors"]:
            raise ValueError("插件同步失败:\n" + "\n".join(f"  - {e}" for e in sync_res["errors"]))

        digest = rt.sha256_dir(target_dir)
        manifest_fp = resolve_manifest_path(dest)
        if manifest_fp is not None:
            manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
            manifest.setdefault("plugins", {})[pid] = {
                "version": str(pdata["version"]),
                "source": source_kind,
                "digest": digest,
            }
            write_manifest(dest, manifest)

        docker_info = extract_plugin_docker_info(target_dir, pdata)

    return pid, {
        "id": pid,
        "version": str(pdata["version"]),
        "source": source_kind,
        "digest": digest,
        "existing_warnings": _flatten_runtime_errors(existing_err_map),
        "sync": sync_res,
        "docker_info": docker_info,
    }


def remove_plugin(dest: Path, plugin_id: str, *, force: bool = False) -> dict[str, Any]:
    """卸载项目 ai_plugins/<id>/，清理自动生成技能存根与 .docker/compose.yml 插件编排区块，保留用户种子数据并更新清单。"""
    dest = dest.resolve()
    if not dest.is_dir():
        raise ValueError(f"目标项目目录不存在: {dest}")
    pid = plugin_id.strip()
    if not _rt().PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID: {plugin_id!r}")

    target_dir = dest / PROJECT_PLUGINS_REL / pid
    if not target_dir.is_dir():
        raise ValueError(f"插件 {pid!r} 未安装于 {dest / PROJECT_PLUGINS_REL}")

    manifest_fp = resolve_manifest_path(dest)
    manifest: dict | None = None
    if manifest_fp is not None:
        try:
            manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
        except Exception:
            manifest = None

    if manifest is not None and not force:
        exp_digest = (manifest.get("plugins") or {}).get(pid, {}).get("digest", "")
        if exp_digest and _rt().sha256_dir(target_dir) != exp_digest:
            raise ValueError(f"插件 {pid!r} 存在本地改动，拒绝卸载（如需强制卸载请追加 --force）")

    docker_info: dict[str, Any] = {
        "affects_docker": False,
        "base_image": "",
        "compose_file": "",
        "base_services": [],
        "has_pkg_deps": False,
        "needs_host_fonts": False,
    }
    preserved_seeds: list[str] = []
    pj = target_dir / "plugin.json"
    if pj.is_file():
        try:
            pdata = json.loads(pj.read_text(encoding="utf-8-sig"))
            if isinstance(pdata, dict):
                docker_info = extract_plugin_docker_info(target_dir, pdata)
                for dst_rel in ((pdata.get("contributions") or {}).get("workspace_seeds") or {}).values():
                    if (dest / dst_rel).exists():
                        preserved_seeds.append(Path(str(dst_rel).replace("\\", "/")).as_posix())
        except Exception:
            pass

    proj_kit_ver = _resolve_project_kit_version(dest)
    existing_valid, _ = _rt().discover_installed_plugins(dest, kit_version=proj_kit_ver)
    remaining_seed_rels = _collect_seed_targets(
        *(ep_data for ep_id, (_, ep_data) in sorted(existing_valid.items()) if ep_id != pid)
    )
    new_dir = dest / PROJECT_PLUGINS_REL / f"{pid}.new"

    with _PluginTxGuard(dest) as tx:
        tx.snapshot_tree(target_dir)
        tx.snapshot_tree(new_dir)
        tx.snapshot_host_state(seed_rels=remaining_seed_rels)

        shutil.rmtree(target_dir)
        if new_dir.is_dir():
            shutil.rmtree(new_dir)

        sync_res = sync_project_plugins(dest, kit_version=proj_kit_ver)

        if manifest is not None:
            manifest.setdefault("plugins", {}).pop(pid, None)
            if isinstance(manifest.get("resolved_conflicts"), dict):
                manifest["resolved_conflicts"].pop(f"{PROJECT_PLUGINS_REL}/{pid}", None)
            write_manifest(dest, manifest)

    return {
        "id": pid,
        "removed": True,
        "preserved_seeds": sorted(set(preserved_seeds)),
        "sync": sync_res,
        "docker_info": docker_info,
    }


def scaffold_new_plugin(
    plugin_id: str,
    dest: Path,
    *,
    name: str = "",
    with_check: bool = False,
    with_hook: bool = False,
    with_docker: bool = False,
    install: bool = False,
) -> dict[str, Any]:
    """按 Plugin Contract v1 生成开箱即用的第三方插件骨架；支持 --install 直接落盘至项目 ai_plugins/<id>/。"""
    rt = _rt()
    pid = plugin_id.strip()
    if not rt.PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID {plugin_id!r}（须匹配 {rt.PLUGIN_ID_RE.pattern}）")

    dest_res = dest.resolve()
    if not dest_res.is_dir():
        raise ValueError(f"目标目录不存在: {dest_res}")

    is_project = (dest_res / COMPOSE_REL).is_file() or (dest_res / MANIFEST_REL).is_file()
    if install and not is_project:
        raise ValueError(
            f"--install 仅支持在派生项目根目录使用（未检测到 {COMPOSE_REL} 或 {MANIFEST_REL}）: {dest_res}"
        )

    target_dir = (dest_res / PROJECT_PLUGINS_REL / pid) if install else (dest_res / pid)
    if target_dir.exists():
        raise ValueError(f"目标插件目录已存在: {target_dir}")

    safe_id = pid.replace("-", "_")
    check_name = f"{safe_id}_check" if safe_id == "governance" else safe_id
    display_name = name.strip() if name and name.strip() else pid
    when_text = f"执行与 {display_name}（{pid}）相关的任务时触发。"

    contributions: dict[str, Any] = {}
    if with_check:
        contributions["checks"] = {
            "dir": "checks",
            "enable": [check_name],
            "default_options": {},
        }
    if with_hook:
        hook_rel = f"scripts/hook_{safe_id}.py"
        contributions["hooks"] = {
            "pre-edit": hook_rel,
        }
        contributions["tools"] = [
            {
                "scenario": f"自测 {display_name} 运行时钩子",
                "script": hook_rel,
                "summary": f"{display_name} pre-edit 钩子脚本（由 ai_src/hook_bus.py 调度）",
                "usage": f"python ai_plugins/{pid}/{hook_rel} pre-edit --path src/example.py",
            }
        ]
    if with_docker:
        contributions["docker"] = {
            "requirements_file": "requirements.txt",
            "needs_host_fonts": False,
        }

    manifest_obj: dict[str, Any] = {
        "schema_version": 1,
        "id": pid,
        "name": display_name,
        "version": "0.1.0",
        "requires_kit": f">={common.parse_kit_version()}",
        "description": f"{display_name} 自定义插件",
        "activation": {
            "when": when_text,
            "skill": "SKILL.md",
        },
    }
    if contributions:
        manifest_obj["contributions"] = contributions

    skill_lines = [
        "---",
        f"name: {pid}",
        f'description: "{when_text.replace(chr(34), chr(92) + chr(34))}"',
        "---",
        "",
        f"# {display_name} (`{pid}`)",
        "",
        "## 适用场景",
        "",
        f"- {when_text}",
        "",
        "## 使用方式",
        "",
        f"- 按需编辑 `ai_plugins/{pid}/plugin.json` 与本文件补充工作流细则。",
    ]
    if with_check:
        skill_lines.append(f"- 质检模块：`python ai_src/lint.py --only {check_name}`")
    if with_hook:
        skill_lines.append(f"- 运行时钩子：由 `python ai_src/hook_bus.py pre-edit` 自动调度 `scripts/hook_{safe_id}.py`。")
    if with_docker:
        skill_lines.append(
            "- 容器依赖：在 `requirements.txt` 增补 Python 包后执行 `docker compose -f .docker/compose.yml up -d --build`。"
        )
    skill_txt = "\n".join(skill_lines) + "\n"

    created_files: list[str] = []
    try:
        target_dir.mkdir(parents=True, exist_ok=False)
        (target_dir / "plugin.json").write_text(
            json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append("plugin.json")

        (target_dir / "SKILL.md").write_text(skill_txt, encoding="utf-8", newline="\n")
        created_files.append("SKILL.md")

        if with_check:
            chk_fp = target_dir / "checks" / f"check_{safe_id}.py"
            chk_fp.parent.mkdir(parents=True, exist_ok=True)
            chk_fp.write_text(
                "#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                f'"""{display_name} 自定义质检模块。"""\n'
                "from __future__ import annotations\n\n"
                "from lint_checks import LintContext\n\n"
                f'NAME = "{check_name}"\n'
                f'DESCRIPTION = "{display_name} 自定义检查"\n\n\n'
                "def run(ctx: LintContext) -> tuple[list[str], list[str]]:\n"
                "    del ctx\n"
                "    return [], []\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append(f"checks/check_{safe_id}.py")

        if with_hook:
            hook_fp = target_dir / "scripts" / f"hook_{safe_id}.py"
            hook_fp.parent.mkdir(parents=True, exist_ok=True)
            hook_fp.write_text(
                "#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                f'"""{display_name} 自定义运行时钩子脚本（由 ai_src/hook_bus.py 调度，消费归一化 _awkit 负载）。"""\n'
                "from __future__ import annotations\n\n"
                "import argparse\n"
                "import importlib.util\n"
                "import json\n"
                "import os\n"
                "import sys\n"
                "from pathlib import Path\n"
                "from types import ModuleType\n\n\n"
                "def _load_hook_utils(root: Path | None = None) -> ModuleType | None:\n"
                '    existing = sys.modules.get("hook_utils")\n'
                "    if existing is not None:\n"
                "        return existing\n"
                "    sp = Path(__file__).resolve()\n"
                "    candidates: list[Path] = []\n"
                "    if root is not None:\n"
                '        candidates.append(root / "ai_src" / "hook_utils.py")\n'
                "    if len(sp.parents) >= 4:\n"
                '        candidates.append(sp.parents[3] / "ai_src" / "hook_utils.py")\n'
                '    candidates.append(Path.cwd() / "ai_src" / "hook_utils.py")\n'
                "    for cand in candidates:\n"
                "        if cand.is_file():\n"
                '            spec = importlib.util.spec_from_file_location("hook_utils", cand)\n'
                "            if spec is not None and spec.loader is not None:\n"
                "                mod = importlib.util.module_from_spec(spec)\n"
                '                sys.modules["hook_utils"] = mod\n'
                "                spec.loader.exec_module(mod)\n"
                "                return mod\n"
                "    try:\n"
                "        import hook_utils as mod  # type: ignore[import-not-found]\n"
                "        return mod\n"
                "    except ImportError:\n"
                "        return None\n\n\n"
                "def _read_stdin_fallback(wait_ms: int = 150) -> str:\n"
                "    stream = sys.stdin\n"
                "    if stream is None or stream.closed:\n"
                '        return ""\n'
                "    try:\n"
                "        if stream.isatty():\n"
                '            return ""\n'
                "        fd = stream.fileno()\n"
                "    except Exception:\n"
                '        return ""\n'
                '    if os.name == "nt":\n'
                "        import ctypes\n"
                "        from ctypes import wintypes\n"
                "        import msvcrt\n"
                "        import time\n\n"
                "        try:\n"
                "            handle = msvcrt.get_osfhandle(fd)\n"
                "        except OSError:\n"
                '            return ""\n'
                '        k32 = ctypes.WinDLL("kernel32", use_last_error=True)\n'
                "        k32.GetFileType.argtypes = [wintypes.HANDLE]\n"
                "        k32.GetFileType.restype = wintypes.DWORD\n"
                "        k32.PeekNamedPipe.argtypes = [\n"
                "            wintypes.HANDLE,\n"
                "            wintypes.LPVOID,\n"
                "            wintypes.DWORD,\n"
                "            ctypes.POINTER(wintypes.DWORD),\n"
                "            ctypes.POINTER(wintypes.DWORD),\n"
                "            ctypes.POINTER(wintypes.DWORD),\n"
                "        ]\n"
                "        k32.PeekNamedPipe.restype = wintypes.BOOL\n"
                "        ftype = k32.GetFileType(wintypes.HANDLE(handle))\n"
                "        if ftype != 1:\n"
                "            if ftype != 3:\n"
                '                return ""\n'
                "            avail = wintypes.DWORD(0)\n"
                "            deadline = time.monotonic() + max(0, wait_ms) / 1000.0\n"
                "            while True:\n"
                "                if not k32.PeekNamedPipe(wintypes.HANDLE(handle), None, 0, None, ctypes.byref(avail), None):\n"
                '                    return ""\n'
                "                if avail.value > 0:\n"
                "                    break\n"
                "                if time.monotonic() >= deadline:\n"
                '                    return ""\n'
                "                time.sleep(0.005)\n"
                "    else:\n"
                "        import select\n"
                "        import stat\n\n"
                "        try:\n"
                "            mode = os.fstat(fd).st_mode\n"
                "        except OSError:\n"
                '            return ""\n'
                "        if stat.S_ISCHR(mode):\n"
                '            return ""\n'
                "        if not stat.S_ISREG(mode):\n"
                "            try:\n"
                "                ready, _, _ = select.select([fd], [], [], max(0, wait_ms) / 1000.0)\n"
                "            except (OSError, ValueError):\n"
                '                return ""\n'
                "            if not ready:\n"
                '                return ""\n'
                "    try:\n"
                '        buf = getattr(stream, "buffer", None)\n'
                "        if buf is not None:\n"
                "            raw_bytes = buf.read()\n"
                '            return raw_bytes.decode("utf-8-sig", errors="replace") if raw_bytes else ""\n'
                '        return stream.read() or ""\n'
                "    except Exception:\n"
                '        return ""\n\n\n'
                "def _read_payload(root: Path | None = None, *, skip_stdin: bool = False) -> dict:\n"
                "    if skip_stdin:\n"
                "        return {}\n"
                "    hu = _load_hook_utils(root)\n"
                "    raw = (hu.read_stdin_text(wait_ms=150) if hu is not None else _read_stdin_fallback(wait_ms=150)).strip()\n"
                "    if not raw:\n"
                "        return {}\n"
                "    try:\n"
                "        obj = json.loads(raw)\n"
                "        return obj if isinstance(obj, dict) else {}\n"
                "    except Exception:\n"
                "        return {}\n\n\n"
                "def main(argv: list[str] | None = None) -> int:\n"
                "    ap = argparse.ArgumentParser(description=__doc__)\n"
                '    ap.add_argument("event", choices=("session-start", "pre-edit", "pre-bash", "stop"))\n'
                '    ap.add_argument("--root", default=".")\n'
                '    ap.add_argument("--format", default="auto")\n'
                '    ap.add_argument("--path", default="")\n'
                '    ap.add_argument("--cmd", default="")\n'
                "    args = ap.parse_args(argv)\n"
                "    root = Path(args.root).resolve()\n"
                "    hu = _load_hook_utils(root)\n"
                "    if hu is not None:\n"
                "        hu.configure_stdio()\n"
                '    skip_stdin = bool(args.path or args.cmd) and os.environ.get("AWKIT_HOOK_BUS_ACTIVE") != "1"\n'
                "    payload = _read_payload(root, skip_stdin=skip_stdin)\n"
                '    aw = payload.get("_awkit") if isinstance(payload.get("_awkit"), dict) else {}\n'
                '    target_rel = str(aw.get("rel_path") or args.path or "")\n'
                '    command = str(aw.get("command") or args.cmd or "")\n'
                "    # 示例：命中自定义拦截条件时向 stderr 输出原因并 return 2\n"
                "    del target_rel, command\n"
                "    return 0\n\n\n"
                'if __name__ == "__main__":\n'
                "    raise SystemExit(main())\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append(f"scripts/hook_{safe_id}.py")

        if with_docker:
            req_fp = target_dir / "requirements.txt"
            req_fp.write_text(
                f"# {pid} 插件 Python 依赖（由 .docker/Dockerfile 自动合并进 box 镜像）\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append("requirements.txt")

        proj_ver = _resolve_project_kit_version(dest_res) if install else None
        pdata, errs = validate_plugin_dir(target_dir, kit_version=proj_ver)
        if errs or pdata is None:
            raise ValueError("生成的插件骨架未通过契约校验:\n" + "\n".join(f"  - {e}" for e in errs))

        sync_res: dict[str, Any] | None = None
        if install:
            existing_valid, _ = rt.discover_installed_plugins(dest_res, kit_version=proj_ver)
            conflict_errs = rt.check_plugin_conflicts(
                [(ep_id, ep_dir, ep_data) for ep_id, (ep_dir, ep_data) in sorted(existing_valid.items())]
            )
            if conflict_errs:
                raise ValueError("新插件与项目既有插件存在冲突:\n" + "\n".join(f"  - {e}" for e in conflict_errs))
            seed_rels = _collect_seed_targets(*(ep_data for _, (_, ep_data) in sorted(existing_valid.items())))
            with _PluginTxGuard(dest_res) as tx:
                tx.snapshot_host_state(seed_rels=seed_rels)
                sync_res = sync_project_plugins(dest_res, kit_version=proj_ver)
                if sync_res["errors"]:
                    raise ValueError("插件同步失败:\n" + "\n".join(f"  - {e}" for e in sync_res["errors"]))
                manifest_fp = resolve_manifest_path(dest_res)
                if manifest_fp is not None:
                    manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
                    manifest.setdefault("plugins", {})[pid] = {
                        "version": str(pdata["version"]),
                        "source": "local",
                        "digest": rt.sha256_dir(target_dir),
                    }
                    write_manifest(dest_res, manifest)
    except BaseException:
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        raise

    return {
        "id": pid,
        "path": str(target_dir),
        "version": str(manifest_obj["version"]),
        "digest": rt.sha256_dir(target_dir),
        "files": created_files,
        "installed": bool(install),
        "sync": sync_res,
    }
