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
    p = pat.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/").rstrip("/")


def _expand_double_star(pat: str) -> list[str]:
    variants = [pat]
    if "/**/" in pat:
        collapsed = pat.replace("/**/", "/")
        if collapsed not in variants:
            variants.append(collapsed)
    return variants


def _glob_to_regex(pat: str) -> re.Pattern[str]:
    norm = _norm_pattern(pat)
    if not norm:
        return re.compile(r"^$")
    regex_parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        if norm.startswith("/**/", i):
            regex_parts.append("(?:/.+/|/)")
            i += 4
        elif i == 0 and norm.startswith("**/", i):
            regex_parts.append("(?:.+/)?")
            i += 3
        elif norm.startswith("/**", i) and i + 3 == n:
            regex_parts.append("(?:/.*)?")
            i += 3
        elif norm.startswith("**", i):
            regex_parts.append(".*")
            i += 2
        elif norm[i] == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(norm[i]))
            i += 1
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def _has_wildcard(seg: str) -> bool:
    return any(ch in seg for ch in ("*", "?", "["))


def _segment_glob_overlap(seg_a: str, seg_b: str) -> bool:
    if seg_a == seg_b:
        return True
    if not _has_wildcard(seg_a) and not _has_wildcard(seg_b):
        return seg_a == seg_b
    if not _has_wildcard(seg_a):
        return bool(_glob_to_regex(seg_b).match(seg_a))
    if not _has_wildcard(seg_b):
        return bool(_glob_to_regex(seg_a).match(seg_b))
    # 双方都含通配符：若都只含单星号/字面前后缀，检查前缀与后缀兼容性（例如 a*.py vs *b.py -> True，*.py vs *.md -> False）
    if "*" in seg_a and "*" in seg_b and "?" not in seg_a and "?" not in seg_b:
        pa_pre, pa_suf = seg_a.split("*", 1)[0], seg_a.rsplit("*", 1)[-1]
        pb_pre, pb_suf = seg_b.split("*", 1)[0], seg_b.rsplit("*", 1)[-1]
        if pa_pre and pb_pre and not (pa_pre.startswith(pb_pre) or pb_pre.startswith(pa_pre)):
            return False
        if pa_suf and pb_suf and not (pa_suf.endswith(pb_suf) or pb_suf.endswith(pa_suf)):
            return False
    return True


def _fixed_prefix_segs(segs: list[str]) -> list[str]:
    prefix: list[str] = []
    for seg in segs:
        if _has_wildcard(seg):
            break
        prefix.append(seg)
    return prefix


def _patterns_overlap(pat_a: str, pat_b: str) -> bool:
    for a in _expand_double_star(_norm_pattern(pat_a)):
        for b in _expand_double_star(_norm_pattern(pat_b)):
            if not a or not b:
                continue
            if a == b:
                return True
            if _path_matches_patterns(a, [b]) or _path_matches_patterns(b, [a]):
                return True

            segs_a = a.split("/")
            segs_b = b.split("/")
            pref_a = _fixed_prefix_segs(segs_a)
            pref_b = _fixed_prefix_segs(segs_b)
            min_pref = min(len(pref_a), len(pref_b))
            if pref_a[:min_pref] != pref_b[:min_pref]:
                continue

            has_ds_a = "**" in segs_a
            has_ds_b = "**" in segs_b
            if not has_ds_a and not has_ds_b:
                if len(segs_a) == len(segs_b) and all(_segment_glob_overlap(sa, sb) for sa, sb in zip(segs_a, segs_b)):
                    return True
                continue

            # 含 ** 时，若固定前缀相容，仅当双方末段均为通配文件名模式（非 ** 且非裸目录名）且互不兼容时才判无交集
            last_a, last_b = segs_a[-1], segs_b[-1]
            if (
                last_a != "**"
                and last_b != "**"
                and _has_wildcard(last_a)
                and _has_wildcard(last_b)
                and not _segment_glob_overlap(last_a, last_b)
            ):
                continue
            return True
    return False


def _path_matches_patterns(rel_path: str, patterns: list[str]) -> bool:
    norm = _norm_pattern(rel_path)
    if not norm:
        return False
    for raw in patterns:
        for pat in _expand_double_star(_norm_pattern(raw)):
            if not pat:
                continue
            if not _has_wildcard(pat):
                if norm == pat or norm.startswith(pat + "/"):
                    return True
                continue
            if _glob_to_regex(pat).match(norm):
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
            f"- **临时目录**：`.ai-tmp/{track}/`\n"
            "- **预期交付与验收条件**：（待补充预期产物与验证命令）\n\n"
            "## 当前进度与有效产物\n"
            "- 初始化任务卡，待开展执行。\n\n"
            "## 最近验证结论与对应产物\n"
            "- 暂无。\n\n"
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


def _resolve_worktree_track(root: Path, active: dict[str, dict]) -> str:
    root_res = root.resolve()
    matched = []
    for trk, info in active.items():
        wt = info.get("worktree", "")
        if not wt:
            continue
        try:
            if Path(wt).resolve() == root_res:
                matched.append(trk)
        except OSError:
            continue
    return matched[0] if len(matched) == 1 else ""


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
    if not target_track:
        target_track = _resolve_worktree_track(root, active)

    if target_track:
        if target_track not in active:
            issues.append(f"未找到活跃任务卡: {target_track}")
        elif (root / ".git").exists():
            if getattr(args, "staged", False):
                gs = subprocess.run(
                    ["git", "-c", "core.quotepath=false", "diff", "--cached", "--name-only"],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                changed_paths = [l.strip().strip('"').replace("\\", "/") for l in gs.stdout.splitlines() if l.strip()] if gs.returncode == 0 else []
            else:
                gs = subprocess.run(
                    ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                changed_paths = [_parse_porcelain_path(l) for l in gs.stdout.splitlines() if len(l) >= 4] if gs.returncode == 0 else []

            if gs.returncode == 0:
                allowed = active[target_track].get("files", [])
                exempt = (
                    f"ai_docs/tasks/{target_track}.md",
                    "ai_docs/events.jsonl",
                    ".ai-tmp/",
                )
                for rel in changed_paths:
                    if rel in ("AGENTS.md", "ai_docs/decisions.md"):
                        issues.append(f"并行禁止直接改动治理文档: {rel}")
                        continue
                    if rel == exempt[0] or rel == exempt[1] or rel.startswith(exempt[2]):
                        continue
                    if allowed and not _path_matches_patterns(rel, allowed):
                        issues.append(
                            f"检测到边界外改动 [{target_track}]: {rel} 不在声明边界 {allowed} 内"
                            "（多 AI 独立写入请使用独立 git worktree）"
                        )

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


def _cmd_prune(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    state_dir = _shared_state_dir(root)
    removed: list[str] = []
    with _state_lock(state_dir):
        reg = _load_registry(state_dir)
        for trk in list(reg.keys()):
            info = reg[trk]
            wt = Path(str(info.get("worktree", ""))) if info.get("worktree") else None
            card_rel = info.get("local_card") or f"ai_docs/tasks/{trk}.md"
            stale = False
            if wt is None or not wt.is_dir():
                stale = True
            elif not (wt / card_rel).is_file() and not (wt / "ai_docs" / "tasks" / f"{trk}.md").is_file():
                stale = True
            if stale:
                del reg[trk]
                removed.append(trk)
        if removed:
            _save_registry(state_dir, reg)
    if removed:
        print(f"[OK] 已清理失效轨道记录: {removed}")
    else:
        print("[INFO] 无失效轨道记录。")
    return 0


def _cmd_drop(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    track = args.track.strip()
    state_dir = _shared_state_dir(root)
    dropped_reg = False
    with _state_lock(state_dir):
        reg = _load_registry(state_dir)
        if track in reg:
            del reg[track]
            _save_registry(state_dir, reg)
            dropped_reg = True
    card_path = root / "ai_docs" / "tasks" / f"{track}.md"
    archived_rel = None
    if card_path.is_file():
        archive_dir = root / "ai_docs" / "tasks" / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(BJ_TZ).strftime("%Y%m%d-%H%M%S")
        arch_path = archive_dir / f"{stamp}-{track}-dropped.md"
        shutil.move(str(card_path), str(arch_path))
        archived_rel = arch_path.relative_to(root)
    if not dropped_reg and archived_rel is None:
        print(f"[FAIL] 未找到轨道或任务卡: {track}", file=sys.stderr)
        return 1
    msg = f"[OK] 已强制释放轨道 {track}"
    if archived_rel:
        msg += f"（本地卡片已归档至 {archived_rel}）"
    print(msg)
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
    p_chk.add_argument("--track", default="", help="可选：待核查的轨道名（默认读 AI_TRACK 或当前 worktree 唯一轨道）")
    p_chk.add_argument("--staged", action="store_true", help="仅检查 Git 暂存区改动（供 pre-commit 使用）")
    p_chk.set_defaults(func=_cmd_check)

    p_cls = sub.add_parser("close", help="输出收口汇总、归档任务卡并刷新 changelog.md")
    p_cls.add_argument("track", help="待收口归档的轨道名")
    p_cls.set_defaults(func=_cmd_close)

    sub.add_parser("prune", help="清理 worktree 或任务卡已不存在的僵死轨道记录").set_defaults(func=_cmd_prune)

    p_drop = sub.add_parser("drop", help="强制释放指定异常轨道并归档本地卡片（如存在）")
    p_drop.add_argument("track", help="待释放的轨道名")
    p_drop.set_defaults(func=_cmd_drop)
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
