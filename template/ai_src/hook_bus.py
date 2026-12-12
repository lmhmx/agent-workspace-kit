#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用插件运行时钩子事件总线（供 Claude Code / Cursor 调用，纯标准库零依赖）。

将 session-start / pre-edit / pre-bash / stop 事件按插件 id 字典序分发至
`ai_plugins/*/plugin.json` 中声明的 `contributions.hooks.<event>` 脚本。
若当前没有任何插件声明该事件钩子，则安全返回退出码 0（避免卸载插件后锁死 IDE）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

AI_SRC_DIR = Path(__file__).resolve().parent
if str(AI_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SRC_DIR))

from lint_checks._plugin_runtime import HOOK_EVENTS, resolve_within_dir  # noqa: E402

EXIT_ALLOW = 0
EXIT_BLOCK = 2
HOOK_BUS_ENV = "AWKIT_HOOK_BUS_ACTIVE"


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
    if AI_SRC_DIR.name == "ai_src":
        return AI_SRC_DIR.parent.resolve()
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
    """跨平台非阻塞探测 stdin 是否有数据，避免在父进程遗留空闲管道上挂起。"""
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


def _read_stdin_text(wait_ms: int = 100) -> str:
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
        ev = payload.get("hook_event_name")
        if isinstance(ev, str):
            if ev in ("SessionStart", "PreToolUse", "PostToolUse", "Stop", "SubagentStop", "Notification"):
                return "claude"
            if ev in ("sessionStart", "preToolUse", "postToolUse", "beforeShellExecution", "afterFileEdit", "stop"):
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
    msg = reason.strip()
    if not msg.startswith("[BLOCK]"):
        msg = f"[BLOCK] {msg}"
    print(msg, file=sys.stderr)
    return EXIT_BLOCK


def _discover_plugin_hooks(root: Path, event: str) -> list[tuple[str, Path | None, str | None]]:
    """扫描 ai_plugins/*/plugin.json，按插件 id 排序返回 (plugin_id, script_path, error)。"""
    plugins_dir = root / "ai_plugins"
    if not plugins_dir.is_dir():
        return []
    entries: list[tuple[str, str, Path | None, str | None]] = []
    for entry in sorted(plugins_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.name == "__pycache__" or entry.name.endswith(".new") or not entry.is_dir():
            continue
        manifest_path = entry / "plugin.json"
        if not manifest_path.is_file():
            entries.append((entry.name, entry.name, None, "缺少 plugin.json"))
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            entries.append((entry.name, entry.name, None, f"plugin.json 解析失败: {exc}"))
            continue
        if not isinstance(data, dict):
            entries.append((entry.name, entry.name, None, "plugin.json 根节点必须为对象"))
            continue
        pid = str(data.get("id") or entry.name).strip()
        contribs = data.get("contributions")
        if not isinstance(contribs, dict):
            continue
        hooks = contribs.get("hooks")
        if not isinstance(hooks, dict) or event not in hooks:
            continue
        rel_script = hooks.get(event)
        if not isinstance(rel_script, str) or not rel_script.strip():
            entries.append((pid, entry.name, None, f"contributions.hooks.{event} 必须为非空相对路径"))
            continue
        target, err = resolve_within_dir(entry, rel_script, f"contributions.hooks.{event}")
        if err:
            entries.append((pid, entry.name, None, err))
        elif target is None or not target.is_file():
            entries.append((pid, entry.name, None, f"钩子脚本不存在: {rel_script}"))
        else:
            entries.append((pid, entry.name, target, None))

    entries.sort(key=lambda item: (item[0], item[1]))
    return [(pid, sp, err) for pid, _, sp, err in entries]


def _extract_hook_text(raw_stdout: str) -> str:
    text = (raw_stdout or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                hso = obj.get("hookSpecificOutput")
                if isinstance(hso, dict) and isinstance(hso.get("additionalContext"), str):
                    return hso["additionalContext"].strip()
                for key in ("additional_context", "additionalContext", "systemMessage", "user_message", "message"):
                    val = obj.get(key)
                    if isinstance(val, str):
                        return val.strip()
        except json.JSONDecodeError:
            pass
    return text


def _run_hook_script(
    script_path: Path,
    event: str,
    root: Path,
    fmt: str,
    stdin_text: str,
    extra_args: list[str],
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env[HOOK_BUS_ENV] = "1"
    cmd = [sys.executable, str(script_path), event, "--root", str(root), "--format", fmt, *extra_args]
    return subprocess.run(
        cmd,
        cwd=str(root),
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=15,
        check=False,
    )


def _dispatch_blocking(
    event: str,
    args: argparse.Namespace,
    override_val: str | None,
    override_flag: str,
    payload_field: str,
) -> int:
    if os.environ.get(HOOK_BUS_ENV) == "1":
        return EXIT_ALLOW

    raw_stdin = "" if override_val is not None else _read_stdin_text(wait_ms=150)
    payload, json_err = _parse_stdin_json(raw_stdin)
    if json_err is not None:
        if override_val is None:
            return _emit_block(f"{event} 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] {event} 忽略非法 stdin JSON（已使用 {override_flag}）: {json_err}", file=sys.stderr)

    root = _resolve_root(args.root, payload)
    fmt = _resolve_format(args.format, payload)
    hooks = _discover_plugin_hooks(root, event)
    if not hooks:
        return EXIT_ALLOW

    if raw_stdin.strip():
        bus_stdin = raw_stdin
    elif override_val is not None:
        bus_stdin = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "cwd": str(root),
                "tool_input": {payload_field: override_val},
                payload_field: override_val,
            },
            ensure_ascii=False,
        )
    else:
        bus_stdin = ""

    extra_args: list[str] = []
    if override_val is not None:
        extra_args = [f"{override_flag}={override_val}"] if override_val.startswith("-") else [override_flag, override_val]

    for pid, script_path, err in hooks:
        if err is not None or script_path is None:
            return _emit_block(f"插件 {pid} {event} 钩子异常（fail-closed）: {err or '未知错误'}")
        try:
            res = _run_hook_script(script_path, event, root, fmt, bus_stdin, extra_args)
        except (OSError, subprocess.SubprocessError) as exc:
            return _emit_block(f"插件 {pid} {event} 钩子执行失败（fail-closed）: {exc}")
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            if detail.startswith("[BLOCK]"):
                return _emit_block(detail)
            return _emit_block(f"[{pid}] {detail}")
    return EXIT_ALLOW


def _dispatch_advisory(event: str, args: argparse.Namespace) -> int:
    if os.environ.get(HOOK_BUS_ENV) == "1":
        return EXIT_ALLOW

    raw_stdin = _read_stdin_text(wait_ms=50)
    payload, _ = _parse_stdin_json(raw_stdin)
    if event == "stop" and isinstance(payload, dict) and payload.get("stop_hook_active") is True:
        return EXIT_ALLOW

    root = _resolve_root(args.root, payload)
    fmt = _resolve_format(args.format, payload)
    hooks = _discover_plugin_hooks(root, event)
    if not hooks:
        return EXIT_ALLOW

    default_event_name = "SessionStart" if event == "session-start" else "Stop"
    bus_stdin = (
        raw_stdin
        if raw_stdin.strip()
        else json.dumps({"hook_event_name": default_event_name, "cwd": str(root)}, ensure_ascii=False)
    )

    chunks: list[str] = []
    for pid, script_path, err in hooks:
        if err is not None or script_path is None:
            if event == "session-start":
                chunks.append(f"[WARN] 插件 {pid} {event} 钩子不可用: {err or '未知错误'}")
            continue
        try:
            res = _run_hook_script(script_path, event, root, fmt, bus_stdin, [])
        except (OSError, subprocess.SubprocessError) as exc:
            if event == "session-start":
                chunks.append(f"[WARN] 插件 {pid} {event} 钩子执行异常: {exc}")
            continue
        text = _extract_hook_text(res.stdout)
        if text:
            chunks.append(text)

    if not chunks:
        return EXIT_ALLOW

    combined = ("\n\n" if event == "session-start" else "\n").join(chunks)
    if event == "session-start":
        if fmt == "claude":
            print(
                json.dumps(
                    {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": combined}},
                    ensure_ascii=False,
                )
            )
        elif fmt == "cursor":
            print(json.dumps({"additional_context": combined}, ensure_ascii=False))
        else:
            print(combined)
    else:
        if fmt == "claude":
            print(json.dumps({"systemMessage": combined}, ensure_ascii=False))
        elif fmt == "cursor":
            print(json.dumps({"user_message": combined}, ensure_ascii=False))
        else:
            print(combined)
    return EXIT_ALLOW


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=None, help="项目根目录（默认按 ai_src/ 或当前工作目录推断）")
    sub = ap.add_subparsers(dest="event", required=True)
    fmt_choices = ("auto", "claude", "cursor", "text")

    for ev in HOOK_EVENTS:
        p = sub.add_parser(ev, help=f"分发 {ev} 事件至全部已安装插件钩子")
        p.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
        p.add_argument("--format", choices=fmt_choices, default="auto", help="输出协议格式（默认 auto）")
        if ev == "pre-edit":
            p.add_argument("--path", default=None, help="目标文件路径（省略时从 stdin hook JSON 解析）")
        elif ev == "pre-bash":
            p.add_argument("--cmd", default=None, help="待执行命令文本（省略时从 stdin hook JSON 解析）")
    return ap


def main() -> int:
    _configure_stdio()
    args = build_parser().parse_args()
    if args.event == "pre-edit":
        return _dispatch_blocking("pre-edit", args, args.path, "--path", "file_path")
    if args.event == "pre-bash":
        return _dispatch_blocking("pre-bash", args, args.cmd, "--cmd", "command")
    return _dispatch_advisory(args.event, args)


if __name__ == "__main__":
    raise SystemExit(main())
