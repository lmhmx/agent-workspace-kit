#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多会话并行任务卡管理工具（开卡、跨 worktree 文件边界碰撞检测与收口归档，零第三方依赖）。

用法示例：
    python ai_src/task_ctl.py new solver-a --files "src/solver/**" --goal "实现并行求解器"
    python ai_src/task_ctl.py list
    python ai_src/task_ctl.py check --track solver-a
    python ai_src/task_ctl.py close solver-a
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACK_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}$")
BJ_TZ = timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def _shared_state_dir(root: Path) -> Path:
    """若处于 Git 仓库/worktree 中，使用所有 worktree 共享的 <git-common-dir>/kit/。"""
    if (root / ".git").exists():
        res = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            common = Path(res.stdout.strip())
            if not common.is_absolute():
                common = (root / common).resolve()
            return common / "kit"
    return root / ".ai-tmp" / "kit"


@contextlib.contextmanager
def _state_lock(state_dir: Path, timeout: float = 5.0):
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / ".task.lock"
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > 60.0:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待任务卡锁超时: {lock_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        lock_path.unlink(missing_ok=True)


def _norm_pattern(pat: str) -> str:
    p = pat.strip().replace("\\", "/").lstrip("./")
    return p.rstrip("/")


def _expand_double_star(pat: str) -> list[str]:
    variants = [pat]
    if "/**/" in pat:
        collapsed = pat.replace("/**/", "/")
        if collapsed not in variants:
            variants.append(collapsed)
    return variants


def _patterns_overlap(pat_a: str, pat_b: str) -> bool:
    for a in _expand_double_star(_norm_pattern(pat_a)):
        for b in _expand_double_star(_norm_pattern(pat_b)):
            if not a or not b:
                continue
            if a == b:
                return True
            a_base = a.removesuffix("/**").removesuffix("/*")
            b_base = b.removesuffix("/**").removesuffix("/*")
            if a_base == b_base:
                return True
            if a_base and (b.startswith(a_base + "/") or fnmatch.fnmatch(b_base, a_base)):
                return True
            if b_base and (a.startswith(b_base + "/") or fnmatch.fnmatch(a_base, b_base)):
                return True
            if fnmatch.fnmatch(a, b) or fnmatch.fnmatch(b, a):
                return True
    return False


def _path_matches_patterns(rel_path: str, patterns: list[str]) -> bool:
    norm = _norm_pattern(rel_path)
    for raw in patterns:
        for pat in _expand_double_star(_norm_pattern(raw)):
            if not pat:
                continue
            if pat.endswith("/**"):
                prefix = pat[:-3]
                if norm == prefix or norm.startswith(prefix + "/"):
                    return True
            elif pat.endswith("/*"):
                prefix = pat[:-2]
                if norm.startswith(prefix + "/") and "/" not in norm[len(prefix) + 1:]:
                    return True
            if fnmatch.fnmatch(norm, pat) or norm == pat or norm.startswith(pat + "/"):
                return True
    return False


def _parse_task_card(card_path: Path) -> dict:
    txt = card_path.read_text(encoding="utf-8")
    meta: dict[str, object] = {"track": card_path.stem, "files": [], "tool": "", "status": "active", "started": ""}
    lines = txt.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            if ":" in line:
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if k == "files":
                    meta["files"] = [x.strip() for x in v.split(",") if x.strip()]
                else:
                    meta[k] = v
    return meta


def _load_registry(state_dir: Path) -> dict[str, dict]:
    reg_path = state_dir / "tracks.json"
    if not reg_path.is_file():
        return {}
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_registry(state_dir: Path, reg: dict[str, dict]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    reg_path = state_dir / "tracks.json"
    reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _collect_all_active(root: Path, state_dir: Path) -> dict[str, dict]:
    active: dict[str, dict] = {}
    reg = _load_registry(state_dir)
    for k, v in reg.items():
        if isinstance(v, dict):
            active[k] = dict(v)
    tasks_dir = root / "ai_docs" / "tasks"
    if tasks_dir.is_dir():
        for fp in sorted(tasks_dir.glob("*.md")):
            if fp.name.startswith("_"):
                continue
            meta = _parse_task_card(fp)
            track = str(meta.get("track") or fp.stem)
            entry = active.get(track, {})
            entry.update({
                "track": track,
                "files": meta.get("files") or entry.get("files", []),
                "tool": meta.get("tool") or entry.get("tool", ""),
                "started": meta.get("started") or entry.get("started", ""),
                "worktree": str(root),
                "local_card": str(fp.relative_to(root)),
            })
            active[track] = entry
    return active


def _cmd_new(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    track = args.track.strip()
    if not TRACK_RE.match(track):
        print(f"[FAIL] 非法 track 名 {track!r}（仅允许 1-40 位字母/数字/_/./-）", file=sys.stderr)
        return 1

    files = [_norm_pattern(f) for f in args.files.split(",") if _norm_pattern(f)]
    if not files:
        print("[FAIL] --files 不能为空（请声明至少一个负责文件/目录 glob）", file=sys.stderr)
        return 1

    card_path = root / "ai_docs" / "tasks" / f"{track}.md"
    if card_path.exists() and not args.force:
        print(f"[FAIL] 任务卡已存在: {card_path.relative_to(root)}（如需覆盖请传 --force）", file=sys.stderr)
        return 1

    state_dir = _shared_state_dir(root)
    with _state_lock(state_dir):
        active = _collect_all_active(root, state_dir)
        conflicts: list[str] = []
        for other_track, info in active.items():
            if other_track == track:
                continue
            for my_pat in files:
                for ot_pat in info.get("files", []):
                    if _patterns_overlap(my_pat, ot_pat):
                        conflicts.append(f"{other_track}: {my_pat} <-> {ot_pat}")
        if conflicts and not args.force:
            print(f"[FAIL] 文件边界与现有活跃任务卡冲突: {conflicts}", file=sys.stderr)
            return 1

        now_ts = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M")
        tool_name = args.tool.strip() or "unspecified"
        card_path.parent.mkdir(parents=True, exist_ok=True)
        content = (
            "---\n"
            f"track: {track}\n"
            f"tool: {tool_name}\n"
            "status: active\n"
            f"started: {now_ts}\n"
            f"files: {', '.join(files)}\n"
            "---\n\n"
            f"# 并行任务卡：{track}\n\n"
            "## 目标与负责文件边界\n"
            f"- **目标**：{args.goal.strip()}\n"
            f"- **负责文件**：{', '.join(f'`{f}`' for f in files)}\n"
            f"- **临时目录**：`.ai-tmp/{track}/`\n\n"
            "## 当前进度与有效产物\n"
            "- 初始化任务卡，待开展执行。\n\n"
            "## 已验证与待决\n"
            "- 暂无。\n\n"
            "## 待升格决策\n"
            "- （若产生关键架构/口径决策，先暂存于此，收口时由主会话升格至 `ai_docs/decisions.md`）\n"
        )
        card_path.write_text(content, encoding="utf-8", newline="\n")

        reg = _load_registry(state_dir)
        reg[track] = {
            "track": track,
            "tool": tool_name,
            "started": now_ts,
            "files": files,
            "worktree": str(root),
        }
        _save_registry(state_dir, reg)

    print(f"[OK] 已创建并行任务卡: {card_path.relative_to(root)} (files={files})")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    state_dir = _shared_state_dir(root)
    active = _collect_all_active(root, state_dir)
    if not active:
        print("[INFO] 当前无活跃并行任务卡（可走串行模式）。")
        return 0
    print(f"=== 活跃并行任务卡 ({len(active)}) ===")
    for track, info in sorted(active.items()):
        wt = info.get("worktree", "")
        loc = "本目录" if wt == str(root) else f"worktree:{wt}"
        print(f"  - {track} [{info.get('tool', '')}] ({loc}) files={info.get('files', [])}")
    return 0


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ")[-1].strip()
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace("\\", "/")


def _cmd_check(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    state_dir = _shared_state_dir(root)
    active = _collect_all_active(root, state_dir)
    issues: list[str] = []

    tracks = sorted(active)
    for i, ta in enumerate(tracks):
        for tb in tracks[i + 1:]:
            for pa in active[ta].get("files", []):
                for pb in active[tb].get("files", []):
                    if _patterns_overlap(pa, pb):
                        issues.append(f"边界碰撞: {ta}({pa}) <-> {tb}({pb})")

    target_track = (args.track or os.environ.get("AI_TRACK", "")).strip()
    if target_track:
        if target_track not in active:
            issues.append(f"未找到活跃任务卡: {target_track}")
        elif (root / ".git").exists():
            gs = subprocess.run(
                ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            if gs.returncode == 0:
                allowed = active[target_track].get("files", [])
                exempt = (
                    f"ai_docs/tasks/{target_track}.md",
                    "ai_docs/events.jsonl",
                    ".ai-tmp/",
                )
                for line in gs.stdout.splitlines():
                    if len(line) < 4:
                        continue
                    rel = _parse_porcelain_path(line)
                    if rel in ("AGENTS.md", "ai_docs/decisions.md"):
                        issues.append(f"并行禁止直接改动治理文档: {rel}")
                        continue
                    if rel == exempt[0] or rel == exempt[1] or rel.startswith(exempt[2]):
                        continue
                    if allowed and not _path_matches_patterns(rel, allowed):
                        issues.append(f"越界修改 [{target_track}]: {rel} 不在声明边界 {allowed} 内")

    if issues:
        for item in issues:
            print(f"[FAIL] {item}", file=sys.stderr)
        return 1
    print(f"[OK] 任务卡边界校验通过（活跃轨道={len(active)}）。")
    return 0


def _cmd_close(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    track = args.track.strip()
    card_path = root / "ai_docs" / "tasks" / f"{track}.md"
    if not card_path.is_file():
        print(f"[FAIL] 未找到活跃任务卡: {card_path.relative_to(root)}", file=sys.stderr)
        return 1

    txt = card_path.read_text(encoding="utf-8")
    meta = _parse_task_card(card_path)
    if (root / ".git").exists():
        gs = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if gs.returncode == 0:
            allowed = list(meta.get("files") or [])
            dirty_in_scope: list[str] = []
            for line in gs.stdout.splitlines():
                if len(line) < 4:
                    continue
                rel = _parse_porcelain_path(line)
                if allowed and _path_matches_patterns(rel, allowed):
                    dirty_in_scope.append(rel)
            if dirty_in_scope:
                print(f"[WARN] 轨道 {track} 边界内仍有未提交改动（请确认后再收口）: {dirty_in_scope[:8]}")

    print(f"=== 收口汇总: {track} ===")
    print(txt.strip())

    events_path = root / "ai_docs" / "events.jsonl"
    if events_path.is_file():
        matched = []
        for raw in events_path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                ev = json.loads(raw)
                if ev.get("track") == track:
                    matched.append(ev)
            except json.JSONDecodeError:
                continue
        if matched:
            print(f"\n--- 本轨道日志事件 ({len(matched)} 条) ---")
            for ev in matched:
                print(f"  - [{ev.get('level')}][{ev.get('action')}] {ev.get('ts')} · {ev.get('summary')}")

    archive_dir = root / "ai_docs" / "tasks" / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(BJ_TZ).strftime("%Y%m%d")
    arch_path = archive_dir / f"{stamp}-{track}.md"
    if arch_path.exists():
        stamp_full = datetime.now(BJ_TZ).strftime("%Y%m%d-%H%M%S")
        arch_path = archive_dir / f"{stamp_full}-{track}.md"
    shutil.move(str(card_path), str(arch_path))

    state_dir = _shared_state_dir(root)
    with _state_lock(state_dir):
        reg = _load_registry(state_dir)
        if track in reg:
            del reg[track]
            _save_registry(state_dir, reg)

    log_tool_path = root / "ai_src" / "log_tool.py"
    if log_tool_path.is_file() and events_path.is_file():
        subprocess.run([sys.executable, str(log_tool_path), "--root", str(root), "render"], check=False)

    print(f"\n[OK] 任务卡已归档至 {arch_path.relative_to(root)}，请主会话将待升格内容汇总至 AGENTS.md B1 / decisions.md。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT, help="项目根目录（默认脚本所在仓库根目录）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="创建并行任务卡并检查文件边界碰撞")
    p_new.add_argument("track", help="轨道名称（1-40 位字母/数字/_/./-）")
    p_new.add_argument("--files", required=True, help="负责文件/目录 glob，逗号分隔（如 src/solver/**,tests/test_solver.py）")
    p_new.add_argument("--goal", required=True, help="一句话任务目标")
    p_new.add_argument("--tool", default=os.environ.get("AI_TOOL_NAME", ""), help="执行工具名")
    p_new.add_argument("--force", action="store_true", help="忽略边界重叠或已有卡强行创建")
    p_new.set_defaults(func=_cmd_new)

    sub.add_parser("list", help="列出本目录及跨 worktree 全部活跃任务卡").set_defaults(func=_cmd_list)

    p_chk = sub.add_parser("check", help="检查任务卡文件边界碰撞及 git 工作区是否越界")
    p_chk.add_argument("--track", default="", help="可选：待核查的轨道名（默认读 AI_TRACK）")
    p_chk.set_defaults(func=_cmd_check)

    p_cls = sub.add_parser("close", help="输出收口汇总、归档任务卡并刷新 changelog.md")
    p_cls.add_argument("track", help="待收口归档的轨道名")
    p_cls.set_defaults(func=_cmd_close)
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
