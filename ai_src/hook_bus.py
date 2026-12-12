#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用插件运行时钩子事件总线（供 Claude Code / Cursor 调用，纯标准库零依赖）。

将 session-start / pre-edit / pre-bash / stop 事件按插件 id 字典序分发至
`ai_plugins/*/plugin.json` 中声明的 `contributions.hooks.<event>` 脚本，
并在 stdin JSON 中注入统一归一化 `_awkit` 字段（同时完整保留原始协议字段）。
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

from hook_utils import (  # noqa: E402
    EXIT_ALLOW,
    HOOK_BUS_ENV,
    configure_stdio,
    emit_block,
    extract_bash_command,
    extract_edit_inputs,
    normalize_repo_rel,
    parse_stdin_json,
    path_eq,
    read_stdin_text,
    resolve_format,
    resolve_project_root,
)
from lint_checks._plugin_runtime import HOOK_EVENTS, resolve_within_dir  # noqa: E402


def _discover_plugin_hooks(root: Path, event: str) -> list[tuple[str, str, Path | None, str | None]]:
    """扫描 ai_plugins/*/plugin.json，按插件 id 排序返回 (plugin_id, dir_name, script_path, error)。"""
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
    return entries


def _is_builtin_plugin_in_manifest(root: Path, dir_name: str) -> bool:
    """判断 ai_plugins/<dir_name> 在清单中是否为受保护的内置插件（防止借破坏内置护栏 plugin.json 绕过门禁）。"""
    manifest_path = root / "ai_docs" / ".kit-manifest.json"
    if not manifest_path.is_file():
        return True
    try:
        m_obj = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return True
    p_meta = (m_obj.get("plugins") or {}).get(dir_name) if isinstance(m_obj, dict) else None
    return isinstance(p_meta, dict) and p_meta.get("source") == "builtin"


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


def _build_normalized_stdin(
    *,
    event: str,
    root: Path,
    fmt: str,
    payload: dict[str, Any] | None,
    target_path: str | None = None,
    target_rel: str | None = None,
    target_cmd: str | None = None,
    default_event_name: str = "PreToolUse",
    payload_field: str | None = None,
    override_val: str | None = None,
) -> str:
    base: dict[str, Any]
    if isinstance(payload, dict):
        base = dict(payload)
    elif override_val is not None and payload_field:
        base = {
            "hook_event_name": default_event_name,
            "cwd": str(root),
            "tool_input": {payload_field: override_val},
            payload_field: override_val,
        }
    else:
        base = {"hook_event_name": default_event_name, "cwd": str(root)}

    aw_meta: dict[str, Any] = {
        "version": 1,
        "event": event,
        "root": str(root),
        "format": fmt,
    }
    if event == "pre-edit":
        aw_meta["path"] = target_path or ""
        aw_meta["rel_path"] = target_rel or ""
    elif event == "pre-bash":
        aw_meta["command"] = target_cmd or ""
    base["_awkit"] = aw_meta
    return json.dumps(base, ensure_ascii=False)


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
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 注入 ai_src 到 PYTHONPATH，便于插件钩子按需复用底座 hook_utils
    ai_src_str = str(AI_SRC_DIR)
    old_pp = env.get("PYTHONPATH", "")
    pp_entries = [p for p in old_pp.split(os.pathsep) if p]
    if ai_src_str not in pp_entries:
        env["PYTHONPATH"] = os.pathsep.join([ai_src_str, *pp_entries]) if pp_entries else ai_src_str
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

    raw_stdin = "" if override_val is not None else read_stdin_text(wait_ms=150)
    payload, json_err = parse_stdin_json(raw_stdin)
    if json_err is not None:
        if override_val is None:
            return emit_block(f"{event} 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] {event} 忽略非法 stdin JSON（已使用 {override_flag}）: {json_err}", file=sys.stderr)

    root = resolve_project_root(args.root, payload, Path(__file__))
    fmt = resolve_format(args.format, payload)
    hooks = _discover_plugin_hooks(root, event)
    if not hooks:
        return EXIT_ALLOW

    target_path: str | None = None
    target_rel: str | None = None
    target_cmd: str | None = None
    if event == "pre-edit":
        stdin_path, _, _ = extract_edit_inputs(payload)
        target_path = override_val if override_val is not None else stdin_path
        if target_path:
            rel, in_repo = normalize_repo_rel(root, target_path)
            if in_repo and rel:
                target_rel = rel
    elif event == "pre-bash":
        target_cmd = override_val if override_val is not None else extract_bash_command(payload)

    bus_stdin = _build_normalized_stdin(
        event=event,
        root=root,
        fmt=fmt,
        payload=payload,
        target_path=target_path,
        target_rel=target_rel,
        target_cmd=target_cmd,
        default_event_name="PreToolUse",
        payload_field=payload_field,
        override_val=override_val,
    )

    extra_args: list[str] = []
    if override_val is not None:
        extra_args = [f"{override_flag}={override_val}"] if override_val.startswith("-") else [override_flag, override_val]

    for pid, dir_name, script_path, err in hooks:
        if err is not None or script_path is None:
            # 解除自锁：当本地第三方插件的 plugin.json 写坏时，允许编辑该 plugin.json 本身以修复语法（受保护内置插件除外）
            if (
                event == "pre-edit"
                and target_rel
                and path_eq(target_rel, f"ai_plugins/{dir_name}/plugin.json")
                and not _is_builtin_plugin_in_manifest(root, dir_name)
            ):
                continue
            return emit_block(f"插件 {pid} {event} 钩子异常（fail-closed）: {err or '未知错误'}")
        try:
            res = _run_hook_script(script_path, event, root, fmt, bus_stdin, extra_args)
        except (OSError, subprocess.SubprocessError) as exc:
            return emit_block(f"插件 {pid} {event} 钩子执行失败（fail-closed）: {exc}")
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            if detail.startswith("[BLOCK]"):
                return emit_block(detail)
            return emit_block(f"[{pid}] {detail}")
    return EXIT_ALLOW


def _dispatch_advisory(event: str, args: argparse.Namespace) -> int:
    if os.environ.get(HOOK_BUS_ENV) == "1":
        return EXIT_ALLOW

    raw_stdin = read_stdin_text(wait_ms=50)
    payload, _ = parse_stdin_json(raw_stdin)
    if event == "stop" and isinstance(payload, dict) and payload.get("stop_hook_active") is True:
        return EXIT_ALLOW

    root = resolve_project_root(args.root, payload, Path(__file__))
    fmt = resolve_format(args.format, payload)
    hooks = _discover_plugin_hooks(root, event)
    if not hooks:
        return EXIT_ALLOW

    default_event_name = "SessionStart" if event == "session-start" else "Stop"
    bus_stdin = _build_normalized_stdin(
        event=event,
        root=root,
        fmt=fmt,
        payload=payload,
        default_event_name=default_event_name,
    )

    chunks: list[str] = []
    for pid, _dir_name, script_path, err in hooks:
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
    configure_stdio()
    args = build_parser().parse_args()
    if args.event == "pre-edit":
        return _dispatch_blocking("pre-edit", args, args.path, "--path", "file_path")
    if args.event == "pre-bash":
        return _dispatch_blocking("pre-bash", args, args.cmd, "--cmd", "command")
    return _dispatch_advisory(args.event, args)


if __name__ == "__main__":
    raise SystemExit(main())
