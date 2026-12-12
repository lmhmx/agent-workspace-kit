#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""remote-docker 插件 pre-bash 护栏（接入底座 ai_src/hook_bus.py，亦可独立调用，纯标准库零依赖）。

仅当项目 `.docker/.env` 显式配置 `DOCKER_TARGET=remote-ssh` 时激活：
- 阻断全局 `docker context use`（防止污染本机其他项目的 Docker 上下文）；
- 阻断本地直接执行 `docker compose ... (up|down|exec|run|build|start|stop|restart|rm|pull|create)`（要求经 SSH 或 `remote_docker.py` 原位执行）。
当 `DOCKER_TARGET=local` 或未配置时直接退出 0 放行。
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _load_hook_utils() -> ModuleType:
    existing = sys.modules.get("hook_utils")
    if existing is not None:
        return existing
    sp = Path(__file__).resolve()
    candidates: list[Path] = []
    if len(sp.parents) >= 4:
        candidates.append(sp.parents[3] / "ai_src" / "hook_utils.py")
        candidates.append(sp.parents[3] / "template" / "ai_src" / "hook_utils.py")
    candidates.append(Path.cwd() / "ai_src" / "hook_utils.py")
    for cand in candidates:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("hook_utils", cand)
            if spec is not None and spec.loader is not None:
                mod = importlib.util.module_from_spec(spec)
                sys.modules["hook_utils"] = mod
                spec.loader.exec_module(mod)
                return mod
    import hook_utils as mod  # type: ignore[import-not-found]
    return mod


_hu = _load_hook_utils()
EXIT_ALLOW: int = _hu.EXIT_ALLOW
cmd_basename = _hu.cmd_basename
configure_stdio = _hu.configure_stdio
emit_block = _hu.emit_block
extract_bash_command = _hu.extract_bash_command
extract_shell_wrapper_command = _hu.extract_shell_wrapper_command
parse_stdin_json = _hu.parse_stdin_json
read_stdin_text = _hu.read_stdin_text
resolve_project_root = _hu.resolve_project_root
split_shell_segments = _hu.split_shell_segments
strip_leading_wrappers = _hu.strip_leading_wrappers
tokenize_segment = _hu.tokenize_segment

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
    "--parallel",
})
BLOCKED_COMPOSE_SUBCMDS = frozenset({"up", "down", "exec", "run", "build", "start", "stop", "restart", "rm", "pull", "create"})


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


def _check_docker_segment(tokens: list[str]) -> str | None:
    if not tokens:
        return None
    base = cmd_basename(tokens[0])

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
    if depth > 5 or not cmd.strip():
        return None
    for seg in split_shell_segments(cmd):
        tokens = strip_leading_wrappers(tokenize_segment(seg))
        if not tokens:
            continue
        base = cmd_basename(tokens[0])
        # ssh 远程命令片段放行（仅在远程服务器执行）
        if base == "ssh":
            continue
        docker_err = _check_docker_segment(tokens)
        if docker_err is not None:
            return docker_err
        wrapped = extract_shell_wrapper_command(tokens)
        if wrapped is not None:
            sub_err = _check_command(wrapped, depth=depth + 1)
            if sub_err is not None:
                return sub_err
    return None


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("event", nargs="?", default="pre-bash", help="钩子事件名（默认 pre-bash，兼容 ai_src/hook_bus.py 调度）")
    ap.add_argument("--root", type=Path, default=None, help="项目根目录（默认按 ai_plugins/<id>/scripts/ 或 cwd 推断）")
    ap.add_argument("--format", choices=("auto", "claude", "cursor", "text"), default="auto", help="钩子格式（默认 auto）")
    ap.add_argument("--cmd", default=None, help="待检查的 Shell 命令（省略时从 stdin hook JSON 解析）")
    return ap


def main() -> int:
    configure_stdio()
    ap = build_parser()
    args = ap.parse_args()

    raw_stdin = "" if args.cmd is not None else read_stdin_text(wait_ms=150)
    payload, json_err = parse_stdin_json(raw_stdin)
    if json_err is not None:
        if args.cmd is None:
            return emit_block(f"[remote-docker] pre-bash 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] [remote-docker] 忽略非法 stdin JSON（已使用 --cmd）: {json_err}", file=sys.stderr)

    root = resolve_project_root(args.root, payload, Path(__file__))
    if _read_docker_target(root) != "remote-ssh":
        return EXIT_ALLOW

    cmd_str = args.cmd if args.cmd is not None else extract_bash_command(payload)
    if not cmd_str or not cmd_str.strip():
        return EXIT_ALLOW

    err = _check_command(cmd_str)
    if err is not None:
        return emit_block(err)
    return EXIT_ALLOW


if __name__ == "__main__":
    raise SystemExit(main())
