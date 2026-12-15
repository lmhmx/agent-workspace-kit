#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent Workspace Kit 统一短命令 CLI（awkit，零第三方依赖）。

用法示例：
    awkit init --dest ../my_proj --name my_proj --plugins sci-compute,report-cn
    awkit upgrade --dest . --diff
    awkit check --dest .
    awkit scan .. --max-depth 4
    awkit doctor --dest .
    awkit plugin list
    awkit plugin add report-cn --dest .
    awkit plugin new my-custom --with-check --with-hook --with-docker --install
    awkit plugin validate ./my-plugin
    awkit plugin sync --dest .
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import common, creator, upgrader
from .common import (
    COMPOSE_REL,
    DOCKER_ENV_REL,
    MANIFEST_REL,
    configure_stdio,
    read_docker_env,
    resolve_manifest_path,
    sha256_dir,
)
from .plugins import (
    PROJECT_PLUGINS_REL,
    discover_builtin_plugins,
    discover_project_plugins,
    extract_plugin_docker_info,
    format_plugins_list,
    inspect_plugins_health,
    install_plugin,
    remove_plugin,
    scaffold_new_plugin,
    sync_project_plugins,
    validate_plugin_dir,
)

SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        ".ai-tmp",
        "legacy",
        "template",
        "__pycache__",
    }
)


def _cmd_init(argv: list[str]) -> int:
    return creator.main(argv, prog="awkit init", configure_io=False)


def _cmd_upgrade(argv: list[str]) -> int:
    return upgrader.main(argv, prog="awkit upgrade", default_dest=Path("."), configure_io=False)


def _cmd_check(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit check",
        description="检查派生项目是否与当前模板基线同步（等价于 awkit upgrade --check）",
    )
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--diff", action="store_true", help="同时输出待更新文件的 unified diff")
    ap.add_argument("--adopt", action="store_true", help="对无受管清单的存量项目执行反推检查")
    ap.add_argument("--bridges", default="", help="可选：检查追加工具桥接后的同步差异")
    ap.add_argument("--docker", action="store_true", help="可选：检查为本机项目启用 Docker 容器编排后的同步差异")
    ap.add_argument("--devcontainer", action="store_true", help="可选：检查追加 Dev Container 后的同步差异")
    args = ap.parse_args(argv)

    fwd: list[str] = ["--dest", str(args.dest), "--check"]
    if args.diff:
        fwd.append("--diff")
    if args.adopt:
        fwd.append("--adopt")
    if args.bridges:
        fwd.extend(["--bridges", args.bridges])
    if args.docker:
        fwd.append("--docker")
    if args.devcontainer:
        fwd.append("--devcontainer")
    return upgrader.main(fwd, prog="awkit check", default_dest=Path("."), configure_io=False)


def _discover_derived_projects(root: Path, max_depth: int) -> list[Path]:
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


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    fmt_row = lambda cols: "  ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
    lines = [
        fmt_row(headers),
        "  ".join("-" * w for w in widths),
    ]
    for row in rows:
        lines.append(fmt_row(row))
    return "\n".join(lines)


def _cmd_scan(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit scan",
        description="递归扫描指定目录下的派生项目并汇总版本、插件与同步状态",
    )
    ap.add_argument("dir", nargs="?", type=Path, default=Path("."), help="扫描根目录（默认当前目录）")
    ap.add_argument("--max-depth", type=int, default=4, help="最大递归深度（默认 4）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出扫描结果")
    args = ap.parse_args(argv)

    if args.max_depth < 0:
        print("[FAIL] --max-depth 不能小于 0", file=sys.stderr)
        return 1

    scan_root = args.dir.resolve()
    if not scan_root.is_dir():
        print(f"[FAIL] 扫描目录不存在: {scan_root}", file=sys.stderr)
        return 1

    baseline = common.parse_kit_version()
    project_dirs = _discover_derived_projects(scan_root, args.max_depth)
    records: list[dict[str, Any]] = []
    summary: dict[str, int] = {
        "ok": 0,
        "out_of_sync": 0,
        "pending_merge": 0,
    }

    for pdir in project_dirs:
        sync = upgrader.check_project_sync(pdir)
        try:
            rel_path = pdir.relative_to(scan_root).as_posix()
        except ValueError:
            rel_path = str(pdir)
        status = sync["sync_status"]
        if status in summary:
            summary[status] += 1
        records.append(
            {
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
        )

    if args.json:
        payload = {
            "root": str(scan_root),
            "baseline_version": baseline,
            "max_depth": args.max_depth,
            "count": len(records),
            "summary": summary,
            "projects": records,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"=== 派生项目扫描 (基线 v{baseline}, 根目录: {scan_root}) ===")
    if not records:
        print(f"未在 {scan_root}（max_depth={args.max_depth}）下发现派生项目。")
        return 0

    table_rows: list[list[str]] = []
    for rec in records:
        kv = rec["kit_version"] or "unknown"
        ver_disp = f"v{kv}" if kv == baseline else f"v{kv} -> v{baseline}"
        plugs_disp = ",".join(rec["plugins"]) if rec["plugins"] else "-"
        table_rows.append(
            [
                rec["name"],
                rec["path"],
                rec["mode"],
                ver_disp,
                plugs_disp,
                rec["upgrade_status"],
                rec["sync_status"],
            ]
        )
    print(_format_table(["NAME", "PATH", "MODE", "VERSION", "PLUGINS", "UPGRADE_STATUS", "SYNC"], table_rows))
    print(
        f"\n共发现 {len(records)} 个派生项目: "
        f"ok={summary['ok']}, out_of_sync={summary['out_of_sync']}, pending_merge={summary['pending_merge']}"
    )
    return 0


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


def _doctor_check_plugins(dest: Path) -> dict[str, Any]:
    psync = inspect_plugins_health(dest)
    issues: list[str] = []
    issues.extend(f"插件契约异常: {e}" for e in psync["errors"])
    issues.extend(
        f"{item}（请运行 `awkit plugin sync --dest .` 或 `python ai_src/lint.py --sync-plugins`）"
        for item in psync["out_of_sync"]
    )
    if issues:
        return {
            "status": "fail",
            "plugins": psync["plugins"],
            "compose_includes": psync["compose_includes"],
            "issues": issues,
            "warnings": [],
            "message": f"插件契约或宿主同步发现 {len(issues)} 项问题",
        }
    return {
        "status": "ok",
        "plugins": psync["plugins"],
        "compose_includes": psync["compose_includes"],
        "issues": [],
        "warnings": [],
        "message": f"已安装 {len(psync['plugins'])} 个插件，契约与技能/Compose 同步正常",
    }


def _doctor_check_governance(dest: Path) -> dict[str, Any]:
    lint_script = dest / "ai_src" / "lint.py"
    if not lint_script.is_file():
        return {
            "status": "fail",
            "present": False,
            "issues": ["缺少受管治理脚本 ai_src/lint.py"],
            "warnings": [],
            "message": "缺少 ai_src/lint.py",
        }
    try:
        res = subprocess.run(
            [sys.executable, str(lint_script), "--only", "governance", "--json"],
            cwd=str(dest),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except Exception as exc:
        return {
            "status": "fail",
            "present": True,
            "issues": [f"执行 ai_src/lint.py 失败: {exc}"],
            "warnings": [],
            "message": f"执行失败: {exc}",
        }

    try:
        data = json.loads(res.stdout)
    except Exception as exc:
        err_detail = (res.stderr or res.stdout).strip()[:200]
        return {
            "status": "fail",
            "present": True,
            "issues": [f"ai_src/lint.py --only governance --json 输出无法解析 ({exc}): {err_detail}"],
            "warnings": [],
            "message": "lint 输出解析失败",
        }

    gov_issues = list(data.get("issues", []))
    gov_warnings = list(data.get("warnings", []))
    ok = bool(data.get("ok")) and res.returncode == 0 and not gov_issues
    if not ok:
        if not gov_issues:
            gov_issues.append(f"ai_src/lint.py --only governance 退出码非 0 ({res.returncode})")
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


def _doctor_check_git(dest: Path) -> dict[str, Any]:
    git_entry = dest / ".git"
    if not git_entry.exists():
        return {
            "status": "warn",
            "is_git": False,
            "branch": None,
            "dirty_count": 0,
            "pre_commit_hook": False,
            "issues": [],
            "warnings": ["当前目录不是 Git 仓库（建议 git init 并运行 python ai_src/lint.py --install-hook）"],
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
        warnings.append("未安装模板 Git pre-commit 门禁钩子（可执行 `python ai_src/lint.py --install-hook`）")

    status = "ok" if not warnings else "warn"
    hook_label = "pre-commit=已安装" if hook_installed else "pre-commit=未安装"
    return {
        "status": status,
        "is_git": True,
        "branch": branch,
        "dirty_count": dirty_count,
        "pre_commit_hook": hook_installed,
        "pre_commit_hook_path": hook_path_str,
        "issues": [],
        "warnings": warnings,
        "message": f"分支={branch}, 未提交={dirty_count}, {hook_label}",
    }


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


def _extract_plugin_base_images(dest: Path) -> list[tuple[str, str, str]]:
    """提取已安装插件声明的基础镜像及构建服务名，返回 [(plugin_id, image, service_name)]。"""
    out: list[tuple[str, str, str]] = []
    for pid, (pdir, pdata) in sorted(discover_project_plugins(dest).items()):
        dinfo = extract_plugin_docker_info(pdir, pdata)
        svc_by_img: dict[str, str] = {}
        for item in dinfo["base_services"]:
            img = item["image"]
            if img and img not in svc_by_img:
                svc_by_img[img] = item["service"]
        seen: set[str] = set()
        bimg = dinfo["base_image"]
        if bimg:
            seen.add(bimg)
            out.append((pid, bimg, svc_by_img.get(bimg, "")))
        for item in dinfo["base_services"]:
            img = item["image"]
            if img and img not in seen:
                seen.add(img)
                out.append((pid, img, item["service"]))
    return out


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


def _doctor_check_docker(dest: Path) -> dict[str, Any]:
    compose_configured = (dest / COMPOSE_REL).is_file()
    docker_enabled = _project_docker_enabled(dest)
    if not docker_enabled and not compose_configured:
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
        status = "ok" if not warnings else "warn"
        msg = (
            f"remote-ssh 模式 (host={rhost}, dir={rdir}, ssh={'可用' if ssh_bin else '缺失'})"
            if (rhost and rdir)
            else f"remote-ssh 模式（{DOCKER_ENV_REL} 缺少 REMOTE_SSH_HOST 或 REMOTE_PROJECT_DIR）"
        )
        return {
            "status": status,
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

    compose_ok = False
    compose_ver = ""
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
            compose_ok = True
            compose_ver = res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        compose_ok = False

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

    warnings = []
    missing_images: list[str] = []
    if _docker_daemon_ready(docker_bin):
        base_img = common.parse_base_image(dest / COMPOSE_REL)
        base_missing = not _docker_image_present(docker_bin, base_img)
        if base_missing:
            missing_images.append(base_img)
            warnings.append(
                f"本机尚未构建共用基础镜像 `{base_img}`（请先执行 `docker compose -f {COMPOSE_REL} --profile base build base-image`）"
            )
        for pid, plug_img, svc in _extract_plugin_base_images(dest):
            if plug_img == base_img:
                continue
            if not _docker_image_present(docker_bin, plug_img):
                missing_images.append(plug_img)
                if svc:
                    if base_missing:
                        build_hint = (
                            f"docker compose -f {COMPOSE_REL} --profile base build base-image"
                            f" && docker compose -f {COMPOSE_REL} --profile base build {svc}"
                        )
                    else:
                        build_hint = f"docker compose -f {COMPOSE_REL} --profile base build {svc}"
                    warnings.append(
                        f"插件 `{pid}` 所需基础镜像 `{plug_img}` 尚未在本机构建（请先按顺序执行 `{build_hint}`）"
                    )
                else:
                    warnings.append(
                        f"插件 `{pid}` 所需基础镜像 `{plug_img}` 尚未在本机构建（请先构建或拉取 `{plug_img}` 后再启动 box）"
                    )

    status = "warn" if warnings else "ok"
    msg = (
        f"docker compose {compose_ver or '可用'} ({COMPOSE_REL}, 缺失镜像={missing_images})"
        if missing_images
        else f"docker compose {compose_ver or '可用'} ({COMPOSE_REL})"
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
        "issues": [],
        "warnings": warnings,
        "message": msg,
    }


def _doctor_check_env(dest: Path) -> dict[str, Any]:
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
            f"{DOCKER_ENV_REL} 尚未生成（新克隆项目请运行 `python ai_src/lint.py --sync-plugins` 自动探测并生成本机配置）"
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

    proj_plugins = discover_project_plugins(dest)
    needs_fonts = False
    for _, pdata in proj_plugins.values():
        contrib = pdata.get("contributions")
        docker_cfg = contrib.get("docker") if isinstance(contrib, dict) else None
        if isinstance(docker_cfg, dict) and bool(docker_cfg.get("needs_host_fonts")):
            needs_fonts = True
            break
    if needs_fonts and has_env and env_data.get("HOST_FONTS_DIR"):
        fonts_dir = env_data["HOST_FONTS_DIR"]
        fp = Path(fonts_dir)
        exists = fp.is_dir() if fp.is_absolute() else ((dest / ".docker" / fp).is_dir() or (dest / fp).is_dir())
        if not exists:
            warnings.append(f"{DOCKER_ENV_REL} 中 HOST_FONTS_DIR 指向目录不存在: {fonts_dir}")

    if issues:
        status = "fail"
        msg = issues[0]
    elif warnings:
        status = "warn"
        msg = f"存在 {len(warnings)} 条环境提醒"
    else:
        status = "ok"
        msg = f"{DOCKER_ENV_REL} 配置正常 (mode={target})"

    return {
        "status": status,
        "env_path": DOCKER_ENV_REL,
        "has_env": has_env,
        "docker_target": target,
        "issues": issues,
        "warnings": warnings,
        "message": msg,
    }


def _cmd_doctor(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit doctor",
        description="对派生项目执行综合健康诊断（清单同步、插件契约与同步、治理门禁、Git/Hook、Docker CLI、.docker/.env）",
    )
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出诊断结果")
    args = ap.parse_args(argv)

    dest = args.dest.resolve()
    if not dest.is_dir():
        err_msg = f"目标项目目录不存在: {dest}"
        if args.json:
            print(json.dumps({"ok": False, "dest": str(dest), "checks": {}, "issues": [err_msg], "warnings": []}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {err_msg}", file=sys.stderr)
        return 1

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

    manifest_check: dict[str, Any] = {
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

    plugins_check = _doctor_check_plugins(dest)
    gov_check = _doctor_check_governance(dest)
    git_check = _doctor_check_git(dest)
    docker_check = _doctor_check_docker(dest)
    env_check = _doctor_check_env(dest)

    checks = {
        "manifest": manifest_check,
        "plugins": plugins_check,
        "governance": gov_check,
        "git": git_check,
        "docker": docker_check,
        "env": env_check,
    }
    all_issues: list[str] = []
    all_warnings: list[str] = []
    for ck in checks.values():
        all_issues.extend(ck.get("issues", []))
        all_warnings.extend(ck.get("warnings", []))

    healthy = len(all_issues) == 0
    payload = {
        "ok": healthy,
        "dest": str(dest),
        "checks": checks,
        "issues": all_issues,
        "warnings": all_warnings,
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if healthy else 1

    tag_map = {"ok": "[OK]", "warn": "[WARN]", "fail": "[FAIL]"}
    label_map = {
        "manifest": "清单与同步",
        "plugins": "插件契约与同步",
        "governance": "治理门禁",
        "git": "Git 与 Hook",
        "docker": "Docker CLI",
        "env": ".docker/.env 配置",
    }
    print(f"=== awkit doctor: {dest} ===")
    for key, ck in checks.items():
        print(f"  {tag_map.get(ck['status'], '[INFO]'):<6} {label_map[key]}: {ck['message']}")
    if all_warnings:
        print("\n[WARN] 建议改进项:")
        for w in all_warnings:
            print(f"  - {w}")
    if all_issues:
        print("\n[FAIL] 发现阻断性问题:")
        for iss in all_issues:
            print(f"  - {iss}")
        return 1
    print(f"\n[OK] 项目健康检查通过（问题=0, 提醒={len(all_warnings)}）。")
    return 0


def _cmd_plugin_list(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin list", description="列出内置可用插件及（若位于项目内）当前项目已安装插件")
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    args = ap.parse_args(argv)

    dest = args.dest.resolve()
    builtin = discover_builtin_plugins()
    is_project = dest.is_dir() and (
        resolve_manifest_path(dest) is not None or (dest / PROJECT_PLUGINS_REL).is_dir()
    )
    installed = discover_project_plugins(dest) if is_project else None
    installed_meta: dict[str, dict[str, str]] = {}
    if is_project:
        mp = resolve_manifest_path(dest)
        if mp is not None:
            try:
                m_obj = json.loads(mp.read_text(encoding="utf-8-sig"))
                if isinstance(m_obj.get("plugins"), dict):
                    installed_meta = m_obj["plugins"]
            except Exception:
                pass

    if args.json:
        payload = {
            "baseline_version": common.parse_kit_version(),
            "dest": str(dest),
            "is_project": is_project,
            "builtin": [
                {
                    "id": pid,
                    "name": pdata.get("name", pid),
                    "version": pdata.get("version", "1.0.0"),
                    "requires_kit": pdata.get("requires_kit", ""),
                    "description": pdata.get("description", ""),
                    "when": (pdata.get("activation") or {}).get("when", "")
                    if isinstance(pdata.get("activation"), dict)
                    else "",
                    "installed": bool(installed is not None and pid in installed),
                }
                for pid, (_, pdata) in builtin.items()
            ],
            "installed": [
                {
                    "id": pid,
                    "name": pdata.get("name", pid),
                    "version": pdata.get("version", "1.0.0"),
                    "source": installed_meta.get(pid, {}).get("source", "builtin" if pid in builtin else "local"),
                    "description": pdata.get("description", ""),
                    "when": (pdata.get("activation") or {}).get("when", "")
                    if isinstance(pdata.get("activation"), dict)
                    else "",
                }
                for pid, (_, pdata) in (installed or {}).items()
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(format_plugins_list(builtin, installed, installed_meta))
    return 0


def _cmd_plugin_add(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin add", description="向派生项目安装内置插件或本地插件目录")
    ap.add_argument("spec", help="内置插件 ID（如 report-cn）或本地插件目录路径")
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--force", action="store_true", help="若插件已存在则强制覆盖重装")
    args = ap.parse_args(argv)

    try:
        pid, info = install_plugin(args.dest, args.spec, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    sync = info["sync"]
    dest_res = args.dest.resolve()
    print(f"[OK] 已安装插件 `{pid}` (v{info['version']}, source={info['source']}) -> {dest_res / PROJECT_PLUGINS_REL / pid}")
    if sync["written_skills"]:
        print(f"  - 已同步技能存根: {', '.join(sync['written_skills'])}")
    if sync["compose_updated"]:
        print(
            f"  - 已更新 {COMPOSE_REL} 插件编排区块"
            f" (box_base_image={sync.get('box_base_image') or '-'}, include={sync['compose_includes']})"
        )
    if sync["copied_seeds"]:
        print(f"  - 已生成种子文件: {', '.join(sync['copied_seeds'])}")
    if sync["log_tags_added"]:
        print(f"  - 已合并日志标签: {', '.join(sync['log_tags_added'])}")
    if sync.get("env_updated"):
        print(f"  - 已同步本机环境配置: {DOCKER_ENV_REL}")

    dinfo = info.get("docker_info") or {}
    has_compose = (dest_res / COMPOSE_REL).is_file()
    if has_compose:
        if dinfo.get("affects_docker"):
            compose_cmd = f"docker compose -f {COMPOSE_REL}"
            base_img = common.parse_base_image(dest_res / COMPOSE_REL)
            docker_bin = shutil.which("docker")
            svc_by_img: dict[str, str] = {}
            for item in dinfo.get("base_services") or []:
                img = item.get("image", "")
                if img and img not in svc_by_img:
                    svc_by_img[img] = item.get("service", "")

            next_steps: list[str] = []
            base_present: bool | None = None

            def _is_base_present() -> bool:
                nonlocal base_present
                if base_present is None:
                    base_present = bool(docker_bin and _docker_image_present(docker_bin, base_img))
                return base_present

            plug_bimg = str(dinfo.get("base_image") or "").strip()
            checked_imgs: set[str] = set()
            if plug_bimg and plug_bimg != base_img:
                checked_imgs.add(plug_bimg)
                plug_present = bool(docker_bin and _docker_image_present(docker_bin, plug_bimg))
                if not plug_present:
                    plug_svc = svc_by_img.get(plug_bimg, "")
                    if plug_svc:
                        build_cmds: list[str] = []
                        if not _is_base_present():
                            build_cmds.append(f"{compose_cmd} --profile base build base-image")
                        build_cmds.append(f"{compose_cmd} --profile base build {plug_svc}")
                        next_steps.append(f"构建基础镜像（仅本机首次需要）: {' && '.join(build_cmds)}")
                    else:
                        next_steps.append(f"先构建或拉取插件所需基础镜像 `{plug_bimg}`")
            for item in dinfo.get("base_services") or []:
                img = str(item.get("image") or "").strip()
                svc = str(item.get("service") or "").strip()
                if not img or not svc or img == base_img or img in checked_imgs:
                    continue
                checked_imgs.add(img)
                if not (docker_bin and _docker_image_present(docker_bin, img)):
                    build_cmds = []
                    if not _is_base_present():
                        build_cmds.append(f"{compose_cmd} --profile base build base-image")
                    build_cmds.append(f"{compose_cmd} --profile base build {svc}")
                    next_steps.append(f"构建基础镜像（仅本机首次需要）: {' && '.join(build_cmds)}")
            next_steps.append(f"重建并启动容器: {compose_cmd} up -d --build")
            print("[INFO] 容器生效下一步:")
            for idx, step in enumerate(next_steps, 1):
                print(f"  {idx}) {step}")
    else:
        host_steps: list[str] = []
        if dinfo.get("has_pkg_deps") and (dest_res / PROJECT_PLUGINS_REL / pid / "requirements.txt").is_file():
            host_steps.append(
                f"在项目独立虚拟环境中安装插件 Python 依赖: pip install -r {PROJECT_PLUGINS_REL}/{pid}/requirements.txt"
            )
        if dinfo.get("base_image") or dinfo.get("compose_file") or dinfo.get("base_services"):
            host_steps.append(
                "本机模式下该插件的纯标准库质检与工具可直接使用；如需启用完整容器工具链，可随时执行: awkit upgrade --dest . --docker"
            )
        if pid == "remote-docker":
            host_steps.append(
                "如需本机 .docker/compose.yml 与 .docker/.env 配合远程编排，可执行: awkit upgrade --dest . --docker"
            )
        if host_steps:
            print("[INFO] 本机模式后续提示:")
            for idx, step in enumerate(host_steps, 1):
                print(f"  {idx}) {step}")
    return 0


def _cmd_plugin_remove(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin remove", description="从派生项目卸载已安装插件")
    ap.add_argument("plugin_id", help="待卸载的插件 ID")
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--force", action="store_true", help="即使插件目录存在本地改动也强制卸载")
    args = ap.parse_args(argv)

    try:
        res = remove_plugin(args.dest, args.plugin_id, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    sync = res["sync"]
    print(f"[OK] 已卸载插件 `{res['id']}`")
    if sync["removed_skills"]:
        print(f"  - 已清理技能存根: {', '.join(sync['removed_skills'])}")
    if sync["compose_updated"]:
        print(
            f"  - 已更新 {COMPOSE_REL} 插件编排区块"
            f" (box_base_image={sync.get('box_base_image') or '-'}, include={sync['compose_includes']})"
        )
    if res["preserved_seeds"]:
        print(f"  - [INFO] 已保留项目种子文件（如需清理请手动移除）: {', '.join(res['preserved_seeds'])}")
    if sync.get("env_updated"):
        print(f"  - 已同步本机环境配置: {DOCKER_ENV_REL}")
    dinfo = res.get("docker_info") or {}
    if (args.dest.resolve() / COMPOSE_REL).is_file() and (
        sync["compose_updated"] or dinfo.get("has_pkg_deps") or dinfo.get("affects_docker")
    ):
        print(
            f"[INFO] 提示: 请运行 docker compose -f {COMPOSE_REL} up -d --build 重建 box 容器"
            "（若存在 .docker/requirements.lock 请先刷新或移除旧锁）。"
        )
    return 0


def _cmd_plugin_new(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin new",
        description="按 Plugin Contract v1 快速生成自定义插件脚手架",
    )
    ap.add_argument("plugin_id", help="新插件 ID（小写字母/数字/_/-，长度 1-40）")
    ap.add_argument("--dest", default=Path("."), type=Path, help="输出根目录或目标派生项目目录（默认当前目录）")
    ap.add_argument("--name", default="", help="可选：插件展示名称（默认同 plugin_id）")
    ap.add_argument("--with-check", action="store_true", help="生成示例质检模块 checks/check_<id>.py")
    ap.add_argument("--with-hook", action="store_true", help="生成示例运行时钩子 scripts/hook_<id>.py（接入 ai_src/hook_bus.py）")
    ap.add_argument("--with-docker", action="store_true", help="生成容器增量 Python 依赖文件 requirements.txt")
    ap.add_argument("--install", action="store_true", help="直接生成到 <dest>/ai_plugins/<id>/ 并在派生项目中同步技能与清单")
    args = ap.parse_args(argv)

    try:
        res = scaffold_new_plugin(
            args.plugin_id,
            args.dest,
            name=args.name,
            with_check=args.with_check,
            with_hook=args.with_hook,
            with_docker=args.with_docker,
            install=args.install,
        )
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 已生成插件骨架 `{res['id']}` (v{res['version']}) -> {res['path']}")
    print(f"  - 文件: {', '.join(res['files'])}")
    if res["installed"]:
        sync = res["sync"] or {}
        print("  - 已安装至项目 ai_plugins/ 并登记至 ai_docs/.kit-manifest.json (source=local)")
        if sync.get("written_skills"):
            print(f"  - 已同步技能存根: {', '.join(sync['written_skills'])}")
    return 0


def _cmd_plugin_validate(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin validate", description="按 Plugin Contract v1 校验插件目录")
    ap.add_argument("dir", type=Path, help="待校验的插件目录路径")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出校验结果")
    args = ap.parse_args(argv)

    target = args.dir.resolve()
    pdata, errs = validate_plugin_dir(target)
    ok = pdata is not None and not errs
    digest = sha256_dir(target) if ok else ""

    if args.json:
        payload = {
            "ok": ok,
            "path": str(target),
            "id": pdata["id"] if pdata else target.name,
            "version": pdata.get("version", "") if pdata else "",
            "digest": digest,
            "errors": errs,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if not ok:
        print(f"[FAIL] 插件契约校验未通过: {target}", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    assert pdata is not None
    print(f"[OK] 插件契约校验通过: {pdata['id']} (v{pdata['version']}, digest={digest[:12]})")
    return 0


def _cmd_plugin_sync(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin sync",
        description=f"扫描 ai_plugins/* 并同步技能存根、{COMPOSE_REL} 插件编排区块与缺失种子",
    )
    ap.add_argument("--dest", default=Path("."), type=Path, help="目标派生项目目录（默认当前目录）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出同步结果")
    args = ap.parse_args(argv)

    dest = args.dest.resolve()
    if not dest.is_dir():
        print(f"[FAIL] 目标项目目录不存在: {dest}", file=sys.stderr)
        return 1

    res = sync_project_plugins(dest)
    ok = not res["errors"]
    if args.json:
        print(json.dumps({"ok": ok, "dest": str(dest), **res}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if not ok:
        print(f"[FAIL] 插件同步发现契约或冲突错误 ({dest}):", file=sys.stderr)
        for e in res["errors"]:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print(f"[OK] 插件宿主同步完成 ({dest}): plugins={res['plugins'] or ['none']}")
    if res["written_skills"]:
        print(f"  - 写入/更新技能存根: {', '.join(res['written_skills'])}")
    if res["removed_skills"]:
        print(f"  - 清理过期技能存根: {', '.join(res['removed_skills'])}")
    if res["compose_updated"]:
        print(
            f"  - 更新 {COMPOSE_REL} 插件编排区块"
            f" (box_base_image={res.get('box_base_image') or '-'}, include={res['compose_includes']})"
        )
    if res["copied_seeds"]:
        print(f"  - 补齐缺失种子文件: {', '.join(res['copied_seeds'])}")
    if res["log_tags_added"]:
        print(f"  - 合并日志标签: {', '.join(res['log_tags_added'])}")
    if res.get("env_updated"):
        print(f"  - 同步本机环境配置: {DOCKER_ENV_REL}")
    return 0


def _cmd_plugin(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin",
        description="管理自包含插件（list / add / remove / new / validate / sync）",
    )
    sub = ap.add_subparsers(dest="subcommand", metavar="<subcommand>")
    sub.add_parser("list", add_help=False, help="列出内置可用插件与当前项目已安装插件")
    sub.add_parser("add", add_help=False, help="安装内置插件或本地插件目录至 ai_plugins/<id>/")
    sub.add_parser("remove", add_help=False, help="卸载 ai_plugins/<id>/ 并清理宿主存根")
    sub.add_parser("new", add_help=False, help="按 Plugin Contract v1 生成自定义插件脚手架")
    sub.add_parser("validate", add_help=False, help="按 Plugin Contract v1 校验插件目录")
    sub.add_parser("sync", add_help=False, help=f"同步 ai_plugins/* 到技能存根与 {COMPOSE_REL} 插件编排区块")

    if not argv:
        ap.print_help()
        return 0

    sub_handlers = {
        "list": _cmd_plugin_list,
        "add": _cmd_plugin_add,
        "remove": _cmd_plugin_remove,
        "new": _cmd_plugin_new,
        "validate": _cmd_plugin_validate,
        "sync": _cmd_plugin_sync,
    }
    subcmd = argv[0]
    if subcmd in sub_handlers:
        return sub_handlers[subcmd](argv[1:])

    ap.parse_args(argv)
    ap.print_help()
    return 1


def build_parser() -> argparse.ArgumentParser:
    epilog = (
        "常见场景速查（人类与 AI 通用）：\n"
        "  1. 查看所有内置插件 ID 与简介：\n"
        "       awkit plugin list\n"
        "  2. 新建项目（若目录已有旧文件需先归档至 legacy/，追加 --archive-existing；纯本机免容器追加 --no-docker）：\n"
        "       awkit init --dest <目录> --name <项目名> --plugins <逗号分隔ID|all|none> [--archive-existing] [--no-docker]\n"
        "  3. 存量目录原地接管（不挪动原有文件）或平滑升级基线：\n"
        "       awkit upgrade --dest <目录> --adopt [--docker]\n"
        "       awkit plugin add <插件ID> --dest <目录>\n"
        "  4. 应用模板后的标准下一步（进入目标项目根目录执行）：\n"
        "       python ai_src/lint.py --sync-plugins   # 生成本机 .docker/.env 并打印定制 Docker 一行启动命令\n"
        "       python ai_src/lint.py --brief          # 查看开工快照与已安装插件路由\n"
        "\n"
        "提示：各子命令均支持 --help 与 --dry-run（预演不落盘）。"
    )
    ap = argparse.ArgumentParser(
        prog="awkit",
        description="Agent Workspace Kit 统一短命令 CLI（派生、升级、同步检查、跨项目扫描、健康诊断与插件管理）",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("-V", "--version", action="store_true", help="显示当前模板基线版本与提交号")
    sub = ap.add_subparsers(dest="command", metavar="<command>")
    sub.add_parser("init", add_help=False, help="派生新业务项目（支持 --plugins / --no-docker / --archive-existing）")
    sub.add_parser("upgrade", add_help=False, help="升级派生项目模板基线、接管存量目录（--adopt）或补装 Docker（--docker）")
    sub.add_parser("check", add_help=False, help="检查项目与模板基线同步状态（--dest 默认 .）")
    sub.add_parser("scan", add_help=False, help="递归扫描目录下的派生项目并汇总同步状态")
    sub.add_parser("doctor", add_help=False, help="综合项目健康检查（清单/插件/治理/Git/Docker/.docker/.env）")
    sub.add_parser("plugin", add_help=False, help="插件管理（list / add / remove / new / validate / sync）")
    return ap


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    if not raw_argv:
        ap.print_help()
        return 0

    handlers = {
        "init": _cmd_init,
        "upgrade": _cmd_upgrade,
        "check": _cmd_check,
        "scan": _cmd_scan,
        "doctor": _cmd_doctor,
        "plugin": _cmd_plugin,
    }
    cmd = raw_argv[0]
    if cmd in handlers:
        return handlers[cmd](raw_argv[1:])

    args = ap.parse_args(raw_argv)
    if args.version:
        print(f"awkit v{common.parse_kit_version()} ({common.get_kit_commit()})")
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
