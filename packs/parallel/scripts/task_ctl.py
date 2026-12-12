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
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

def _default_root() -> Path:
    script_dir = Path(__file__).resolve().parent
    parent = script_dir.parent
    if script_dir.name == "ai_src" or (parent / "ai_docs").is_dir():
        return parent
    cwd = Path.cwd().resolve()
    if (cwd / "ai_docs").is_dir():
        return cwd
    return parent


ROOT = _default_root()
TRACK_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}$")
BJ_TZ = timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _shared_state_dir(root: Path) -> Path:
    """若处于 Git 仓库/worktree 中，使用所有 worktree 共享的 <git-common-dir>/kit/。"""
    if (root / ".git").exists():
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
            if res.returncode == 0 and res.stdout.strip():
                common = Path(res.stdout.strip())
                if not common.is_absolute():
                    common = (root / common).resolve()
                return common / "kit"
        except OSError:
            pass
    return root / ".ai-tmp" / "kit"


@contextlib.contextmanager
def _state_lock(state_dir: Path, timeout: float = 5.0):
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / ".task.lock"
    deadline = time.monotonic() + timeout
    token = f"{os.getpid()}:{time.time_ns()}"
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, token.encode("utf-8"))
            finally:
                os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > 60.0:
                    stale_path = state_dir / f".task.lock.stale.{os.getpid()}.{time.time_ns()}"
                    try:
                        os.replace(str(lock_path), str(stale_path))
                        stale_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待任务卡锁超时: {lock_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            if lock_path.is_file() and lock_path.read_text(encoding="utf-8", errors="ignore").strip() == token:
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass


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
    return any(ch in seg for ch in ("*", "?"))


def _looks_like_file_literal(norm_pat: str) -> bool:
    if not norm_pat or _has_wildcard(norm_pat):
        return False
    last = norm_pat.split("/")[-1]
    return "." in last.lstrip(".")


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
    def _expand_for_overlap(p: str) -> list[str]:
        norm = _norm_pattern(p)
        out = _expand_double_star(norm)
        if norm and not _has_wildcard(norm) and not _looks_like_file_literal(norm):
            ds = f"{norm}/**"
            if ds not in out:
                out.append(ds)
        return out

    for a in _expand_for_overlap(pat_a):
        for b in _expand_for_overlap(pat_b):
            if not a or not b:
                continue
            if a == b:
                return True
            if _path_matches_patterns(a, [b]) or _path_matches_patterns(b, [a]):
                return True
            if _looks_like_file_literal(a) and not _looks_like_file_literal(b):
                continue
            if _looks_like_file_literal(b) and not _looks_like_file_literal(a):
                continue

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
    txt = card_path.read_text(encoding="utf-8-sig")
    meta: dict[str, object] = {
        "track": card_path.stem,
        "files": [],
        "tool": "",
        "status": "active",
        "started": "",
        "verify": "",
    }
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
                elif k == "force_overlap":
                    meta["force_overlap"] = v.lower() == "true"
                else:
                    meta[k] = v
    return meta


def _load_registry(state_dir: Path) -> dict[str, dict]:
    reg_path = state_dir / "tracks.json"
    if not reg_path.is_file():
        return {}
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8-sig"))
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
            resolved_wt = str(entry.get("worktree") or meta.get("worktree") or root)
            entry.update({
                "track": track,
                "files": meta.get("files") or entry.get("files", []),
                "tool": meta.get("tool") or entry.get("tool", ""),
                "started": meta.get("started") or entry.get("started", ""),
                "worktree": resolved_wt,
                "force_overlap": bool(entry.get("force_overlap") or meta.get("force_overlap")),
                "verify": str(meta.get("verify") or entry.get("verify") or ""),
                "local_card": str(fp.relative_to(root)),
            })
            active[track] = entry
    return active


def _is_within(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _copy_local_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.name == ".env":
        lines = src.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        kept = [ln for ln in lines if not ln.lstrip().startswith("COMPOSE_PROJECT_NAME=")]
        env_text = "\n".join(kept) + ("\n" if kept else "")
        dst.write_text(env_text, encoding="utf-8", newline="\n")
    else:
        shutil.copy2(str(src), str(dst))


def _sync_worktree_local_files(root: Path) -> None:
    """在 linked git worktree 开卡时自动同步 .env 及可选 .worktreeinclude 声明的本机文件。"""
    if not (root / ".git").is_file():
        return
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
        return
    if res.returncode != 0 or not res.stdout.strip():
        return
    common_dir = Path(res.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (root / common_dir).resolve()
    else:
        common_dir = common_dir.resolve()
    main_root = common_dir.parent.resolve()
    root_res = root.resolve()
    if main_root == root_res:
        return

    # 1. 自动同步根目录 .env（过滤 COMPOSE_PROJECT_NAME= 避免容器名碰撞）
    root_env = root_res / ".env"
    main_env = main_root / ".env"
    if not root_env.is_file() and not root_env.exists() and not root_env.is_symlink() and main_env.is_file():
        try:
            _copy_local_file(main_env, root_env)
            print("[INFO] 已从主工作区同步本机 .env 配置")
        except OSError as exc:
            print(f"[WARN] 同步主工作区 .env 失败: {exc}")

    # 2. 按可选 .worktreeinclude 同步其余本机忽略文件（缺省零开销）
    include_path = main_root / ".worktreeinclude"
    if not include_path.is_file():
        include_path = root_res / ".worktreeinclude"
    if not include_path.is_file():
        return

    try:
        include_lines = include_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError as exc:
        print(f"[WARN] 读取 .worktreeinclude 失败: {exc}")
        return

    synced: list[str] = []
    for raw_line in include_lines:
        entry = raw_line.strip()
        if not entry or entry.startswith("#"):
            continue
        norm_entry = entry.replace("\\", "/")
        if (
            "\x00" in norm_entry
            or norm_entry.startswith("/")
            or bool(re.match(r"^[A-Za-z]:", norm_entry))
        ):
            print(f"[WARN] .worktreeinclude 忽略非法路径（禁止绝对路径）: {entry}")
            continue
        raw_parts = [p for p in norm_entry.split("/") if p]
        if not raw_parts or any(p == ".." for p in raw_parts):
            print(f"[WARN] .worktreeinclude 忽略非法路径（禁止 .. 穿越）: {entry}")
            continue
        rel_parts = [p for p in raw_parts if p != "."]
        if not rel_parts or rel_parts[0] == ".git":
            print(f"[WARN] .worktreeinclude 忽略非法路径: {entry}")
            continue
        rel_path = Path(*rel_parts)
        if rel_path.is_absolute() or rel_path.anchor or rel_path.drive:
            print(f"[WARN] .worktreeinclude 忽略非法路径（禁止绝对路径）: {entry}")
            continue

        src = main_root / rel_path
        dst = root_res / rel_path
        try:
            src_res = src.resolve()
            dst_res = dst.resolve()
        except OSError as exc:
            print(f"[WARN] .worktreeinclude 路径解析失败: {entry} ({exc})")
            continue

        if not _is_within(src_res, main_root) or src_res == main_root:
            print(f"[WARN] .worktreeinclude 忽略越界源路径: {entry}")
            continue
        if not _is_within(dst_res, root_res) or dst_res == root_res:
            print(f"[WARN] .worktreeinclude 忽略越界目标路径: {entry}")
            continue

        if not src_res.is_file():
            continue
        if dst.exists() or dst.is_symlink():
            continue

        try:
            _copy_local_file(src_res, dst)
            synced.append("/".join(rel_parts))
        except OSError as exc:
            print(f"[WARN] .worktreeinclude 同步 {entry} 失败: {exc}")

    if synced:
        print(f"[INFO] 已按 .worktreeinclude 同步: {', '.join(synced)}")


def _warn_parallel_ports(root: Path, active_count: int) -> None:
    if active_count <= 1:
        return
    port_re = re.compile(r"^\s*ports\s*:")
    for fname in ("compose.yml", "compose.override.yml"):
        fp = root / fname
        if not fp.is_file():
            continue
        try:
            txt = fp.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if any(port_re.match(line) for line in txt.splitlines()):
            print(
                "[WARN] 检测到 compose 配置声明了宿主机端口映射 (ports:)，多 worktree 并行启动容器可能发生端口冲突，"
                "建议在各 worktree 的 compose.override.yml 中区分端口。"
            )
            return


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
    state_dir = _shared_state_dir(root)
    with _state_lock(state_dir):
        if card_path.exists() and not args.force:
            print(f"[FAIL] 任务卡已存在: {card_path.relative_to(root)}（如需覆盖请传 --force）", file=sys.stderr)
            return 1

        reg = _load_registry(state_dir)
        if track in reg:
            prev_wt = str(reg[track].get("worktree", ""))
            try:
                same_wt = bool(prev_wt) and Path(prev_wt).resolve() == root.resolve()
            except OSError:
                same_wt = prev_wt == str(root)
            if prev_wt and not same_wt and not args.force:
                print(
                    f"[FAIL] 轨道 {track!r} 已在其他工作区激活 ({prev_wt})，请更换轨道名或传 --force",
                    file=sys.stderr,
                )
                return 1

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

        force_overlap = bool(conflicts and args.force)
        now_ts = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M")
        tool_name = args.tool.strip() or "unspecified"
        verify_cmd = re.sub(r"[\r\n]+", " ", getattr(args, "verify", "") or "").strip()
        card_path.parent.mkdir(parents=True, exist_ok=True)
        extra_meta_lines: list[str] = []
        if force_overlap:
            extra_meta_lines.append("force_overlap: true\n")
        if verify_cmd:
            extra_meta_lines.append(f"verify: {verify_cmd}\n")
        extra_meta = "".join(extra_meta_lines)
        verify_body = f"- **验收命令**：`{verify_cmd}`\n" if verify_cmd else ""
        content = (
            "---\n"
            f"track: {track}\n"
            f"tool: {tool_name}\n"
            "status: active\n"
            f"started: {now_ts}\n"
            f"worktree: {root}\n"
            f"{extra_meta}"
            f"files: {', '.join(files)}\n"
            "---\n\n"
            f"# 并行任务卡：{track}\n\n"
            "## 目标与负责文件边界\n"
            f"- **目标**：{args.goal.strip()}\n"
            f"- **负责文件**：{', '.join(f'`{f}`' for f in files)}\n"
            f"- **临时目录**：`.ai-tmp/{track}/`\n"
            f"{verify_body}"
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

        reg[track] = {
            "track": track,
            "tool": tool_name,
            "started": now_ts,
            "files": files,
            "worktree": str(root),
            "force_overlap": force_overlap,
            "verify": verify_cmd,
        }
        _save_registry(state_dir, reg)
        active_count = len(set(active) | {track})

    print(f"[OK] 已创建并行任务卡: {card_path.relative_to(root)} (files={files})")
    _sync_worktree_local_files(root)
    _warn_parallel_ports(root, active_count)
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
        verify_cmd = str(info.get("verify") or "").strip()
        verify_suffix = f" verify={verify_cmd}" if verify_cmd else ""
        print(f"  - {track} [{info.get('tool', '')}] ({loc}) files={info.get('files', [])}{verify_suffix}")
    return 0


def _matching_worktree_tracks(root: Path, active: dict[str, dict]) -> list[str]:
    root_res = root.resolve()
    matched: list[str] = []
    for trk, info in active.items():
        wt = info.get("worktree", "")
        if not wt:
            continue
        try:
            if Path(wt).resolve() == root_res:
                matched.append(trk)
        except OSError:
            continue
    return sorted(matched)


def _git_changed_paths(root: Path, staged: bool) -> tuple[list[str] | None, str]:
    try:
        if staged:
            gs = subprocess.run(
                ["git", "-c", "core.quotepath=false", "diff", "--cached", "--no-renames", "--name-only", "-z"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if gs.returncode != 0:
                return None, gs.stderr.strip() or f"git diff exited {gs.returncode}"
            paths = [p.replace("\\", "/") for p in gs.stdout.split("\0") if p]
            return paths, ""
        gs = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain", "-uall", "--no-renames", "-z"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if gs.returncode != 0:
            return None, gs.stderr.strip() or f"git status exited {gs.returncode}"
        paths = [entry[3:].replace("\\", "/") for entry in gs.stdout.split("\0") if len(entry) >= 4]
        return paths, ""
    except OSError as exc:
        return None, str(exc)


def _cmd_check(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    state_dir = _shared_state_dir(root)
    active = _collect_all_active(root, state_dir)
    issues: list[str] = []

    tracks = sorted(active)
    for i, ta in enumerate(tracks):
        for tb in tracks[i + 1:]:
            forced = bool(active[ta].get("force_overlap") or active[tb].get("force_overlap"))
            for pa in active[ta].get("files", []):
                for pb in active[tb].get("files", []):
                    if _patterns_overlap(pa, pb):
                        msg = f"边界碰撞: {ta}({pa}) <-> {tb}({pb})"
                        if forced:
                            print(f"[WARN] 已按 --force 豁免{msg}")
                        else:
                            issues.append(msg)

    target_track = (args.track or os.environ.get("AI_TRACK", "")).strip()
    staged_mode = bool(getattr(args, "staged", False))
    if not target_track and active:
        matched = _matching_worktree_tracks(root, active)
        if len(matched) == 1:
            target_track = matched[0]
        elif len(matched) > 1:
            issues.append(f"当前工作区存在多个活跃任务卡 {matched}，请通过 --track 或 AI_TRACK 指定当前轨道")
        elif (root / ".git").exists():
            changed_paths, git_err = _git_changed_paths(root, staged_mode)
            if changed_paths is None:
                issues.append(f"无法读取 Git 变更状态以校验任务边界: {git_err}")
            else:
                for rel in changed_paths:
                    if rel in ("AGENTS.md", "ai_docs/decisions.md", "ai_docs/.kit-manifest.json"):
                        issues.append(f"并行禁止直接改动治理文档: {rel}")
                        continue
                    for ot_trk, ot_info in active.items():
                        ot_files = ot_info.get("files", [])
                        if ot_files and _path_matches_patterns(rel, ot_files):
                            issues.append(
                                f"未绑定轨道的改动命中其他活跃轨道 [{ot_trk}] 边界: {rel}"
                            )

    if target_track:
        if target_track not in active:
            issues.append(f"未找到活跃任务卡: {target_track}")
        elif (root / ".git").exists():
            changed_paths, git_err = _git_changed_paths(root, staged_mode)
            if changed_paths is None:
                issues.append(f"无法读取 Git 变更状态以校验任务边界: {git_err}")
            else:
                allowed = active[target_track].get("files", [])
                exempt = (
                    f"ai_docs/tasks/{target_track}.md",
                    "ai_docs/events.jsonl",
                    ".ai-tmp/",
                )
                for rel in changed_paths:
                    if rel in ("AGENTS.md", "ai_docs/decisions.md", "ai_docs/.kit-manifest.json"):
                        issues.append(f"并行禁止直接改动治理文档: {rel}")
                        continue
                    if rel == exempt[0] or rel == exempt[1] or rel.startswith(exempt[2]):
                        continue
                    if allowed and not _path_matches_patterns(rel, allowed):
                        issues.append(
                            f"检测到边界外改动 [{target_track}]: {rel} 不在声明边界 {allowed} 内"
                            "（多 AI 独立写入请使用独立 git worktree）"
                        )

    _warn_parallel_ports(root, len(active))
    if issues:
        for item in issues:
            print(f"[FAIL] {item}", file=sys.stderr)
        return 1
    print(f"[OK] 任务卡边界校验通过（活跃轨道={len(active)}）。")
    return 0


_DECISION_EMPTY_VALUES = {"暂无", "暂无。", "无", "无。", "none", "n/a", "-", "—"}


def _extract_pending_decisions(card_text: str) -> list[str]:
    """提取任务卡 `## 待升格决策` 中的实质决策条目，过滤空行与默认占位提示。"""
    lines = card_text.splitlines()
    in_section = False
    in_fence = False
    decisions: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            if in_section:
                decisions.append(f"  {line.rstrip()}")
            continue
        if not in_fence:
            if not in_section:
                if re.match(r"^##\s+待升格决策(?:\s|$)", stripped):
                    in_section = True
                continue
            if re.match(r"^#{1,2}\s+", stripped):
                break
        if not in_section:
            continue
        if in_fence:
            decisions.append(f"  {line.rstrip()}")
            continue
        if not stripped:
            continue
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            continue

        body = re.sub(r"^(?:[-*+]|\d+[.)])\s*", "", stripped).strip()
        if not body:
            continue
        if "若产生关键架构/口径决策" in body:
            continue
        if body.lower() in _DECISION_EMPTY_VALUES:
            continue

        if re.match(r"^(?:[-*+]|\d+[.)])\s+", stripped):
            indent = len(line) - len(line.lstrip(" "))
            decisions.append(f"  {' ' * indent}{stripped}")
        elif stripped.startswith("###"):
            decisions.append(f"  {stripped}")
        else:
            decisions.append(f"  - {stripped}")

    return decisions


def _cmd_close(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    track = args.track.strip()
    card_path = root / "ai_docs" / "tasks" / f"{track}.md"
    if not card_path.is_file():
        print(f"[FAIL] 未找到活跃任务卡: {card_path.relative_to(root)}", file=sys.stderr)
        return 1

    txt = card_path.read_text(encoding="utf-8-sig")
    meta = _parse_task_card(card_path)
    if (root / ".git").exists():
        changed_paths, _ = _git_changed_paths(root, staged=False)
        if changed_paths:
            allowed = list(meta.get("files") or [])
            dirty_in_scope = [rel for rel in changed_paths if allowed and _path_matches_patterns(rel, allowed)]
            if dirty_in_scope:
                print(f"[WARN] 轨道 {track} 边界内仍有未提交改动（请确认后再收口）: {dirty_in_scope[:8]}")

    print(f"=== 收口汇总: {track} ===")
    print(txt.strip())

    events_path = root / "ai_docs" / "events.jsonl"
    if events_path.is_file():
        matched = []
        for raw in events_path.read_text(encoding="utf-8-sig").splitlines():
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

    pending_decisions = _extract_pending_decisions(txt)
    if pending_decisions:
        print("\n=== ⚠️ 待升格决策（请主会话写入 ai_docs/decisions.md） ===")
        for item in pending_decisions:
            print(item)

    archive_dir = root / "ai_docs" / "tasks" / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(BJ_TZ).strftime("%Y%m%d")
    arch_path = archive_dir / f"{stamp}-{track}.md"
    if arch_path.exists():
        stamp_full = datetime.now(BJ_TZ).strftime("%Y%m%d-%H%M%S")
        arch_path = archive_dir / f"{stamp_full}-{track}.md"

    verify_cmd = str(meta.get("verify") or "").strip()
    state_dir = _shared_state_dir(root)
    with _state_lock(state_dir):
        shutil.move(str(card_path), str(arch_path))
        reg = _load_registry(state_dir)
        if track in reg:
            if not verify_cmd:
                verify_cmd = str(reg[track].get("verify") or "").strip()
            del reg[track]
            _save_registry(state_dir, reg)

    log_tool_path = root / "ai_src" / "log_tool.py"
    if log_tool_path.is_file() and events_path.is_file():
        res = subprocess.run([sys.executable, str(log_tool_path), "--root", str(root), "render"], check=False)
        if res.returncode != 0:
            print(f"[WARN] log_tool.py render 返回非零退出码 ({res.returncode})，请手动检查 ai_docs/events.jsonl 与 changelog.md。")

    if verify_cmd:
        print(f"\n[提示] 登记验收命令（请按需在容器或宿主机复核）: {verify_cmd}")

    print(f"\n[OK] 任务卡已归档至 {arch_path.relative_to(root)}，请主会话将待升格内容汇总至 AGENTS.md B1 / decisions.md。")
    return 0


def _is_other_os_path(raw_wt: str) -> bool:
    if not raw_wt:
        return False
    if os.name == "nt":
        return raw_wt.startswith("/")
    return bool(re.match(r"^[A-Za-z]:[\\/]", raw_wt))


def _cmd_prune(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    state_dir = _shared_state_dir(root)
    removed: list[str] = []
    with _state_lock(state_dir):
        reg = _load_registry(state_dir)
        for trk in list(reg.keys()):
            info = reg[trk]
            raw_wt = str(info.get("worktree", ""))
            if not getattr(args, "force", False) and _is_other_os_path(raw_wt):
                continue
            wt = Path(raw_wt) if raw_wt else None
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
    p_new.add_argument("--verify", default="", help="可选：登记本轨道预期验收命令（仅作交接展示，不自动执行）")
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

    p_prune = sub.add_parser("prune", help="清理 worktree 或任务卡已不存在的僵死轨道记录")
    p_prune.add_argument("--force", action="store_true", help="强制清理含跨 OS 格式路径在内的全部不可达记录")
    p_prune.set_defaults(func=_cmd_prune)

    p_drop = sub.add_parser("drop", help="强制释放指定异常轨道并归档本地卡片（如存在）")
    p_drop.add_argument("track", help="待释放的轨道名")
    p_drop.set_defaults(func=_cmd_drop)
    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
