#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""底座与插件钩子共享的纯标准库辅助模块（非阻塞 stdin、协议嗅探、路径归一与 Shell 词法分段）。"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

EXIT_ALLOW = 0
EXIT_BLOCK = 2
HOOK_BUS_ENV = "AWKIT_HOOK_BUS_ACTIVE"

ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
POSIX_SHELL_WRAPPERS: frozenset[str] = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
SHELL_WRAPPERS: frozenset[str] = POSIX_SHELL_WRAPPERS | frozenset({"pwsh", "powershell"})
FD_DUP_TARGET_RE = re.compile(r"^(?:\d+|-|\d+-)$")
_REDIR_STOP_CHARS: frozenset[str] = frozenset({" ", "\t", "\r", "\n", ">", "<", "|", ";", "&", "(", ")"})

# OpenSSH 带独立参数值的短选项集合（用于精确提取 ssh 远程命令片段）
SSH_OPTS_WITH_ARG: frozenset[str] = frozenset({
    "-B",
    "-b",
    "-c",
    "-D",
    "-E",
    "-e",
    "-F",
    "-I",
    "-i",
    "-J",
    "-L",
    "-l",
    "-m",
    "-O",
    "-o",
    "-P",
    "-p",
    "-Q",
    "-R",
    "-S",
    "-W",
    "-w",
})


def configure_stdio() -> None:
    """强制 stdout/stderr 使用 UTF-8，避免 Windows GBK 控制台崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def emit_block(reason: str) -> int:
    msg = reason.strip()
    if not msg.startswith("[BLOCK]"):
        msg = f"[BLOCK] {msg}"
    print(msg, file=sys.stderr)
    return EXIT_BLOCK


def stdin_ready(fd: int, wait_ms: int) -> bool:
    """跨平台非阻塞探测 stdin 是否有可读数据，避免在父进程遗留的空闲管道上挂起。"""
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
        if ftype != 3:  # FILE_TYPE_PIPE
            return False

        avail = wintypes.DWORD(0)
        deadline = time.monotonic() + max(0, wait_ms) / 1000.0
        while True:
            ok = kernel32.PeekNamedPipe(wintypes.HANDLE(handle), None, 0, None, ctypes.byref(avail), None)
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


def read_stdin_text(wait_ms: int = 100) -> str:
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
    if not stdin_ready(fd, wait_ms):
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


def parse_stdin_json(raw: str) -> tuple[dict[str, Any] | None, str | None]:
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


def resolve_format(requested: str, payload: dict[str, Any] | None) -> str:
    if requested in ("claude", "cursor", "text"):
        return requested
    if isinstance(payload, dict):
        aw = payload.get("_awkit")
        if isinstance(aw, dict) and aw.get("format") in ("claude", "cursor", "text"):
            return str(aw["format"])
        ev = payload.get("hook_event_name")
        if isinstance(ev, str):
            if ev in ("SessionStart", "PreToolUse", "PostToolUse", "Stop", "SubagentStop", "Notification"):
                return "claude"
            if ev in (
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


def resolve_project_root(
    cli_root: Path | None,
    payload: dict[str, Any] | None = None,
    script_file: Path | None = None,
) -> Path:
    if cli_root is not None:
        return cli_root.resolve()
    env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
    if env_root:
        cand = Path(env_root)
        if cand.is_dir():
            return cand.resolve()
    if isinstance(payload, dict):
        aw = payload.get("_awkit")
        if isinstance(aw, dict) and isinstance(aw.get("root"), str) and aw["root"].strip():
            cand = Path(aw["root"].strip())
            if cand.is_dir():
                return cand.resolve()
    if script_file is not None:
        sp = script_file.resolve()
        sdir = sp.parent
        if len(sp.parents) >= 4 and sdir.name == "scripts" and sp.parents[2].name == "plugins" and sp.parents[3].name == ".awkit":
            return sp.parents[4] if len(sp.parents) >= 5 else sp.parents[3]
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
    cwd = Path.cwd().resolve()
    for cur in (cwd, *cwd.parents):
        if (cur / ".awkit").is_dir() or (cur / "AGENTS.md").is_file():
            return cur
    return cwd


def normalize_repo_rel(root: Path, raw_path: str) -> tuple[str | None, bool]:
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


def path_eq(rel: str, target: str) -> bool:
    if os.name == "nt":
        return rel.lower() == target.lower()
    return rel == target


def extract_edit_inputs(payload: dict[str, Any] | None) -> tuple[str | None, str | None, list[tuple[str, str, bool]]]:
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
    if not target_path:
        aw = payload.get("_awkit")
        if isinstance(aw, dict) and isinstance(aw.get("path"), str) and aw["path"].strip():
            target_path = aw["path"]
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


def extract_bash_command(payload: dict[str, Any] | None) -> str | None:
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
    aw = payload.get("_awkit")
    if isinstance(aw, dict) and isinstance(aw.get("command"), str) and aw["command"].strip():
        return aw["command"]
    return None


def _find_matching_paren(s: str, open_idx: int) -> int:
    """找到 s[open_idx] == '(' 对应的匹配 ')' 索引（感知引号与嵌套括号）；找不到返回 -1。"""
    n = len(s)
    depth = 1
    i = open_idx + 1
    in_single = False
    in_double = False
    while i < n:
        ch = s[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and s[i + 1] in ('"', "\\", "$", "`"):
                i += 2
                continue
            if ch == '"':
                in_double = False
                i += 1
                continue
            if ch == "$" and i + 1 < n and s[i + 1] == "(":
                end_sub = _find_matching_paren(s, i + 1)
                if end_sub != -1:
                    i = end_sub + 1
                    continue
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and s[i + 1] in ("'", '"', "(", ")", "\\"):
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_matching_backtick(s: str, open_idx: int, in_double: bool = False) -> tuple[str, int] | None:
    """找到 s[open_idx] == '`' 对应的闭合反引号，返回 (unescaped_inner, close_idx)；未闭合返回 None。"""
    n = len(s)
    j = open_idx + 1
    esc = ("\\", "`", "$", '"') if in_double else ("\\", "`", "$")
    buf: list[str] = []
    while j < n:
        ch = s[j]
        if ch == "\\" and j + 1 < n and s[j + 1] in esc:
            buf.append(s[j + 1])
            j += 2
            continue
        if ch == "`":
            return "".join(buf), j
        buf.append(ch)
        j += 1
    return None


def _extract_command_substitutions(seg: str) -> list[str]:
    """提取单引号之外的 $(...) / `...` 命令替换体（及 <(...) / >(...) 进程替换体）。"""
    subs: list[str] = []
    n = len(seg)
    i = 0
    in_single = False
    in_double = False
    while i < n:
        ch = seg[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "\\", "$", "`"):
                i += 2
                continue
            if ch == '"':
                in_double = False
                i += 1
                continue
            if ch == "$" and i + 1 < n and seg[i + 1] == "(":
                if i + 2 < n and seg[i + 2] == "(":
                    i += 3
                    continue
                end_idx = _find_matching_paren(seg, i + 1)
                if end_idx != -1:
                    inner = seg[i + 2 : end_idx].strip()
                    if inner:
                        subs.append(inner)
                    i = end_idx + 1
                    continue
            if ch == "`":
                bt = _find_matching_backtick(seg, i, in_double=True)
                if bt is not None:
                    inner = bt[0].strip()
                    if inner:
                        subs.append(inner)
                    i = bt[1] + 1
                    continue
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and seg[i + 1] in ("'", '"', "$", "`", "\\", "(", ")"):
            i += 2
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == "(":
            if i + 2 < n and seg[i + 2] == "(":
                i += 3
                continue
            end_idx = _find_matching_paren(seg, i + 1)
            if end_idx != -1:
                inner = seg[i + 2 : end_idx].strip()
                if inner:
                    subs.append(inner)
                i = end_idx + 1
                continue
        if ch in ("<", ">") and i + 1 < n and seg[i + 1] == "(":
            end_idx = _find_matching_paren(seg, i + 1)
            if end_idx != -1:
                inner = seg[i + 2 : end_idx].strip()
                if inner:
                    subs.append(inner)
                i = end_idx + 1
                continue
        if ch == "`":
            bt = _find_matching_backtick(seg, i, in_double=False)
            if bt is not None:
                inner = bt[0].strip()
                if inner:
                    subs.append(inner)
                i = bt[1] + 1
                continue
        i += 1
    return subs


def _split_top_level_segments(cmd: str) -> list[str]:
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
            if ch == "\\" and i + 1 < n and cmd[i + 1] in ('"', "\\", "$", "`"):
                cur.append(ch)
                cur.append(cmd[i + 1])
                i += 2
                continue
            if ch == "$" and i + 1 < n and cmd[i + 1] == "(":
                end_idx = _find_matching_paren(cmd, i + 1)
                if end_idx != -1:
                    cur.append(cmd[i : end_idx + 1])
                    i = end_idx + 1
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
        if ch == "\\" and i + 1 < n and cmd[i + 1] in (";", "&", "|", "\n", "'", '"', "(", ")", "$", "`", "\\"):
            cur.append(ch)
            cur.append(cmd[i + 1])
            i += 2
            continue
        if ch == "$" and i + 1 < n and cmd[i + 1] == "(":
            end_idx = _find_matching_paren(cmd, i + 1)
            if end_idx != -1:
                cur.append(cmd[i : end_idx + 1])
                i = end_idx + 1
                continue
        if ch in ("<", ">") and i + 1 < n and cmd[i + 1] == "(":
            end_idx = _find_matching_paren(cmd, i + 1)
            if end_idx != -1:
                cur.append(cmd[i : end_idx + 1])
                i = end_idx + 1
                continue
        if ch == "`":
            bt = _find_matching_backtick(cmd, i, in_double=False)
            if bt is not None:
                cur.append(cmd[i : bt[1] + 1])
                i = bt[1] + 1
                continue
        if ch == "(" and not "".join(cur).strip():
            end_idx = _find_matching_paren(cmd, i)
            if end_idx != -1:
                cur.append(cmd[i : end_idx + 1])
                i = end_idx + 1
                continue
        if ch == ">" and i + 1 < n and cmd[i + 1] == "|":
            if i + 2 < n and cmd[i + 2] == "&":
                cur.append(">|&")
                i += 3
            else:
                cur.append(">|")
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


def split_shell_segments(cmd: str, _depth: int = 0) -> list[str]:
    """拆分 Shell 命令段，同时展开平衡子 Shell `(...)`、花括号组 `{ ...; }` 与单引号外的 `$(...)`/`...` 命令替换体。"""
    stripped = cmd.strip()
    if not stripped:
        return []
    if _depth >= 6:
        return [stripped]

    results: list[str] = []
    for raw_seg in _split_top_level_segments(stripped):
        seg = raw_seg.strip()
        if not seg:
            continue
        # 展开平衡外层子 Shell `(...)`（如 `(rm -rf /)` 或 `(cd /p && docker compose up)`）
        if seg.startswith("("):
            end_idx = _find_matching_paren(seg, 0)
            if end_idx != -1:
                inner = seg[1:end_idx].strip()
                tail = seg[end_idx + 1 :].strip()
                if not tail:
                    if inner:
                        results.extend(split_shell_segments(inner, _depth + 1))
                    continue
                # 保留带尾随重定向的整段（如 `(echo hi) > AGENTS.md`），同时展开内部子段
                results.append(seg)
                if inner:
                    results.extend(split_shell_segments(inner, _depth + 1))
                for sub in _extract_command_substitutions(tail):
                    results.extend(split_shell_segments(sub, _depth + 1))
                continue
        # 兼容 POSIX 花括号分组 `{ cmd; }` / PowerShell 脚本块 `{ cmd }`
        if seg.startswith("{") and len(seg) > 1 and seg[1] in (" ", "\t", "\n"):
            inner_brace = seg[1:].strip()
            if inner_brace.endswith("}") and len(inner_brace) > 1 and inner_brace[-2] in (" ", "\t", "\n", ";"):
                inner_brace = inner_brace[:-1].strip()
            if inner_brace:
                results.extend(split_shell_segments(inner_brace, _depth + 1))
                continue

        results.append(seg)
        for sub in _extract_command_substitutions(seg):
            results.extend(split_shell_segments(sub, _depth + 1))
    return results


def _read_shell_word(seg: str, start: int) -> tuple[str, int]:
    """从 start 位置读取单个 Shell 词（跳过前导水平空白，支持单双引号与反斜杠转义），返回 (unquoted_word, next_idx)。"""
    n = len(seg)
    i = start
    while i < n and seg[i] in (" ", "\t"):
        i += 1
    cur: list[str] = []
    in_single = False
    in_double = False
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
            if ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "\\"):
                cur.append(seg[i + 1])
                i += 2
                continue
            if ch == '"':
                in_double = False
            else:
                cur.append(ch)
            i += 1
            continue
        if ch in _REDIR_STOP_CHARS:
            break
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and seg[i + 1] in (" ", "\t", "'", '"', ">", "<", "&", "|", ";", "(", ")", "\\"):
            cur.append(seg[i + 1])
            i += 2
            continue
        cur.append(ch)
        i += 1
    return "".join(cur), i


def extract_redirection_targets(seg: str) -> list[str]:
    """引号感知地扫描单段 Shell 命令中的未加引号输出重定向目标（支持 >、>>、>|、&>、&>>、1>、2>>，忽略 >&2 / 2>&1 等 FD 复制）。"""
    targets: list[str] = []
    n = len(seg)
    i = 0
    in_single = False
    in_double = False
    while i < n:
        ch = seg[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "\\", "$", "`"):
                i += 2
                continue
            if ch == '"':
                in_double = False
                i += 1
                continue
            if ch == "$" and i + 1 < n and seg[i + 1] == "(":
                end_sub = _find_matching_paren(seg, i + 1)
                if end_sub != -1:
                    i = end_sub + 1
                    continue
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and seg[i + 1] in ("'", '"', ">", "<", "&", "\\", "$", "`", "(", ")"):
            i += 2
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == "(":
            end_sub = _find_matching_paren(seg, i + 1)
            if end_sub != -1:
                i = end_sub + 1
                continue
        if ch in ("<", ">") and i + 1 < n and seg[i + 1] == "(":
            end_sub = _find_matching_paren(seg, i + 1)
            if end_sub != -1:
                i = end_sub + 1
                continue
        if ch == "`":
            bt = _find_matching_backtick(seg, i, in_double=False)
            if bt is not None:
                i = bt[1] + 1
                continue
        if ch == "&" and i + 1 < n and seg[i + 1] == ">":
            i += 3 if (i + 2 < n and seg[i + 2] == ">") else 2
            target, i = _read_shell_word(seg, i)
            if target:
                targets.append(target)
            continue
        if ch == ">":
            is_fd_dup = False
            if i + 2 < n and seg[i + 1] == "|" and seg[i + 2] == "&":
                i += 3
            elif i + 1 < n and seg[i + 1] in (">", "|"):
                i += 2
            elif i + 1 < n and seg[i + 1] == "&":
                is_fd_dup = True
                i += 2
            else:
                i += 1
            target, i = _read_shell_word(seg, i)
            if target:
                if is_fd_dup and FD_DUP_TARGET_RE.match(target):
                    continue
                targets.append(target)
            continue
        i += 1
    return targets


def tokenize_segment(seg: str) -> list[str]:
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
            if ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "\\"):
                cur.append(seg[i + 1])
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


def cmd_basename(token: str) -> str:
    norm = token.strip().replace("\\", "/")
    base = norm.rsplit("/", 1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def strip_leading_wrappers(tokens: list[str]) -> list[str]:
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        base = cmd_basename(tok)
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


def extract_shell_wrapper_command(tokens: list[str]) -> str | None:
    if len(tokens) < 3:
        return None
    base = cmd_basename(tokens[0])
    if base in POSIX_SHELL_WRAPPERS:
        idx = 1
        n = len(tokens)
        while idx < n - 1:
            t = tokens[idx]
            tl = t.lower()
            if t == "--":
                break
            if t in ("-o", "+o", "-O", "+O"):
                idx += 2
                continue
            if tl in ("-command", "--command") or (
                t.startswith("-") and not t.startswith("--") and len(t) >= 2 and "c" in t[1:] and t[1:].isalpha()
            ):
                return tokens[idx + 1]
            idx += 1
    elif base in ("pwsh", "powershell"):
        idx = 1
        n = len(tokens)
        while idx < n - 1:
            tl = tokens[idx].lower()
            if tl == "--":
                break
            if tl in ("-c", "-cmd", "-command", "--command") or (
                tl.startswith("-") and not tl.startswith("--") and len(tl) >= 2 and "-command".startswith(tl)
            ):
                rest = tokens[idx + 1 :]
                if len(rest) == 1:
                    return rest[0]
                return " ".join(shlex.quote(tok) for tok in rest)
            idx += 1
    elif base == "cmd":
        for idx in range(1, len(tokens) - 1):
            if tokens[idx].lower() in ("/c", "/k"):
                return " ".join(tokens[idx + 1 :])
    return None


def extract_ssh_remote_command(tokens: list[str]) -> str | None:
    """若命令为 `ssh [opts] [--] <host> <remote_cmd...>`，返回远程命令文本；否则返回 None。"""
    if not tokens or cmd_basename(tokens[0]) != "ssh":
        return None
    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if tok in SSH_OPTS_WITH_ARG:
            i += 2
            continue
        if tok.startswith("-") and len(tok) > 1:
            # 处理紧贴参数形式如 -oConnectTimeout=10 / -p2222
            if tok[:2] in SSH_OPTS_WITH_ARG:
                i += 1
                continue
            i += 1
            continue
        break
    # tokens[i] 为远程主机，tokens[i + 1:] 为远程命令
    if i + 1 >= n:
        return None
    remote_tokens = tokens[i + 1 :]
    if len(remote_tokens) == 1:
        return remote_tokens[0].strip() or None
    parts: list[str] = []
    for tok in remote_tokens:
        if tok in (";", "&&", "||", "|"):
            parts.append(tok)
        elif tok == "\\;":
            parts.append(";")
        else:
            parts.append(shlex.quote(tok))
    return " ".join(parts).strip() or None
