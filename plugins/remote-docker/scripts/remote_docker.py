#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""远程 Linux 服务器 Docker 原位执行工具（纯标准库零依赖，不做任何整仓本地/远程同步）。

配置读取自本机 `.docker/.env`（文件顶部附有完整变量与格式说明；缺失时可运行 `awkit plugin sync` 生成）：
    DOCKER_TARGET=remote-ssh
    REMOTE_SSH_HOST=my-gpu-server
    REMOTE_PROJECT_DIR=/data/projects/my_proj
    REMOTE_COMPOSE_FILE=.docker/compose.yml
    REMOTE_SSH_OPTS=-o ConnectTimeout=10

用法示例：
    awkit run remote-docker remote_docker -- status --dry-run
    awkit run remote-docker remote_docker -- compose -- up -d
    awkit run remote-docker remote_docker -- exec -- python src/eval.py
    awkit run remote-docker remote_docker -- run-bg --name train1 -- python src/train.py
    awkit run remote-docker remote_docker -- ps
    awkit run remote-docker remote_docker -- kill --name train1
    awkit run remote-docker remote_docker -- logs --job train1 --tail 80
    awkit run remote-docker remote_docker -- fetch docs/fig1.png
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

JOB_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$")
SERVICE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
ALLOWED_SIGNALS = ("TERM", "INT", "KILL")
DISALLOWED_SSH_OPT_PATTERNS = (
    re.compile(r"(?i)(?:^|[^a-z])(?:sshpass|password|passwd)\s*="),
    re.compile(r"(?i)^(?:sshpass|--password|--passwd)$"),
    re.compile(r"(?i)(?:proxycommand|localcommand|permitlocalcommand|remotecommand)\s*="),
    re.compile(r"-----BEGIN\b"),
)


@dataclass(frozen=True)
class RemoteConfig:
    target: str
    host: str
    project_dir: str
    compose_file: str
    ssh_opts: tuple[str, ...]


try:
    from awkit.plugin_sdk import (
        configure_stdio as _configure_stdio,
        get_project_root as _sdk_get_root,
        read_docker_env,
    )
except ImportError:
    def _configure_stdio() -> None:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if callable(reconf):
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    def _sdk_get_root(explicit: Path | None = None, *, script_file: str | Path | None = None) -> Path:
        if explicit is not None:
            return explicit.resolve()
        env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
        if env_root and Path(env_root).is_dir():
            return Path(env_root).resolve()
        return Path.cwd().resolve()

    def read_docker_env(root: Path) -> dict[str, str]:
        env_path = root / ".docker" / ".env"
        data: dict[str, str] = {}
        if not env_path.is_file():
            return data
        for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            data[k] = v
        return data


def _default_root() -> Path:
    return _sdk_get_root(script_file=__file__)


def _resolve_root(cli_root: Path | None) -> Path:
    return _sdk_get_root(cli_root, script_file=__file__)


def _has_control_chars(val: str) -> bool:
    return any(ch in val for ch in ("\r", "\n", "\x00"))


def load_remote_config(root: Path) -> tuple[RemoteConfig | None, list[str], list[str]]:
    """读取并严格校验 `.docker/.env` 远程配置，返回 (config, errors, warnings)。"""
    env_data = read_docker_env(root)
    errors: list[str] = []
    warnings: list[str] = []

    target = env_data.get("DOCKER_TARGET", "local").strip().lower() or "local"
    host = env_data.get("REMOTE_SSH_HOST", "").strip()
    project_dir = env_data.get("REMOTE_PROJECT_DIR", "").strip()
    compose_file = env_data.get("REMOTE_COMPOSE_FILE", ".docker/compose.yml").strip() or ".docker/compose.yml"
    raw_opts = env_data.get("REMOTE_SSH_OPTS", "").strip()

    if target != "remote-ssh":
        warnings.append(
            f"当前 .docker/.env 中 DOCKER_TARGET={target!r}（非 'remote-ssh'）；"
            "若确认要经 SSH 原位操作远程服务器，请在 .docker/.env 设 DOCKER_TARGET=remote-ssh。"
        )

    for key, val in (
        ("REMOTE_SSH_HOST", host),
        ("REMOTE_PROJECT_DIR", project_dir),
        ("REMOTE_COMPOSE_FILE", compose_file),
        ("REMOTE_SSH_OPTS", raw_opts),
    ):
        if _has_control_chars(val):
            errors.append(f"{key} 包含非法换行或空字节")

    if not host:
        errors.append("缺少 REMOTE_SSH_HOST（请人类在 .docker/.env 配置 ~/.ssh/config 主机别名，文件顶部附有格式说明）")
    else:
        if host.startswith("-"):
            errors.append(f"REMOTE_SSH_HOST 不得以 '-' 开头: {host!r}")
        if any(ch.isspace() for ch in host):
            errors.append(f"REMOTE_SSH_HOST 不得包含空白字符: {host!r}")
        if "@" in host and ":" in host.split("@", 1)[0]:
            errors.append("REMOTE_SSH_HOST 禁止内联密码（请使用 ~/.ssh/config 别名与密钥认证）")

    if not project_dir:
        errors.append("缺少 REMOTE_PROJECT_DIR（请人类在 .docker/.env 配置远程服务器项目目录绝对路径，文件顶部附有格式说明）")

    if compose_file.startswith("-"):
        errors.append(f"REMOTE_COMPOSE_FILE 不得以 '-' 开头: {compose_file!r}")

    ssh_opts: list[str] = []
    if raw_opts:
        try:
            ssh_opts = shlex.split(raw_opts, posix=True)
        except ValueError as exc:
            errors.append(f"REMOTE_SSH_OPTS 语法解析失败: {exc}")
        else:
            for idx, tok in enumerate(ssh_opts):
                if any(pat.search(tok) for pat in DISALLOWED_SSH_OPT_PATTERNS):
                    errors.append(f"REMOTE_SSH_OPTS 包含禁止的敏感或命令注入选项: {tok!r}")
                if tok == "-o" and idx + 1 < len(ssh_opts):
                    opt_val = ssh_opts[idx + 1]
                    if any(pat.search(opt_val) for pat in DISALLOWED_SSH_OPT_PATTERNS):
                        errors.append(f"REMOTE_SSH_OPTS 包含禁止的 -o 选项: {opt_val!r}")

    if errors:
        return None, errors, warnings
    return (
        RemoteConfig(
            target=target,
            host=host,
            project_dir=project_dir,
            compose_file=compose_file,
            ssh_opts=tuple(ssh_opts),
        ),
        errors,
        warnings,
    )


def _strip_leading_dashdash(items: list[str]) -> list[str]:
    if items and items[0] == "--":
        return items[1:]
    return list(items)


def _build_ssh_argv(cfg: RemoteConfig, remote_cmd: str) -> list[str]:
    return ["ssh", *cfg.ssh_opts, "--", cfg.host, remote_cmd]


def _translate_ssh_opts_for_scp(ssh_opts: tuple[str, ...]) -> list[str]:
    """将 ssh 参数中的 `-p <port>` 映射为 scp 的 `-P <port>`，其余选项保持原样。"""
    out: list[str] = []
    i = 0
    while i < len(ssh_opts):
        tok = ssh_opts[i]
        if tok == "-p" and i + 1 < len(ssh_opts):
            out.extend(["-P", ssh_opts[i + 1]])
            i += 2
            continue
        if tok.startswith("-p") and len(tok) > 2 and tok[2:].isdigit():
            out.append("-P" + tok[2:])
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def _format_cmd_display(argv: list[str]) -> str:
    return " ".join(shlex.quote(arg) for arg in argv)


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _execute_remote(
    cfg: RemoteConfig,
    remote_cmd: str,
    dry_run: bool,
    extra_hints: list[str] | None = None,
    *,
    subcmd: str = "",
    as_json: bool = False,
    warnings: list[str] | None = None,
) -> int:
    ssh_argv = _build_ssh_argv(cfg, remote_cmd)
    if dry_run:
        if as_json:
            _emit_json(
                {
                    "ok": True,
                    "dry_run": True,
                    "subcmd": subcmd,
                    "target": cfg.target,
                    "host": cfg.host,
                    "project_dir": cfg.project_dir,
                    "compose_file": cfg.compose_file,
                    "argv": ssh_argv,
                    "remote_cmd": remote_cmd,
                    "warnings": warnings or [],
                }
            )
            return 0
        print(
            f"[DRY-RUN] 配置: target={cfg.target} host={cfg.host} "
            f"dir={cfg.project_dir} compose={cfg.compose_file}"
        )
        print(f"[DRY-RUN] SSH 命令: {_format_cmd_display(ssh_argv)}")
        print(f"[DRY-RUN] 远程脚本: {remote_cmd}")
        for hint in extra_hints or []:
            print(hint)
        return 0

    if not shutil.which("ssh"):
        msg = "本机未找到 ssh 客户端，请先安装 OpenSSH 后再执行远程操作。"
        if as_json:
            _emit_json({"ok": False, "dry_run": False, "subcmd": subcmd, "error": msg, "warnings": warnings or []})
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1

    if as_json:
        res = subprocess.run(ssh_argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        payload: dict[str, Any] = {
            "ok": res.returncode == 0,
            "dry_run": False,
            "subcmd": subcmd,
            "returncode": int(res.returncode),
            "argv": ssh_argv,
            "stdout": res.stdout or "",
            "stderr": res.stderr or "",
            "warnings": warnings or [],
        }
        if res.returncode != 0:
            payload["error"] = (res.stderr or res.stdout or f"ssh exited with {res.returncode}").strip()
        _emit_json(payload)
        return int(res.returncode)

    res = subprocess.run(ssh_argv, check=False)
    if res.returncode == 0:
        for hint in extra_hints or []:
            print(hint)
    return int(res.returncode)


def _require_config(args: argparse.Namespace) -> tuple[RemoteConfig | None, list[str]]:
    root = _resolve_root(args.root)
    cfg, errors, warnings = load_remote_config(root)
    as_json = bool(getattr(args, "json", False))
    if not as_json:
        for w in warnings:
            print(f"[WARN] {w}", file=sys.stderr)
    if errors or cfg is None:
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "subcmd": getattr(args, "subcmd", ""),
                    "error": "; ".join(errors) or "远程配置无效",
                    "errors": errors,
                    "warnings": warnings,
                }
            )
        else:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
        return None, warnings
    return cfg, warnings


def _fail_msg(args: argparse.Namespace, msg: str, warnings: list[str] | None = None) -> int:
    if getattr(args, "json", False):
        _emit_json(
            {
                "ok": False,
                "subcmd": getattr(args, "subcmd", ""),
                "error": msg,
                "warnings": warnings or [],
            }
        )
    else:
        print(f"[FAIL] {msg}", file=sys.stderr)
    return 1


def _validate_service(service: str, args: argparse.Namespace | None = None, warnings: list[str] | None = None) -> str | None:
    svc = service.strip()
    if not SERVICE_NAME_RE.match(svc):
        msg = f"非法服务名 {service!r}（仅允许字母/数字/_/./-）"
        if args is not None and getattr(args, "json", False):
            _emit_json({"ok": False, "subcmd": getattr(args, "subcmd", ""), "error": msg, "warnings": warnings or []})
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return None
    return svc


def _validate_job_name(raw_name: str, args: argparse.Namespace | None = None, warnings: list[str] | None = None) -> str | None:
    job = raw_name.strip()
    if not JOB_NAME_RE.match(job):
        msg = f"非法任务名 {raw_name!r}（须匹配 ^[a-zA-Z0-9][a-zA-Z0-9_.-]{{0,47}}$）"
        if args is not None and getattr(args, "json", False):
            _emit_json({"ok": False, "subcmd": getattr(args, "subcmd", ""), "error": msg, "warnings": warnings or []})
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return None
    return job


def _validate_safe_remote_file_rel(raw: str) -> tuple[str | None, str | None]:
    s = raw.strip().replace("\\", "/")
    if not s or _has_control_chars(s):
        return None, "远程文件相对路径不能为空或包含控制字符"
    if s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        return None, f"fetch 仅允许远程项目目录内的相对文件路径（禁止绝对路径）: {raw!r}"
    if s.endswith("/"):
        return None, f"fetch 仅支持单文件单向拉取（禁止拉取目录）: {raw!r}"
    if any(ch in s for ch in ("*", "?", "[", "]")):
        return None, f"fetch 禁止通配符批量拉取（仅支持单个具体文件）: {raw!r}"
    raw_parts = [p for p in s.split("/") if p]
    if not raw_parts or any(p == ".." for p in raw_parts):
        return None, f"fetch 路径禁止 '..' 穿越: {raw!r}"
    parts = [p for p in raw_parts if p != "."]
    if not parts:
        return None, f"fetch 远程路径无效: {raw!r}"
    return "/".join(parts), None


def _cmd_status(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    missing_msg = shlex.quote(f"[FAIL] 远程项目目录不存在: {cfg.project_dir}")
    remote_cmd = (
        f"test -d {q_dir} || {{ echo {missing_msg} >&2; exit 1; }}; "
        f"cd {q_dir} && docker compose -f {q_compose} ps"
    )
    if not args.dry_run and not args.json:
        print(f"[INFO] 远程配置: host={cfg.host} dir={cfg.project_dir} compose={cfg.compose_file}")
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="status", as_json=args.json, warnings=warnings)


def _cmd_compose(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    compose_args = _strip_leading_dashdash(list(args.compose_args))
    if not compose_args:
        return _fail_msg(args, "compose 子命令缺少参数（示例: compose -- up -d 或 compose ps）", warnings)
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_args = " ".join(shlex.quote(a) for a in compose_args)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} {q_args}"
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="compose", as_json=args.json, warnings=warnings)


def _cmd_exec(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    service = _validate_service(args.service, args, warnings)
    if service is None:
        return 1
    cmd_args = _strip_leading_dashdash(list(args.cmd_args))
    if not cmd_args:
        return _fail_msg(args, "exec 子命令缺少容器内执行命令（示例: exec -- python src/eval.py）", warnings)
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    q_cmd = " ".join(shlex.quote(a) for a in cmd_args)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} {q_cmd}"
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="exec", as_json=args.json, warnings=warnings)


def _cmd_run_bg(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    job = _validate_job_name(args.name, args, warnings)
    if job is None:
        return 1
    service = _validate_service(args.service, args, warnings)
    if service is None:
        return 1
    cmd_args = _strip_leading_dashdash(list(args.cmd_args))
    if not cmd_args:
        return _fail_msg(args, "run-bg 子命令缺少容器内执行命令（示例: run-bg --name train1 -- python src/train.py）", warnings)

    job_dir = "/workspace/.awkit/tmp/remote-jobs"
    log_path = f"{job_dir}/{job}.log"
    pid_path = f"{job_dir}/{job}.pid"
    exit_path = f"{job_dir}/{job}.exit"
    inner_exec = " ".join(shlex.quote(a) for a in cmd_args)
    runner_sh = f"{inner_exec}; printf '%s\\n' \"$?\" > {shlex.quote(exit_path)}"
    q_runner = shlex.quote(runner_sh)
    q_log = shlex.quote(log_path)
    q_pid = shlex.quote(pid_path)
    q_exit = shlex.quote(exit_path)
    inner_sh = (
        f"mkdir -p {job_dir} && rm -f {q_exit} && "
        f"{{ if command -v setsid >/dev/null 2>&1; then "
        f"nohup setsid sh -c {q_runner} > {q_log} 2>&1 < /dev/null & "
        f"else "
        f"nohup sh -c {q_runner} > {q_log} 2>&1 < /dev/null & "
        f"fi; pid=$!; printf '%s\\n' \"$pid\" > {q_pid}; echo \"$pid\"; }}"
    )
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} sh -c {shlex.quote(inner_sh)}"
    hints = [
        f"[INFO] 后台任务文件（远程）: .awkit/tmp/remote-jobs/{job}.{{log,pid,exit}}",
        f"[INFO] 查看任务状态: awkit run remote-docker remote_docker -- ps",
        f"[INFO] 查看日志命令: awkit run remote-docker remote_docker -- logs --job {job}",
        f"[INFO] 终止任务命令: awkit run remote-docker remote_docker -- kill --name {job}",
    ]
    return _execute_remote(cfg, remote_cmd, args.dry_run, extra_hints=hints, subcmd="run-bg", as_json=args.json, warnings=warnings)


def _cmd_ps(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    service = _validate_service(args.service, args, warnings)
    if service is None:
        return 1
    inner_sh = (
        'dir=/workspace/.awkit/tmp/remote-jobs; '
        'if [ ! -d "$dir" ]; then echo "(无后台任务)"; exit 0; fi; '
        'found=0; '
        'for pf in "$dir"/*.pid; do '
        '  [ -f "$pf" ] || continue; found=1; '
        '  name=$(basename "$pf" .pid); '
        '  pid=$(cat "$pf" 2>/dev/null | tr -d "[:space:]"); '
        '  ef="$dir/$name.exit"; '
        '  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then '
        '    st="running"; '
        '  elif [ -f "$ef" ]; then '
        '    code=$(cat "$ef" 2>/dev/null | tr -d "[:space:]"); '
        '    st="exited($code)"; '
        '  else '
        '    st="stopped(no-exit-code)"; '
        '  fi; '
        '  printf "%s\\tpid=%s\\tstatus=%s\\tlog=.awkit/tmp/remote-jobs/%s.log\\n" "$name" "${pid:-?}" "$st" "$name"; '
        'done; '
        'if [ "$found" -eq 0 ]; then echo "(无后台任务)"; fi'
    )
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} sh -c {shlex.quote(inner_sh)}"
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="ps", as_json=args.json, warnings=warnings)


def _cmd_kill(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    job = _validate_job_name(args.name, args, warnings)
    if job is None:
        return 1
    service = _validate_service(args.service, args, warnings)
    if service is None:
        return 1
    sig = args.signal.strip().upper()
    if sig not in ALLOWED_SIGNALS:
        return _fail_msg(args, f"不支持的信号 {args.signal!r}（仅允许 {ALLOWED_SIGNALS}）", warnings)

    pid_path = f"/workspace/.awkit/tmp/remote-jobs/{job}.pid"
    inner_sh = (
        f'pf={shlex.quote(pid_path)}; '
        f'if [ ! -f "$pf" ]; then echo "[FAIL] 未找到后台任务 PID 文件: {job}" >&2; exit 1; fi; '
        'pid=$(cat "$pf" 2>/dev/null | tr -d "[:space:]"); '
        'if [ -z "$pid" ]; then echo "[FAIL] PID 文件为空" >&2; exit 1; fi; '
        'if ! kill -0 -- -"$pid" 2>/dev/null && ! kill -0 -"$pid" 2>/dev/null && ! kill -0 "$pid" 2>/dev/null; then '
        f'  echo "[INFO] 后台任务 {job} (pid=$pid) 已结束"; exit 0; '
        'fi; '
        f'{{ kill -s {sig} -- -"$pid" 2>/dev/null || kill -s {sig} -"$pid" 2>/dev/null || kill -s {sig} "$pid"; }} '
        f'&& echo "[OK] 已向后台任务 {job} (pid=$pid) 发送 SIG{sig}"'
    )
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} sh -c {shlex.quote(inner_sh)}"
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="kill", as_json=args.json, warnings=warnings)


def _cmd_logs(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    if args.tail <= 0:
        return _fail_msg(args, f"--tail 必须为正整数: {args.tail}", warnings)

    q_dir = shlex.quote(cfg.project_dir)
    if args.job:
        job = _validate_job_name(args.job, args, warnings)
        if job is None:
            return 1
        rel_log = f".awkit/tmp/remote-jobs/{job}.log"
        remote_cmd = f"cd {q_dir} && tail -n {args.tail} {shlex.quote(rel_log)}"
    else:
        service = _validate_service(args.service, args, warnings)
        if service is None:
            return 1
        q_compose = shlex.quote(cfg.compose_file)
        q_service = shlex.quote(service)
        remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} logs --tail {args.tail} {q_service}"
    return _execute_remote(cfg, remote_cmd, args.dry_run, subcmd="logs", as_json=args.json, warnings=warnings)


def _cmd_fetch(args: argparse.Namespace) -> int:
    cfg, warnings = _require_config(args)
    if cfg is None:
        return 1
    norm_rel, err = _validate_safe_remote_file_rel(args.remote_path)
    if err or not norm_rel:
        return _fail_msg(args, err or "非法远程路径", warnings)

    root = _resolve_root(args.root)
    awkit_tmp_root = (root / ".awkit" / "tmp").resolve()
    if args.out:
        out_clean = args.out.strip().replace("\\", "/")
        if not out_clean or out_clean.startswith("/") or re.match(r"^[A-Za-z]:", out_clean) or ".." in out_clean.split("/"):
            return _fail_msg(args, f"--out 必须为 .awkit/tmp/ 内的安全相对路径: {args.out!r}", warnings)
        out_rel = out_clean.removeprefix(".awkit/tmp/").lstrip("/")
        if not out_rel or out_rel.endswith("/"):
            return _fail_msg(args, f"--out 必须指向具体目标文件名: {args.out!r}", warnings)
        local_dst = (awkit_tmp_root / Path(*out_rel.split("/"))).resolve()
    else:
        local_dst = (awkit_tmp_root / "remote-fetch" / Path(*norm_rel.split("/"))).resolve()

    try:
        local_dst.relative_to(awkit_tmp_root)
    except ValueError:
        return _fail_msg(args, f"本地落盘目标越界出 .awkit/tmp/ 目录: {local_dst}", warnings)

    remote_full = f"{cfg.project_dir.rstrip('/')}/{norm_rel}"
    scp_opts = _translate_ssh_opts_for_scp(cfg.ssh_opts)
    scp_argv = ["scp", *scp_opts, "--", f"{cfg.host}:{remote_full}", str(local_dst)]
    if args.dry_run:
        if args.json:
            _emit_json(
                {
                    "ok": True,
                    "dry_run": True,
                    "subcmd": "fetch",
                    "target": cfg.target,
                    "host": cfg.host,
                    "remote": remote_full,
                    "local_dst": str(local_dst),
                    "argv": scp_argv,
                    "warnings": warnings,
                }
            )
            return 0
        print(
            f"[DRY-RUN] 配置: target={cfg.target} host={cfg.host} "
            f"remote={remote_full} -> local={local_dst}"
        )
        print(f"[DRY-RUN] SCP 命令: {_format_cmd_display(scp_argv)}")
        return 0

    if not shutil.which("scp"):
        return _fail_msg(args, "本机未找到 scp 客户端，请先安装 OpenSSH 后再拉取预览文件。", warnings)

    local_dst.parent.mkdir(parents=True, exist_ok=True)
    if args.json:
        res = subprocess.run(scp_argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        payload: dict[str, Any] = {
            "ok": res.returncode == 0,
            "dry_run": False,
            "subcmd": "fetch",
            "returncode": int(res.returncode),
            "remote": remote_full,
            "local_dst": str(local_dst),
            "argv": scp_argv,
            "stdout": res.stdout or "",
            "stderr": res.stderr or "",
            "warnings": warnings,
        }
        if res.returncode != 0:
            payload["error"] = (res.stderr or res.stdout or f"scp exited with {res.returncode}").strip()
        _emit_json(payload)
        return int(res.returncode)

    res = subprocess.run(scp_argv, check=False)
    if res.returncode == 0:
        print(f"[OK] 已单向拉取远程文件至本地临时目录: {local_dst}")
    return int(res.returncode)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--dest",
        "--root",
        dest="root",
        type=Path,
        default=None,
        help="项目根目录（默认按 .awkit/plugins/<id>/scripts/ 或当前工作目录推断）",
    )
    sub = ap.add_subparsers(dest="subcmd", required=True)

    p_status = sub.add_parser("status", help="检查远程项目目录存在性与 docker compose ps 状态")
    p_status.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_status.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_status.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_status.set_defaults(func=_cmd_status)

    p_compose = sub.add_parser("compose", help="在远程项目目录原位执行 docker compose -f <file> <args...>")
    p_compose.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_compose.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_compose.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_compose.add_argument("compose_args", nargs=argparse.REMAINDER, help="传给远程 docker compose 的参数（建议用 -- 分隔）")
    p_compose.set_defaults(func=_cmd_compose)

    p_exec = sub.add_parser("exec", help="在远程容器内同步执行命令（docker compose exec -T）")
    p_exec.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_exec.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_exec.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_exec.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_exec.add_argument("cmd_args", nargs=argparse.REMAINDER, help="容器内执行命令及参数（建议用 -- 分隔）")
    p_exec.set_defaults(func=_cmd_exec)

    p_bg = sub.add_parser("run-bg", help="在远程容器内启动断线不中断的后台任务（落盘 .awkit/tmp/remote-jobs/<job>.{log,pid,exit}）")
    p_bg.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_bg.add_argument("--name", required=True, help="任务名（匹配 ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$）")
    p_bg.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_bg.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_bg.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_bg.add_argument("cmd_args", nargs=argparse.REMAINDER, help="容器内后台执行命令及参数（建议用 -- 分隔）")
    p_bg.set_defaults(func=_cmd_run_bg)

    p_ps = sub.add_parser("ps", help="列出远程容器内 run-bg 后台任务的运行状态、PID 与退出码")
    p_ps.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_ps.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_ps.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_ps.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_ps.set_defaults(func=_cmd_ps)

    p_kill = sub.add_parser("kill", help="终止远程容器内指定的 run-bg 后台任务")
    p_kill.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_kill.add_argument("--name", required=True, help="待终止的任务名")
    p_kill.add_argument("--signal", choices=ALLOWED_SIGNALS, default="TERM", help="发送的信号（默认 TERM）")
    p_kill.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_kill.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_kill.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_kill.set_defaults(func=_cmd_kill)

    p_logs = sub.add_parser("logs", help="查看远程容器日志或 run-bg 后台任务日志")
    p_logs.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_logs.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box，未传 --job 时生效）")
    p_logs.add_argument("--job", default="", help="后台任务名（读取远程 .awkit/tmp/remote-jobs/<job>.log）")
    p_logs.add_argument("--tail", type=int, default=100, help="显示末尾行数（默认 100）")
    p_logs.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_logs.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_logs.set_defaults(func=_cmd_logs)

    p_fetch = sub.add_parser("fetch", help="按需单向拉取单个远程预览图或交付件至本地 .awkit/tmp/（严禁整仓/目录同步）")
    p_fetch.add_argument("--dest", "--root", dest="root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --dest）")
    p_fetch.add_argument("remote_path", help="远程项目目录内的单个文件相对路径（如 docs/fig1.png）")
    p_fetch.add_argument("-o", "--out", default="", help="可选：本地 .awkit/tmp/ 内的目标相对文件路径（默认 remote-fetch/<remote_path>）")
    p_fetch.add_argument("--dry-run", action="store_true", help="仅打印构造的 SCP 命令，不实际下载")
    p_fetch.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    p_fetch.set_defaults(func=_cmd_fetch)

    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
