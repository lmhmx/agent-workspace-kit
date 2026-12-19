#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用插件运行时钩子事件总线（供 Claude Code / Cursor 调用，纯标准库零依赖）。

将 session-start / pre-edit / pre-bash / stop 事件按插件 id 字典序分发至
内置与 `.awkit/plugins/` 活跃插件中声明的 `contributions.hooks.<event>` 脚本，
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

PKG_DIR = Path(__file__).resolve().parent
PKG_PARENT = PKG_DIR.parent

from . import common  # noqa: E402
from .hook_utils import (  # noqa: E402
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
from .plugin_runtime import (  # noqa: E402
    HOOK_EVENTS,
    discover_active_plugins,
    resolve_plugin_file,
    resolve_within_dir,
)


def _discover_plugin_hooks(root: Path, event: str) -> list[tuple[str, str, Path | None, str | None, str]]:
    """按插件 id 排序返回 (plugin_id, dir_name, script_path, error, source)。"""
    kit_ver: str | None = None
    ap = root / "AGENTS.md"
    if ap.is_file():
        try:
            from .plugin_runtime import parse_kit_version_from_agents

            kit_ver = parse_kit_version_from_agents(ap.read_text(encoding="utf-8-sig"))
        except OSError:
            pass
    if not kit_ver:
        try:
            kit_ver = common.parse_kit_version()
        except Exception:
            kit_ver = None
    active, plugin_errors = discover_active_plugins(root, common.PLUGINS_DIR, kit_version=kit_ver)
    entries: list[tuple[str, str, Path | None, str | None, str]] = []

    for err_name, errs in sorted(plugin_errors.items()):
        if err_name.startswith("_"):
            continue
        entries.append((err_name, err_name, None, "; ".join(errs), "local"))

    for pid, (pdir, pdata, source) in sorted(active.items()):
        contribs = pdata.get("contributions")
        if not isinstance(contribs, dict):
            continue
        hooks = contribs.get("hooks")
        if not isinstance(hooks, dict) or event not in hooks:
            continue
        rel_script = hooks.get(event)
        if not isinstance(rel_script, str) or not rel_script.strip():
            entries.append((pid, pid, None, f"contributions.hooks.{event} 必须为非空相对路径", source))
            continue
        target = resolve_plugin_file(root, pid, pdir, rel_script)
        if target is None or not target.is_file():
            entries.append((pid, pid, None, f"钩子脚本不存在: {rel_script}", source))
        else:
            entries.append((pid, pid, target, None, source))

    entries.sort(key=lambda item: (item[0], item[1]))
    return entries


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
    env["AWKIT_PROJECT_ROOT"] = str(root)
    # 注入 awkit 所在路径到 PYTHONPATH，便于插件钩子复用 awkit.hook_utils
    old_pp = env.get("PYTHONPATH", "")
    pp_entries = [p for p in old_pp.split(os.pathsep) if p]
    for inject in (str(PKG_DIR), str(PKG_PARENT)):
        if inject not in pp_entries:
            pp_entries.insert(0, inject)
    env["PYTHONPATH"] = os.pathsep.join(pp_entries)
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

    for pid, dir_name, script_path, err, source in hooks:
        if err is not None or script_path is None:
            # 解除自锁：当本地自定义插件的 plugin.json 写坏时，允许编辑该 plugin.json 本身以修复语法
            if (
                event == "pre-edit"
                and source == "local"
                and target_rel
                and path_eq(target_rel, f".awkit/plugins/{dir_name}/plugin.json")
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
    for pid, _dir_name, script_path, err, _source in hooks:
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


HOOK_BEGIN = "# >>> KIT:PRE-COMMIT BEGIN >>>"
HOOK_END = "# <<< KIT:PRE-COMMIT END <<<"
CLIENT_HOOK_TEMPLATES: dict[str, tuple[str, str]] = {
    "claude": ("claude-settings.json", ".claude/settings.json"),
    "cursor": ("cursor-hooks.json", ".cursor/hooks.json"),
}


def _build_hook_snippet() -> str:
    cur_py = Path(sys.executable).resolve().as_posix().replace('"', '')
    py_cands = f'"{cur_py}" python3 python py' if cur_py else "python3 python py"
    return f"""{HOOK_BEGIN}
if command -v awkit >/dev/null 2>&1; then
  awkit lint --only governance --dest . || exit 1
else
  PY_BIN=""
  for _kit_cand in {py_cands}; do
    if ( [ -x "$_kit_cand" ] || command -v "$_kit_cand" >/dev/null 2>&1 ) && "$_kit_cand" -c "import awkit" >/dev/null 2>&1; then
      PY_BIN="$_kit_cand"
      break
    fi
  done
  if [ -z "$PY_BIN" ]; then
    echo "[FAIL] pre-commit 门禁未找到 awkit CLI 或可用 Python 环境" >&2
    exit 1
  fi
  "$PY_BIN" -m awkit lint --only governance --dest . || exit 1
fi
{HOOK_END}"""


def _resolve_hooks_dir(root: Path) -> Path | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    p = Path(res.stdout.strip())
    return p if p.is_absolute() else (root / p).resolve()


def _is_posix_shell_shebang(first_line: str) -> bool:
    import re as _re

    posix_shells = {"sh", "bash", "dash", "zsh", "ash", "ksh"}
    body = first_line[2:].strip()
    if not body:
        return False
    parts = body.split()
    interp = Path(parts[0]).name.lower()
    if interp in posix_shells:
        return True
    if interp == "env":
        idx = 1
        while idx < len(parts):
            tok = parts[idx]
            if tok == "--":
                idx += 1
                break
            if tok.startswith("-"):
                idx += 1
                continue
            if "=" in tok and not tok.startswith("="):
                idx += 1
                continue
            break
        if idx < len(parts):
            return Path(parts[idx]).name.lower() in posix_shells
    return False


def install_git_pre_commit_hook(root: Path) -> int:
    import re as _re

    hooks_dir = _resolve_hooks_dir(root)
    if hooks_dir is None:
        print("[FAIL] 当前目录不是 Git 仓库，无法安装 pre-commit 钩子", file=sys.stderr)
        return 1
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    snippet = _build_hook_snippet()
    if hook_path.is_file():
        old = hook_path.read_text(encoding="utf-8-sig")
        if HOOK_BEGIN in old and HOOK_END in old:
            new_txt = _re.sub(
                rf"{_re.escape(HOOK_BEGIN)}.*?{_re.escape(HOOK_END)}",
                lambda _m: snippet,
                old,
                flags=_re.DOTALL,
            )
        else:
            lines = old.splitlines(keepends=True)
            insert_idx = 0
            if lines and lines[0].startswith("#!"):
                if not _is_posix_shell_shebang(lines[0]):
                    print(
                        f"[FAIL] 既有 pre-commit 钩子不是 POSIX Shell 脚本（shebang={lines[0].strip()!r}），"
                        "已拒绝注入以免破坏原钩子；请手动在其内调用 `awkit lint --only governance`。",
                        file=sys.stderr,
                    )
                    return 1
                insert_idx = 1
                if len(lines) > 1 and _re.match(r"^\s*set\s+-[A-Za-z]+", lines[1]):
                    insert_idx = 2
            head = "".join(lines[:insert_idx])
            tail = "".join(lines[insert_idx:])
            if head and not head.endswith("\n"):
                head += "\n"
            new_txt = head + snippet + "\n" + ("\n" + tail if tail and not tail.startswith("\n") else tail)
    else:
        new_txt = "#!/bin/sh\nset -e\n\n" + snippet + "\n"
    try:
        hook_path.write_text(new_txt, encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"[FAIL] 无法写入 pre-commit 钩子 ({hook_path})，请在宿主机终端执行: {exc}", file=sys.stderr)
        return 1
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass
    print(f"[OK] 已安装 pre-commit 治理门禁钩子: {hook_path}")
    return 0


def uninstall_git_pre_commit_hook(root: Path) -> int:
    import re as _re

    hooks_dir = _resolve_hooks_dir(root)
    if hooks_dir is None:
        print("[FAIL] 当前目录不是 Git 仓库", file=sys.stderr)
        return 1
    hook_path = hooks_dir / "pre-commit"
    if not hook_path.is_file():
        print("[INFO] 未找到 pre-commit 钩子，无需卸载。")
        return 0
    old = hook_path.read_text(encoding="utf-8-sig")
    if HOOK_BEGIN not in old:
        print("[INFO] pre-commit 钩子不包含模板门禁区块，未做改动。")
        return 0
    cleaned = _re.sub(
        rf"\n?{_re.escape(HOOK_BEGIN)}.*?{_re.escape(HOOK_END)}\n?",
        "\n",
        old,
        flags=_re.DOTALL,
    )
    meaningful = [l for l in cleaned.splitlines() if l.strip() and not l.strip().startswith("#!") and l.strip() != "set -e"]
    try:
        if not meaningful:
            hook_path.unlink()
            print(f"[OK] 已移除 pre-commit 钩子: {hook_path}")
        else:
            hook_path.write_text(cleaned.rstrip() + "\n", encoding="utf-8", newline="\n")
            print(f"[OK] 已从 pre-commit 钩子移除模板门禁区块（保留原有自定义脚本）: {hook_path}")
    except OSError as exc:
        print(f"[FAIL] 无法修改 pre-commit 钩子 ({hook_path})，请在宿主机终端执行: {exc}", file=sys.stderr)
        return 1
    return 0


def _rewrite_hook_commands(node: Any, prefix_cmd: str) -> Any:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "command" and isinstance(v, str) and v.startswith("awkit hook "):
                out[k] = f"{prefix_cmd} {v[len('awkit '):]}"
            else:
                out[k] = _rewrite_hook_commands(v, prefix_cmd)
        return out
    if isinstance(node, list):
        return [_rewrite_hook_commands(item, prefix_cmd) for item in node]
    return node


def install_client_hooks(root: Path, client: str, *, force: bool = False, portable: bool = False) -> int:
    import shutil as _shutil

    seed_dir = common.PLUGINS_DIR / "agent-hooks" / "seed"
    targets = list(CLIENT_HOOK_TEMPLATES.keys()) if client == "all" else [client]
    in_isolated_env = (
        sys.prefix != getattr(sys, "base_prefix", sys.prefix)
        or bool(os.environ.get("CONDA_PREFIX"))
        or (_shutil.which("awkit") is None)
    )
    use_explicit_py = (not portable) and in_isolated_env and bool(sys.executable)
    py_prefix = f'"{Path(sys.executable).resolve().as_posix()}" -m awkit' if use_explicit_py else ""

    for client_name in targets:
        src_name, dst_rel = CLIENT_HOOK_TEMPLATES[client_name]
        src_fp = seed_dir / src_name
        if not src_fp.is_file():
            print(f"[FAIL] 缺少内置客户端接线模板: {src_fp}", file=sys.stderr)
            return 1
        dst_fp = root / Path(*dst_rel.split("/"))
        if dst_fp.exists() and not force:
            print(f"[SKIP] {dst_rel} 已存在，保留既有配置（如需覆盖请追加 --force）。")
            continue
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        raw_content = src_fp.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        if use_explicit_py:
            parsed = json.loads(raw_content)
            content = json.dumps(_rewrite_hook_commands(parsed, py_prefix), ensure_ascii=False, indent=2) + "\n"
        else:
            content = raw_content
        dst_fp.write_text(content, encoding="utf-8", newline="\n")
        mode_hint = "（已绑定当前 Python 环境解释器，避免 GUI 客户端缺 PATH 锁死；入库共享可加 --portable）" if use_explicit_py else ""
        print(f"[OK] 已生成 {client_name} 客户端钩子接线配置: {dst_rel}{mode_hint}")
    return 0


def uninstall_client_hooks(root: Path, client: str, *, force: bool = False) -> int:
    targets = list(CLIENT_HOOK_TEMPLATES.keys()) if client == "all" else [client]
    for client_name in targets:
        _, dst_rel = CLIENT_HOOK_TEMPLATES[client_name]
        dst_fp = root / Path(*dst_rel.split("/"))
        if not dst_fp.is_file():
            print(f"[INFO] 未找到 {dst_rel}，无需卸载。")
            continue
        txt = dst_fp.read_text(encoding="utf-8-sig", errors="replace")
        if "awkit hook" not in txt and not force:
            print(f"[SKIP] {dst_rel} 不包含 awkit hook 接线配置，已保留（如需强制删除请追加 --force）。")
            continue
        dst_fp.unlink()
        parent = dst_fp.parent
        try:
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
        print(f"[OK] 已移除 {client_name} 客户端钩子接线配置: {dst_rel}")
    return 0


def _handle_install(args: argparse.Namespace) -> int:
    root = common.resolve_default_dest(getattr(args, "root", None))
    target = args.target
    if target == "git":
        return install_git_pre_commit_hook(root)
    if target in ("claude", "cursor"):
        return install_client_hooks(root, target, force=args.force, portable=args.portable)
    # target == "all"
    rc = install_client_hooks(root, "all", force=args.force, portable=args.portable)
    if rc != 0:
        return rc
    if (root / ".git").exists():
        return install_git_pre_commit_hook(root)
    print("[SKIP] 当前目录不是 Git 仓库，跳过 Git pre-commit 钩子安装。")
    return 0


def _handle_uninstall(args: argparse.Namespace) -> int:
    root = common.resolve_default_dest(getattr(args, "root", None))
    target = args.target
    if target == "git":
        return uninstall_git_pre_commit_hook(root)
    if target in ("claude", "cursor"):
        return uninstall_client_hooks(root, target, force=args.force)
    rc = uninstall_client_hooks(root, "all", force=args.force)
    if rc != 0:
        return rc
    if (root / ".git").exists():
        return uninstall_git_pre_commit_hook(root)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", "--root", dest="root", type=Path, default=None, help="项目根目录（默认按 .awkit/ 或当前工作目录推断）")
    sub = ap.add_subparsers(dest="event", required=True)
    fmt_choices = ("auto", "claude", "cursor", "text")

    for ev in HOOK_EVENTS:
        p = sub.add_parser(ev, help=f"分发 {ev} 事件至全部已安装插件钩子")
        p.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
        p.add_argument("--format", choices=fmt_choices, default="auto", help="输出协议格式（默认 auto）")
        if ev == "pre-edit":
            p.add_argument("--path", default=None, help="目标文件路径（省略时从 stdin hook JSON 解析）")
        elif ev == "pre-bash":
            p.add_argument("--cmd", default=None, help="待执行命令文本（省略时从 stdin hook JSON 解析）")

    p_inst = sub.add_parser("install", help="安装 Git pre-commit 门禁或 AI 客户端（claude / cursor / all）钩子接线")
    p_inst.add_argument("target", nargs="?", choices=("git", "claude", "cursor", "all"), default="git", help="安装目标（默认 git）")
    p_inst.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_inst.add_argument("--force", action="store_true", help="客户端配置文件已存在时强制覆盖")
    p_inst.add_argument("--portable", action="store_true", help="客户端配置始终写入通用裸 `awkit hook` 命令（不绑定当前虚拟环境解释器路径）")

    p_uninst = sub.add_parser("uninstall", help="卸载 Git pre-commit 门禁或 AI 客户端（claude / cursor / all）钩子接线")
    p_uninst.add_argument("target", nargs="?", choices=("git", "claude", "cursor", "all"), default="git", help="卸载目标（默认 git）")
    p_uninst.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_uninst.add_argument("--force", action="store_true", help="强制删除非模板生成的客户端钩子文件")
    return ap


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        configure_stdio()
    args = build_parser().parse_args(argv)
    if args.event == "install":
        return _handle_install(args)
    if args.event == "uninstall":
        return _handle_uninstall(args)
    if args.event == "pre-edit":
        return _dispatch_blocking("pre-edit", args, args.path, "--path", "file_path")
    if args.event == "pre-bash":
        return _dispatch_blocking("pre-bash", args, args.cmd, "--cmd", "command")
    return _dispatch_advisory(args.event, args)


if __name__ == "__main__":
    raise SystemExit(main())
