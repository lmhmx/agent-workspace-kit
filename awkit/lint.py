#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用模块化项目质检与状态快照调度器。

支持：
- awkit/lint_checks/ 内置治理检查
- 内置插件与 .awkit/plugins/ 混合模式插件的 check_*.py 自动发现（含单文件覆写）
- --dest / --brief / --tools / --list / --json / --only / --skip / --install-hook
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

from awkit import lint_checks as awkit_lint_checks
from awkit import plugins as awkit_plugins
from awkit.common import (
    CONFIG_REL,
    PROJECT_PLUGINS_REL,
    PROJECT_TASKS_REL,
    check_cli_version_against_project,
    configure_stdio,
    is_in_container,
    resolve_default_dest,
)
from awkit.docker_images import (
    collect_base_images,
    docker_image_exists,
    required_images_for_project,
)
from awkit.lint_checks import LintContext, resolve_path
from awkit.plugin_runtime import (
    COMPOSE_REL,
    discover_active_plugins,
    parse_kit_version_from_agents,
    read_docker_env,
    resolve_plugin_file,
    sync_plugins,
)

# 兼容外部插件使用 `from lint_checks import LintContext`
sys.modules.setdefault("lint_checks", awkit_lint_checks)

BUILTIN_CHECKS_DIR = Path(__file__).resolve().parent / "lint_checks"

BASE_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "plugin": None,
        "scenario": "开工一键状态快照",
        "script": "awkit brief",
        "summary": "聚合 README.md 进展与聚焦任务、活跃插件路由、任务清单、Git 与容器状态",
        "usage": "awkit brief",
    },
    {
        "plugin": None,
        "scenario": "项目交付与治理体检",
        "script": "awkit lint",
        "summary": "自动加载 awkit 内置检查与活跃插件质检模块",
        "usage": "awkit lint --only governance",
    },
    {
        "plugin": None,
        "scenario": "动态工具总清单",
        "script": "awkit tools",
        "summary": "聚合底座与全部活跃插件声明的工具入口（支持 --json）",
        "usage": "awkit tools",
    },
    {
        "plugin": None,
        "scenario": "宿主机插件同步",
        "script": "awkit plugin sync",
        "summary": "同步 .docker/ 依赖与 compose 编排、工作区种子与日志标签（可选 --skills 导出存根）",
        "usage": "awkit plugin sync",
    },
    {
        "plugin": None,
        "scenario": "宿主机共享基础镜像构建",
        "script": "awkit docker build-image",
        "summary": "按项目启用的插件在宿主机构建共享基础 Docker 镜像",
        "usage": "awkit docker build-image --dest .",
    },
    {
        "plugin": None,
        "scenario": "阶段复杂任务单管理",
        "script": "awkit task",
        "summary": "在 docs/dev/tasks/ 下按标准验收骨架创建、列出或完结删除阶段任务清单",
        "usage": "awkit task list | awkit task new <slug> | awkit task done <slug>",
    },
    {
        "plugin": None,
        "scenario": "插件运行时钩子总线",
        "script": "awkit hook",
        "summary": "按插件 id 顺序分发 session-start/pre-edit/pre-bash/stop 至活跃插件 hooks",
        "usage": "awkit hook --help",
    },
)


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
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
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


HOOK_BEGIN = "# >>> KIT:PRE-COMMIT BEGIN >>>"
HOOK_END = "# <<< KIT:PRE-COMMIT END <<<"


def _build_hook_snippet() -> str:
    cur_py = Path(sys.executable).resolve().as_posix().replace('"', '')
    py_cands = f'"{cur_py}" python3 python py' if cur_py else "python3 python py"
    return f"""{HOOK_BEGIN}
if command -v awkit >/dev/null 2>&1; then
  awkit lint --only governance --dest . || exit 1
else
  PY_BIN=""
  for _kit_cand in {py_cands}; do
    if ( [ -x "$_kit_cand" ] || command -v "$_kit_cand" >/dev/null 2>&1 ) && "$_kit_cand" -c "import awkit" >/dev/null 2>&1; then
      PY_BIN="$_kit_cand"
      break
    fi
  done
  if [ -z "$PY_BIN" ]; then
    echo "[FAIL] pre-commit 门禁未找到 awkit CLI 或可用 Python 环境" >&2
    exit 1
  fi
  "$PY_BIN" -m awkit lint --only governance --dest . || exit 1
fi
{HOOK_END}"""


HOOK_SNIPPET = _build_hook_snippet()


def _resolve_hooks_dir(root: Path) -> Path | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    p = Path(res.stdout.strip())
    return p if p.is_absolute() else (root / p).resolve()


def _is_posix_shell_shebang(first_line: str) -> bool:
    posix_shells = {"sh", "bash", "dash", "zsh", "ash", "ksh"}
    body = first_line[2:].strip()
    if not body:
        return False
    parts = body.split()
    interp = Path(parts[0]).name.lower()
    if interp in posix_shells:
        return True
    if interp == "env":
        idx = 1
        while idx < len(parts):
            tok = parts[idx]
            if tok == "--":
                idx += 1
                break
            if tok.startswith("-"):
                idx += 1
                continue
            if "=" in tok and not tok.startswith("="):
                idx += 1
                continue
            break
        if idx < len(parts):
            return Path(parts[idx]).name.lower() in posix_shells
    return False


def _install_pre_commit_hook(root: Path) -> int:
    hooks_dir = _resolve_hooks_dir(root)
    if hooks_dir is None:
        print("[FAIL] 当前目录不是 Git 仓库，无法安装 pre-commit 钩子", file=sys.stderr)
        return 1
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    snippet = _build_hook_snippet()
    if hook_path.is_file():
        old = hook_path.read_text(encoding="utf-8-sig")
        if HOOK_BEGIN in old and HOOK_END in old:
            new_txt = re.sub(
                rf"{re.escape(HOOK_BEGIN)}.*?{re.escape(HOOK_END)}",
                lambda _m: snippet,
                old,
                flags=re.DOTALL,
            )
        else:
            lines = old.splitlines(keepends=True)
            insert_idx = 0
            if lines and lines[0].startswith("#!"):
                if not _is_posix_shell_shebang(lines[0]):
                    print(
                        f"[FAIL] 既有 pre-commit 钩子不是 POSIX Shell 脚本（shebang={lines[0].strip()!r}），"
                        "已拒绝注入以免破坏原钩子；请手动在其内调用 `awkit lint --only governance`。",
                        file=sys.stderr,
                    )
                    return 1
                insert_idx = 1
                if len(lines) > 1 and re.match(r"^\s*set\s+-[A-Za-z]+", lines[1]):
                    insert_idx = 2
            head = "".join(lines[:insert_idx])
            tail = "".join(lines[insert_idx:])
            if head and not head.endswith("\n"):
                head += "\n"
            new_txt = head + snippet + "\n" + ("\n" + tail if tail and not tail.startswith("\n") else tail)
    else:
        new_txt = "#!/bin/sh\nset -e\n\n" + snippet + "\n"
    try:
        hook_path.write_text(new_txt, encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"[FAIL] 无法写入 pre-commit 钩子 ({hook_path})，请在宿主机终端执行: {exc}", file=sys.stderr)
        return 1
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass
    print(f"[OK] 已安装 pre-commit 治理门禁钩子: {hook_path}")
    return 0


def _uninstall_pre_commit_hook(root: Path) -> int:
    hooks_dir = _resolve_hooks_dir(root)
    if hooks_dir is None:
        print("[FAIL] 当前目录不是 Git 仓库", file=sys.stderr)
        return 1
    hook_path = hooks_dir / "pre-commit"
    if not hook_path.is_file():
        print("[INFO] 未找到 pre-commit 钩子，无需卸载。")
        return 0
    old = hook_path.read_text(encoding="utf-8-sig")
    if HOOK_BEGIN not in old:
        print("[INFO] pre-commit 钩子不包含模板门禁区块，未做改动。")
        return 0
    cleaned = re.sub(
        rf"\n?{re.escape(HOOK_BEGIN)}.*?{re.escape(HOOK_END)}\n?",
        "\n",
        old,
        flags=re.DOTALL,
    )
    meaningful = [l for l in cleaned.splitlines() if l.strip() and not l.strip().startswith("#!") and l.strip() != "set -e"]
    try:
        if not meaningful:
            hook_path.unlink()
            print(f"[OK] 已移除 pre-commit 钩子: {hook_path}")
        else:
            hook_path.write_text(cleaned.rstrip() + "\n", encoding="utf-8", newline="\n")
            print(f"[OK] 已从 pre-commit 钩子移除模板门禁区块（保留原有自定义脚本）: {hook_path}")
    except OSError as exc:
        print(f"[FAIL] 无法修改 pre-commit 钩子 ({hook_path})，请在宿主机终端执行: {exc}", file=sys.stderr)
        return 1
    return 0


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
    plugins_summary: list[dict[str, str]] = []
    for pid, (_, pdata, source) in sorted(valid_plugins.items()):
        plugins_summary.append(
            {
                "id": pid,
                "name": str(pdata.get("name", pid)),
                "version": str(pdata.get("version", "")),
                "source": source,
                "when": str((pdata.get("activation") or {}).get("when", "")),
                "show_cmd": f"awkit plugin show {pid}",
            }
        )

    git_info = _collect_brief_git(root)
    tasks = _collect_brief_tasks(root)
    completed_tasks = [tt["file"] for tt in tasks if tt["open"] == 0 and tt["done"] > 0]
    dirty_paths = git_info.pop("dirty_paths", [])
    handoff_hint = _has_unstaged_work_without_handoff(dirty_paths)
    has_changelog = "changelog" in valid_plugins or (root / ".awkit" / "events.jsonl").is_file()
    readme_status = _extract_readme_status(root / "README.md")
    optional_skills = _collect_optional_skills(root)
    payload = {
        "ok": not plugin_errors,
        "root": str(root),
        "version_warning": ver_warn,
        "readme_status": readme_status,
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
            print(f"  - {src_tag}{p['id']}: {p['when']} -> {p['show_cmd']}")
    elif not plugin_errors:
        print("  - （无；可按需运行 awkit plugin add <id> 或放入 .awkit/plugins/<id>/）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"  [WARN] 插件 {pname} 校验失败: {'; '.join(errs)}")

    if optional_skills:
        print(f"[已导出本地技能存根 ({len(optional_skills)})]")
        for sp in optional_skills:
            print(f"  - {sp}")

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


def _run_tools(root: Path, agents_path: Path, as_json: bool) -> int:
    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, plugin_errors = discover_active_plugins(root, kit_version=kit_ver)
    tools: list[dict[str, Any]] = [dict(t) for t in BASE_TOOLS]
    for pid, (_, pdata, source) in sorted(valid_plugins.items()):
        for item in (pdata.get("contributions") or {}).get("tools") or []:
            rel_script = str(item["script"]).strip().replace("\\", "/")
            while rel_script.startswith("./"):
                rel_script = rel_script[2:]
            tool_name = Path(rel_script).stem
            tools.append(
                {
                    "plugin": pid,
                    "source": source,
                    "tool": tool_name,
                    "scenario": str(item["scenario"]),
                    "script": f"awkit run {pid} {tool_name}",
                    "raw_script": rel_script,
                    "summary": str(item["summary"]),
                    "usage": str(item["usage"]),
                }
            )
    payload = {
        "ok": not plugin_errors,
        "plugins": sorted(valid_plugins.keys()),
        "plugin_errors": plugin_errors,
        "tools": tools,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print("=== 可用工具总清单 (awkit tools) ===")
    print("[底座命令]")
    for t in tools:
        if t["plugin"] is None:
            print(f"  - {t['scenario']} | `{t['script']}` | {t['summary']} | `{t['usage']}`")
    plugin_tools = [t for t in tools if t["plugin"] is not None]
    if plugin_tools:
        print(f"[活跃插件工具 ({len(plugin_tools)})]")
        for t in plugin_tools:
            print(f"  - [{t['plugin']}] {t['scenario']} | `{t['script']}` | {t['summary']} | `{t['usage']}`")
    else:
        print("[活跃插件工具 (0)] （当前无插件声明工具）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"[WARN] 插件 {pname} 校验失败: {'; '.join(errs)}")
    return 0


def _inspect_docker_bootstrap(root: Path, kit_version: str | None = None) -> dict[str, Any]:
    if not (root / COMPOSE_REL).is_file():
        return {"status": "disabled", "mode": "host", "missing_images": [], "recommended_command": ""}
    if is_in_container():
        return {"status": "in_container", "mode": "container", "missing_images": [], "recommended_command": ""}
    docker_env = read_docker_env(root)
    if (docker_env.get("DOCKER_TARGET") or "local").strip().lower() == "remote-ssh":
        return {"status": "remote", "mode": "remote-ssh", "missing_images": [], "recommended_command": ""}

    registry = collect_base_images(root)
    try:
        required = required_images_for_project(root, registry)
    except ValueError as exc:
        return {
            "status": "invalid_image_chain",
            "mode": "local",
            "missing_images": [],
            "error": str(exc),
            "recommended_command": "",
        }
    up_cmd = f"docker compose -f {COMPOSE_REL} up -d --build"
    if not shutil.which("docker"):
        build_cmd = f"awkit docker build-image --dest {root}"
        return {
            "status": "docker_cli_unavailable",
            "mode": "local",
            "missing_images": [spec.name for spec in required],
            "recommended_command": f"{build_cmd} && {up_cmd}" if required else up_cmd,
        }

    missing: list[str] = []
    for spec in required:
        exists = docker_image_exists(spec.image)
        if exists is None:
            return {
                "status": "docker_unavailable",
                "mode": "local",
                "missing_images": [],
                "recommended_command": f"awkit docker build-image --dest . && {up_cmd}",
            }
        if not exists:
            missing.append(spec.name)
    if missing:
        targets = " ".join(missing)
        return {
            "status": "missing_base_images",
            "mode": "local",
            "missing_images": missing,
            "recommended_command": f"awkit docker build-image {targets} --dest . && {up_cmd}",
        }
    return {"status": "ready", "mode": "local", "missing_images": [], "recommended_command": up_cmd}


def _run_sync_plugins(root: Path, agents_path: Path, as_json: bool, sync_skills: bool = False) -> int:
    kit_ver = _read_local_kit_version(root, agents_path)
    result = sync_plugins(root, kit_version=kit_ver, sync_skills=sync_skills)
    bootstrap: dict[str, Any] | None = None
    if result["ok"]:
        awkit_plugins._update_manifest_plugins(root)
        bootstrap = _inspect_docker_bootstrap(root, kit_version=kit_ver)
        result["docker_bootstrap"] = bootstrap
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    if result["skills_written"]:
        print(f"[SYNC] 已写入/更新技能存根: {result['skills_written']}")
    if result["skills_removed"]:
        print(f"[SYNC] 已清理失效技能存根: {result['skills_removed']}")
    if result["compose_updated"]:
        print(
            f"[SYNC] 已更新 {COMPOSE_REL} 插件编排区块 "
            f"(box_base_image={result.get('box_base_image', '')})"
        )
    if result.get("deps_updated"):
        print(f"[SYNC] 已更新依赖文件插件区块: {result['deps_updated']}")
    if result["seeds_copied"]:
        print(f"[SYNC] 已补齐缺失工作区种子: {result['seeds_copied']}")
    if result["log_tags_added"]:
        print(f"[SYNC] 已合并日志标签至 .awkit/log_schema.json: {result['log_tags_added']}")
    if result.get("docker_env_updated"):
        print("[SYNC] 已创建/更新 .docker/.env（保留全部人类注释与自定义键）")
    if result["errors"]:
        for pname, errs in sorted(result["errors"].items()):
            for err in errs:
                print(f"[FAIL] 插件同步错误 ({pname}): {err}", file=sys.stderr)
        return 1
    print(f"[OK] 插件同步完成（活跃插件={len(result['plugins'])}）。")
    if bootstrap:
        st = bootstrap.get("status", "")
        rec_cmd = bootstrap.get("recommended_command", "")
        if st == "ready" and rec_cmd:
            print(f"[DOCKER] 本机已具备所需基础镜像，可直接启动：\n  {rec_cmd}")
        elif st == "missing_base_images":
            missing_str = ", ".join(bootstrap.get("missing_images") or [])
            print(f"[DOCKER] 本机缺少基础镜像 ({missing_str})，请先在宿主机构建：\n  {rec_cmd}")
        elif st == "docker_cli_unavailable":
            print("[DOCKER] 未检测到本机 docker 命令；安装 Docker 后可按 .docker/README.md 构建并启动容器。")
        elif st == "remote":
            print("[DOCKER] 当前为 remote-ssh 模式，请在远程服务器原位构建并启动容器。")
        elif st == "invalid_image_chain":
            print(f"[WARN] 基础镜像依赖链配置异常: {bootstrap.get('error', '')}", file=sys.stderr)
    return 0


def run_brief(dest: Path, agents: Path | None = None, as_json: bool = False) -> int:
    root = Path(dest).resolve()
    ap = resolve_path(root, agents) if agents is not None else (root / "AGENTS.md")
    return _run_brief(root, ap, as_json)


def run_tools(dest: Path, agents: Path | None = None, as_json: bool = False) -> int:
    root = Path(dest).resolve()
    ap = resolve_path(root, agents) if agents is not None else (root / "AGENTS.md")
    return _run_tools(root, ap, as_json)


def run_sync_plugins(dest: Path, agents: Path | None = None, as_json: bool = False, sync_skills: bool = False) -> int:
    root = Path(dest).resolve()
    ap = resolve_path(root, agents) if agents is not None else (root / "AGENTS.md")
    return _run_sync_plugins(root, ap, as_json, sync_skills=sync_skills)


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        _configure_stdio()
    fast_ap = argparse.ArgumentParser(add_help=False)
    fast_ap.add_argument("--dest", type=Path, default=None)
    fast_ap.add_argument("--brief", action="store_true")
    fast_ap.add_argument("--tools", action="store_true")
    fast_ap.add_argument("--sync-plugins", action="store_true")
    fast_ap.add_argument("--skills", action="store_true")
    fast_ap.add_argument("--agents", type=Path, default=None)
    fast_ap.add_argument("--json", action="store_true")
    fast_ap.add_argument("--install-hook", action="store_true")
    fast_ap.add_argument("--uninstall-hook", action="store_true")
    fast_args, _ = fast_ap.parse_known_args(argv)

    root = resolve_default_dest(fast_args.dest)
    agents_path = resolve_path(root, fast_args.agents) if fast_args.agents is not None else (root / "AGENTS.md")

    if fast_args.install_hook:
        return _install_pre_commit_hook(root)
    if fast_args.uninstall_hook:
        return _uninstall_pre_commit_hook(root)
    if fast_args.brief:
        return _run_brief(root, agents_path, fast_args.json)
    if fast_args.tools:
        return _run_tools(root, agents_path, fast_args.json)
    if fast_args.sync_plugins:
        return _run_sync_plugins(root, agents_path, fast_args.json, sync_skills=fast_args.skills)

    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, _plugin_errors = discover_active_plugins(root, kit_version=kit_ver)
    checks, load_errors, check_plugins = discover_checks(BUILTIN_CHECKS_DIR, root=root, plugins=valid_plugins)

    ap = argparse.ArgumentParser(prog="awkit lint", description=__doc__)
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--config", type=Path, default=None, help="质检配置文件路径（默认 <dest>/.awkit/config.json）")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
    ap.add_argument("--brief", action="store_true", help="输出开工状态快照")
    ap.add_argument("--tools", action="store_true", help="汇总输出底座与活跃插件声明的工具清单")
    ap.add_argument("--sync-plugins", action="store_true", help="同步插件声明文件至工作区")
    ap.add_argument("--skills", action="store_true", help="配合 --sync-plugins 导出 .agents/skills/ 存根")
    ap.add_argument("--only", action="append", default=[], help="仅运行指定模块（可重复或逗号分隔）")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定模块（可重复或逗号分隔）")
    ap.add_argument("--agents", type=Path, default=None, help="AGENTS.md 路径")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")
    ap.add_argument("--install-hook", action="store_true", help="安装 Git pre-commit 治理门禁钩子")
    ap.add_argument("--uninstall-hook", action="store_true", help="卸载 Git pre-commit 治理门禁钩子")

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
