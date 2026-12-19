#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""派生项目批量扫描（scan）与六维综合健康诊断（doctor）领域引擎（纯标准库）。

从 `cli.py` 抽离，负责跨目录递归发现派生项目（跳过 `SCAN_SKIP_DIRS`）、聚合同步状态与
无冲突批量升级（`scan_projects`），以及执行清单/插件/治理/Git/Docker/`.env` 六项体检（`run_doctor`）。
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import common, docker_images, lint, plugin_runtime, upgrader
from .common import (
    COMPOSE_REL,
    DOCKER_ENV_REL,
    MANIFEST_REL,
    check_cli_version_against_project,
    is_in_container,
    read_docker_env,
    resolve_manifest_path,
)
from .plugins import inspect_plugins_health

SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".awkit",
        "node_modules",
        ".venv",
        "legacy",
        "template",
        "__pycache__",
    }
)


def discover_derived_projects(root: Path, max_depth: int) -> list[Path]:
    """递归发现包含 .awkit/manifest.json 的派生项目根目录。"""
    found: list[Path] = []

    def _walk(cur: Path, depth: int) -> None:
        if (cur / MANIFEST_REL).is_file():
            found.append(cur)
            return
        if depth >= max_depth:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            if entry.name in SCAN_SKIP_DIRS:
                continue
            try:
                if entry.is_symlink() or not entry.is_dir():
                    continue
            except OSError:
                continue
            _walk(entry, depth + 1)

    _walk(root, 0)
    return found


def scan_projects(
    scan_root: Path,
    *,
    max_depth: int = 4,
    upgrade: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """扫描派生项目并汇总版本/同步状态；可选对无本地冲突的 out_of_sync 项目执行批量安全升级。"""
    baseline = common.parse_kit_version()
    project_dirs = discover_derived_projects(scan_root, max_depth)
    records: list[dict[str, Any]] = []
    summary: dict[str, int] = {"ok": 0, "out_of_sync": 0, "pending_merge": 0}
    batch_summary: dict[str, int] = {
        "upgraded": 0,
        "would_upgrade": 0,
        "skipped_conflict": 0,
        "failed": 0,
    }

    for pdir in project_dirs:
        sync = upgrader.check_project_sync(pdir)
        batch_action = "none"
        if upgrade and sync["sync_status"] == "out_of_sync":
            batch_action, sync = _apply_batch_upgrade_one(pdir, sync, dry_run=dry_run, batch_summary=batch_summary)

        try:
            rel_path = pdir.relative_to(scan_root).as_posix()
        except ValueError:
            rel_path = str(pdir)
        status = sync["sync_status"]
        if status in summary:
            summary[status] += 1
        rec_obj: dict[str, Any] = {
            "name": sync["name"],
            "path": rel_path or ".",
            "abs_path": str(pdir),
            "docker": bool(sync.get("docker", True)),
            "mode": "docker" if sync.get("docker", True) else "host",
            "kit_version": sync["kit_version"],
            "baseline_version": sync["baseline_version"],
            "plugins": sync["plugins"],
            "upgrade_status": sync["upgrade_status"],
            "sync_status": status,
            "manifest": sync["manifest_path"],
            "actions_count": len(sync["actions"]),
            "conflicts_count": len(sync["conflicts"]),
            "error": sync["error"],
        }
        if upgrade:
            rec_obj["batch_action"] = batch_action
        records.append(rec_obj)

    payload: dict[str, Any] = {
        "root": str(scan_root),
        "baseline_version": baseline,
        "max_depth": max_depth,
        "count": len(records),
        "summary": summary,
        "projects": records,
    }
    if upgrade:
        payload["batch_summary"] = batch_summary
        payload["dry_run"] = bool(dry_run)
    return payload


def _apply_batch_upgrade_one(
    pdir: Path,
    sync: dict[str, Any],
    *,
    dry_run: bool,
    batch_summary: dict[str, int],
) -> tuple[str, dict[str, Any]]:
    if sync["error"]:
        batch_summary["failed"] += 1
        return "failed", sync
    try:
        plan = upgrader.plan_upgrade(pdir)
        if plan.conflicts:
            batch_summary["skipped_conflict"] += 1
            return "skipped_conflict", sync
        if dry_run:
            batch_summary["would_upgrade"] += 1
            return "would_upgrade", sync
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = upgrader.apply_upgrade(plan)
        if rc == 0:
            batch_summary["upgraded"] += 1
            return "upgraded", upgrader.check_project_sync(pdir)
        batch_summary["failed"] += 1
        return "failed", sync
    except Exception as exc:
        sync["error"] = str(exc)
        batch_summary["failed"] += 1
        return "failed", sync


def _run_git_cmd(dest: Path, git_args: list[str], timeout: int = 5) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *git_args],
            cwd=str(dest),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _docker_daemon_ready(docker_bin: str) -> bool:
    try:
        res = subprocess.run(
            [docker_bin, "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_image_present(docker_bin: str, image: str) -> bool:
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _project_docker_enabled(dest: Path) -> bool:
    """判断项目是否启用 Docker 模式：优先读取清单 docker 字段；无清单时依据 .docker/compose.yml 存在性反推。"""
    mp = resolve_manifest_path(dest)
    if mp is not None:
        try:
            m_obj = json.loads(mp.read_text(encoding="utf-8-sig"))
            if isinstance(m_obj, dict) and "docker" in m_obj:
                return bool(m_obj["docker"])
            return True
        except Exception:
            pass
    return (dest / COMPOSE_REL).is_file()


def doctor_check_manifest(dest: Path) -> dict[str, Any]:
    sync = upgrader.check_project_sync(dest)
    manifest_issues: list[str] = []
    if not sync["has_manifest"]:
        manifest_issues.append(f"缺少模板受管清单 {MANIFEST_REL}（可用 `awkit upgrade --dest . --adopt` 接管）")
    elif sync["sync_status"] == "pending_merge":
        manifest_issues.append(f"存在未收口升级冲突 (pending_merge): {sync['pending_conflicts']}")
    elif sync["sync_status"] != "ok":
        detail = sync["error"] or (
            f"当前 v{sync['kit_version']} -> 基线 v{sync['baseline_version']}，"
            f"待处理变更 {len(sync['actions'])} 项 / 冲突 {len(sync['conflicts'])} 项"
        )
        manifest_issues.append(f"项目与模板基线不同步: {detail}")

    return {
        "status": "ok" if not manifest_issues else "fail",
        "sync_status": sync["sync_status"],
        "kit_version": sync["kit_version"],
        "baseline_version": sync["baseline_version"],
        "plugins": sync["plugins"],
        "upgrade_status": sync["upgrade_status"],
        "actions_count": len(sync["actions"]),
        "conflicts_count": len(sync["conflicts"]),
        "issues": manifest_issues,
        "warnings": [],
        "message": f"v{sync['kit_version']} (基线 v{sync['baseline_version']}, {sync['sync_status']})"
        if sync["has_manifest"]
        else "缺少受管清单",
    }


def doctor_check_plugins(dest: Path) -> dict[str, Any]:
    psync = inspect_plugins_health(dest)
    issues: list[str] = []
    issues.extend(f"插件契约异常: {e}" for e in psync["errors"])
    issues.extend(f"{item}（请运行 `awkit plugin sync --dest .`）" for item in psync["out_of_sync"])
    if issues:
        return {
            "status": "fail",
            "plugins": psync["plugins"],
            "issues": issues,
            "warnings": [],
            "message": f"插件契约或宿主同步发现 {len(issues)} 项问题",
        }
    return {
        "status": "ok",
        "plugins": psync["plugins"],
        "issues": [],
        "warnings": [],
        "message": f"已启用 {len(psync['plugins'])} 个插件，契约与宿主同步正常",
    }


def doctor_check_governance(dest: Path) -> dict[str, Any]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = lint.main(["--dest", str(dest), "--only", "governance", "--json"], configure_io=False)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:
        return {
            "status": "fail",
            "present": True,
            "issues": [f"执行 awkit lint 失败: {exc}"],
            "warnings": [],
            "message": f"执行失败: {exc}",
        }

    raw_out = out_buf.getvalue()
    raw_err = err_buf.getvalue()
    try:
        data = json.loads(raw_out)
    except Exception as exc:
        err_detail = (raw_err or raw_out).strip()[:200]
        return {
            "status": "fail",
            "present": True,
            "issues": [f"awkit lint --only governance --json 输出无法解析 ({exc}): {err_detail}"],
            "warnings": [],
            "message": "lint 输出解析失败",
        }

    gov_issues = list(data.get("issues", []))
    gov_warnings = list(data.get("warnings", []))
    ok = bool(data.get("ok")) and rc == 0 and not gov_issues
    if not ok:
        if not gov_issues:
            gov_issues.append(f"awkit lint --only governance 退出码非 0 ({rc})")
        return {
            "status": "fail",
            "present": True,
            "issues": gov_issues,
            "warnings": gov_warnings,
            "message": f"治理检查发现 {len(gov_issues)} 项问题",
        }
    if gov_warnings:
        return {
            "status": "warn",
            "present": True,
            "issues": [],
            "warnings": gov_warnings,
            "message": f"治理检查通过（含 {len(gov_warnings)} 条提醒）",
        }
    return {
        "status": "ok",
        "present": True,
        "issues": [],
        "warnings": [],
        "message": "治理检查通过",
    }


def doctor_check_git(dest: Path) -> dict[str, Any]:
    if not (dest / ".git").exists():
        return {
            "status": "warn",
            "is_git": False,
            "branch": None,
            "dirty_count": 0,
            "pre_commit_hook": False,
            "issues": [],
            "warnings": ["当前目录不是 Git 仓库（建议 git init 并运行 awkit hook install git）"],
            "message": "非 Git 仓库",
        }

    br = _run_git_cmd(dest, ["rev-parse", "--abbrev-ref", "HEAD"])
    st = _run_git_cmd(dest, ["status", "--porcelain"])
    hk = _run_git_cmd(dest, ["rev-parse", "--git-path", "hooks"])

    branch = br.stdout.strip() if (br is not None and br.returncode == 0 and br.stdout.strip()) else "unknown"
    dirty_lines = [l for l in st.stdout.splitlines() if l.strip()] if (st is not None and st.returncode == 0) else []
    dirty_count = len(dirty_lines)

    hook_installed = False
    hook_path_str: str | None = None
    if hk is not None and hk.returncode == 0 and hk.stdout.strip():
        raw_hk = Path(hk.stdout.strip())
        hooks_dir = raw_hk if raw_hk.is_absolute() else (dest / raw_hk).resolve()
        hook_file = hooks_dir / "pre-commit"
        hook_path_str = str(hook_file)
        if hook_file.is_file():
            try:
                hook_installed = "KIT:PRE-COMMIT BEGIN" in hook_file.read_text(encoding="utf-8-sig")
            except OSError:
                hook_installed = False

    warnings: list[str] = []
    if not hook_installed:
        warnings.append("未安装模板 Git pre-commit 门禁钩子（可执行 `awkit hook install git`）")

    hook_label = "pre-commit=已安装" if hook_installed else "pre-commit=未安装"
    return {
        "status": "ok" if not warnings else "warn",
        "is_git": True,
        "branch": branch,
        "dirty_count": dirty_count,
        "pre_commit_hook": hook_installed,
        "pre_commit_hook_path": hook_path_str,
        "issues": [],
        "warnings": warnings,
        "message": f"分支={branch}, 未提交={dirty_count}, {hook_label}",
    }


def _doctor_check_docker_remote_ssh(docker_env: dict[str, str], compose_configured: bool) -> dict[str, Any]:
    ssh_bin = shutil.which("ssh")
    rhost = (docker_env.get("REMOTE_SSH_HOST") or "").strip()
    rdir = (docker_env.get("REMOTE_PROJECT_DIR") or "").strip()
    warnings: list[str] = []
    if not ssh_bin:
        warnings.append("DOCKER_TARGET=remote-ssh 但本机未检测到 ssh 客户端（请安装 OpenSSH）")
    if not rhost or not rdir:
        warnings.append(
            f"{DOCKER_ENV_REL} 中 DOCKER_TARGET=remote-ssh 配置不完整（请人类补全 REMOTE_SSH_HOST 与 REMOTE_PROJECT_DIR）"
        )
    msg = (
        f"remote-ssh 模式 (host={rhost}, dir={rdir}, ssh={'可用' if ssh_bin else '缺失'})"
        if (rhost and rdir)
        else f"remote-ssh 模式（{DOCKER_ENV_REL} 缺少 REMOTE_SSH_HOST 或 REMOTE_PROJECT_DIR）"
    )
    return {
        "status": "ok" if not warnings else "warn",
        "mode": "remote-ssh",
        "compose_configured": compose_configured,
        "compose_path": COMPOSE_REL,
        "ssh_available": bool(ssh_bin),
        "remote_host": rhost,
        "remote_dir": rdir,
        "cli_available": bool(shutil.which("docker")),
        "compose_available": False,
        "compose_version": "",
        "issues": [],
        "warnings": warnings,
        "message": msg,
    }


def _probe_compose_version(docker_bin: str) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            [docker_bin, "compose", "version", "--short"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            return True, res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return False, ""


def doctor_check_docker(dest: Path) -> dict[str, Any]:
    if is_in_container():
        return {
            "status": "ok",
            "mode": "container",
            "compose_configured": (dest / COMPOSE_REL).is_file(),
            "compose_path": COMPOSE_REL,
            "cli_available": False,
            "compose_available": False,
            "compose_version": "",
            "issues": [],
            "warnings": [],
            "message": "当前运行在容器内（跳过宿主机 Docker 探测）",
        }
    compose_configured = (dest / COMPOSE_REL).is_file()
    if not _project_docker_enabled(dest) and not compose_configured:
        return {
            "status": "ok",
            "mode": "host",
            "compose_configured": False,
            "compose_path": COMPOSE_REL,
            "cli_available": bool(shutil.which("docker")),
            "compose_available": False,
            "compose_version": "",
            "issues": [],
            "warnings": [],
            "message": "本机模式（未启用 Docker；如需启用可执行 awkit upgrade --docker）",
        }

    docker_env = read_docker_env(dest)
    target = (docker_env.get("DOCKER_TARGET") or "local").strip().lower() or "local"
    if target == "remote-ssh":
        return _doctor_check_docker_remote_ssh(docker_env, compose_configured)

    docker_bin = shutil.which("docker")
    if not docker_bin:
        return {
            "status": "warn",
            "mode": "local",
            "compose_configured": compose_configured,
            "compose_path": COMPOSE_REL,
            "cli_available": False,
            "compose_available": False,
            "compose_version": "",
            "issues": [],
            "warnings": ["未检测到 docker CLI（宿主机治理可用，容器执行需安装 Docker）"],
            "message": "docker CLI 不可用",
        }

    compose_ok, compose_ver = _probe_compose_version(docker_bin)
    if not compose_ok:
        return {
            "status": "warn",
            "mode": "local",
            "compose_configured": compose_configured,
            "compose_path": COMPOSE_REL,
            "cli_available": True,
            "compose_available": False,
            "compose_version": "",
            "issues": [],
            "warnings": ["检测到 docker CLI，但 `docker compose` 子命令不可用"],
            "message": "docker compose 不可用",
        }

    if not compose_configured:
        return {
            "status": "warn",
            "mode": "local",
            "compose_configured": False,
            "compose_path": COMPOSE_REL,
            "cli_available": True,
            "compose_available": True,
            "compose_version": compose_ver,
            "issues": [],
            "warnings": [f"未找到容器编排文件 {COMPOSE_REL}"],
            "message": f"docker compose {compose_ver or '可用'}（缺少 {COMPOSE_REL}）",
        }

    issues: list[str] = []
    warnings: list[str] = []
    missing_images: list[str] = []
    registry = docker_images.collect_base_images(dest)
    try:
        required_specs = docker_images.required_images_for_project(dest, registry)
    except ValueError as exc:
        issues.append(f"基础镜像依赖链配置错误: {exc}")
        required_specs = []
    if not issues and _docker_daemon_ready(docker_bin):
        host_ver = common.parse_kit_version()
        for spec in required_specs:
            if not _docker_image_present(docker_bin, spec.image):
                missing_images.append(spec.name)
                continue
            img_ver = docker_images.docker_image_awkit_version(spec.image)
            if (
                img_ver
                and common.parse_semver(img_ver) is not None
                and common.parse_semver(host_ver) is not None
                and common.parse_semver(img_ver) < common.parse_semver(host_ver)  # type: ignore[operator]
            ):
                warnings.append(
                    f"本机基础镜像 {spec.image} 内预装的 awkit (v{img_ver}) 低于宿主机版本 (v{host_ver})"
                    f"（建议运行 `awkit docker build {spec.name} --rebuild` 同步容器内 /opt/awkit）"
                )
        if missing_images:
            targets = " ".join(missing_images)
            warnings.append(
                f"本机尚未构建项目所需共享基础镜像 ({', '.join(missing_images)})（请在宿主机执行 `awkit docker build {targets} --dest .`）"
            )

    status = "fail" if issues else ("warn" if warnings else "ok")
    msg = (
        issues[0]
        if issues
        else (
            f"docker compose {compose_ver or '可用'} ({COMPOSE_REL}, 缺失镜像={missing_images})"
            if missing_images
            else f"docker compose {compose_ver or '可用'} ({COMPOSE_REL})"
        )
    )
    return {
        "status": status,
        "mode": "local",
        "compose_configured": True,
        "compose_path": COMPOSE_REL,
        "cli_available": True,
        "compose_available": True,
        "compose_version": compose_ver,
        "missing_images": missing_images,
        "issues": issues,
        "warnings": warnings,
        "message": msg,
    }


def doctor_check_env(dest: Path) -> dict[str, Any]:
    if is_in_container():
        return {
            "status": "ok",
            "env_path": DOCKER_ENV_REL,
            "has_env": (dest / DOCKER_ENV_REL).is_file(),
            "docker_target": "container",
            "issues": [],
            "warnings": [],
            "message": "当前运行在容器内（跳过宿主机 .docker/.env 检查）",
        }
    if not _project_docker_enabled(dest) and not (dest / COMPOSE_REL).is_file():
        return {
            "status": "ok",
            "env_path": DOCKER_ENV_REL,
            "has_env": False,
            "docker_target": "host",
            "issues": [],
            "warnings": [],
            "message": "本机模式（无需 .docker/.env）",
        }
    issues: list[str] = []
    warnings: list[str] = []
    env_path = dest / DOCKER_ENV_REL
    has_env = env_path.is_file()
    env_data: dict[str, str] = {}
    if has_env:
        try:
            env_data = read_docker_env(dest)
        except Exception as exc:
            issues.append(f"{DOCKER_ENV_REL} 读取失败: {exc}")
    else:
        warnings.append(
            f"{DOCKER_ENV_REL} 尚未生成（新克隆项目请运行 `awkit plugin sync --dest .` 自动探测并生成本机配置）"
        )

    target = (env_data.get("DOCKER_TARGET") or "local").strip().lower() or "local"
    if target == "remote-ssh":
        rhost = (env_data.get("REMOTE_SSH_HOST") or "").strip()
        rdir = (env_data.get("REMOTE_PROJECT_DIR") or "").strip()
        if not rhost:
            warnings.append(f"{DOCKER_ENV_REL} 启用了 DOCKER_TARGET=remote-ssh，但缺少 REMOTE_SSH_HOST")
        elif "@" in rhost and ":" in rhost.split("@", 1)[0]:
            warnings.append(f"{DOCKER_ENV_REL} 中 REMOTE_SSH_HOST 禁止内联密码（请使用 ~/.ssh/config 主机别名）")
        if not rdir:
            warnings.append(f"{DOCKER_ENV_REL} 启用了 DOCKER_TARGET=remote-ssh，但缺少 REMOTE_PROJECT_DIR")

    active_plugins, _ = plugin_runtime.discover_active_plugins(dest, common.PLUGINS_DIR)
    needs_fonts = any(
        isinstance((pdata.get("contributions") or {}).get("docker"), dict)
        and bool(((pdata.get("contributions") or {}).get("docker") or {}).get("needs_host_fonts"))
        for _, pdata, _ in active_plugins.values()
    )
    if needs_fonts and has_env and env_data.get("HOST_FONTS_DIR"):
        fonts_dir = env_data["HOST_FONTS_DIR"]
        fp = Path(fonts_dir)
        exists = fp.is_dir() if fp.is_absolute() else ((dest / ".docker" / fp).is_dir() or (dest / fp).is_dir())
        if not exists:
            warnings.append(f"{DOCKER_ENV_REL} 中 HOST_FONTS_DIR 指向目录不存在: {fonts_dir}")

    if issues:
        status, msg = "fail", issues[0]
    elif warnings:
        status, msg = "warn", f"存在 {len(warnings)} 条环境提醒"
    else:
        status, msg = "ok", f"{DOCKER_ENV_REL} 配置正常 (mode={target})"

    return {
        "status": status,
        "env_path": DOCKER_ENV_REL,
        "has_env": has_env,
        "docker_target": target,
        "issues": issues,
        "warnings": warnings,
        "message": msg,
    }


def run_doctor(dest: Path) -> dict[str, Any]:
    """执行全量项目健康诊断并返回结构化结果字典。"""
    checks = {
        "manifest": doctor_check_manifest(dest),
        "plugins": doctor_check_plugins(dest),
        "governance": doctor_check_governance(dest),
        "git": doctor_check_git(dest),
        "docker": doctor_check_docker(dest),
        "env": doctor_check_env(dest),
    }
    all_issues: list[str] = []
    all_warnings: list[str] = []
    ver_warn = check_cli_version_against_project(dest)
    if ver_warn:
        all_warnings.append(ver_warn)
    for ck in checks.values():
        all_issues.extend(ck.get("issues", []))
        all_warnings.extend(ck.get("warnings", []))

    return {
        "ok": len(all_issues) == 0,
        "dest": str(dest),
        "checks": checks,
        "issues": all_issues,
        "warnings": all_warnings,
    }
