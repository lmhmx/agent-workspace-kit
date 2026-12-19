#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent Workspace Kit 统一短命令 CLI（awkit，零第三方依赖）。

用法示例：
    awkit init --dest ../my_proj --name my_proj --plugins sci-compute,report-cn
    awkit upgrade --dest . --check --diff
    awkit scan .. --max-depth 4
    awkit doctor --dest .
    awkit brief
    awkit lint
    awkit plugin list
    awkit plugin add report-cn --dest .
    awkit docker build --dest .
    awkit run --list
    awkit hook install git
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import common, creator, diagnostics, docker_images, hook_bus, lint, plugin_runtime, upgrader, verify
from .common import (
    configure_stdio,
    is_in_container,
    resolve_default_dest,
    resolve_manifest_path,
)
from .diagnostics import SCAN_SKIP_DIRS, discover_derived_projects as _discover_derived_projects
from .plugin_runtime import COMPOSE_REL, DOCKER_ENV_REL, sha256_dir
from .plugins import (
    PROJECT_PLUGINS_REL,
    collect_project_python_deps,
    discover_builtin_plugins,
    export_plugin_file,
    format_plugins_list,
    install_plugin,
    list_project_plugin_tools,
    remove_plugin,
    resolve_target_python,
    run_plugin_tool,
    scaffold_new_plugin,
    show_plugin_doc,
    sync_project_plugins,
    validate_plugin_dir,
)


def _cmd_init(argv: list[str]) -> int:
    return creator.main(argv, prog="awkit init", configure_io=False)


def _cmd_upgrade(argv: list[str]) -> int:
    return upgrader.main(argv, prog="awkit upgrade", default_dest=Path("."), configure_io=False)


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def _fmt_row(cols: list[str]) -> str:
        return "  ".join(c.ljust(widths[i]) for i, c in enumerate(cols))

    lines = [_fmt_row(headers), "  ".join("-" * w for w in widths)]
    lines.extend(_fmt_row(row) for row in rows)
    return "\n".join(lines)


def _cmd_scan(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit scan",
        description="递归扫描指定目录下的派生项目并汇总版本、插件与同步状态（可选 --upgrade 批量安全升级无冲突项目）",
    )
    ap.add_argument("dir", nargs="?", type=Path, default=Path("."), help="扫描根目录（默认当前目录）")
    ap.add_argument("--max-depth", type=int, default=4, help="最大递归深度（默认 4）")
    ap.add_argument("--upgrade", action="store_true", help="自动批量升级所有无本地冲突的 out_of_sync 派生项目（有冲突项目安全跳过）")
    ap.add_argument("--dry-run", action="store_true", help="配合 --upgrade 仅预览批量升级计划，不实际落盘")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出扫描结果")
    args = ap.parse_args(argv)

    if args.max_depth < 0:
        print("[FAIL] --max-depth 不能小于 0", file=sys.stderr)
        return 1
    scan_root = args.dir.resolve()
    if not scan_root.is_dir():
        print(f"[FAIL] 扫描目录不存在: {scan_root}", file=sys.stderr)
        return 1

    payload = diagnostics.scan_projects(
        scan_root, max_depth=args.max_depth, upgrade=args.upgrade, dry_run=args.dry_run
    )
    batch_summary = payload.get("batch_summary", {"failed": 0})
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if batch_summary.get("failed", 0) > 0 else 0

    baseline = payload["baseline_version"]
    records = payload["projects"]
    summary = payload["summary"]
    print(f"=== 派生项目扫描 (基线 v{baseline}, 根目录: {scan_root}) ===")
    if not records:
        print(f"未在 {scan_root}（max_depth={args.max_depth}）下发现派生项目。")
        return 0

    headers = ["NAME", "PATH", "MODE", "VERSION", "PLUGINS", "UPGRADE_STATUS", "SYNC"]
    if args.upgrade:
        headers.append("BATCH")
    table_rows: list[list[str]] = []
    for rec in records:
        kv = rec["kit_version"] or "unknown"
        ver_disp = f"v{kv}" if kv == baseline else f"v{kv} -> v{baseline}"
        plugs_disp = ",".join(rec["plugins"]) if rec["plugins"] else "-"
        row = [rec["name"], rec["path"], rec["mode"], ver_disp, plugs_disp, rec["upgrade_status"], rec["sync_status"]]
        if args.upgrade:
            row.append(str(rec.get("batch_action", "none")))
        table_rows.append(row)
    print(_format_table(headers, table_rows))
    print(
        f"\n共发现 {len(records)} 个派生项目: "
        f"ok={summary['ok']}, out_of_sync={summary['out_of_sync']}, pending_merge={summary['pending_merge']}"
    )
    if args.upgrade:
        print(
            f"批量升级结果{' (dry-run)' if args.dry_run else ''}: "
            f"upgraded={batch_summary['upgraded']}, would_upgrade={batch_summary['would_upgrade']}, "
            f"skipped_conflict={batch_summary['skipped_conflict']}, failed={batch_summary['failed']}"
        )
    return 1 if batch_summary.get("failed", 0) > 0 else 0


def _cmd_doctor(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit doctor",
        description="对派生项目执行综合健康诊断（清单同步、插件契约与同步、治理门禁、Git/Hook、Docker CLI、.docker/.env）",
    )
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出诊断结果")
    args = ap.parse_args(argv)

    dest = resolve_default_dest(args.dest)
    if not dest.is_dir():
        err_msg = f"目标项目目录不存在: {dest}"
        if args.json:
            print(json.dumps({"ok": False, "dest": str(dest), "checks": {}, "issues": [err_msg], "warnings": []}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {err_msg}", file=sys.stderr)
        return 1

    payload = diagnostics.run_doctor(dest)
    healthy = payload["ok"]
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
    for key, ck in payload["checks"].items():
        print(f"  {tag_map.get(ck['status'], '[INFO]'):<6} {label_map[key]}: {ck['message']}")
    if payload["warnings"]:
        print("\n[WARN] 建议改进项:")
        for w in payload["warnings"]:
            print(f"  - {w}")
    if payload["issues"]:
        print("\n[FAIL] 发现阻断性问题:")
        for iss in payload["issues"]:
            print(f"  - {iss}")
        return 1
    print(f"\n[OK] 项目健康检查通过（问题=0, 提醒={len(payload['warnings'])}）。")
    return 0


def _cmd_plugin_list(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin list", description="列出内置可用插件及（若位于项目内）当前项目已安装插件")
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    args = ap.parse_args(argv)

    dest = resolve_default_dest(args.dest)
    builtin = discover_builtin_plugins()
    is_project = dest.is_dir() and (
        resolve_manifest_path(dest) is not None
        or (dest / ".awkit" / "config.json").is_file()
        or (dest / PROJECT_PLUGINS_REL).is_dir()
    )
    installed: dict[str, tuple[Path, dict[str, Any]]] | None = None
    installed_meta: dict[str, dict[str, str]] = {}
    plugin_errs: dict[str, list[str]] = {}
    if is_project:
        active_map, plugin_errs = plugin_runtime.discover_active_plugins(dest, common.PLUGINS_DIR)
        installed = {pid: (pdir, pdata) for pid, (pdir, pdata, _) in active_map.items()}
        for pid, (_, _, src_kind) in active_map.items():
            installed_meta[pid] = {"source": src_kind}

    if args.json:
        payload: dict[str, Any] = {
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
            "errors": plugin_errs,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if plugin_errs else 0

    print(format_plugins_list(builtin, installed))
    if plugin_errs:
        for k, errs in sorted(plugin_errs.items()):
            print(f"[WARN] 插件 {k} 校验失败: {'; '.join(errs)}", file=sys.stderr)
        return 1
    return 0


def _cmd_plugin_add(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin add", description="向派生项目启用内置插件或安装本地插件目录")
    ap.add_argument("spec", help="内置插件 ID（如 report-cn）或本地插件目录路径")
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--force", action="store_true", help="若插件已存在则强制覆盖重装")
    ap.add_argument("--skills", action="store_true", help="同步导出 .agents/skills/ 技能存根")
    ap.add_argument("--build-image", action="store_true", help="安装后在宿主机构建插件所需的共享基础镜像")
    args = ap.parse_args(argv)

    dest_res = resolve_default_dest(args.dest)
    try:
        pid, info = install_plugin(dest_res, args.spec, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    sync = info["sync"]
    if args.skills:
        sync = sync_project_plugins(dest_res, sync_skills=True)
    if info["source"] == "builtin":
        print(f"[OK] 已启用内置插件 `{pid}` (v{info['version']}) -> .awkit/config.json (enabled_plugins)")
    else:
        print(f"[OK] 已安装本地插件 `{pid}` (v{info['version']}) -> {dest_res / PROJECT_PLUGINS_REL / pid}")
    if sync.get("skills_written"):
        print(f"  - 已同步技能存根: {', '.join(sync['skills_written'])}")
    if sync.get("compose_updated"):
        print(f"  - 已更新 {COMPOSE_REL} 插件编排区块 (box_base_image={sync.get('box_base_image') or '-'})")
    if sync.get("deps_updated"):
        print(f"  - 已更新依赖文件插件区块: {', '.join(sync['deps_updated'])}")
    if sync.get("seeds_copied"):
        print(f"  - 已生成种子文件: {', '.join(sync['seeds_copied'])}")
    if sync.get("log_tags_added"):
        print(f"  - 已合并日志标签: {', '.join(sync['log_tags_added'])}")
    if sync.get("docker_env_updated"):
        print(f"  - 已同步本机环境配置: {DOCKER_ENV_REL}")

    has_compose = (dest_res / COMPOSE_REL).is_file()
    affects_docker = bool(sync.get("compose_updated") or sync.get("deps_updated") or args.build_image)
    if has_compose and affects_docker:
        if args.build_image:
            rc_img = docker_images.cmd_build_image(dest=dest_res, targets=[])
            if rc_img != 0:
                return rc_img
        if not is_in_container():
            compose_cmd = f"docker compose -f {COMPOSE_REL}"
            registry = docker_images.collect_base_images(dest_res)
            try:
                required_specs = docker_images.required_images_for_project(dest_res, registry)
            except ValueError as exc:
                print(f"[WARN] 基础镜像依赖链提示: {exc}", file=sys.stderr)
                required_specs = []
            missing = [
                spec.name for spec in required_specs
                if docker_images.docker_image_exists(spec.image) is False
            ]
            print("[INFO] 容器生效下一步:")
            step = 1
            if missing:
                print(f"  {step}) 构建所需基础镜像（仅本机首次需要）: awkit docker build {' '.join(missing)} --dest .")
                step += 1
            print(f"  {step}) 重建并启动容器: {compose_cmd} up -d --build")
        else:
            print(
                f"[WARN] 当前运行在容器内，{COMPOSE_REL} 或容器依赖已更新；"
                f"请回到宿主机执行 `awkit plugin sync && docker compose -f {COMPOSE_REL} up -d --build`（或 Rebuild Container）使其生效。"
            )
    elif not has_compose:
        print(f"[INFO] 本机模式：可通过 `awkit plugin show {pid}` 查看插件说明或用 `awkit run --list` 查看可用工具。")
    return 0


def _cmd_plugin_remove(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin remove", description="从派生项目卸载已安装插件")
    ap.add_argument("plugin_id", help="待卸载的插件 ID")
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--force", action="store_true", help="即使插件目录存在本地改动也强制卸载")
    args = ap.parse_args(argv)

    dest_res = resolve_default_dest(args.dest)
    try:
        res = remove_plugin(dest_res, args.plugin_id, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    sync = res["sync"]
    print(f"[OK] 已卸载/禁用插件 `{res['removed']}`")
    if res.get("overrides_preserved"):
        print(f"  - 已保留项目单文件覆写目录 {PROJECT_PLUGINS_REL}/{res['removed']}/（如需一并删除请传 --force）")
    if sync.get("skills_removed"):
        print(f"  - 已清理技能存根: {', '.join(sync['skills_removed'])}")
    if sync.get("compose_updated"):
        print(f"  - 已更新 {COMPOSE_REL} 插件编排区块 (box_base_image={sync.get('box_base_image') or '-'})")
    if sync.get("deps_updated"):
        print(f"  - 已更新依赖文件插件区块: {', '.join(sync['deps_updated'])}")
    if sync.get("docker_env_updated"):
        print(f"  - 已同步本机环境配置: {DOCKER_ENV_REL}")
    if (dest_res / COMPOSE_REL).is_file() and (
        sync.get("compose_updated") or sync.get("deps_updated")
    ):
        if is_in_container():
            print(f"[WARN] 当前运行在容器内，请回到宿主机执行 `awkit plugin sync && docker compose -f {COMPOSE_REL} up -d --build` 重建容器。")
        else:
            print(f"[INFO] 提示: 请运行 docker compose -f {COMPOSE_REL} up -d --build 重建 box 容器。")
    return 0


def _cmd_plugin_new(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin new",
        description="按 Plugin Contract v1 快速生成自定义插件脚手架",
    )
    ap.add_argument("plugin_id", help="新插件 ID（小写字母/数字/_/-，长度 1-40）")
    ap.add_argument("--dest", default=None, type=Path, help="输出根目录或目标派生项目目录（默认当前目录，--install 时自动向上寻根）")
    ap.add_argument("--name", default="", help="可选：插件展示名称（默认同 plugin_id）")
    ap.add_argument("--with-check", action="store_true", help="生成示例质检模块 checks/check_<id>.py")
    ap.add_argument("--with-hook", action="store_true", help="生成示例运行时钩子 scripts/hook_<id>.py（接入 awkit hook）")
    ap.add_argument("--with-docker", action="store_true", help="生成容器增量 Python 依赖文件 requirements.txt")
    ap.add_argument("--install", action="store_true", help="直接生成到 <dest>/.awkit/plugins/<id>/ 并在派生项目中同步宿主配置与清单")
    args = ap.parse_args(argv)

    eff_dest = resolve_default_dest(args.dest) if args.install else (args.dest or Path(".")).resolve()
    try:
        res = scaffold_new_plugin(
            args.plugin_id,
            eff_dest,
            name=args.name,
            with_check=args.with_check,
            with_hook=args.with_hook,
            with_docker=args.with_docker,
            install=args.install,
        )
    except (ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 已生成插件骨架 `{res.get('plugin_id', res.get('id', ''))}` -> {res.get('plugin_dir', res.get('path', ''))}")
    print(f"  - 文件: {', '.join(res['files'])}")
    if res["installed"]:
        sync = res["sync"] or {}
        print(f"  - 已安装至项目 {PROJECT_PLUGINS_REL}/")
        if sync.get("skills_written"):
            print(f"  - 已同步技能存根: {', '.join(sync['skills_written'])}")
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
        description=f"同步活跃插件依赖、{COMPOSE_REL} 插件编排区块与缺失种子（可选 --skills 导出存根）",
    )
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--skills", action="store_true", help="同时导出 .agents/skills/ 技能存根")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出同步结果")
    args = ap.parse_args(argv)

    dest = resolve_default_dest(args.dest)
    if not dest.is_dir():
        print(f"[FAIL] 目标项目目录不存在: {dest}", file=sys.stderr)
        return 1

    res = sync_project_plugins(dest, sync_skills=args.skills)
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
    if res.get("skills_written"):
        print(f"  - 写入/更新技能存根: {', '.join(res['skills_written'])}")
    if res.get("skills_removed"):
        print(f"  - 清理过期技能存根: {', '.join(res['skills_removed'])}")
    if res.get("compose_updated"):
        print(f"  - 更新 {COMPOSE_REL} 插件编排区块 (box_base_image={res.get('box_base_image') or '-'})")
    if res.get("deps_updated"):
        print(f"  - 更新依赖文件插件区块: {', '.join(res['deps_updated'])}")
    if res.get("seeds_copied"):
        print(f"  - 补齐缺失种子文件: {', '.join(res['seeds_copied'])}")
    if res.get("log_tags_added"):
        print(f"  - 合并日志标签: {', '.join(res['log_tags_added'])}")
    if res.get("docker_env_updated"):
        print(f"  - 同步本机环境配置: {DOCKER_ENV_REL}")
    bootstrap = res.get("docker_bootstrap")
    if isinstance(bootstrap, dict):
        st = bootstrap.get("status", "")
        rec_cmd = bootstrap.get("recommended_command", "")
        if st == "ready" and rec_cmd:
            print(f"[DOCKER] 本机已具备所需基础镜像，可直接启动：\n  {rec_cmd}")
        elif st == "missing_base_images":
            missing_str = ", ".join(bootstrap.get("missing_images") or [])
            print(f"[DOCKER] 本机缺少基础镜像 ({missing_str})，请先在宿主机构建：\n  {rec_cmd}")
        elif st == "docker_cli_unavailable":
            print("[DOCKER] 未检测到本机 docker 命令；安装 Docker 后可按 .docker/README.md 构建并启动容器。")
        elif st == "remote":
            print("[DOCKER] 当前为 remote-ssh 模式，请在远程服务器原位构建并启动容器。")
        elif st == "invalid_image_chain":
            print(f"[WARN] 基础镜像依赖链配置异常: {bootstrap.get('error', '')}", file=sys.stderr)
    return 0


def _cmd_plugin_show(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin show", description="查看插件使用说明 (SKILL.md) 或其他文件")
    ap.add_argument("plugin_id", help="插件 ID")
    ap.add_argument("file", nargs="?", default=None, help="可选：插件内相对路径（默认 SKILL.md）")
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--list", action="store_true", help="列出该插件内的全部文件及项目覆盖状态")
    args = ap.parse_args(argv)
    dest = resolve_default_dest(args.dest)
    try:
        out = show_plugin_doc(dest, args.plugin_id, rel_file=args.file, list_files=args.list)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(out)
    return 0


def _cmd_plugin_export(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit plugin export", description="导出内置插件文件至 .awkit/plugins/<id>/ 进行单文件覆盖")
    ap.add_argument("plugin_id", help="插件 ID")
    ap.add_argument("file", help="插件内相对路径（如 checks/terms/general.json）")
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--force", action="store_true", help="若目标覆盖文件已存在则强制覆盖")
    args = ap.parse_args(argv)
    dest = resolve_default_dest(args.dest)
    try:
        out_path = export_plugin_file(dest, args.plugin_id, args.file, force=args.force)
    except (FileNotFoundError, FileExistsError, ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(f"[OK] 已导出至 {out_path}")
    return 0


def _cmd_plugin_deps(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin deps",
        description="汇总、导出或在当前 Python 虚拟环境中安装活跃插件声明的 Python 依赖（兼容本机 --no-docker 与容器模式）",
    )
    ap.add_argument("--dest", default=None, type=Path, help="目标派生项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("-o", "--out", default=None, type=Path, help="将插件依赖受管区块写入/合并到指定 requirements.txt 文件")
    ap.add_argument("--install", action="store_true", help="在目标项目虚拟环境 ($VIRTUAL_ENV / .venv) 或指定解释器中安装插件依赖")
    ap.add_argument("--python", default=None, type=Path, help="可选：显式指定用于 --install 的目标 Python 解释器路径")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出汇总结果")
    args = ap.parse_args(argv)

    dest = resolve_default_dest(args.dest)
    try:
        dep_lines, pkg_specs = collect_project_python_deps(dest)
        target_py = resolve_target_python(dest, args.python)
    except (ValueError, FileNotFoundError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "dest": str(dest), "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    out_written: str | None = None
    if args.out is not None:
        out_fp = args.out if args.out.is_absolute() else (dest / args.out)
        old_txt = out_fp.read_text(encoding="utf-8-sig") if out_fp.is_file() else "# 项目 Python 依赖清单\n"
        new_txt = plugin_runtime.apply_dep_file_plugin_block(old_txt, dep_lines)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        out_fp.write_text(new_txt, encoding="utf-8", newline="\n")
        out_written = str(out_fp.resolve())

    installed_rc = 0
    if args.install and pkg_specs:
        if args.json:
            res = subprocess.run(
                [target_py, "-m", "pip", "install", *pkg_specs],
                cwd=str(dest),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        else:
            res = subprocess.run([target_py, "-m", "pip", "install", *pkg_specs], cwd=str(dest), check=False)
        installed_rc = res.returncode
        if installed_rc != 0:
            if args.json:
                err_out = ((res.stderr or "") + "\n" + (res.stdout or "")).strip()[-800:]
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "dest": str(dest),
                            "python": target_py,
                            "packages": pkg_specs,
                            "exit_code": installed_rc,
                            "error": err_out,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            return installed_rc

    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dest": str(dest),
                    "python": target_py,
                    "lines": dep_lines,
                    "packages": pkg_specs,
                    "out_file": out_written,
                    "installed": bool(args.install),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if out_written:
        print(f"[OK] 已将插件 Python 依赖区块写入: {out_written}（共 {len(pkg_specs)} 项依赖）")
    if args.install:
        if pkg_specs:
            print(f"[OK] 已在目标 Python 环境 ({target_py}) 中安装 {len(pkg_specs)} 项插件依赖。")
        else:
            print("[INFO] 当前活跃插件未声明额外 Python 依赖。")
    if not out_written and not args.install:
        if dep_lines:
            print("\n".join(dep_lines))
        else:
            print("# (当前活跃插件未声明额外 Python 依赖)")
    return 0


def _cmd_plugin(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit plugin",
        description="管理自包含插件（list / add / remove / show / export / deps / new / validate / sync）",
    )
    sub = ap.add_subparsers(dest="subcommand", metavar="<subcommand>")
    sub.add_parser("list", add_help=False, help="列出内置可用插件与当前项目已启用插件")
    sub.add_parser("add", add_help=False, help="启用内置插件或安装本地插件目录")
    sub.add_parser("remove", add_help=False, help="禁用/卸载插件并清理宿主存根")
    sub.add_parser("show", add_help=False, help="输出插件 SKILL.md 或指定文件内容")
    sub.add_parser("export", add_help=False, help="导出内置插件文件到 .awkit/plugins/<id>/ 用于项目定制覆盖")
    sub.add_parser("deps", add_help=False, help="汇总、导出或一键安装活跃插件的 Python 依赖")
    sub.add_parser("new", add_help=False, help="按 Plugin Contract v1 生成自定义插件脚手架")
    sub.add_parser("validate", add_help=False, help="按 Plugin Contract v1 校验插件目录")
    sub.add_parser("sync", add_help=False, help=f"同步活跃插件依赖与 {COMPOSE_REL} 插件编排区块")

    if not argv:
        ap.print_help()
        return 0

    sub_handlers = {
        "list": _cmd_plugin_list,
        "add": _cmd_plugin_add,
        "remove": _cmd_plugin_remove,
        "show": _cmd_plugin_show,
        "export": _cmd_plugin_export,
        "deps": _cmd_plugin_deps,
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


def _cmd_brief(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="awkit brief", description="输出项目开工状态快照（进展、聚焦、插件、任务、Git、容器）")
    ap.add_argument("--dest", default=None, type=Path, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--agents", default=None, type=Path, help="AGENTS.md 路径")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    args = ap.parse_args(argv)
    return lint.run_brief(resolve_default_dest(args.dest), agents=args.agents, as_json=args.json)


def _cmd_lint(argv: list[str]) -> int:
    return lint.main(argv, configure_io=False)


def _cmd_hook(argv: list[str]) -> int:
    return hook_bus.main(argv, configure_io=False)


def _print_plugin_tools_list(dest: Path, as_json: bool) -> int:
    info = list_project_plugin_tools(dest)
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0 if info["ok"] else 1
    tools = info["tools"]
    print(f"=== 活跃插件工具清单 ({len(tools)}) ===")
    if tools:
        for t in tools:
            print(f"  - [{t['plugin']}] {t['scenario']} | `{t['script']}` | {t['summary']} | `{t['usage']}`")
    else:
        print("  - （当前未启用含脚本工具的插件；可通过 `awkit plugin list` 查看可用插件）")
    for pname, errs in sorted(info["plugin_errors"].items()):
        print(f"  [WARN] 插件 {pname} 校验失败: {'; '.join(errs)}", file=sys.stderr)
    return 0 if info["ok"] else 1


def _cmd_run_verify(argv: list[str]) -> int:
    vap = argparse.ArgumentParser(
        prog="awkit run --verify",
        description="按模块名称、Git 改动路径（--changed）或全量（--all）运行 .awkit/config.json 声明的业务验证项",
    )
    vap.add_argument("names", nargs="*", help="要运行的验证项名称（支持空格或逗号分隔，如 unit,sim；省略时列出全部可选项）")
    vap.add_argument("--list", action="store_true", help="列出当前项目声明的业务验证项")
    vap.add_argument("--changed", action="store_true", help="仅运行 paths 命中当前 Git 改动文件的验证项")
    vap.add_argument("--all", dest="run_all", action="store_true", help="运行全部已声明的验证项")
    vap.add_argument("--docker", dest="in_docker", action="store_true", help="在 Docker box 容器内转发执行验证命令")
    vap.add_argument("--dry-run", action="store_true", help="仅预演将执行的验证项与命令，不实际运行")
    vap.add_argument("--json", action="store_true", help="以 JSON 格式输出验证列表或结果")
    vap.add_argument("--dest", default=None, type=Path, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    vargs = vap.parse_args(argv)
    return verify.run_verify(
        resolve_default_dest(vargs.dest),
        names=vargs.names,
        changed=vargs.changed,
        run_all=vargs.run_all,
        list_only=vargs.list,
        in_docker=vargs.in_docker,
        dry_run=vargs.dry_run,
        as_json=vargs.json,
    )


def _cmd_run(argv: list[str]) -> int:
    head_before_sep = argv[: argv.index("--")] if "--" in argv else argv
    if "--verify" in head_before_sep:
        v_idx = argv.index("--verify")
        return _cmd_run_verify(argv[:v_idx] + argv[v_idx + 1 :])

    ap = argparse.ArgumentParser(
        prog="awkit run",
        description="运行活跃插件脚本工具，或经 --verify 按模块运行项目业务验证项",
    )
    ap.add_argument("plugin_id", nargs="?", help="插件 ID（如 changelog / report-cn；省略或传 --list 时列出可用插件工具）")
    ap.add_argument("tool", nargs="?", help="工具脚本名（如 log_tool / tex_to_docx，不含 .py 亦可）")
    ap.add_argument("--list", action="store_true", help="列出当前项目活跃插件声明的全部脚本工具")
    ap.add_argument("--verify", action="store_true", help="切换为按模块业务验证模式（awkit run --verify <name> | --changed | --all | --list）")
    ap.add_argument("--json", action="store_true", help="配合 --list 以 JSON 格式输出插件工具清单")
    ap.add_argument("--dest", default=None, type=Path, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    if "--" in argv:
        idx = argv.index("--")
        head = argv[:idx]
        extra = argv[idx + 1 :]
        args = ap.parse_args(head)
        if args.list or not args.plugin_id:
            return _print_plugin_tools_list(resolve_default_dest(args.dest), as_json=args.json)
        if not args.tool:
            ap.error("运行插件工具时必须同时提供 <plugin_id> 与 <tool>")
        return run_plugin_tool(resolve_default_dest(args.dest), args.plugin_id, args.tool, extra)

    dest: Path | None = None
    list_mode = False
    as_json = False
    pos: list[str] = []
    extra: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if len(pos) < 2 and tok in ("-h", "--help"):
            ap.parse_args(["--help"])
            return 0
        if len(pos) < 2 and tok == "--list":
            list_mode = True
            i += 1
            continue
        if len(pos) < 2 and tok == "--json" and (list_mode or not pos):
            as_json = True
            i += 1
            continue
        if tok == "--dest":
            if i + 1 >= len(argv):
                ap.error("argument --dest: expected one argument")
            dest = Path(argv[i + 1])
            i += 2
            continue
        if tok.startswith("--dest="):
            dest = Path(tok.split("=", 1)[1])
            i += 1
            continue
        if len(pos) < 2 and not tok.startswith("-"):
            pos.append(tok)
            i += 1
            continue
        if len(pos) < 2:
            ap.parse_args(argv)
            return 2
        extra.append(tok)
        i += 1

    if list_mode or len(pos) == 0:
        return _print_plugin_tools_list(resolve_default_dest(dest), as_json=as_json)
    if len(pos) < 2:
        ap.error("运行插件工具时必须同时提供 <plugin_id> 与 <tool>（查看列表请用 `awkit run --list`）")
        return 2
    return run_plugin_tool(resolve_default_dest(dest), pos[0], pos[1], extra)


def _cmd_docker(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="awkit docker",
        description="管理宿主机共享基础镜像（build / list / show）",
    )
    sub = ap.add_subparsers(dest="subcommand", metavar="<subcommand>")
    sub.add_parser("build", add_help=False, help="在宿主机构建共享基础镜像（base / 插件镜像 / --all）")
    sub.add_parser("list", add_help=False, help="列出可构建的共享基础镜像及本机状态")
    sub.add_parser("show", add_help=False, help="输出基础镜像的 Dockerfile 内容")

    if not argv:
        ap.print_help()
        return 0

    subcmd = argv[0]
    rest = argv[1:]
    if subcmd == "build":
        bap = argparse.ArgumentParser(prog="awkit docker build", description="在宿主机构建共享基础镜像")
        bap.add_argument("targets", nargs="*", help="镜像名（如 base / report-cn；不传则按 --dest 自动推断）")
        bap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
        bap.add_argument("--all", action="store_true", help="构建全部已知共享基础镜像")
        bap.add_argument("--rebuild", action="store_true", help="即使本机已存在镜像也强制重建")
        bap.add_argument("--no-cache", action="store_true", help="传递 --no-cache 给 docker build")
        bap.add_argument("--dry-run", action="store_true", help="仅打印将执行的构建计划与命令")
        bap.add_argument("--apt-mirror", default=None, help="可选：覆盖 APT_MIRROR 构建参数")
        bap.add_argument("--pip-index-url", default=None, help="可选：覆盖 PIP_INDEX_URL 构建参数")
        bargs = bap.parse_args(rest)
        return docker_images.cmd_build_image(
            dest=resolve_default_dest(bargs.dest),
            targets=bargs.targets,
            build_all=bargs.all,
            rebuild=bargs.rebuild,
            no_cache=bargs.no_cache,
            dry_run=bargs.dry_run,
            apt_mirror=bargs.apt_mirror,
            pip_index_url=bargs.pip_index_url,
        )
    if subcmd == "list":
        lap = argparse.ArgumentParser(prog="awkit docker list", description="列出共享基础镜像")
        lap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
        lap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
        largs = lap.parse_args(rest)
        return docker_images.cmd_list_images(dest=resolve_default_dest(largs.dest), as_json=largs.json)
    if subcmd == "show":
        sap = argparse.ArgumentParser(prog="awkit docker show", description="查看基础镜像 Dockerfile")
        sap.add_argument("name", nargs="?", default=None, help="镜像名（默认按当前项目活跃插件自动推断，无插件镜像时为 base）")
        sap.add_argument("--dest", default=None, type=Path, help="目标项目目录（默认自动向上定位 .awkit 项目根或当前目录）")
        sargs = sap.parse_args(rest)
        return docker_images.cmd_show_image(dest=resolve_default_dest(sargs.dest), name=sargs.name)

    ap.parse_args(argv)
    ap.print_help()
    return 1


def build_parser() -> argparse.ArgumentParser:
    epilog = (
        "常见场景速查（人类与 AI 通用）：\n"
        "  1. 开工快照、插件工具与治理体检：\n"
        "       awkit brief | awkit run --list | awkit lint\n"
        "  2. 新建项目（支持 --plugins / --no-docker / --archive-existing / --build-image）：\n"
        "       awkit init --dest <目录> --name <项目名> --plugins <逗号分隔ID|all|none>\n"
        "  3. 存量目录接管、基线升级或同步差异检查：\n"
        "       awkit upgrade --dest <目录> --adopt [--docker] | awkit upgrade --dest <目录> --check [--diff]\n"
        "  4. 插件、共享基础镜像与钩子接线管理：\n"
        "       awkit plugin list | awkit plugin add <id> | awkit plugin show <id>\n"
        "       awkit docker list | awkit docker build --dest .\n"
        "       awkit hook install git | awkit hook install claude|cursor|all\n"
        "       awkit run <plugin_id> <tool> [args...]\n"
        "\n"
        "提示：各子命令均支持 --help。"
    )
    ap = argparse.ArgumentParser(
        prog="awkit",
        description="Agent Workspace Kit 统一短命令 CLI（10 项核心命令：初始化、升级、开工快照、质检、插件、镜像与钩子）",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("-V", "--version", action="store_true", help="显示当前模板基线版本与提交号")
    sub = ap.add_subparsers(dest="command", metavar="<command>")
    sub.add_parser("init", add_help=False, help="派生新业务项目（支持 --plugins / --no-docker / --archive-existing）")
    sub.add_parser("upgrade", add_help=False, help="升级派生项目模板基线、检查差异（--check）、接管存量目录（--adopt）或切换 Docker/本机模式")
    sub.add_parser("scan", add_help=False, help="递归扫描目录下的派生项目并汇总同步状态（支持 --upgrade 批量安全升级）")
    sub.add_parser("doctor", add_help=False, help="综合项目健康检查（清单/插件/治理/Git/Docker/.docker/.env）")
    sub.add_parser("brief", add_help=False, help="输出项目开工状态快照（进展、聚焦、未决问题、任务、插件、Git、容器）")
    sub.add_parser("lint", add_help=False, help="运行项目治理与插件交付物质检模块（纯只读门禁）")
    sub.add_parser("plugin", add_help=False, help="插件管理（list / add / remove / show / export / deps / new / validate / sync）")
    sub.add_parser("docker", add_help=False, help="宿主机共享基础镜像管理（build / list / show）")
    sub.add_parser("run", add_help=False, help="运行插件脚本工具或按模块业务验证（awkit run <plugin> <tool> | --list | --verify）")
    sub.add_parser("hook", add_help=False, help="运行时钩子分发与安装（session-start/pre-edit/pre-bash/stop | install/uninstall）")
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
        "scan": _cmd_scan,
        "doctor": _cmd_doctor,
        "brief": _cmd_brief,
        "lint": _cmd_lint,
        "plugin": _cmd_plugin,
        "docker": _cmd_docker,
        "run": _cmd_run,
        "hook": _cmd_hook,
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
