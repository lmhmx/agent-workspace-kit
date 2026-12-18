#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用模块化项目质检总调度器（支持 ai_src/lint_checks/ 与 ai_plugins/ 自包含插件自动发现、--brief/--tools/--sync-plugins/--json）。

用法示例：
    python ai_src/lint.py
    python ai_src/lint.py --brief
    python ai_src/lint.py --tools
    python ai_src/lint.py --sync-plugins
    python ai_src/lint.py --list
    python ai_src/lint.py --json
    python ai_src/lint.py --only governance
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

AI_SRC_DIR = Path(__file__).resolve().parent
ROOT = AI_SRC_DIR.parent
if str(AI_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SRC_DIR))

from lint_checks import (  # noqa: E402
    COMPOSE_REL,
    LintContext,
    discover_installed_plugins,
    parse_kit_version_from_agents,
    read_docker_env,
    resolve_docker_bootstrap_plan,
    resolve_path,
    sync_plugins,
)

BASE_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "plugin": None,
        "scenario": "开工一键状态快照",
        "script": "ai_src/lint.py",
        "summary": "聚合 README.md 进展与聚焦任务、已安装插件路由、专题计划、Git 与容器状态",
        "usage": "python ai_src/lint.py --brief",
    },
    {
        "plugin": None,
        "scenario": "项目交付与治理体检",
        "script": "ai_src/lint.py",
        "summary": "自动加载 ai_src/lint_checks/ 与 ai_plugins/ 质检模块，支持 --json 与 --install-hook",
        "usage": "python ai_src/lint.py --only governance",
    },
    {
        "plugin": None,
        "scenario": "动态工具总清单",
        "script": "ai_src/lint.py",
        "summary": "聚合底座与全部已安装插件声明的工具入口（支持 --json）",
        "usage": "python ai_src/lint.py --tools",
    },
    {
        "plugin": None,
        "scenario": "宿主机插件同步",
        "script": "ai_src/lint.py",
        "summary": "刷新 .agents/skills/ 薄存根、.docker/compose.yml 插件编排区块、工作区种子与日志标签",
        "usage": "python ai_src/lint.py --sync-plugins",
    },
    {
        "plugin": None,
        "scenario": "插件运行时钩子总线",
        "script": "ai_src/hook_bus.py",
        "summary": "按插件 id 顺序分发 session-start/pre-edit/pre-bash/stop 至已安装插件 hooks（零插件安全放行）",
        "usage": "python ai_src/hook_bus.py --help",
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


def discover_checks(
    checks_dir: Path,
    plugins: dict[str, tuple[Path, dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    modules: dict[str, Any] = {}
    load_errors: dict[str, str] = {}
    name_sources: dict[str, str] = {}
    check_plugins: dict[str, str] = {}

    if checks_dir.is_dir():
        for fp in sorted(checks_dir.glob("check_*.py")):
            _load_check_file(
                fp=fp,
                mod_name=f"lint_checks.{fp.stem}",
                source_label=fp.name,
                modules=modules,
                load_errors=load_errors,
                name_sources=name_sources,
                check_plugins=check_plugins,
                plugin_id=None,
            )

    for pid, (pdir, pdata) in sorted((plugins or {}).items()):
        checks_cfg = (pdata.get("contributions") or {}).get("checks") or {}
        rel_dir = checks_cfg.get("dir")
        if not isinstance(rel_dir, str) or not rel_dir.strip():
            continue
        p_checks_dir = (pdir / Path(*rel_dir.strip().replace("\\", "/").split("/"))).resolve()
        if not p_checks_dir.is_dir():
            continue
        p_scripts_dir = (pdir / "scripts").resolve()
        safe_pid = re.sub(r"[^A-Za-z0-9_]", "_", pid)
        injected: list[str] = []
        for candidate in (p_checks_dir, p_scripts_dir):
            if candidate.is_dir():
                cand_str = str(candidate)
                if cand_str not in sys.path:
                    sys.path.insert(0, cand_str)
                    injected.append(cand_str)
        try:
            for fp in sorted(p_checks_dir.glob("check_*.py")):
                _load_check_file(
                    fp=fp,
                    mod_name=f"kit_plugin_{safe_pid}_{fp.stem}",
                    source_label=f"ai_plugins/{pid}/{rel_dir}/{fp.name}",
                    modules=modules,
                    load_errors=load_errors,
                    name_sources=name_sources,
                    check_plugins=check_plugins,
                    plugin_id=pid,
                )
        finally:
            for entry in injected:
                if entry in sys.path:
                    sys.path.remove(entry)

    return modules, load_errors, check_plugins


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {"enabled": ["governance"], "disabled": [], "targets": {}, "options": {}, "plugins": {}}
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
HOOK_SNIPPET = f"""{HOOK_BEGIN}
PY_BIN=""
for _kit_cand in python3 python py; do
  if command -v "$_kit_cand" >/dev/null 2>&1 && "$_kit_cand" -c "import sys" >/dev/null 2>&1; then
    PY_BIN="$_kit_cand"
    break
  fi
done
if [ -f "ai_src/lint.py" ]; then
  if [ -z "$PY_BIN" ]; then
    echo "[FAIL] pre-commit 门禁未找到可用 Python 解释器（python3/python/py）" >&2
    exit 1
  fi
  "$PY_BIN" ai_src/lint.py --only governance || exit 1
fi
{HOOK_END}"""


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
    """判断 shebang 行是否指向 POSIX 兼容 shell（sh/bash/dash/zsh/ash/ksh 或 env <shell>）。"""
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
    if hook_path.is_file():
        old = hook_path.read_text(encoding="utf-8-sig")
        if HOOK_BEGIN in old and HOOK_END in old:
            new_txt = re.sub(
                rf"{re.escape(HOOK_BEGIN)}.*?{re.escape(HOOK_END)}",
                HOOK_SNIPPET,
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
                        "已拒绝注入以免破坏原钩子；请手动在其内调用 `python ai_src/lint.py --only governance`。",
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
            new_txt = head + HOOK_SNIPPET + "\n" + ("\n" + tail if tail and not tail.startswith("\n") else tail)
    else:
        new_txt = "#!/bin/sh\nset -e\n\n" + HOOK_SNIPPET + "\n"
    hook_path.write_text(new_txt, encoding="utf-8", newline="\n")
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
    if not meaningful:
        hook_path.unlink()
        print(f"[OK] 已移除 pre-commit 钩子: {hook_path}")
    else:
        hook_path.write_text(cleaned.rstrip() + "\n", encoding="utf-8", newline="\n")
        print(f"[OK] 已从 pre-commit 钩子移除模板门禁区块（保留原有自定义脚本）: {hook_path}")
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


def _extract_b1_items(agents_path: Path) -> list[str]:
    if not agents_path.is_file():
        return []
    lines = agents_path.read_text(encoding="utf-8-sig").splitlines()
    start: int | None = None
    items: list[str] = []
    for idx, line in enumerate(lines):
        if line.startswith("## ") and "B1." in line and ("交接" in line or "项目概览" in line):
            start = idx + 1
            continue
        if start is not None:
            if line.startswith("## ") or line.startswith("# "):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                items.append(stripped[2:])
    return items


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ")[-1].strip()
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace("\\", "/")


def _collect_brief_git(root: Path) -> dict[str, Any]:
    if not (root / ".git").exists():
        return {"is_git": False, "recent_commits": []}
    try:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        st = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        lg = subprocess.run(
            ["git", "log", "--oneline", "-5"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return {
            "is_git": True,
            "branch": "unknown",
            "dirty_count": 0,
            "dirty_preview": [],
            "dirty_paths": [],
            "recent_commits": [],
        }
    raw_lines = [l for l in st.stdout.splitlines() if len(l) >= 4] if st.returncode == 0 else []
    dirty = [l.strip() for l in raw_lines]
    dirty_paths = [_parse_porcelain_path(l) for l in raw_lines]
    recent_commits = [l.strip() for l in lg.stdout.splitlines() if l.strip()] if lg.returncode == 0 else []
    return {
        "is_git": True,
        "branch": br.stdout.strip() if br.returncode == 0 else "unknown",
        "dirty_count": len(dirty),
        "dirty_preview": dirty[:10],
        "dirty_paths": dirty_paths,
        "recent_commits": recent_commits,
    }


def _collect_brief_events(root: Path, limit: int = 3) -> list[dict[str, Any]]:
    ev_path = root / "ai_docs" / "events.jsonl"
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
    docker_env = read_docker_env(root)
    target = (docker_env.get("DOCKER_TARGET") or "local").strip().lower()
    if target == "remote-ssh":
        host = (docker_env.get("REMOTE_SSH_HOST") or "").strip()
        rdir = (docker_env.get("REMOTE_PROJECT_DIR") or "").strip()
        return {
            "configured": configured,
            "mode": "remote-ssh",
            "container": "box",
            "remote_host": host,
            "remote_dir": rdir,
            "status": "remote_configured" if (host and rdir) else "remote_incomplete",
        }
    if not configured:
        return {"configured": False, "mode": "host", "container": None, "status": "none"}
    if not shutil.which("docker"):
        return {"configured": True, "mode": "local", "container": "box", "status": "docker_cli_unavailable"}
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
        return {"configured": True, "mode": "local", "container": "box", "status": "unavailable"}
    if ps_res.returncode != 0:
        return {"configured": True, "mode": "local", "container": "box", "status": "unavailable"}
    cid = next((line.strip() for line in ps_res.stdout.splitlines() if line.strip()), "")
    if not cid:
        return {"configured": True, "mode": "local", "container": "box", "status": "not_running"}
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
            return {"configured": True, "mode": "local", "container": "box", "status": "unavailable"}
        raw_name, _, raw_status = insp.stdout.strip().partition("|")
        cname = raw_name.lstrip("/") or "box"
        status = raw_status.strip() or "unknown"
        return {"configured": True, "mode": "local", "container": cname, "status": status}
    except Exception:
        return {"configured": True, "mode": "local", "container": "box", "status": "unavailable"}


def _collect_brief_topic_tasks(root: Path) -> list[dict[str, Any]]:
    topics_dir = root / "ai_docs" / "topics"
    if not topics_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for fp in sorted(topics_dir.glob("task-*.md")):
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


def _has_unstaged_work_without_handoff(dirty_paths: list[str]) -> bool:
    if not dirty_paths:
        return False
    has_work = any(p.startswith(("src/", "docs/")) for p in dirty_paths)
    has_handoff = any(p in ("README.md", "AGENTS.md", "ai_docs/events.jsonl") for p in dirty_paths)
    return has_work and not has_handoff


def _run_brief(root: Path, agents_path: Path, as_json: bool) -> int:
    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, plugin_errors = discover_installed_plugins(root, kit_version=kit_ver)
    plugins_summary: list[dict[str, str]] = []
    for pid, (_, pdata) in sorted(valid_plugins.items()):
        rel_skill = str((pdata.get("activation") or {}).get("skill", "SKILL.md")).strip().replace("\\", "/")
        while rel_skill.startswith("./"):
            rel_skill = rel_skill[2:]
        plugins_summary.append(
            {
                "id": pid,
                "name": str(pdata.get("name", pid)),
                "version": str(pdata.get("version", "")),
                "when": str((pdata.get("activation") or {}).get("when", "")),
                "skill": f"ai_plugins/{pid}/{rel_skill}",
            }
        )

    git_info = _collect_brief_git(root)
    topic_tasks = _collect_brief_topic_tasks(root)
    completed_topic_tasks = [tt["file"] for tt in topic_tasks if tt["open"] == 0 and tt["done"] > 0]
    dirty_paths = git_info.pop("dirty_paths", [])
    handoff_hint = _has_unstaged_work_without_handoff(dirty_paths)
    has_changelog = (
        (root / "ai_plugins" / "changelog" / "scripts" / "log_tool.py").is_file()
        or (root / "ai_docs" / "events.jsonl").is_file()
    )
    readme_status = _extract_readme_status(root / "README.md")
    legacy_b1 = [] if (readme_status["progress"] or readme_status["focus"]) else _extract_b1_items(agents_path)
    payload = {
        "ok": not plugin_errors,
        "root": str(root),
        "readme_status": readme_status,
        "b1": readme_status["progress"] or legacy_b1,
        "plugins": plugins_summary,
        "plugin_errors": plugin_errors,
        "topic_tasks": topic_tasks,
        "completed_topic_tasks": completed_topic_tasks,
        "git": git_info,
        "recent_events": _collect_brief_events(root, limit=3),
        "container": _collect_brief_container(root),
        "handoff_reminder": handoff_hint,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print("=== 开工状态快照 (lint --brief) ===")
    if readme_status["progress"] or readme_status["focus"]:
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
    else:
        print("[B1 交接]")
        if legacy_b1:
            for item in legacy_b1:
                print(f"  - {item}")
        else:
            print("  - （未找到 README.md「当前进展」或 B1 交接条目）")

    print(f"[已安装插件 ({len(plugins_summary)})]")
    if plugins_summary:
        for p in plugins_summary:
            print(f"  - {p['id']}: {p['when']} -> {p['skill']}")
    elif not plugin_errors:
        print("  - （无；可按需运行 awkit plugin add 或放入 ai_plugins/<id>/）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"  [WARN] 插件 ai_plugins/{pname} 校验失败: {'; '.join(errs)}")

    if topic_tasks:
        print(f"[专题计划 ({len(topic_tasks)})]")
        for tt in topic_tasks:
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
    if c.get("mode") == "remote-ssh":
        if c.get("status") == "remote_configured":
            print(
                f"[容器] 模式=remote-ssh (host={c.get('remote_host', '')}, dir={c.get('remote_dir', '')}) — "
                "本地为控制桩，业务代码与容器命令须在远程服务器原位执行（如已安装远程插件请按下方插件路由执行）"
            )
        else:
            print(
                "[容器] 模式=remote-ssh (配置不完整：请人类在 .docker/.env 补全 "
                "REMOTE_SSH_HOST=<SSH别名> 与 REMOTE_PROJECT_DIR=<远程绝对路径>，文件顶部附有格式说明)"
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
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 README.md 与 events.jsonl 尚未更新（阶段收工时请记得同步）。")
        else:
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 README.md「当前进展」尚未更新（阶段收工时请记得刷新交接状态）。")
    if completed_topic_tasks:
        print(f"[提醒] 以下专题计划已全部完成，建议归档至 ai_docs/topics/archive/: {', '.join(completed_topic_tasks)}")
    return 0


def _run_tools(root: Path, agents_path: Path, as_json: bool) -> int:
    kit_ver = _read_local_kit_version(root, agents_path)
    valid_plugins, plugin_errors = discover_installed_plugins(root, kit_version=kit_ver)
    tools: list[dict[str, Any]] = [dict(t) for t in BASE_TOOLS]
    for pid, (_, pdata) in sorted(valid_plugins.items()):
        for item in (pdata.get("contributions") or {}).get("tools") or []:
            rel_script = str(item["script"]).strip().replace("\\", "/")
            while rel_script.startswith("./"):
                rel_script = rel_script[2:]
            tools.append(
                {
                    "plugin": pid,
                    "scenario": str(item["scenario"]),
                    "script": f"ai_plugins/{pid}/{rel_script}",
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

    print("=== 可用工具总清单 (lint --tools) ===")
    print("[底座工具]")
    for t in tools:
        if t["plugin"] is None:
            print(f"  - {t['scenario']} | `{t['script']}` | {t['summary']} | `{t['usage']}`")
    plugin_tools = [t for t in tools if t["plugin"] is not None]
    if plugin_tools:
        print(f"[已安装插件工具 ({len(plugin_tools)})]")
        for t in plugin_tools:
            print(f"  - [{t['plugin']}] {t['scenario']} | `{t['script']}` | {t['summary']} | `{t['usage']}`")
    else:
        print("[已安装插件工具 (0)] （当前无插件声明工具）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"[WARN] 插件 ai_plugins/{pname} 校验失败: {'; '.join(errs)}")
    return 0


_DOCKER_DAEMON_ERR_HINTS = (
    "permission denied",
    "cannot connect to the docker daemon",
    "is the docker daemon running",
    "error during connect",
    "pipe/docker_engine",
    "failed to connect to the docker api",
    "docker desktop",
)


def _probe_local_docker_image(docker_bin: str, image: str) -> tuple[str, str]:
    """探测本机单个 Docker 镜像状态，返回 ('present'|'missing'|'unavailable', detail)。"""
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
    except Exception as exc:
        return "unavailable", str(exc)
    if res.returncode == 0:
        return "present", ""
    err_txt = (res.stderr or res.stdout or "").strip()
    low = err_txt.lower()
    if any(hint in low for hint in _DOCKER_DAEMON_ERR_HINTS):
        return "unavailable", err_txt.splitlines()[0] if err_txt else "Docker 守护进程不可用或权限不足"
    return "missing", ""


def _inspect_docker_bootstrap(root: Path, kit_version: str | None = None) -> dict[str, Any]:
    """在 --sync-plugins 末尾按当前项目配置探测本机基础镜像并生成定制一行启动命令。"""
    valid_plugins, _ = discover_installed_plugins(root, kit_version=kit_version)
    plan = resolve_docker_bootstrap_plan(root, valid_plugins)
    compose_cmd = f"docker compose -f {COMPOSE_REL}"
    up_cmd = f"{compose_cmd} up -d --build"
    if not plan["enabled"]:
        return {
            "status": "disabled",
            "mode": "host",
            "box_base_image": "",
            "missing_images": [],
            "recommended_command": "",
            "detail": "",
        }
    if plan["mode"] == "remote-ssh":
        return {
            "status": "remote",
            "mode": "remote-ssh",
            "box_base_image": plan["box_base_image"],
            "missing_images": [],
            "recommended_command": "",
            "detail": "",
        }

    base_chain: list[dict[str, str]] = list(plan["base_chain"])
    box_base = str(plan["box_base_image"])
    full_build_parts = [f"{compose_cmd} --profile base build {item['service']}" for item in base_chain if item.get("service")]
    full_cmd = " && ".join([*full_build_parts, up_cmd]) if full_build_parts else up_cmd

    docker_bin = shutil.which("docker")
    if not docker_bin:
        return {
            "status": "docker_cli_unavailable",
            "mode": "local",
            "box_base_image": box_base,
            "missing_images": [],
            "recommended_command": full_cmd,
            "detail": "未检测到 docker 命令",
        }

    # 先查最终 box_base_image：若已存在，则本机无需构建任何底层共享镜像
    if box_base:
        top_state, top_detail = _probe_local_docker_image(docker_bin, box_base)
        if top_state == "present":
            return {
                "status": "ready",
                "mode": "local",
                "box_base_image": box_base,
                "missing_images": [],
                "recommended_command": up_cmd,
                "detail": "",
            }
        if top_state == "unavailable":
            return {
                "status": "docker_unavailable",
                "mode": "local",
                "box_base_image": box_base,
                "missing_images": [],
                "recommended_command": full_cmd,
                "detail": top_detail,
            }

    missing_images: list[str] = []
    build_parts: list[str] = []
    unbuildable_missing: list[str] = []
    for item in base_chain:
        img = item.get("image", "")
        svc = item.get("service", "")
        if not img:
            continue
        if img == box_base:
            state, detail = "missing", ""
        else:
            state, detail = _probe_local_docker_image(docker_bin, img)
        if state == "unavailable":
            return {
                "status": "docker_unavailable",
                "mode": "local",
                "box_base_image": box_base,
                "missing_images": [],
                "recommended_command": full_cmd,
                "detail": detail,
            }
        if state == "missing":
            missing_images.append(img)
            if svc:
                build_parts.append(f"{compose_cmd} --profile base build {svc}")
            else:
                unbuildable_missing.append(img)

    if unbuildable_missing:
        rec_cmd = up_cmd
    else:
        rec_cmd = " && ".join([*build_parts, up_cmd]) if build_parts else up_cmd

    return {
        "status": "missing_base_images" if missing_images else "ready",
        "mode": "local",
        "box_base_image": box_base,
        "missing_images": missing_images,
        "recommended_command": rec_cmd,
        "detail": (
            f"需先拉取或构建外部镜像: {', '.join(unbuildable_missing)}" if unbuildable_missing else ""
        ),
    }


def _run_sync_plugins(root: Path, agents_path: Path, as_json: bool) -> int:
    kit_ver = _read_local_kit_version(root, agents_path)
    result = sync_plugins(root, kit_version=kit_ver)
    bootstrap: dict[str, Any] | None = None
    if result["ok"]:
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
            f"(box_base_image={result.get('box_base_image', '')}, include={result['compose_includes']})"
        )
    if result["seeds_copied"]:
        print(f"[SYNC] 已补齐缺失工作区种子: {result['seeds_copied']}")
    if result["log_tags_added"]:
        print(f"[SYNC] 已合并日志标签至 ai_docs/log_schema.json: {result['log_tags_added']}")
    if result.get("docker_env_updated"):
        print("[SYNC] 已创建/更新 .docker/.env（保留全部人类注释与自定义键）")
    if result["errors"]:
        for pname, errs in sorted(result["errors"].items()):
            for err in errs:
                print(f"[FAIL] 插件同步错误 ({pname}): {err}", file=sys.stderr)
        return 1
    print(f"[OK] 插件同步完成（已安装插件={len(result['plugins'])}）。")
    if bootstrap:
        st = bootstrap.get("status", "")
        rec_cmd = bootstrap.get("recommended_command", "")
        if st == "ready" and rec_cmd:
            print(f"[DOCKER] 本机已具备基础镜像 ({bootstrap.get('box_base_image', '')})，可直接启动：\n  {rec_cmd}")
        elif st == "missing_base_images":
            missing_str = ", ".join(bootstrap.get("missing_images") or [])
            if bootstrap.get("detail"):
                print(f"[DOCKER] 本机缺少基础镜像 ({missing_str})；{bootstrap['detail']}，就绪后执行：\n  {rec_cmd}")
            else:
                print(f"[DOCKER] 本机缺少共享基础镜像 ({missing_str})，首次一键构建并启动：\n  {rec_cmd}")
        elif st == "docker_unavailable":
            detail = bootstrap.get("detail") or "守护进程未运行或权限不足"
            print(
                f"[DOCKER] 暂无法连接本机 Docker（{detail}）；确认 Docker 已启动（Linux 可加 sudo 或加入 docker 组）后执行：\n"
                f"  {rec_cmd}"
            )
        elif st == "docker_cli_unavailable":
            print("[DOCKER] 未检测到本机 docker 命令；安装 Docker 后可按 ai_docs/WORKSPACE.md 构建并启动容器。")
        elif st == "remote":
            print("[DOCKER] 当前为 remote-ssh 模式，请在远程服务器原位构建并启动容器（见已安装远程插件文档）。")
    return 0


def main() -> int:
    _configure_stdio()
    fast_ap = argparse.ArgumentParser(add_help=False)
    fast_ap.add_argument("--brief", action="store_true")
    fast_ap.add_argument("--tools", action="store_true")
    fast_ap.add_argument("--sync-plugins", action="store_true")
    fast_ap.add_argument("--agents", type=Path, default=ROOT / "AGENTS.md")
    fast_ap.add_argument("--json", action="store_true")
    fast_ap.add_argument("--install-hook", action="store_true")
    fast_ap.add_argument("--uninstall-hook", action="store_true")
    fast_args, _ = fast_ap.parse_known_args()
    if fast_args.install_hook:
        return _install_pre_commit_hook(ROOT)
    if fast_args.uninstall_hook:
        return _uninstall_pre_commit_hook(ROOT)
    if fast_args.brief:
        return _run_brief(ROOT, resolve_path(ROOT, fast_args.agents), fast_args.json)
    if fast_args.tools:
        return _run_tools(ROOT, resolve_path(ROOT, fast_args.agents), fast_args.json)
    if fast_args.sync_plugins:
        return _run_sync_plugins(ROOT, resolve_path(ROOT, fast_args.agents), fast_args.json)

    kit_ver = _read_local_kit_version(ROOT, resolve_path(ROOT, fast_args.agents))
    valid_plugins, _plugin_errors = discover_installed_plugins(ROOT, kit_version=kit_ver)
    checks, load_errors, check_plugins = discover_checks(AI_SRC_DIR / "lint_checks", plugins=valid_plugins)

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "ai_docs" / "lint_config.json", help="质检配置文件路径")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
    ap.add_argument("--brief", action="store_true", help="输出开工状态快照（B1/已安装插件/专题计划/Git/容器/最近日志）")
    ap.add_argument("--tools", action="store_true", help="汇总输出底座与已安装插件声明的工具清单")
    ap.add_argument("--sync-plugins", action="store_true", help="宿主机同步插件技能存根、.docker/compose.yml 插件编排区块、工作区种子与日志标签")
    ap.add_argument("--only", action="append", default=[], help="仅运行指定模块（可重复或逗号分隔）")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定模块（可重复或逗号分隔）")
    ap.add_argument("--agents", type=Path, default=ROOT / "AGENTS.md", help="AGENTS.md 路径")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")
    ap.add_argument("--install-hook", action="store_true", help="安装 Git pre-commit 治理门禁钩子")
    ap.add_argument("--uninstall-hook", action="store_true", help="卸载 Git pre-commit 治理门禁钩子")

    for mod in checks.values():
        reg = getattr(mod, "register_args", None)
        if callable(reg):
            reg(ap)

    args = ap.parse_args()
    try:
        raw_config = load_config(resolve_path(ROOT, args.config))
    except Exception as exc:
        msg = f"[FAIL] 质检配置文件加载失败 ({args.config}): {exc}"
        if args.json:
            print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1

    # 按 plugin_id 隔离保存插件 default_options（杜绝跨插件或污染 governance 命名空间）
    disabled_set = {x for x in (raw_config.get("disabled") or []) if isinstance(x, str)}
    plugin_default_options: dict[str, dict[str, Any]] = {}
    plugin_enabled: list[str] = []
    plugin_on_demand: set[str] = set()
    for pid, (_, pdata) in sorted(valid_plugins.items()):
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
        root=ROOT,
        config=config,
        args=args,
        agents_path=resolve_path(ROOT, args.agents),
        check_plugins=check_plugins,
        plugin_default_options=plugin_default_options,
    )

    all_issues: list[str] = []
    all_warnings: list[str] = []
    captured_logs: list[str] = []

    for name in to_run:
        if args.json:
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    iss, warn = checks[name].run(ctx)
            except Exception as exc:
                iss = [f"[{name}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
            out_txt = buf.getvalue().strip()
            if out_txt:
                captured_logs.extend(out_txt.splitlines())
        else:
            try:
                iss, warn = checks[name].run(ctx)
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
