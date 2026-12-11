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
import subprocess
import sys
from pathlib import Path
from typing import Any

AI_SRC_DIR = Path(__file__).resolve().parent
ROOT = AI_SRC_DIR.parent
if str(AI_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SRC_DIR))

from lint_checks import LintContext, resolve_path  # noqa: E402


def discover_checks(checks_dir: Path) -> dict[str, Any]:
    modules: dict[str, Any] = {}
    if not checks_dir.is_dir():
        return modules
    for fp in sorted(checks_dir.glob("check_*.py")):
        mod_name = f"lint_checks.{fp.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, fp)
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        check_name = getattr(mod, "NAME", fp.stem.removeprefix("check_"))
        if hasattr(mod, "run"):
            modules[check_name] = mod
    return modules


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {"enabled": ["governance"], "options": {}}
    return json.loads(config_path.read_text(encoding="utf-8"))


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
PY_BIN=$(command -v python3 || command -v python || true)
if [ -n "$PY_BIN" ] && [ -f "ai_src/lint.py" ]; then
  "$PY_BIN" ai_src/lint.py --only governance
  if [ -f "ai_src/task_ctl.py" ] && [ -d "ai_docs/tasks" ]; then
    "$PY_BIN" ai_src/task_ctl.py check
  fi
fi
{HOOK_END}"""


def _resolve_hooks_dir(root: Path) -> Path | None:
    res = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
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
        old = hook_path.read_text(encoding="utf-8")
        if HOOK_BEGIN in old and HOOK_END in old:
            new_txt = re.sub(
                rf"{re.escape(HOOK_BEGIN)}.*?{re.escape(HOOK_END)}",
                HOOK_SNIPPET,
                old,
                flags=re.DOTALL,
            )
        else:
            sep = "\n" if old and not old.endswith("\n") else ""
            new_txt = old + sep + "\n" + HOOK_SNIPPET + "\n"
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
    old = hook_path.read_text(encoding="utf-8")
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


def main() -> int:
    checks = discover_checks(AI_SRC_DIR / "lint_checks")

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "ai_docs" / "lint_config.json", help="质检配置文件路径")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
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
    if args.install_hook:
        return _install_pre_commit_hook(ROOT)
    if args.uninstall_hook:
        return _uninstall_pre_commit_hook(ROOT)
    config = load_config(resolve_path(ROOT, args.config))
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
                ]
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        print("=== 已安装质检模块 ===")
        for name, mod in checks.items():
            state = "enabled" if name in enabled_cfg else "disabled"
            desc = getattr(mod, "DESCRIPTION", "")
            print(f"  - {name} [{state}]: {desc}")
        return 0

    only_set = {x.strip() for item in args.only for x in item.split(",") if x.strip()}
    skip_set = {x.strip() for item in args.skip for x in item.split(",") if x.strip()}

    if only_set:
        unknown = sorted(only_set - set(checks))
        if unknown:
            msg = f"[FAIL] --only 包含未安装模块: {unknown}"
            if args.json:
                print(json.dumps({"ok": False, "checks": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 1
        to_run = [name for name in checks if name in only_set and name not in skip_set]
    else:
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
            with contextlib.redirect_stdout(buf):
                iss, warn = checks[name].run(ctx)
            out_txt = buf.getvalue().strip()
            if out_txt:
                captured_logs.extend(out_txt.splitlines())
        else:
            iss, warn = checks[name].run(ctx)
        all_issues.extend(iss)
        all_warnings.extend(warn)

    if args.json:
        payload = {
            "ok": not all_issues,
            "checks": to_run,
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

    print("\n[OK] 全部体检项通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
