#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段复杂任务清单（docs/dev/tasks/<slug>.md）轻量生命周期管理（纯标准库，做完即删）。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .common import PROJECT_TASKS_REL, get_tz, resolve_default_dest

TASK_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
_OPEN_ITEM_RE = re.compile(r"^\s*[-*]\s+\[ \]", re.MULTILINE)
_DONE_ITEM_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]", re.MULTILINE)


def _normalize_slug(raw: str) -> str:
    s = raw.strip()
    if s.lower().endswith(".md"):
        s = s[:-3]
    if not TASK_SLUG_RE.match(s) or ".." in s:
        raise ValueError(f"非法任务标识 {raw!r}（仅允许字母/数字/下划线/点/连字符，且不含 '..'）")
    return s


def list_tasks(dest: Path) -> list[dict[str, Any]]:
    root = dest.resolve()
    tdir = root / PROJECT_TASKS_REL
    if not tdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for fp in sorted(tdir.glob("*.md")):
        txt = fp.read_text(encoding="utf-8-sig", errors="replace")
        title = fp.stem
        for ln in txt.splitlines():
            s = ln.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
        open_cnt = len(_OPEN_ITEM_RE.findall(txt))
        done_cnt = len(_DONE_ITEM_RE.findall(txt))
        out.append(
            {
                "slug": fp.stem,
                "file": fp.name,
                "rel_path": fp.relative_to(root).as_posix(),
                "title": title,
                "open": open_cnt,
                "done": done_cnt,
                "lines": len(txt.splitlines()),
                "completed": open_cnt == 0 and done_cnt > 0,
            }
        )
    return out


def create_task(
    dest: Path,
    raw_slug: str,
    *,
    title: str = "",
    goal: str = "",
    baseline: str = "",
    verify: str = "",
    force: bool = False,
) -> Path:
    root = dest.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"目标项目目录不存在: {root}")
    slug = _normalize_slug(raw_slug)
    tdir = root / PROJECT_TASKS_REL
    fp = tdir / f"{slug}.md"
    if fp.exists() and not force:
        raise FileExistsError(f"阶段任务已存在（如需覆盖请传 --force）: {fp.relative_to(root).as_posix()}")

    today = datetime.now(get_tz()).strftime("%Y-%m-%d")
    eff_title = title.strip() or slug
    eff_goal = goal.strip() or "明确本阶段要解决的核心问题、交付产物与不做事项边界。"
    eff_base = baseline.strip() or "`README.md`、`AGENTS.md` 与相关输入数据/规范文件。"
    eff_verify = verify.strip() or "运行项目测试与 `awkit lint` 并对核心产物做断言抽检（退出码 0 不等于正确）"

    content = (
        f"# {eff_title}\n\n"
        f"> 创建日期：{today} | 状态：进行中（全部完成并更新 `README.md`「当前进展」后执行 `awkit task done {slug}` 删除）\n\n"
        "## 目标与边界\n"
        f"- **目标**：{eff_goal}\n"
        "- **范围边界**：仅修改本阶段涉及的模块与文档，不做无关顺手重构。\n\n"
        "## 输入与刚性基准\n"
        f"- **参考输入**：{eff_base}\n\n"
        "## 执行步骤\n"
        "- [ ] 拆解并完成核心实现或分析计算\n"
        "- [ ] 补充或更新对应的回归测试 / 数据核对\n\n"
        "## 验收标准与核验命令\n"
        f"- [ ] {eff_verify}\n"
        "- [ ] 刷新 `README.md`「当前进展」（必要时追加 `docs/dev/decisions.md`）\n"
    )
    tdir.mkdir(parents=True, exist_ok=True)
    fp.write_text(content, encoding="utf-8", newline="\n")
    return fp


def complete_task(dest: Path, raw_slug: str, *, force: bool = False) -> dict[str, Any]:
    root = dest.resolve()
    slug = _normalize_slug(raw_slug)
    tdir = root / PROJECT_TASKS_REL
    fp = tdir / f"{slug}.md"
    if not fp.is_file():
        raise FileNotFoundError(f"未找到阶段任务文件: {PROJECT_TASKS_REL}/{slug}.md")

    txt = fp.read_text(encoding="utf-8-sig", errors="replace")
    open_cnt = len(_OPEN_ITEM_RE.findall(txt))
    done_cnt = len(_DONE_ITEM_RE.findall(txt))
    if open_cnt > 0 and not force:
        raise ValueError(
            f"任务 `{slug}` 仍有 {open_cnt} 项未勾选待办（已完成 {done_cnt} 项）；请先完成并勾选为 `[x]`，或传 `--force` 强制移除。"
        )

    rel_p = fp.relative_to(root).as_posix()
    fp.unlink()
    try:
        if tdir.is_dir() and not any(tdir.iterdir()):
            tdir.rmdir()
    except OSError:
        pass
    return {"slug": slug, "removed": rel_p, "open": open_cnt, "done": done_cnt}


def cmd_task(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit task",
        description=f"管理按需阶段复杂任务单（{PROJECT_TASKS_REL}/<slug>.md：list / new / done，做完即删）",
    )
    sub = ap.add_subparsers(dest="subcommand", metavar="<subcommand>")
    sub.add_parser("list", add_help=False, help="列出当前活跃的阶段任务清单及完成进度")
    sub.add_parser("new", add_help=False, help="按标准工程验收骨架创建阶段任务单")
    sub.add_parser("done", add_help=False, help="确认待办全部完成后删除阶段任务单（保持 docs/dev/ 洁净）")

    if not argv:
        ap.print_help()
        return 0

    subcmd = argv[0]
    rest = argv[1:]
    if subcmd == "list":
        lap = argparse.ArgumentParser(prog="awkit task list", description="列出当前活跃的阶段任务单")
        lap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上寻根）")
        lap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
        largs = lap.parse_args(rest)
        dest = resolve_default_dest(largs.dest)
        items = list_tasks(dest)
        if largs.json:
            print(json.dumps({"dest": str(dest), "count": len(items), "tasks": items}, ensure_ascii=False, indent=2))
            return 0
        if not items:
            print(f"[INFO] 当前无活跃阶段任务（{PROJECT_TASKS_REL}/ 为空或未创建）。")
            return 0
        print(f"=== 活跃阶段任务 ({len(items)}) ===")
        for it in items:
            st = "可收尾删除" if it["completed"] else f"待办={it['open']}, 已完成={it['done']}"
            print(f"  - {it['slug']} ({it['rel_path']}): {it['title']} [{st}]")
        return 0

    if subcmd == "new":
        nap = argparse.ArgumentParser(prog="awkit task new", description="创建标准阶段任务单（含目标边界、基准与验收核验命令）")
        nap.add_argument("slug", help="任务短标识（如 stage1-model-calib）")
        nap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上寻根）")
        nap.add_argument("--title", default="", help="任务标题（默认同 slug）")
        nap.add_argument("--goal", default="", help="一句话阶段目标")
        nap.add_argument("--input", dest="baseline", default="", help="参考输入与刚性基准说明")
        nap.add_argument("--verify", default="", help="验收标准与自动化核验命令")
        nap.add_argument("--force", action="store_true", help="若同名任务已存在则覆盖")
        nap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
        nargs = nap.parse_args(rest)
        dest = resolve_default_dest(nargs.dest)
        try:
            fp = create_task(
                dest,
                nargs.slug,
                title=nargs.title,
                goal=nargs.goal,
                baseline=nargs.baseline,
                verify=nargs.verify,
                force=nargs.force,
            )
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as exc:
            if nargs.json:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        rel_p = fp.relative_to(dest).as_posix()
        if nargs.json:
            print(json.dumps({"ok": True, "slug": fp.stem, "rel_path": rel_p, "path": str(fp)}, ensure_ascii=False, indent=2))
        else:
            print(f"[OK] 已创建阶段任务单: {rel_p}")
        return 0

    if subcmd == "done":
        dap = argparse.ArgumentParser(prog="awkit task done", description="校验待办勾选完毕后删除已完结阶段任务单")
        dap.add_argument("slug", help="任务短标识")
        dap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上寻根）")
        dap.add_argument("--force", action="store_true", help="即使仍有未勾选 [ ] 待办也强制移除")
        dap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
        dargs = dap.parse_args(rest)
        dest = resolve_default_dest(dargs.dest)
        try:
            res = complete_task(dest, dargs.slug, force=dargs.force)
        except (ValueError, FileNotFoundError, OSError) as exc:
            if dargs.json:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        if dargs.json:
            print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
        else:
            print(f"[OK] 已完结并移除阶段任务单: {res['removed']}（请确认已同步刷新 README.md「当前进展」）")
        return 0

    ap.parse_args(argv)
    ap.print_help()
    return 1
