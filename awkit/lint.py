#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用模块化项目只读质检（lint）与开工状态快照（brief）调度器（纯标准库）。

核心不变量：
- 始终加载内置 `awkit/lint_checks/check_governance.py`（名称 `governance` 为系统保留，禁止覆盖）；
- 自动发现活跃内置/本地插件的 `checks/check_*.py`（支持单文件覆写），并通过 `_plugin_import_scope`
  在 `run(ctx)` 期间隔离各插件同目录辅助模块，防止跨插件同名模块串扰；
- 全程保持纯只读，不修改业务文件或清单。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import lint_checks as awkit_lint_checks
from .common import (
    CONFIG_REL,
    PROJECT_PLUGINS_REL,
    PROJECT_TASKS_REL,
    check_cli_version_against_project,
    configure_stdio,
    is_in_container,
    resolve_default_dest,
)
from .lint_checks import LintContext, resolve_path
from .plugin_runtime import (
    COMPOSE_REL,
    discover_active_plugins,
    parse_kit_version_from_agents,
    read_docker_env,
    resolve_plugin_file,
)
from .verify import list_verify_specs

# 兼容外部插件使用 `from lint_checks import LintContext`
sys.modules.setdefault("lint_checks", awkit_lint_checks)

BUILTIN_CHECKS_DIR = Path(__file__).resolve().parent / "lint_checks"


def _read_local_kit_version(root: Path, agents_path: Path | None = None) -> str | None:
    ap = agents_path or (root / "AGENTS.md")
    if not ap.is_file():
        return None
    try:
        return parse_kit_version_from_agents(ap.read_text(encoding="utf-8-sig"))
    except OSError:
        return None


def _load_check_file(
    fp: Path,
    mod_name: str,
    source_label: str,
    modules: dict[str, Any],
    load_errors: dict[str, str],
    name_sources: dict[str, str],
    check_plugins: dict[str, str],
    plugin_id: str | None = None,
) -> None:
    fallback_name = fp.stem.removeprefix("check_")
    spec = importlib.util.spec_from_file_location(mod_name, fp)
    if spec is None or spec.loader is None:
        load_errors[fallback_name] = f"无法创建模块加载器: {source_label}"
        return
    mod = importlib.util.module_from_spec(spec)
    # Python 3.12+ 下，含 `from __future__ import annotations` 与 `@dataclass` 的动态加载模块
    # 会在类定义阶段查询 `sys.modules[cls.__module__]`，须先注册并在异常时回滚。
    prev_mod = sys.modules.get(mod_name)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
        if prev_mod is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = prev_mod
        load_errors[fallback_name] = f"{type(exc).__name__}: {exc}"
        return
    check_name = getattr(mod, "NAME", fallback_name)
    if check_name == "governance" and (plugin_id is not None or fp.name != "check_governance.py"):
        load_errors[fp.stem] = f"插件名 'governance' 为系统保留模块，禁止覆盖 ({source_label})"
        return
    if check_name in modules:
        load_errors[f"{plugin_id}:{fp.stem}" if plugin_id else fp.stem] = (
            f"插件名 {check_name!r} 与 {name_sources[check_name]} 冲突 ({source_label})"
        )
        return
    if hasattr(mod, "run"):
        modules[check_name] = mod
        name_sources[check_name] = source_label
        if plugin_id is not None:
            check_plugins[check_name] = plugin_id


@contextlib.contextmanager
def _plugin_import_scope(search_dirs: list[Path], local_cache: dict[str, Any]):
    """隔离单个插件的同目录/scripts 搜索路径与本地辅助模块缓存，兼顾 run(ctx) 延迟导入并消除跨插件同名模块串扰。"""
    resolved_roots = [d.resolve() for d in search_dirs if d.is_dir()]
    injected: list[str] = []
    for d in resolved_roots:
        d_str = str(d)
        if d_str not in sys.path:
            sys.path.insert(0, d_str)
            injected.append(d_str)

    saved_conflicts: dict[str, Any] = {}
    for mname, mobj in local_cache.items():
        if mname in sys.modules and sys.modules[mname] is not mobj:
            saved_conflicts[mname] = sys.modules[mname]
        sys.modules[mname] = mobj

    before_keys = set(sys.modules.keys())
    try:
        yield
    finally:
        for entry in injected:
            if entry in sys.path:
                sys.path.remove(entry)
        for mname in list(sys.modules.keys()):
            if mname.startswith(("awkit.", "kit_plugin_")) or mname in ("awkit", "lint_checks"):
                continue
            mobj = sys.modules.get(mname)
            mfile = getattr(mobj, "__file__", None) if mobj is not None else None
            if isinstance(mfile, str) and mfile:
                try:
                    mfp = Path(mfile).resolve()
                except OSError:
                    mfp = None
                if mfp is not None and any(mfp == r or r in mfp.parents for r in resolved_roots):
                    if mname not in before_keys or mname in local_cache:
                        local_cache[mname] = mobj
                        sys.modules.pop(mname, None)
        for mname, orig_mod in saved_conflicts.items():
            sys.modules[mname] = orig_mod


def discover_checks(
    checks_dir: Path,
    root: Path | None = None,
    plugins: dict[str, tuple[Path, dict[str, Any], str]] | None = None,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    modules: dict[str, Any] = {}
    load_errors: dict[str, str] = {}
    name_sources: dict[str, str] = {}
    check_plugins: dict[str, str] = {}

    if checks_dir.is_dir():
        for fp in sorted(checks_dir.glob("check_*.py")):
            _load_check_file(
                fp=fp,
                mod_name=f"awkit.lint_checks.{fp.stem}",
                source_label=fp.name,
                modules=modules,
                load_errors=load_errors,
                name_sources=name_sources,
                check_plugins=check_plugins,
                plugin_id=None,
            )

    for pid, (pdir, pdata, source) in sorted((plugins or {}).items()):
        checks_cfg = (pdata.get("contributions") or {}).get("checks") or {}
        rel_dir = checks_cfg.get("dir")
        if not isinstance(rel_dir, str) or not rel_dir.strip():
            continue
        norm_rel_dir = rel_dir.strip().replace("\\", "/")
        p_checks_dir = (pdir / Path(*norm_rel_dir.split("/"))).resolve()
        ov_checks_dir = ((root / PROJECT_PLUGINS_REL / pid / Path(*norm_rel_dir.split("/"))).resolve() if root is not None else None)
        if not p_checks_dir.is_dir() and not (ov_checks_dir is not None and ov_checks_dir.is_dir()):
            continue
        p_scripts_dir = (pdir / "scripts").resolve()
        ov_scripts_dir = ((root / PROJECT_PLUGINS_REL / pid / "scripts").resolve() if root is not None else None)
        safe_pid = re.sub(r"[^A-Za-z0-9_]", "_", pid)
        # 先注入源目录，再将项目单文件覆写目录插到最前，使覆写辅助模块优先被 import
        scope_dirs = [d for d in (p_checks_dir, p_scripts_dir, ov_checks_dir, ov_scripts_dir) if d is not None and d.is_dir()]
        plugin_mod_cache: dict[str, Any] = {}
        before_check_names = set(modules.keys())
        with _plugin_import_scope(scope_dirs, plugin_mod_cache):
            seen_files: set[str] = set()
            if p_checks_dir.is_dir():
                for fp in sorted(p_checks_dir.glob("check_*.py")):
                    seen_files.add(fp.name)
                    eff_fp = (
                        resolve_plugin_file(root, pid, pdir, f"{norm_rel_dir}/{fp.name}")
                        if root is not None
                        else fp
                    ) or fp
                    eff_src = f"override:{pid}/{norm_rel_dir}/{fp.name}" if eff_fp != fp else f"{source}:{pid}/{rel_dir}/{fp.name}"
                    _load_check_file(
                        fp=eff_fp,
                        mod_name=f"kit_plugin_{safe_pid}_{fp.stem}",
                        source_label=eff_src,
                        modules=modules,
                        load_errors=load_errors,
                        name_sources=name_sources,
                        check_plugins=check_plugins,
                        plugin_id=pid,
                    )
            if ov_checks_dir is not None and ov_checks_dir.is_dir():
                for fp in sorted(ov_checks_dir.glob("check_*.py")):
                    if fp.name in seen_files:
                        continue
                    _load_check_file(
                        fp=fp,
                        mod_name=f"kit_plugin_{safe_pid}_{fp.stem}",
                        source_label=f"override:{pid}/{norm_rel_dir}/{fp.name}",
                        modules=modules,
                        load_errors=load_errors,
                        name_sources=name_sources,
                        check_plugins=check_plugins,
                        plugin_id=pid,
                    )
        for added_name in set(modules.keys()) - before_check_names:
            setattr(modules[added_name], "_awkit_import_scope", (scope_dirs, plugin_mod_cache))

    return modules, load_errors, check_plugins


_configure_stdio = configure_stdio


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {"enabled": ["governance"], "disabled": [], "targets": {}, "options": {}, "enabled_plugins": []}
    return json.loads(config_path.read_text(encoding="utf-8-sig"))


def _cli_triggered(mod: Any, args: argparse.Namespace) -> bool:
    triggers = getattr(mod, "CLI_TRIGGERS", ())
    for attr in triggers:
        val = getattr(args, attr, None)
        if val:
            return True
    return False





def _extract_readme_status(readme_path: Path) -> dict[str, list[str]]:
    if not readme_path.is_file():
        return {"progress": [], "focus": []}
    txt = re.sub(r"<!--[\s\S]*?-->", "", readme_path.read_text(encoding="utf-8-sig"))
    lines = txt.splitlines()
    progress: list[str] = []
    focus: list[str] = []

    in_progress = False
    for line in lines:
        if line.startswith("## "):
            in_progress = "当前进展" in line
            continue
        if in_progress:
            if line.startswith("#"):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                progress.append(stripped[2:])

    in_focus = False
    in_roadmap = False
    roadmap_items: list[str] = []
    for line in lines:
        if line.startswith("## "):
            in_roadmap = "未来规划" in line or "当前任务" in line
            in_focus = False
            continue
        if line.startswith("### "):
            in_focus = in_roadmap and "当前聚焦" in line
            continue
        if in_focus:
            if line.startswith("# "):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                focus.append(stripped[2:])
        elif in_roadmap:
            stripped = line.strip()
            if stripped.startswith("- "):
                roadmap_items.append(stripped[2:])

    if not focus and roadmap_items:
        focus = roadmap_items[:10]
    else:
        focus = focus[:10]
    return {"progress": progress, "focus": focus}


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ")[-1].strip()
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace("\\", "/")


def _collect_brief_git(root: Path) -> dict[str, Any]:
    try:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return {"is_git": False}
    if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        return {"is_git": False}

    branch_res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "unknown"

    st_res = subprocess.run(
        ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    dirty_lines = [line.rstrip("\r\n") for line in st_res.stdout.splitlines() if line.strip()]
    dirty_paths = [_parse_porcelain_path(line) for line in dirty_lines]

    log_res = subprocess.run(
        ["git", "log", "-n", "3", "--oneline"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    recent_commits = (
        [line.strip() for line in log_res.stdout.splitlines() if line.strip()]
        if log_res.returncode == 0
        else []
    )
    return {
        "is_git": True,
        "branch": branch,
        "dirty_count": len(dirty_lines),
        "dirty_preview": dirty_lines[:10],
        "dirty_paths": dirty_paths,
        "recent_commits": recent_commits,
    }


def _collect_brief_events(root: Path, limit: int = 3) -> list[dict[str, Any]]:
    ev_path = root / ".awkit" / "events.jsonl"
    if not ev_path.is_file():
        return []
    indexed_events: list[tuple[str, int, dict[str, Any]]] = []
    for idx, raw in enumerate(ev_path.read_text(encoding="utf-8-sig").splitlines()):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                indexed_events.append((str(obj.get("ts", "")), idx, obj))
        except json.JSONDecodeError:
            continue
    indexed_events.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in indexed_events[-limit:]]


def _collect_brief_container(root: Path) -> dict[str, Any]:
    configured = (root / COMPOSE_REL).is_file()
    if is_in_container():
        return {
            "configured": configured,
            "mode": "container",
            "in_container": True,
            "container": os.environ.get("HOSTNAME", "box"),
            "status": "running_inside",
        }
    docker_env = read_docker_env(root)
    target = (docker_env.get("DOCKER_TARGET") or "local").strip().lower()
    if target == "remote-ssh":
        host = (docker_env.get("REMOTE_SSH_HOST") or "").strip()
        rdir = (docker_env.get("REMOTE_PROJECT_DIR") or "").strip()
        return {
            "configured": configured,
            "mode": "remote-ssh",
            "in_container": False,
            "container": "box",
            "remote_host": host,
            "remote_dir": rdir,
            "status": "remote_configured" if (host and rdir) else "remote_incomplete",
        }
    if not configured:
        return {"configured": False, "mode": "host", "in_container": False, "container": None, "status": "none"}
    if not shutil.which("docker"):
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "docker_cli_unavailable"}
    try:
        ps_res = subprocess.run(
            ["docker", "compose", "-f", COMPOSE_REL, "ps", "-a", "-q", "box"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
    except Exception:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
    if ps_res.returncode != 0:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
    cid = next((line.strip() for line in ps_res.stdout.splitlines() if line.strip()), "")
    if not cid:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "not_running"}
    try:
        insp = subprocess.run(
            ["docker", "inspect", "-f", "{{.Name}}|{{.State.Status}}", cid],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
        if insp.returncode != 0 or not insp.stdout.strip():
            return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
        raw_name, _, raw_status = insp.stdout.strip().partition("|")
        cname = raw_name.lstrip("/") or "box"
        status = raw_status.strip() or "unknown"
        return {"configured": True, "mode": "local", "in_container": False, "container": cname, "status": status}
    except Exception:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}


def _collect_brief_tasks(root: Path) -> list[dict[str, Any]]:
    tasks_dir = root / PROJECT_TASKS_REL
    if not tasks_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for fp in sorted(tasks_dir.glob("*.md")):
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        title = fp.stem
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
        open_cnt = len(re.findall(r"^\s*[-*]\s+\[ \]", txt, re.MULTILINE))
        done_cnt = len(re.findall(r"^\s*[-*]\s+\[[xX]\]", txt, re.MULTILINE))
        items.append({"file": fp.name, "title": title, "open": open_cnt, "done": done_cnt})
    return items


_HUMAN_NOTE_SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".awkit", "dist", "build"}
_HUMAN_NOTE_SKIP_FILES = {"docs/dev/changelog.md", "docs/dev/decisions.md"}
_HUMAN_NOTE_EXTS = {".md", ".txt", ".py", ".js", ".ts", ".tsx", ".jsx", ".tex", ".yml", ".yaml", ".toml", ".sh", ".ps1", ".c", ".cpp", ".h", ".hpp", ".rs", ".go", ".java", ".r", ".m"}
_HUMAN_REVIEW_RE = re.compile(r"@HUMAN\[\s*to[- ]be[- ]reviewed\s*\]", re.IGNORECASE)
_HUMAN_TAG_RE = re.compile(r"@HUMAN\b")
_MD_CHECKED_ITEM_RE = re.compile(r"^\s*[-*+]\s+\[[xX]\]\s+")


def _collect_brief_human_notes(root: Path, limit: int = 15) -> list[dict[str, Any]]:
    """扫描 README.md、src/ 与 docs/ 中带 @HUMAN / @HUMAN[to be reviewed] 的人类介入批注。"""
    targets: list[Path] = []
    readme_p = root / "README.md"
    if readme_p.is_file():
        targets.append(readme_p)
    for folder in ("src", "docs"):
        base = root / folder
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in _HUMAN_NOTE_SKIP_DIRS)
            for fn in sorted(filenames):
                fp = Path(dirpath) / fn
                if fp.suffix.lower() in _HUMAN_NOTE_EXTS:
                    targets.append(fp)

    hits: list[dict[str, Any]] = []
    for fp in targets:
        if len(hits) >= limit:
            break
        try:
            rel = fp.relative_to(root).as_posix()
            if rel in _HUMAN_NOTE_SKIP_FILES or fp.stat().st_size > 262144:
                continue
            raw_lines = fp.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            continue
        is_md = fp.suffix.lower() == ".md"
        in_fence = False
        for lineno, line in enumerate(raw_lines, 1):
            stripped = line.strip()
            if stripped.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if is_md and _MD_CHECKED_ITEM_RE.match(line):
                continue
            # 跳过反引号内的语法说明（如 `@HUMAN`）
            no_code = re.sub(r"`[^`]*`", "", line)
            if _HUMAN_REVIEW_RE.search(no_code):
                status = "to_be_reviewed"
            elif _HUMAN_TAG_RE.search(no_code):
                status = "open"
            else:
                continue
            snippet = stripped[:100] + ("…" if len(stripped) > 100 else "")
            hits.append({"file": rel, "line": lineno, "text": snippet, "status": status})
            if len(hits) >= limit:
                break
    return hits


def _collect_brief_verify(root: Path) -> tuple[list[dict[str, Any]], str | None]:
    try:
        specs = list_verify_specs(root)
        return list(specs.values()), None
    except ValueError as exc:
        return [], str(exc)


def _collect_optional_skills(root: Path) -> list[str]:
    skills_dir = root / ".agents" / "skills"
    if not skills_dir.is_dir():
        return []
    found: list[str] = []
    for sub in sorted(skills_dir.iterdir()):
        if sub.is_dir() and (sub / "SKILL.md").is_file():
            found.append(f".agents/skills/{sub.name}/SKILL.md")
    return found


def _has_unstaged_work_without_handoff(dirty_paths: list[str]) -> bool:
    if not dirty_paths:
        return False
    has_work = any(
        p.startswith(("src/", "awkit/", "plugins/", "template/"))
        or (p.startswith("docs/") and not p.startswith("docs/dev/"))
        for p in dirty_paths
    )
    has_handoff = any(
        p in ("README.md", "AGENTS.md", ".awkit/events.jsonl", "docs/dev/changelog.md")
        for p in dirty_paths
    )
    return has_work and not has_handoff


def _run_brief(root: Path, agents_path: Path, as_json: bool) -> int:
    ver_warn = check_cli_version_against_project(root)
    if ver_warn and not as_json:
        print(ver_warn, file=sys.stderr)

    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, plugin_errors = discover_active_plugins(root, kit_version=kit_ver)
    project_cfg = load_config(root / ".awkit" / "config.json")
    plugins_cfg_map = project_cfg.get("plugins") if isinstance(project_cfg.get("plugins"), dict) else {}
    plugins_summary: list[dict[str, Any]] = []
    for pid, (pdir, pdata, source) in sorted(valid_plugins.items()):
        tool_names = [
            Path(str(t["script"]).strip().replace("\\", "/")).stem
            for t in ((pdata.get("contributions") or {}).get("tools") or [])
            if isinstance(t, dict) and t.get("script")
        ]
        pcfg = plugins_cfg_map.get(pid)
        config_keys = sorted(str(k) for k in pcfg.keys()) if isinstance(pcfg, dict) else []
        ov_count = 0
        if source == "builtin":
            ov_dir = root / ".awkit" / "plugins" / pid
            if ov_dir.is_dir() and ov_dir.resolve() != pdir.resolve() and not (ov_dir / "plugin.json").is_file():
                ov_count = sum(
                    1
                    for fp in ov_dir.rglob("*")
                    if fp.is_file() and "__pycache__" not in fp.parts and fp.suffix.lower() not in (".pyc", ".pyo")
                )
        plugins_summary.append(
            {
                "id": pid,
                "name": str(pdata.get("name", pid)),
                "version": str(pdata.get("version", "")),
                "source": source,
                "tools": tool_names,
                "config_keys": config_keys,
                "override_count": ov_count,
                "when": str((pdata.get("activation") or {}).get("when", "")),
                "show_cmd": f"awkit plugin show {pid}",
            }
        )

    git_info = _collect_brief_git(root)
    tasks = _collect_brief_tasks(root)
    human_notes = _collect_brief_human_notes(root)
    verify_items, verify_error = _collect_brief_verify(root)
    completed_tasks = [tt["file"] for tt in tasks if tt["open"] == 0 and tt["done"] > 0]
    dirty_paths = git_info.pop("dirty_paths", [])
    handoff_hint = _has_unstaged_work_without_handoff(dirty_paths)
    has_changelog = "changelog" in valid_plugins or (root / ".awkit" / "events.jsonl").is_file()
    readme_status = _extract_readme_status(root / "README.md")
    optional_skills = _collect_optional_skills(root)
    payload = {
        "ok": not plugin_errors and verify_error is None,
        "root": str(root),
        "version_warning": ver_warn,
        "readme_status": readme_status,
        "human_notes": human_notes,
        "verify": verify_items,
        "verify_error": verify_error,
        "plugins": plugins_summary,
        "plugin_errors": plugin_errors,
        "skills": optional_skills,
        "tasks": tasks,
        "completed_tasks": completed_tasks,
        "git": git_info,
        "recent_events": _collect_brief_events(root, limit=3),
        "container": _collect_brief_container(root),
        "handoff_reminder": handoff_hint,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print("=== 开工状态快照 (awkit brief) ===")
    print("[项目进展与交接]")
    if readme_status["progress"]:
        for item in readme_status["progress"]:
            print(f"  - {item}")
    else:
        print("  - （未找到 README.md「当前进展」条目）")
    if readme_status["focus"]:
        print("[当前聚焦]")
        for item in readme_status["focus"]:
            print(f"  - {item}")

    print(f"[已启用插件 ({len(plugins_summary)})]")
    if plugins_summary:
        for p in plugins_summary:
            src_tag = f"[{p['source']}] " if p["source"] == "local" else ""
            meta_bits: list[str] = []
            if p.get("config_keys"):
                meta_bits.append(f"config: {', '.join(p['config_keys'])}")
            if p.get("override_count"):
                meta_bits.append(f"override: {p['override_count']}")
            meta_tag = f" ({'; '.join(meta_bits)})" if meta_bits else ""
            print(f"  - {src_tag}{p['id']}{meta_tag}: {p['when']} -> {p['show_cmd']}")
    elif not plugin_errors:
        print("  - （无；可按需运行 awkit plugin add <id> 或放入 .awkit/plugins/<id>/）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"  [WARN] 插件 {pname} 校验失败: {'; '.join(errs)}")

    tool_plugins = [p for p in plugins_summary if p.get("tools")]
    if tool_plugins:
        print("[可用插件工具 (awkit run <plugin> <tool>)]")
        for p in tool_plugins:
            print(f"  - {p['id']}: {', '.join(p['tools'])}")

    if optional_skills:
        print(f"[已导出本地技能存根 ({len(optional_skills)})]")
        for sp in optional_skills:
            print(f"  - {sp}")

    if human_notes:
        open_notes = [h for h in human_notes if h.get("status") != "to_be_reviewed"]
        review_notes = [h for h in human_notes if h.get("status") == "to_be_reviewed"]
        if open_notes:
            print(f"[人类待办 @HUMAN ({len(open_notes)})]")
            for hn in open_notes:
                print(f"  - {hn['file']}:L{hn['line']} -> {hn['text']}")
        if review_notes:
            print(f"[待人类验收 @HUMAN[to be reviewed] ({len(review_notes)})]")
            for hn in review_notes:
                print(f"  - {hn['file']}:L{hn['line']} -> {hn['text']}")

    if verify_items:
        vnames = ", ".join(v["name"] for v in verify_items)
        print(f"[项目验证项 ({len(verify_items)})] {vnames} -> awkit run --verify <name> | --changed | --all")
    elif verify_error:
        print(f"  [WARN] verify 配置校验失败: {verify_error}")

    if tasks:
        print(f"[项目任务清单 ({len(tasks)})]")
        for tt in tasks:
            print(f"  - {tt['file']}: {tt['title']}（待办={tt['open']}, 已完成={tt['done']}）")

    g = payload["git"]
    if g.get("is_git"):
        print(f"[Git] 分支={g['branch']}, 未提交改动={g['dirty_count']}")
        for line in g["dirty_preview"]:
            print(f"  - {line}")
        recent_commits = g.get("recent_commits") or []
        if recent_commits:
            print("  最近提交:")
            for commit in recent_commits:
                print(f"    - {commit}")
    else:
        print("[Git] 非 Git 仓库")

    c = payload["container"]
    if c.get("in_container"):
        print(f"[容器] 当前运行在容器内 ({c['container']}) — 直接执行项目命令即可")
    elif c.get("mode") == "remote-ssh":
        if c.get("status") == "remote_configured":
            print(
                f"[容器] 模式=remote-ssh (host={c.get('remote_host', '')}, dir={c.get('remote_dir', '')}) — "
                "本地为控制桩，业务代码与容器命令须在远程服务器原位执行（详见 awkit plugin show remote-docker）"
            )
        else:
            print(
                "[容器] 模式=remote-ssh (配置不完整：请人类在 .docker/.env 补全 "
                "REMOTE_SSH_HOST=<SSH别名> 与 REMOTE_PROJECT_DIR=<远程绝对路径>)"
            )
    elif c.get("configured"):
        print(f"[容器] {c['container']} -> {c['status']} (模式=local)")
    else:
        print("[容器] 未启用（本机模式，按项目独立虚拟环境运行）")

    if has_changelog:
        evs = payload["recent_events"]
        print(f"[最近事件 ({len(evs)})]")
        if evs:
            for ev in reversed(evs):
                print(f"  - [{ev.get('level')}][{ev.get('action')}] {ev.get('ts')} · {ev.get('tool')} · {ev.get('summary')}")
        else:
            print("  - （暂无事件）")
    if handoff_hint:
        if has_changelog:
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 README.md 与 .awkit/events.jsonl 尚未更新（阶段收工时请记得同步）。")
        else:
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 README.md「当前进展」尚未更新（阶段收工时请记得刷新交接状态）。")
    if completed_tasks:
        print(f"[提醒] 以下任务清单已全部完成，建议直接删除（位于 {PROJECT_TASKS_REL}/）: {', '.join(completed_tasks)}")
    return 0


def run_brief(dest: Path, agents: Path | None = None, as_json: bool = False) -> int:
    root = Path(dest).resolve()
    ap = resolve_path(root, agents) if agents is not None else (root / "AGENTS.md")
    return _run_brief(root, ap, as_json)


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        _configure_stdio()
    fast_ap = argparse.ArgumentParser(add_help=False)
    fast_ap.add_argument("--dest", type=Path, default=None)
    fast_ap.add_argument("--agents", type=Path, default=None)
    fast_args, _ = fast_ap.parse_known_args(argv)

    root = resolve_default_dest(fast_args.dest)
    agents_path = resolve_path(root, fast_args.agents) if fast_args.agents is not None else (root / "AGENTS.md")

    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, _plugin_errors = discover_active_plugins(root, kit_version=kit_ver)
    checks, load_errors, check_plugins = discover_checks(BUILTIN_CHECKS_DIR, root=root, plugins=valid_plugins)

    ap = argparse.ArgumentParser(prog="awkit lint", description=__doc__)
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--config", type=Path, default=None, help="质检配置文件路径（默认 <dest>/.awkit/config.json）")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
    ap.add_argument("--only", action="append", default=[], help="仅运行指定模块（可重复或逗号分隔）")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定模块（可重复或逗号分隔）")
    ap.add_argument("--agents", type=Path, default=None, help="AGENTS.md 路径")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")

    for mod in checks.values():
        reg = getattr(mod, "register_args", None)
        if callable(reg):
            reg(ap)

    args = ap.parse_args(argv)
    cfg_path = resolve_path(root, args.config) if args.config is not None else (root / CONFIG_REL)
    try:
        raw_config = load_config(cfg_path)
    except Exception as exc:
        msg = f"[FAIL] 质检配置文件加载失败 ({cfg_path}): {exc}"
        if args.json:
            print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1

    disabled_set = {x for x in (raw_config.get("disabled") or []) if isinstance(x, str)}
    plugin_default_options: dict[str, dict[str, Any]] = {}
    plugin_enabled: list[str] = []
    plugin_on_demand: set[str] = set()
    for pid, (_, pdata, _) in sorted(valid_plugins.items()):
        checks_cfg = (pdata.get("contributions") or {}).get("checks") or {}
        d_opts = checks_cfg.get("default_options") or {}
        if isinstance(d_opts, dict) and d_opts:
            plugin_default_options[pid] = dict(d_opts)
        if pid in disabled_set:
            continue
        for cname in checks_cfg.get("enable") or []:
            if cname not in plugin_enabled:
                plugin_enabled.append(cname)
        for cname in checks_cfg.get("on_demand") or []:
            plugin_on_demand.add(cname)
    config = dict(raw_config)
    config["options"] = dict(raw_config.get("options") or {})

    def _is_disabled(check_name: str) -> bool:
        pid = check_plugins.get(check_name)
        return check_name in disabled_set or (pid is not None and pid in disabled_set)

    enabled_cfg: list[str] = []
    for cname in list(config.get("enabled", ["governance"])) + plugin_enabled:
        if cname not in enabled_cfg and not _is_disabled(cname):
            enabled_cfg.append(cname)

    def _check_mode(check_name: str) -> str:
        if _is_disabled(check_name):
            return "disabled"
        if check_name in enabled_cfg:
            return "enabled"
        if check_name in plugin_on_demand:
            return "on_demand"
        return "disabled"

    if args.list:
        if args.json:
            payload = {
                "checks": [
                    {
                        "name": name,
                        "enabled": name in enabled_cfg,
                        "mode": _check_mode(name),
                        "plugin": check_plugins.get(name),
                        "description": getattr(mod, "DESCRIPTION", ""),
                    }
                    for name, mod in checks.items()
                ],
                "load_errors": load_errors,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        print("=== 已安装质检模块 ===")
        for name, mod in checks.items():
            state = _check_mode(name)
            pid = check_plugins.get(name)
            src_tag = f" (plugin:{pid})" if pid else ""
            desc = getattr(mod, "DESCRIPTION", "")
            print(f"  - {name} [{state}]{src_tag}: {desc}")
        for name, err in sorted(load_errors.items()):
            state = _check_mode(name)
            print(f"  - {name} [{state}, load_error]: {err}")
        return 0

    only_set = {x.strip() for item in args.only for x in item.split(",") if x.strip()}
    skip_set = {x.strip() for item in args.skip for x in item.split(",") if x.strip()}

    if only_set:
        bad_loads = {n: load_errors[n] for n in sorted(only_set) if n in load_errors}
        if bad_loads:
            msg = f"[FAIL] 质检模块加载失败: {bad_loads}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        unknown = sorted(only_set - set(checks))
        if unknown:
            msg = f"[FAIL] --only 包含未安装模块: {unknown}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        to_run = [name for name in checks if name in only_set and name not in skip_set]
    else:
        bad_enabled = {n: load_errors[n] for n in enabled_cfg if n in load_errors and n not in skip_set}
        if bad_enabled:
            msg = f"[FAIL] 已启用质检模块加载失败: {bad_enabled}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        missing_cfg = sorted(set(enabled_cfg) - set(checks) - set(load_errors))
        if missing_cfg:
            msg = f"[FAIL] 已启用质检清单包含未安装模块: {missing_cfg}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        to_run = [name for name in enabled_cfg if name in checks and name not in skip_set]
        targets_cfg = config.get("targets") or {}
        for name, mod in checks.items():
            if name in to_run or name in skip_set:
                continue
            if _cli_triggered(mod, args):
                to_run.append(name)
            elif not _is_disabled(name) and isinstance(targets_cfg, dict) and targets_cfg.get(name):
                to_run.append(name)

    ctx = LintContext(
        root=root,
        config=config,
        args=args,
        agents_path=agents_path,
        check_plugins=check_plugins,
        plugin_default_options=plugin_default_options,
    )

    all_issues: list[str] = []
    all_warnings: list[str] = []
    captured_logs: list[str] = []

    for name in to_run:
        mod_obj = checks[name]
        imp_scope = getattr(mod_obj, "_awkit_import_scope", None)
        scope_cm = _plugin_import_scope(imp_scope[0], imp_scope[1]) if imp_scope is not None else contextlib.nullcontext()
        if args.json:
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf), scope_cm:
                    iss, warn = mod_obj.run(ctx)
            except Exception as exc:
                iss = [f"[{name}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
            out_txt = buf.getvalue().strip()
            if out_txt:
                captured_logs.extend(out_txt.splitlines())
        else:
            try:
                with scope_cm:
                    iss, warn = mod_obj.run(ctx)
            except Exception as exc:
                iss = [f"[{name}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
        all_issues.extend(iss)
        all_warnings.extend(warn)

    skipped_names = {item["check"] for item in ctx.skipped}
    executed = [name for name in to_run if name not in skipped_names]
    if not to_run or not executed:
        all_issues.append("未实际执行任何质检模块（请检查 enabled 配置、targets 或传入按需检查参数）")

    if args.json:
        payload = {
            "ok": not all_issues,
            "checks": to_run,
            "executed": executed,
            "skipped": ctx.skipped,
            "issues": all_issues,
            "warnings": all_warnings,
            "logs": captured_logs,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if all_issues else 0

    if all_warnings:
        print("\n[WARN] 提示性核查项（不阻断门禁）:")
        for item in all_warnings:
            print("  -", item)

    if all_issues:
        print("\n[FAIL] 发现以下问题:")
        for item in all_issues:
            print("  -", item)
        return 1

    print(f"\n[OK] 全部已执行体检项通过（执行={len(executed)}, 跳过={len(ctx.skipped)}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
