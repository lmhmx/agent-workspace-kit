#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""远程 Linux 服务器 Docker 原位执行工具（纯标准库零依赖，不做任何本地/远程文件复制同步）。

配置读取自项目 `.docker/.env`（参考 `.docker/remote.env.example`）：
    DOCKER_TARGET=remote-ssh
    REMOTE_SSH_HOST=my-gpu-server
    REMOTE_PROJECT_DIR=/data/projects/my_proj
    REMOTE_COMPOSE_FILE=.docker/compose.yml
    REMOTE_SSH_OPTS=-o ConnectTimeout=10

用法示例：
    python ai_plugins/remote-docker/scripts/remote_docker.py status --dry-run
    python ai_plugins/remote-docker/scripts/remote_docker.py compose -- up -d
    python ai_plugins/remote-docker/scripts/remote_docker.py exec -- python src/eval.py
    python ai_plugins/remote-docker/scripts/remote_docker.py run-bg --name train1 -- python src/train.py
    python ai_plugins/remote-docker/scripts/remote_docker.py logs --job train1 --tail 80
"""
from __future__ import annotations

import argparse
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

JOB_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$")
SERVICE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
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


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _default_root() -> Path:
    script_path = Path(__file__).resolve()
    script_dir = script_path.parent
    if (
        len(script_path.parents) >= 4
        and script_dir.name == "scripts"
        and script_path.parents[2].name == "ai_plugins"
    ):
        return script_path.parents[3]
    return Path.cwd().resolve()


def _resolve_root(cli_root: Path | None) -> Path:
    if cli_root is not None:
        return cli_root.resolve()
    return _default_root()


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
        errors.append("缺少 REMOTE_SSH_HOST（请在 .docker/.env 配置 ~/.ssh/config 中的主机别名）")
    else:
        if host.startswith("-"):
            errors.append(f"REMOTE_SSH_HOST 不得以 '-' 开头: {host!r}")
        if any(ch.isspace() for ch in host):
            errors.append(f"REMOTE_SSH_HOST 不得包含空白字符: {host!r}")
        if "@" in host and ":" in host.split("@", 1)[0]:
            errors.append("REMOTE_SSH_HOST 禁止内联密码（请使用 ~/.ssh/config 别名与密钥认证）")

    if not project_dir:
        errors.append("缺少 REMOTE_PROJECT_DIR（请在 .docker/.env 配置远程服务器项目目录绝对路径）")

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


def _format_cmd_display(argv: list[str]) -> str:
    return " ".join(shlex.quote(arg) for arg in argv)


def _execute_remote(
    cfg: RemoteConfig,
    remote_cmd: str,
    dry_run: bool,
    extra_hints: list[str] | None = None,
) -> int:
    ssh_argv = _build_ssh_argv(cfg, remote_cmd)
    if dry_run:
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
        print("[FAIL] 本机未找到 ssh 客户端，请先安装 OpenSSH 后再执行远程操作。", file=sys.stderr)
        return 1

    res = subprocess.run(ssh_argv, check=False)
    if res.returncode == 0:
        for hint in extra_hints or []:
            print(hint)
    return int(res.returncode)


def _require_config(args: argparse.Namespace) -> RemoteConfig | None:
    root = _resolve_root(args.root)
    cfg, errors, warnings = load_remote_config(root)
    for w in warnings:
        print(f"[WARN] {w}", file=sys.stderr)
    if errors or cfg is None:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        return None
    return cfg


def _validate_service(service: str) -> str | None:
    svc = service.strip()
    if not SERVICE_NAME_RE.match(svc):
        print(f"[FAIL] 非法服务名 {service!r}（仅允许字母/数字/_/./-）", file=sys.stderr)
        return None
    return svc


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = _require_config(args)
    if cfg is None:
        return 1
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    missing_msg = shlex.quote(f"[FAIL] 远程项目目录不存在: {cfg.project_dir}")
    remote_cmd = (
        f"test -d {q_dir} || {{ echo {missing_msg} >&2; exit 1; }}; "
        f"cd {q_dir} && docker compose -f {q_compose} ps"
    )
    if not args.dry_run:
        print(f"[INFO] 远程配置: host={cfg.host} dir={cfg.project_dir} compose={cfg.compose_file}")
    return _execute_remote(cfg, remote_cmd, args.dry_run)


def _cmd_compose(args: argparse.Namespace) -> int:
    cfg = _require_config(args)
    if cfg is None:
        return 1
    compose_args = _strip_leading_dashdash(list(args.compose_args))
    if not compose_args:
        print("[FAIL] compose 子命令缺少参数（示例: compose -- up -d 或 compose ps）", file=sys.stderr)
        return 1
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_args = " ".join(shlex.quote(a) for a in compose_args)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} {q_args}"
    return _execute_remote(cfg, remote_cmd, args.dry_run)


def _cmd_exec(args: argparse.Namespace) -> int:
    cfg = _require_config(args)
    if cfg is None:
        return 1
    service = _validate_service(args.service)
    if service is None:
        return 1
    cmd_args = _strip_leading_dashdash(list(args.cmd_args))
    if not cmd_args:
        print("[FAIL] exec 子命令缺少容器内执行命令（示例: exec -- python src/eval.py）", file=sys.stderr)
        return 1
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    q_cmd = " ".join(shlex.quote(a) for a in cmd_args)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} {q_cmd}"
    return _execute_remote(cfg, remote_cmd, args.dry_run)


def _cmd_run_bg(args: argparse.Namespace) -> int:
    cfg = _require_config(args)
    if cfg is None:
        return 1
    job = args.name.strip()
    if not JOB_NAME_RE.match(job):
        print(
            f"[FAIL] 非法任务名 {args.name!r}（须匹配 ^[a-zA-Z0-9][a-zA-Z0-9_.-]{{0,47}}$）",
            file=sys.stderr,
        )
        return 1
    service = _validate_service(args.service)
    if service is None:
        return 1
    cmd_args = _strip_leading_dashdash(list(args.cmd_args))
    if not cmd_args:
        print("[FAIL] run-bg 子命令缺少容器内执行命令（示例: run-bg --name train1 -- python src/train.py）", file=sys.stderr)
        return 1

    log_path = f"/workspace/.ai-tmp/remote-jobs/{job}.log"
    inner_exec = " ".join(shlex.quote(a) for a in cmd_args)
    inner_sh = (
        f"mkdir -p /workspace/.ai-tmp/remote-jobs && "
        f"nohup {inner_exec} > {shlex.quote(log_path)} 2>&1 < /dev/null & echo $!"
    )
    q_dir = shlex.quote(cfg.project_dir)
    q_compose = shlex.quote(cfg.compose_file)
    q_service = shlex.quote(service)
    remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} exec -T {q_service} sh -c {shlex.quote(inner_sh)}"
    hints = [
        f"[INFO] 后台任务日志路径（远程）: .ai-tmp/remote-jobs/{job}.log",
        f"[INFO] 查看日志命令: python ai_plugins/remote-docker/scripts/remote_docker.py logs --job {job}",
    ]
    return _execute_remote(cfg, remote_cmd, args.dry_run, extra_hints=hints)


def _cmd_logs(args: argparse.Namespace) -> int:
    cfg = _require_config(args)
    if cfg is None:
        return 1
    if args.tail <= 0:
        print(f"[FAIL] --tail 必须为正整数: {args.tail}", file=sys.stderr)
        return 1

    q_dir = shlex.quote(cfg.project_dir)
    if args.job:
        job = args.job.strip()
        if not JOB_NAME_RE.match(job):
            print(
                f"[FAIL] 非法任务名 {args.job!r}（须匹配 ^[a-zA-Z0-9][a-zA-Z0-9_.-]{{0,47}}$）",
                file=sys.stderr,
            )
            return 1
        rel_log = f".ai-tmp/remote-jobs/{job}.log"
        remote_cmd = f"cd {q_dir} && tail -n {args.tail} {shlex.quote(rel_log)}"
    else:
        service = _validate_service(args.service)
        if service is None:
            return 1
        q_compose = shlex.quote(cfg.compose_file)
        q_service = shlex.quote(service)
        remote_cmd = f"cd {q_dir} && docker compose -f {q_compose} logs --tail {args.tail} {q_service}"
    return _execute_remote(cfg, remote_cmd, args.dry_run)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--root",
        type=Path,
        default=None,
        help="项目根目录（默认按 ai_plugins/<id>/scripts/ 或当前工作目录推断）",
    )
    sub = ap.add_subparsers(dest="subcmd", required=True)

    p_status = sub.add_parser("status", help="检查远程项目目录存在性与 docker compose ps 状态")
    p_status.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_status.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_status.set_defaults(func=_cmd_status)

    p_compose = sub.add_parser("compose", help="在远程项目目录原位执行 docker compose -f <file> <args...>")
    p_compose.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_compose.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_compose.add_argument("compose_args", nargs=argparse.REMAINDER, help="传给远程 docker compose 的参数（建议用 -- 分隔）")
    p_compose.set_defaults(func=_cmd_compose)

    p_exec = sub.add_parser("exec", help="在远程容器内同步执行命令（docker compose exec -T）")
    p_exec.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_exec.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_exec.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_exec.add_argument("cmd_args", nargs=argparse.REMAINDER, help="容器内执行命令及参数（建议用 -- 分隔）")
    p_exec.set_defaults(func=_cmd_exec)

    p_bg = sub.add_parser("run-bg", help="在远程容器内启动断线不中断的后台任务（nohup 写日志至 .ai-tmp/remote-jobs/）")
    p_bg.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_bg.add_argument("--name", required=True, help="任务名（匹配 ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$）")
    p_bg.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box）")
    p_bg.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_bg.add_argument("cmd_args", nargs=argparse.REMAINDER, help="容器内后台执行命令及参数（建议用 -- 分隔）")
    p_bg.set_defaults(func=_cmd_run_bg)

    p_logs = sub.add_parser("logs", help="查看远程容器日志或 run-bg 后台任务日志")
    p_logs.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_logs.add_argument("--service", default="box", help="目标 Compose 服务名（默认 box，未传 --job 时生效）")
    p_logs.add_argument("--job", default="", help="后台任务名（读取远程 .ai-tmp/remote-jobs/<job>.log）")
    p_logs.add_argument("--tail", type=int, default=100, help="显示末尾行数（默认 100）")
    p_logs.add_argument("--dry-run", action="store_true", help="仅打印构造的 SSH 命令与远程脚本，不实际连接")
    p_logs.set_defaults(func=_cmd_logs)

    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
