#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 运行时护栏规则脚本（由底座 ai_src/hook_bus.py 调度，亦可独立调用，纯标准库零依赖）。

用法示例：
    python ai_plugins/agent-hooks/scripts/hook_guard.py session-start --format claude
    python ai_plugins/agent-hooks/scripts/hook_guard.py pre-edit --path ai_docs/.kit-manifest.json
    python ai_plugins/agent-hooks/scripts/hook_guard.py pre-bash --cmd "git push --force"
    python ai_plugins/agent-hooks/scripts/hook_guard.py stop --format text
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

EXIT_ALLOW = 0
EXIT_BLOCK = 2

HOOK_BUS_ENV = "AWKIT_HOOK_BUS_ACTIVE"

PART_A_RE = re.compile(r"(<!--\s*KIT:PART-A BEGIN[^>]*-->.*?<!--\s*KIT:PART-A END\s*-->)", re.DOTALL)
PART_A_MARKER_RE = re.compile(r"KIT:PART-A", re.IGNORECASE)
PART_A_HEADING_RE = re.compile(r"(?m)^\s*(?:#\s+Part\s+A\b|##\s+A[1-5]\.)")

MANIFEST_REL_PATH = "ai_docs/.kit-manifest.json"
HOST_ALLOWED_PY_PREFIXES = ("ai_src/", "ai_plugins/", "tests/")

PYTHON_BIN_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)$")
PY_LAUNCHER_VER_RE = re.compile(r"^-\d+(?:\.\d+)?(?:-\d+)?$")
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

GIT_GLOBAL_OPTS_WITH_ARG = frozenset({
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
})
PYTHON_OPTS_WITH_ARG = frozenset({"-W", "-X", "--check-hash-based-pycs"})
DOCKER_GLOBAL_OPTS_WITH_ARG = frozenset({
    "-H",
    "--host",
    "--config",
    "-c",
    "--context",
    "-l",
    "--log-level",
    "--tlscacert",
    "--tlscert",
    "--tlskey",
})
COMPOSE_OPTS_WITH_ARG = frozenset({
    "-f",
    "--file",
    "-p",
    "--project-name",
    "--project-directory",
    "--env-file",
    "--profile",
    "--ansi",
    "--progress",
})
DOCKER_EXEC_OPTS_WITH_ARG = frozenset({
    "-e",
    "--env",
    "--env-file",
    "-u",
    "--user",
    "-w",
    "--workdir",
    "--index",
    "--detach-keys",
    "-v",
    "--volume",
    "--entrypoint",
    "--name",
    "-l",
    "--label",
    "-p",
    "--publish",
})
SHELL_WRAPPERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "pwsh", "powershell"})


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _resolve_root(cli_root: Path | None, payload: dict[str, Any] | None = None) -> Path:
    if cli_root is not None:
        return cli_root.resolve()
    script_path = Path(__file__).resolve()
    script_dir = script_path.parent
    # 安装在派生项目 ai_plugins/<id>/scripts/hook_guard.py 时向上 3 级即为项目根
    if (
        len(script_path.parents) >= 4
        and script_dir.name == "scripts"
        and script_path.parents[2].name == "ai_plugins"
    ):
        return script_path.parents[3]
    if script_dir.name == "ai_src":
        return script_dir.parent
    if isinstance(payload, dict):
        raw_cwd = payload.get("cwd")
        if isinstance(raw_cwd, str) and raw_cwd.strip():
            cand = Path(raw_cwd.strip())
            if cand.is_dir():
                return cand.resolve()
        ws_roots = payload.get("workspace_roots")
        if isinstance(ws_roots, list):
            for entry in ws_roots:
                if isinstance(entry, str) and entry.strip():
                    cand = Path(entry.strip())
                    if cand.is_dir():
                        return cand.resolve()
    return Path.cwd().resolve()


def _stdin_ready(fd: int, wait_ms: int) -> bool:
    """跨平台探测 stdin 是否有可读数据，避免在父进程遗留的空闲管道上永久阻塞。"""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        import time

        try:
            handle = msvcrt.get_osfhandle(fd)
        except OSError:
            return False

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetFileType.argtypes = [wintypes.HANDLE]
        kernel32.GetFileType.restype = wintypes.DWORD
        kernel32.PeekNamedPipe.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.PeekNamedPipe.restype = wintypes.BOOL

        ftype = kernel32.GetFileType(wintypes.HANDLE(handle))
        if ftype == 1:  # FILE_TYPE_DISK
            return True
        if ftype != 3:  # FILE_TYPE_CHAR (e.g. NUL) or unknown
            return False

        avail = wintypes.DWORD(0)
        deadline = time.monotonic() + max(0, wait_ms) / 1000.0
        while True:
            ok = kernel32.PeekNamedPipe(
                wintypes.HANDLE(handle),
                None,
                0,
                None,
                ctypes.byref(avail),
                None,
            )
            if not ok:
                return False
            if avail.value > 0:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)

    import select
    import stat

    try:
        mode = os.fstat(fd).st_mode
    except OSError:
        return False
    if stat.S_ISREG(mode):
        return True
    if stat.S_ISCHR(mode):
        return False
    try:
        ready, _, _ = select.select([fd], [], [], max(0, wait_ms) / 1000.0)
    except (OSError, ValueError):
        return False
    return bool(ready)


def _read_stdin_text(wait_ms: int = 50) -> str:
    stream = sys.stdin
    if stream is None or stream.closed:
        return ""
    try:
        if stream.isatty():
            return ""
    except Exception:
        return ""
    try:
        fd = stream.fileno()
    except Exception:
        try:
            return stream.read() or ""
        except Exception:
            return ""
    if not _stdin_ready(fd, wait_ms):
        return ""
    try:
        buf = getattr(stream, "buffer", None)
        if buf is not None:
            raw_bytes = buf.read()
            if not raw_bytes:
                return ""
            try:
                return raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                return raw_bytes.decode("utf-8", errors="replace")
        return stream.read() or ""
    except Exception:
        return ""


def _parse_stdin_json(raw: str) -> tuple[dict[str, Any] | None, str | None]:
    stripped = raw.strip()
    if not stripped:
        return None, None
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return None, f"JSON 解析失败: {exc}"
    if not isinstance(obj, dict):
        return None, f"期望 JSON 对象，实际收到 {type(obj).__name__}"
    return obj, None


def _resolve_format(requested: str, payload: dict[str, Any] | None) -> str:
    if requested in ("claude", "cursor", "text"):
        return requested
    if isinstance(payload, dict):
        event = payload.get("hook_event_name")
        if isinstance(event, str):
            if event in ("SessionStart", "PreToolUse", "PostToolUse", "Stop", "SubagentStop", "Notification"):
                return "claude"
            if event in (
                "sessionStart",
                "preToolUse",
                "postToolUse",
                "beforeShellExecution",
                "afterFileEdit",
                "stop",
            ):
                return "cursor"
        if any(k in payload for k in ("conversation_id", "workspace_roots", "generation_id", "cursor_version")):
            return "cursor"
        if any(k in payload for k in ("transcript_path", "tool_use_id", "session_id", "permission_mode")):
            return "claude"
    if os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude"
    if os.environ.get("CURSOR_PROJECT_DIR") or os.environ.get("CURSOR_VERSION"):
        return "cursor"
    return "text"


def _emit_block(reason: str) -> int:
    print(f"[BLOCK] {reason}", file=sys.stderr)
    return EXIT_BLOCK


def _normalize_repo_rel(root: Path, raw_path: str) -> tuple[str | None, bool]:
    cleaned = raw_path.strip()
    if not cleaned:
        return None, False
    root_res = root.resolve()
    p = Path(cleaned)
    if not p.is_absolute() and "\\" in cleaned:
        p = Path(cleaned.replace("\\", "/"))
    try:
        cand = p.resolve() if p.is_absolute() else (root_res / p).resolve()
    except OSError:
        return None, False
    try:
        rel = cand.relative_to(root_res).as_posix()
        return ("" if rel == "." else rel), True
    except ValueError:
        if os.name == "nt":
            try:
                rel_str = os.path.relpath(str(cand), str(root_res))
                if not rel_str.startswith("..") and not os.path.isabs(rel_str):
                    norm = rel_str.replace("\\", "/")
                    return ("" if norm == "." else norm), True
            except ValueError:
                pass
        return None, False


def _path_eq(rel: str, target: str) -> bool:
    if os.name == "nt":
        return rel.lower() == target.lower()
    return rel == target


def _is_manifest_path(rel: str) -> bool:
    return _path_eq(rel, MANIFEST_REL_PATH)


def _is_agents_root_path(rel: str) -> bool:
    return _path_eq(rel, "AGENTS.md")


def _extract_sec0_raw(agents_txt: str) -> str:
    m = PART_A_RE.search(agents_txt)
    head = agents_txt[: m.start(1)] if m else agents_txt
    return head.replace("\r\n", "\n").strip()


def _extract_part_a_b_gap(agents_txt: str) -> str:
    m = PART_A_RE.search(agents_txt)
    if not m:
        return ""
    m_part_b = re.search(r"^# Part B\b", agents_txt[m.end(1):], re.MULTILINE)
    if not m_part_b:
        return ""
    gap = agents_txt[m.end(1): m.end(1) + m_part_b.start()].strip()
    return re.sub(r"^---+$", "", gap, count=1, flags=re.MULTILINE).strip()


def _extract_edit_inputs(payload: dict[str, Any] | None) -> tuple[str | None, str | None, list[tuple[str, str, bool]]]:
    if not isinstance(payload, dict):
        return None, None, []
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        alt = payload.get("arguments")
        tool_input = alt if isinstance(alt, dict) else {}

    def _first_str(keys: tuple[str, ...]) -> str | None:
        for container in (tool_input, payload):
            for k in keys:
                val = container.get(k)
                if isinstance(val, str):
                    return val
        return None

    target_path = _first_str(("file_path", "path", "target_file", "notebook_path"))
    content = _first_str(("content", "contents", "file_text"))

    edits: list[tuple[str, str, bool]] = []
    raw_edits = tool_input.get("edits") if isinstance(tool_input.get("edits"), list) else payload.get("edits")
    if isinstance(raw_edits, list):
        for item in raw_edits:
            if not isinstance(item, dict):
                continue
            old_s = item.get("old_string")
            if not isinstance(old_s, str):
                old_s = item.get("old_str") if isinstance(item.get("old_str"), str) else item.get("oldText")
            new_s = item.get("new_string")
            if not isinstance(new_s, str):
                new_s = item.get("new_str") if isinstance(item.get("new_str"), str) else item.get("newText")
            rep_all = bool(item.get("replace_all", False))
            if isinstance(old_s, str) or isinstance(new_s, str):
                edits.append((old_s if isinstance(old_s, str) else "", new_s if isinstance(new_s, str) else "", rep_all))

    old_single = _first_str(("old_string", "old_str", "oldText"))
    new_single = _first_str(("new_string", "new_str", "newText"))
    if old_single is not None or new_single is not None:
        rep_all = bool(tool_input.get("replace_all", payload.get("replace_all", False)))
        edits.append((old_single or "", new_single or "", rep_all))

    return target_path, content, edits


def _check_agents_part_a(
    root: Path,
    content: str | None,
    edits: list[tuple[str, str, bool]],
) -> str | None:
    agents_path = root / "AGENTS.md"
    existing_txt = ""
    if agents_path.is_file():
        try:
            existing_txt = agents_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        except OSError:
            existing_txt = ""
    orig_m = PART_A_RE.search(existing_txt) if existing_txt else None
    orig_sec0 = _extract_sec0_raw(existing_txt) if orig_m else ""
    orig_gap = _extract_part_a_b_gap(existing_txt) if orig_m else ""

    if content is not None:
        new_txt = content.replace("\r\n", "\n")
        if orig_m is not None:
            new_m = PART_A_RE.search(new_txt)
            if new_m is None:
                return "禁止删除或破坏 AGENTS.md 中的 KIT:PART-A 🔒 只读标记块。"
            if new_m.group(1) != orig_m.group(1):
                return "禁止修改 AGENTS.md 的 Part A 🔒 只读区内容（定制规则请写在 Part B B2 `[U]` 条目）。"
            if _extract_sec0_raw(new_txt) != orig_sec0:
                return "禁止修改 AGENTS.md 的 0. 阅读须知 🔒 只读区内容。"
            new_gap = _extract_part_a_b_gap(new_txt)
            if new_gap and new_gap != orig_gap:
                return "禁止在 AGENTS.md 的 KIT:PART-A END 与 # Part B 之间插入未授权内容。"
        elif PART_A_MARKER_RE.search(new_txt):
            return "禁止直接写入或篡改 AGENTS.md 的 KIT:PART-A 标记块。"

    if edits:
        sim_txt = existing_txt
        readonly_prefix = existing_txt[: orig_m.end(1)] if orig_m is not None else ""
        for old_s, new_s, rep_all in edits:
            old_norm = old_s.replace("\r\n", "\n")
            new_norm = new_s.replace("\r\n", "\n")
            if old_norm == new_norm:
                continue
            if PART_A_MARKER_RE.search(old_norm) or PART_A_MARKER_RE.search(new_norm):
                return "禁止触碰 AGENTS.md 中的 KIT:PART-A 标记块。"
            if PART_A_HEADING_RE.search(old_norm) or PART_A_HEADING_RE.search(new_norm):
                return "禁止修改 AGENTS.md 中的 Part A 🔒 章节内容。"
            if orig_m is not None and old_norm:
                if old_norm in readonly_prefix:
                    return "禁止修改 AGENTS.md 的 Part A / 0. 阅读须知 🔒 只读区内容。"
                if old_norm in sim_txt:
                    if rep_all:
                        sim_txt = sim_txt.replace(old_norm, new_norm)
                    else:
                        sim_txt = sim_txt.replace(old_norm, new_norm, 1)

        if orig_m is not None and sim_txt != existing_txt:
            new_m = PART_A_RE.search(sim_txt)
            if new_m is None or new_m.group(1) != orig_m.group(1):
                return "编辑结果篡改了 AGENTS.md 的 Part A 🔒 只读区内容。"
            if _extract_sec0_raw(sim_txt) != orig_sec0:
                return "编辑结果篡改了 AGENTS.md 的 0. 阅读须知 🔒 只读区内容。"
            new_gap = _extract_part_a_b_gap(sim_txt)
            if new_gap and new_gap != orig_gap:
                return "编辑结果在 AGENTS.md 的 KIT:PART-A END 与 # Part B 之间引入了未授权内容。"

    return None


def _cmd_session_start(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    raw_stdin = _read_stdin_text(wait_ms=150 if in_bus else (0 if args.format != "auto" else 50))
    payload, _ = _parse_stdin_json(raw_stdin)
    root = _resolve_root(args.root, payload)
    fmt = _resolve_format(args.format, payload)

    lint_script = root / "ai_src" / "lint.py"
    if not lint_script.is_file():
        snapshot = "[agent-hooks] 未找到 ai_src/lint.py，跳过开工状态快照注入。"
    else:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            res = subprocess.run(
                [sys.executable, str(lint_script), "--brief"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=15,
                check=False,
            )
            out = (res.stdout or "").strip()
            err = (res.stderr or "").strip()
            if res.returncode == 0 and out:
                snapshot = f"{out}\n{err}" if err else out
            elif res.returncode != 0:
                detail = err or out or f"exit code {res.returncode}"
                snapshot = f"[agent-hooks] 开工快照执行返回非零状态（不阻断会话）: {detail}"
            else:
                snapshot = "[agent-hooks] lint.py --brief 未输出内容。"
        except (OSError, subprocess.SubprocessError) as exc:
            snapshot = f"[agent-hooks] 开工快照执行异常（不阻断会话）: {exc}"

    if fmt == "claude":
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": snapshot,
                    }
                },
                ensure_ascii=False,
            )
        )
    elif fmt == "cursor":
        print(json.dumps({"additional_context": snapshot}, ensure_ascii=False))
    else:
        print(snapshot)
    return EXIT_ALLOW


def _cmd_pre_edit(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    wait_ms = 150 if (args.path is None or in_bus) else 20
    raw_stdin = _read_stdin_text(wait_ms=wait_ms)
    payload, json_err = _parse_stdin_json(raw_stdin)
    if json_err is not None:
        if not args.path:
            return _emit_block(f"pre-edit 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] pre-edit 忽略非法 stdin JSON（已使用 --path）: {json_err}", file=sys.stderr)

    root = _resolve_root(args.root, payload)
    stdin_path, content, edits = _extract_edit_inputs(payload)
    target_raw = args.path or stdin_path
    if not target_raw or not target_raw.strip():
        return EXIT_ALLOW

    rel, in_repo = _normalize_repo_rel(root, target_raw)
    if not in_repo or not rel:
        return EXIT_ALLOW

    if _is_manifest_path(rel):
        return _emit_block(f"禁止直接编辑机器生成的清单文件 {rel}（该文件仅由模板工具维护，AI 不得手工修改）。")

    if _is_agents_root_path(rel):
        part_a_err = _check_agents_part_a(root, content, edits)
        if part_a_err is not None:
            return _emit_block(part_a_err)

    return EXIT_ALLOW


def _split_shell_segments(cmd: str) -> list[str]:
    segments: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if in_single:
            cur.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and cmd[i + 1] in ('"', "\\"):
                cur.append(ch)
                cur.append(cmd[i + 1])
                i += 2
                continue
            cur.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            cur.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            cur.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n and cmd[i + 1] in (";", "&", "|", "\n"):
            cur.append(ch)
            cur.append(cmd[i + 1])
            i += 2
            continue
        if ch in ("&", "|") and i + 1 < n and cmd[i + 1] == ch:
            seg = "".join(cur).strip()
            if seg:
                segments.append(seg)
            cur = []
            i += 2
            continue
        if ch == "&":
            prev = cmd[i - 1] if i > 0 else ""
            nxt = cmd[i + 1] if i + 1 < n else ""
            if prev in (">", "<") or nxt == ">":
                cur.append(ch)
                i += 1
                continue
            seg = "".join(cur).strip()
            if seg:
                segments.append(seg)
            cur = []
            i += 1
            continue
        if ch in (";", "|", "\n"):
            seg = "".join(cur).strip()
            if seg:
                segments.append(seg)
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        segments.append(tail)
    return segments


def _tokenize_segment(seg: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    started = False
    in_single = False
    in_double = False
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                cur.append(ch)
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and seg[i + 1] == '"':
                cur.append('"')
                i += 2
                continue
            if ch == '"':
                in_double = False
            else:
                cur.append(ch)
            i += 1
            continue
        if ch in (" ", "\t", "\r", "\n"):
            if started:
                tokens.append("".join(cur))
                cur = []
                started = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            started = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            started = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and seg[i + 1] in (" ", "\t", "'", '"'):
            cur.append(seg[i + 1])
            started = True
            i += 2
            continue
        cur.append(ch)
        started = True
        i += 1
    if started:
        tokens.append("".join(cur))
    return tokens


def _cmd_basename(token: str) -> str:
    norm = token.strip().replace("\\", "/")
    base = norm.rsplit("/", 1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _strip_leading_wrappers(tokens: list[str]) -> list[str]:
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        base = _cmd_basename(tok)
        if base == "env":
            idx += 1
            while idx < n and (tokens[idx].startswith("-") or ENV_ASSIGN_RE.match(tokens[idx])):
                if tokens[idx] in ("-u", "--unset", "-C", "--chdir") and idx + 1 < n:
                    idx += 2
                else:
                    idx += 1
            continue
        if base == "command":
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                idx += 1
            continue
        break
    return tokens[idx:]


def _extract_docker_inner_tokens(tokens: list[str]) -> list[str] | None:
    """若命令为 docker compose [-f ...] exec/run 或 docker exec/run，返回容器内命令片段；否则返回 None。"""
    if not tokens:
        return None
    base = _cmd_basename(tokens[0])
    if base == "docker-compose":
        i = 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] in COMPOSE_OPTS_WITH_ARG and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
        if i >= len(tokens) or tokens[i] not in ("exec", "run"):
            return None
        i += 1
    elif base == "docker":
        i = 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] in DOCKER_GLOBAL_OPTS_WITH_ARG and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
        if i >= len(tokens):
            return None
        if tokens[i] == "compose":
            i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                if tokens[i] in COMPOSE_OPTS_WITH_ARG and i + 1 < len(tokens):
                    i += 2
                else:
                    i += 1
            if i >= len(tokens) or tokens[i] not in ("exec", "run"):
                return None
            i += 1
        elif tokens[i] in ("exec", "run"):
            i += 1
        else:
            return None
    else:
        return None

    while i < len(tokens) and tokens[i].startswith("-"):
        if tokens[i] in DOCKER_EXEC_OPTS_WITH_ARG and i + 1 < len(tokens):
            i += 2
        else:
            i += 1
    if i < len(tokens):
        i += 1
    return tokens[i:]


def _check_destructive_git(tokens: list[str]) -> str | None:
    if not tokens or _cmd_basename(tokens[0]) != "git":
        return None
    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in GIT_GLOBAL_OPTS_WITH_ARG:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        break
    if i >= n:
        return None
    subcmd = tokens[i]
    rest = tokens[i + 1:]

    if subcmd == "push":
        for tok in rest:
            if tok == "--":
                break
            if tok == "--force" or (tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:]):
                return "A3 安全红线阻断高危 Git 命令: 禁止未经明确同意执行 `git push --force` / `git push -f`。"
    elif subcmd == "reset":
        for tok in rest:
            if tok == "--":
                break
            if tok == "--hard":
                return "A3 安全红线阻断高危 Git 命令: 禁止未经明确同意执行 `git reset --hard`。"
    return None


def _check_host_business_python(root: Path, tokens: list[str]) -> str | None:
    if not tokens:
        return None
    base = _cmd_basename(tokens[0])
    if not PYTHON_BIN_RE.match(base):
        return None

    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if tok == "-c":
            return None
        if tok == "-m":
            if i + 1 < n:
                mod_name = tokens[i + 1].strip()
                if mod_name == "src" or mod_name.startswith("src."):
                    return (
                        f"A5 容器沙箱规范阻断宿主机业务 Python 执行: `{tokens[0]} -m {mod_name}`"
                        "（请改用 `docker compose -f .docker/compose.yml exec box python ...` 在容器内执行）。"
                    )
            return None
        if tok in PYTHON_OPTS_WITH_ARG:
            i += 2
            continue
        if base == "py" and PY_LAUNCHER_VER_RE.match(tok):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        break

    if i >= n:
        return None

    script_tok = tokens[i].strip()
    if not script_tok:
        return None

    norm_script = script_tok.replace("\\", "/")
    while norm_script.startswith("./"):
        norm_script = norm_script[2:]

    rel, in_repo = _normalize_repo_rel(root, script_tok)
    target = rel if (in_repo and rel) else norm_script
    target_cmp = target.lower() if os.name == "nt" else target

    if target_cmp.startswith(HOST_ALLOWED_PY_PREFIXES):
        return None
    if target_cmp == "src" or target_cmp.startswith("src/"):
        return (
            f"A5 容器沙箱规范阻断宿主机业务 Python 执行: `{script_tok}`"
            "（业务代码请通过 `docker compose -f .docker/compose.yml exec box python ...` 在容器内运行；仅 `ai_src/`、`ai_plugins/` 与 `tests/` 允许宿主机直跑）。"
        )
    return None


def _extract_shell_wrapper_command(tokens: list[str]) -> str | None:
    if len(tokens) < 3:
        return None
    base = _cmd_basename(tokens[0])
    if base in SHELL_WRAPPERS:
        for idx in range(1, len(tokens) - 1):
            t = tokens[idx].lower()
            if t in ("-c", "-lc", "-command", "--command"):
                return tokens[idx + 1]
    elif base == "cmd":
        for idx in range(1, len(tokens) - 1):
            if tokens[idx].lower() in ("/c", "/k"):
                return " ".join(tokens[idx + 1:])
    return None


def _check_command_string(root: Path, cmd: str, in_container: bool = False, depth: int = 0) -> str | None:
    if depth > 3 or not cmd.strip():
        return None
    for seg in _split_shell_segments(cmd):
        tokens = _strip_leading_wrappers(_tokenize_segment(seg))
        if not tokens:
            continue

        docker_inner = _extract_docker_inner_tokens(tokens)
        if docker_inner is not None:
            inner_tokens = _strip_leading_wrappers(docker_inner)
            git_err = _check_destructive_git(inner_tokens)
            if git_err is not None:
                return git_err
            wrapped_inner = _extract_shell_wrapper_command(inner_tokens)
            if wrapped_inner is not None:
                sub_err = _check_command_string(root, wrapped_inner, in_container=True, depth=depth + 1)
                if sub_err is not None:
                    return sub_err
            continue

        git_err = _check_destructive_git(tokens)
        if git_err is not None:
            return git_err

        if not in_container:
            py_err = _check_host_business_python(root, tokens)
            if py_err is not None:
                return py_err

        wrapped = _extract_shell_wrapper_command(tokens)
        if wrapped is not None:
            sub_err = _check_command_string(root, wrapped, in_container=in_container, depth=depth + 1)
            if sub_err is not None:
                return sub_err

    return None


def _extract_bash_command(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        alt = payload.get("arguments")
        tool_input = alt if isinstance(alt, dict) else {}
    for container in (tool_input, payload):
        for key in ("command", "cmd"):
            val = container.get(key)
            if isinstance(val, str):
                return val
    return None


def _cmd_pre_bash(args: argparse.Namespace) -> int:
    raw_stdin = "" if args.cmd is not None else _read_stdin_text(wait_ms=150)
    payload, json_err = _parse_stdin_json(raw_stdin)
    if json_err is not None:
        if not args.cmd:
            return _emit_block(f"pre-bash 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] pre-bash 忽略非法 stdin JSON（已使用 --cmd）: {json_err}", file=sys.stderr)

    root = _resolve_root(args.root, payload)
    cmd_str = args.cmd if args.cmd is not None else _extract_bash_command(payload)
    if not cmd_str or not cmd_str.strip():
        return EXIT_ALLOW

    err = _check_command_string(root, cmd_str)
    if err is not None:
        return _emit_block(err)

    return EXIT_ALLOW


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ")[-1].strip()
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace("\\", "/")


def _cmd_stop(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    raw_stdin = _read_stdin_text(wait_ms=150 if in_bus else 50)
    payload, _ = _parse_stdin_json(raw_stdin)
    if isinstance(payload, dict) and payload.get("stop_hook_active") is True:
        return EXIT_ALLOW

    root = _resolve_root(args.root, payload)
    fmt = _resolve_format(args.format, payload)

    if not (root / ".git").exists():
        return EXIT_ALLOW

    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return EXIT_ALLOW

    if res.returncode != 0:
        return EXIT_ALLOW

    dirty_paths = [_parse_porcelain_path(line) for line in res.stdout.splitlines() if len(line) >= 4]
    has_work = any(
        p == "src" or p.startswith("src/") or p == "docs" or p.startswith("docs/")
        for p in dirty_paths
    )
    has_agents = any(_is_agents_root_path(p) for p in dirty_paths)

    if not (has_work and not has_agents):
        return EXIT_ALLOW

    reminder = "[提醒] 检测到 src/ 或 docs/ 存在未提交改动，但 AGENTS.md 尚未更新；如已完成阶段工作，请刷新 B1 交接状态（非阻断提醒）。"
    if fmt == "claude":
        print(json.dumps({"systemMessage": reminder}, ensure_ascii=False))
    elif fmt == "cursor":
        print(json.dumps({"user_message": reminder}, ensure_ascii=False))
    else:
        print(reminder)
    return EXIT_ALLOW


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--root",
        type=Path,
        default=None,
        help="项目根目录（默认按 ai_plugins/<id>/scripts/ 或当前工作目录推断）",
    )
    sub = ap.add_subparsers(dest="subcmd", required=True)

    fmt_choices = ("auto", "claude", "cursor", "text")

    p_start = sub.add_parser("session-start", help="运行 lint.py --brief 输出开工状态快照（永不阻断）")
    p_start.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_start.add_argument("--format", choices=fmt_choices, default="auto", help="输出格式（默认 auto 自动识别）")
    p_start.set_defaults(func=_cmd_session_start)

    p_edit = sub.add_parser("pre-edit", help="校验文件写入权限（清单与 AGENTS.md Part A 防篡改）")
    p_edit.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_edit.add_argument("--path", default=None, help="目标文件路径（省略时从 stdin hook JSON 解析）")
    p_edit.add_argument("--format", choices=fmt_choices, default="auto", help="钩子协议格式（默认 auto）")
    p_edit.set_defaults(func=_cmd_pre_edit)

    p_bash = sub.add_parser("pre-bash", help="校验 Shell 命令（阻断 A3 高危 Git 与宿主机业务 Python 执行）")
    p_bash.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_bash.add_argument("--cmd", default=None, help="待执行命令文本（省略时从 stdin hook JSON 解析）")
    p_bash.add_argument("--format", choices=fmt_choices, default="auto", help="钩子协议格式（默认 auto）")
    p_bash.set_defaults(func=_cmd_pre_bash)

    p_stop = sub.add_parser("stop", help="收工前检查 src/ 或 docs/ 未交接改动并输出非阻断提醒")
    p_stop.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_stop.add_argument("--format", choices=fmt_choices, default="auto", help="输出格式（默认 auto 自动识别）")
    p_stop.set_defaults(func=_cmd_stop)

    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
