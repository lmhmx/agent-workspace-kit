#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用模块化项目质检总调度器（插件自注册参数，支持 --json 与 ai_docs/lint_config.json 自由扩展）。

用法示例：
    python ai_src/lint.py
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

from lint_checks import LintContext, resolve_path  # noqa: E402


def discover_checks(checks_dir: Path) -> tuple[dict[str, Any], dict[str, str]]:
    modules: dict[str, Any] = {}
    load_errors: dict[str, str] = {}
    name_sources: dict[str, str] = {}
    if not checks_dir.is_dir():
        return modules, load_errors
    for fp in sorted(checks_dir.glob("check_*.py")):
        mod_name = f"lint_checks.{fp.stem}"
        fallback_name = fp.stem.removeprefix("check_")
        spec = importlib.util.spec_from_file_location(mod_name, fp)
        if spec is None or spec.loader is None:
            load_errors[fallback_name] = f"无法创建模块加载器: {fp.name}"
            continue
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:
            load_errors[fallback_name] = f"{type(exc).__name__}: {exc}"
            continue
        check_name = getattr(mod, "NAME", fallback_name)
        if check_name == "governance" and fp.name != "check_governance.py":
            load_errors[fp.stem] = f"插件名 'governance' 为系统保留模块，禁止覆盖 ({fp.name})"
            continue
        if check_name in modules:
            load_errors[fp.stem] = f"插件名 {check_name!r} 与 {name_sources[check_name]} 冲突"
            continue
        if hasattr(mod, "run"):
            modules[check_name] = mod
            name_sources[check_name] = fp.name
    return modules, load_errors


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
        return {"enabled": ["governance"], "options": {}}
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
  if [ -f "ai_src/task_ctl.py" ]; then
    "$PY_BIN" ai_src/task_ctl.py check --staged || exit 1
  fi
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


def _extract_b1_items(agents_path: Path) -> list[str]:
    if not agents_path.is_file():
        return []
    lines = agents_path.read_text(encoding="utf-8").splitlines()
    start: int | None = None
    items: list[str] = []
    for idx, line in enumerate(lines):
        if line.startswith("## ") and "B1." in line:
            start = idx + 1
            continue
        if start is not None:
            if line.startswith("## ") or line.startswith("# "):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                items.append(stripped[2:])
    return items


def _collect_brief_tasks(root: Path) -> list[dict[str, Any]]:
    tasks: dict[str, dict[str, Any]] = {}
    task_ctl_path = AI_SRC_DIR / "task_ctl.py"
    if task_ctl_path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("_task_ctl_brief", task_ctl_path)
            if spec and spec.loader:
                tmod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(tmod)
                state_dir = tmod._shared_state_dir(root)
                active = tmod._collect_all_active(root, state_dir)
                for trk, info in sorted(active.items()):
                    tasks[trk] = {
                        "track": trk,
                        "tool": info.get("tool", ""),
                        "files": info.get("files", []),
                        "worktree": info.get("worktree", ""),
                    }
        except Exception:
            pass
    if not tasks:
        tasks_dir = root / "ai_docs" / "tasks"
        if tasks_dir.is_dir():
            for fp in sorted(tasks_dir.glob("*.md")):
                if not fp.name.startswith("_"):
                    tasks[fp.stem] = {"track": fp.stem, "tool": "", "files": [], "worktree": str(root)}
    return list(tasks.values())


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
    configured = (root / "compose.yml").is_file() or (root / ".docker" / "docker-compose.yml").is_file()
    if not configured:
        return {"configured": False, "container": None, "status": "none"}
    if not shutil.which("docker"):
        return {"configured": True, "container": "box", "status": "docker_cli_unavailable"}
    try:
        ps_res = subprocess.run(
            ["docker", "compose", "ps", "-a", "-q", "box"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
    except Exception:
        return {"configured": True, "container": "box", "status": "unavailable"}
    if ps_res.returncode != 0:
        return {"configured": True, "container": "box", "status": "unavailable"}
    cid = next((line.strip() for line in ps_res.stdout.splitlines() if line.strip()), "")
    if not cid:
        return {"configured": True, "container": "box", "status": "not_running"}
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
            return {"configured": True, "container": "box", "status": "unavailable"}
        raw_name, _, raw_status = insp.stdout.strip().partition("|")
        cname = raw_name.lstrip("/") or "box"
        status = raw_status.strip() or "unknown"
        return {"configured": True, "container": cname, "status": status}
    except Exception:
        return {"configured": True, "container": "box", "status": "unavailable"}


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
    has_handoff = any(p in ("AGENTS.md", "ai_docs/events.jsonl") for p in dirty_paths)
    return has_work and not has_handoff


def _has_worktree_missing_env(root: Path) -> bool:
    if not (root / ".git").is_file() or (root / ".env").is_file():
        return False
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return False
    if res.returncode != 0 or not res.stdout.strip():
        return False
    common_dir = (root / res.stdout.strip()).resolve()
    main_root = common_dir.parent
    return (main_root / ".env").is_file()


def _run_brief(root: Path, agents_path: Path, as_json: bool) -> int:
    git_info = _collect_brief_git(root)
    topic_tasks = _collect_brief_topic_tasks(root)
    completed_topic_tasks = [tt["file"] for tt in topic_tasks if tt["open"] == 0 and tt["done"] > 0]
    dirty_paths = git_info.pop("dirty_paths", [])
    handoff_hint = _has_unstaged_work_without_handoff(dirty_paths)
    has_parallel = (AI_SRC_DIR / "task_ctl.py").is_file()
    has_changelog = (AI_SRC_DIR / "log_tool.py").is_file() or (root / "ai_docs" / "events.jsonl").is_file()
    worktree_env_reminder = _has_worktree_missing_env(root)
    payload = {
        "ok": True,
        "root": str(root),
        "b1": _extract_b1_items(agents_path),
        "tasks": _collect_brief_tasks(root),
        "topic_tasks": topic_tasks,
        "completed_topic_tasks": completed_topic_tasks,
        "git": git_info,
        "recent_events": _collect_brief_events(root, limit=3),
        "container": _collect_brief_container(root),
        "handoff_reminder": handoff_hint,
        "worktree_env_reminder": worktree_env_reminder,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print("=== 开工状态快照 (lint --brief) ===")
    print("[B1 交接]")
    if payload["b1"]:
        for item in payload["b1"]:
            print(f"  - {item}")
    else:
        print("  - （未找到 B1 条目）")

    tasks = payload["tasks"]
    if has_parallel or tasks:
        if tasks:
            print(f"[并行任务卡 ({len(tasks)})]")
            for t in tasks:
                print(f"  - {t['track']} [{t.get('tool', '')}] files={t.get('files', [])}")
        else:
            print("[并行任务卡] 无活跃卡（串行模式）")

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
    if c.get("configured"):
        print(f"[容器] {c['container']} -> {c['status']}")
    else:
        print("[容器] 未配置")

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
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 AGENTS.md 与 events.jsonl 尚未更新（阶段收工时请记得同步）。")
        else:
            print("[提醒] 检测到 src/ 或 docs/ 有未提交改动，但 AGENTS.md B1 尚未更新（阶段收工时请记得刷新交接状态）。")
    if worktree_env_reminder:
        print("[提醒] 当前为 git worktree 且缺少本机 .env，可从主工作区复制 .env（或由 task_ctl.py new 自动同步）以继承宿主机字体/UID 配置。")
    if completed_topic_tasks:
        print(f"[提醒] 以下专题计划已全部完成，建议归档至 ai_docs/topics/archive/: {', '.join(completed_topic_tasks)}")
    return 0


def main() -> int:
    _configure_stdio()
    fast_ap = argparse.ArgumentParser(add_help=False)
    fast_ap.add_argument("--brief", action="store_true")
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

    checks, load_errors = discover_checks(AI_SRC_DIR / "lint_checks")

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "ai_docs" / "lint_config.json", help="质检配置文件路径")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
    ap.add_argument("--brief", action="store_true", help="输出开工状态快照（B1/任务卡/Git/容器/最近日志）")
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
        config = load_config(resolve_path(ROOT, args.config))
    except Exception as exc:
        msg = f"[FAIL] 质检配置文件加载失败 ({args.config}): {exc}"
        if args.json:
            print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1
    enabled_cfg = list(config.get("enabled", []))

    if args.list:
        if args.json:
            payload = {
                "checks": [
                    {
                        "name": name,
                        "enabled": name in enabled_cfg,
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
            state = "enabled" if name in enabled_cfg else "disabled"
            desc = getattr(mod, "DESCRIPTION", "")
            print(f"  - {name} [{state}]: {desc}")
        for name, err in sorted(load_errors.items()):
            state = "enabled" if name in enabled_cfg else "disabled"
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
            msg = f"[FAIL] lint_config.json enabled 包含未安装模块: {missing_cfg}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        to_run = [name for name in enabled_cfg if name in checks and name not in skip_set]
        for name, mod in checks.items():
            if name not in to_run and name not in skip_set and _cli_triggered(mod, args):
                to_run.append(name)

    ctx = LintContext(
        root=ROOT,
        config=config,
        args=args,
        agents_path=resolve_path(ROOT, args.agents),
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
        all_issues.append("未实际执行任何质检模块（请检查 enabled 配置或传入目标参数，如 --tex/--md/--docx/--pptx）")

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
