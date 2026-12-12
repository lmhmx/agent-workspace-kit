#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""remote-docker 插件 pre-bash 护栏（接入底座 ai_src/hook_bus.py，亦可独立调用，纯标准库零依赖）。

仅当项目 `.docker/.env` 显式配置 `DOCKER_TARGET=remote-ssh` 时激活：
- 阻断全局 `docker context use`（防止污染本机其他项目的 Docker 上下文）；
- 阻断本地直接执行 `docker compose ... (up|down|exec|run|build)`（要求经 SSH 或 `remote_docker.py` 原位执行）。
当 `DOCKER_TARGET=local` 或未配置时直接退出 0 放行。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

EXIT_ALLOW = 0
EXIT_BLOCK = 2

ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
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
BLOCKED_COMPOSE_SUBCMDS = frozenset({"up", "down", "exec", "run", "build"})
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
    if (
        len(script_path.parents) >= 4
        and script_dir.name == "scripts"
        and script_path.parents[2].name == "ai_plugins"
    ):
        return script_path.parents[3]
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
        if ftype == 1:
            return True
        if ftype != 3:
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


def _read_stdin_text(wait_ms: int = 150) -> str:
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


def _read_docker_target(root: Path) -> str:
    env_path = root / ".docker" / ".env"
    if not env_path.is_file():
        return "local"
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return "local"
    target = "local"
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() != "DOCKER_TARGET":
            continue
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        target = val.strip().lower() or "local"
    return target


def _emit_block(reason: str) -> int:
    print(f"[BLOCK] {reason}", file=sys.stderr)
    return EXIT_BLOCK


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


def _check_docker_segment(tokens: list[str]) -> str | None:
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
        if i < len(tokens) and tokens[i] in BLOCKED_COMPOSE_SUBCMDS:
            return (
                f"[remote-docker] 当前配置为 DOCKER_TARGET=remote-ssh，禁止在本地执行 `docker-compose {tokens[i]}`；"
                "请改用 `python ai_plugins/remote-docker/scripts/remote_docker.py ...` 经 SSH 在远程服务器原位执行。"
            )
        return None

    if base != "docker":
        return None

    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        if tokens[i] in DOCKER_GLOBAL_OPTS_WITH_ARG and i + 1 < len(tokens):
            i += 2
        else:
            i += 1
    if i >= len(tokens):
        return None

    subcmd = tokens[i]
    if subcmd == "context":
        j = i + 1
        while j < len(tokens) and tokens[j].startswith("-"):
            j += 1
        if j < len(tokens) and tokens[j] == "use":
            return (
                "[remote-docker] 禁止执行全局 `docker context use`（会污染本机全部项目的 Docker 上下文）；"
                "请保持本机上下文不变，改用 `python ai_plugins/remote-docker/scripts/remote_docker.py ...` 经 SSH 在远程服务器原位执行。"
            )
        return None

    if subcmd == "compose":
        j = i + 1
        while j < len(tokens) and tokens[j].startswith("-"):
            if tokens[j] in COMPOSE_OPTS_WITH_ARG and j + 1 < len(tokens):
                j += 2
            else:
                j += 1
        if j < len(tokens) and tokens[j] in BLOCKED_COMPOSE_SUBCMDS:
            return (
                f"[remote-docker] 当前配置为 DOCKER_TARGET=remote-ssh，禁止在本地执行 `docker compose {tokens[j]}`；"
                "请改用 `python ai_plugins/remote-docker/scripts/remote_docker.py ...` 经 SSH 在远程服务器原位执行。"
            )
    return None


def _check_command(cmd: str, depth: int = 0) -> str | None:
    if depth > 3 or not cmd.strip():
        return None
    for seg in _split_shell_segments(cmd):
        tokens = _strip_leading_wrappers(_tokenize_segment(seg))
        if not tokens:
            continue
        base = _cmd_basename(tokens[0])
        # ssh 远程命令片段放行（仅在远程服务器执行）
        if base == "ssh":
            continue
        docker_err = _check_docker_segment(tokens)
        if docker_err is not None:
            return docker_err
        wrapped = _extract_shell_wrapper_command(tokens)
        if wrapped is not None:
            sub_err = _check_command(wrapped, depth=depth + 1)
            if sub_err is not None:
                return sub_err
    return None


def _extract_command(payload: dict[str, Any] | None) -> str | None:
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


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("event", nargs="?", default="pre-bash", help="钩子事件名（默认 pre-bash，兼容 ai_src/hook_bus.py 调度）")
    ap.add_argument("--root", type=Path, default=None, help="项目根目录（默认按 ai_plugins/<id>/scripts/ 或 cwd 推断）")
    ap.add_argument("--format", choices=("auto", "claude", "cursor", "text"), default="auto", help="钩子格式（默认 auto）")
    ap.add_argument("--cmd", default=None, help="待检查的 Shell 命令（省略时从 stdin hook JSON 解析）")
    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()

    raw_stdin = "" if args.cmd is not None else _read_stdin_text(wait_ms=150)
    payload, json_err = _parse_stdin_json(raw_stdin)
    if json_err is not None:
        if args.cmd is None:
            return _emit_block(f"[remote-docker] pre-bash 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] [remote-docker] 忽略非法 stdin JSON（已使用 --cmd）: {json_err}", file=sys.stderr)

    root = _resolve_root(args.root, payload)
    if _read_docker_target(root) != "remote-ssh":
        return EXIT_ALLOW

    cmd_str = args.cmd if args.cmd is not None else _extract_command(payload)
    if not cmd_str or not cmd_str.strip():
        return EXIT_ALLOW

    err = _check_command(cmd_str)
    if err is not None:
        return _emit_block(err)
    return EXIT_ALLOW


if __name__ == "__main__":
    raise SystemExit(main())
