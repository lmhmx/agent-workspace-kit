#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 template/ 与可选 plugins/ 一键派生新业务项目的生成器（纯标准库）。

架构与阶段流水线（通过 `_InitContext` 顺序串联，避免隐式共享状态）：
1. 参数校验与环境探测（默认纯本机模式，支持 `--docker` 按需生成 `.docker/`；`--devcontainer`/`--build-image` 自动启用 `--docker`）；
2. `--dry-run` 预演短路；
3. 可选归档非空目标目录（`--archive-existing` -> `legacy/`）；
4. 拷贝 `template/` 骨架与第三方本地插件；
5. 占位符渲染并断言零残留（`LEFTOVER_RE`）；
6. 按需生成 `.docker/` 并写入初始 `decisions.md`，执行 `sync_project_plugins`；
7. 可选 `--git` 初始化 Git 仓库；
8. 输出面向当前模式与镜像状态的后续指引。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import common, docker_images, plugin_schema, plugins
from .common import (
    COMPOSE_REL,
    CONFIG_REL,
    DECISIONS_REL,
    DEVCONTAINER_REL,
    DIR_NAME_RE,
    DOCKER_ENV_REL,
    GITKEEP_DIRS,
    LEFTOVER_RE,
    NAME_RE,
    STANDARD_DIRS,
    configure_stdio,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    get_tz,
    parse_bridges,
    read_project_config,
    write_bridge_files,
    write_devcontainer_file,
    write_docker_env,
    write_project_config,
)
from .plugins import (
    PROJECT_PLUGINS_REL,
    check_plugin_conflicts,
    format_plugins_list,
    resolve_plugin_specs,
    sync_project_plugins,
    validate_plugin_dir,
)

TEXT_EXTS = {".md", ".yml", ".yaml", ".py", ".json", ".txt"}
SPECIAL_TEXT_NAMES = {".gitignore", ".gitattributes", ".dockerignore", "Dockerfile", "Dockerfile.dockerignore"}


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--dest", type=Path, help="新项目目标目录路径（若已存在，可交互确认或传 --archive-existing 存档后初始化）")
    ap.add_argument("--name", help="可选：新项目名称 / Compose 栈名（小写字母/数字/_/-；省略时自动从 --dest 目录名推断）")
    ap.add_argument("--title", help="项目展示标题（默认同 --name）")
    ap.add_argument("--desc", default="待补充项目一句话介绍。", help="项目一句话介绍")
    ap.add_argument(
        "--plugins",
        action="append",
        default=None,
        help=(
            "可选：选择插件（默认纯净通用底座 none；支持 all、none、逗号/多次传参、-id 排除，"
            "以及内置插件名或本地插件目录路径，如 sci-compute,report-cn 或 ./my-plugin）"
        ),
    )
    ap.add_argument(
        "--bridges",
        default="",
        help=(
            "可选：生成多工具极薄桥接文件（默认不生成；现代 Cursor/Codex/Antigravity/Copilot/Claude Code(>=2.1.277) "
            "均已原生读取 AGENTS.md。可选 claude,gemini 供旧版客户端或串联 CLAUDE.local.md 使用，"
            "copilot 仅作旧版兼容，亦可传 all）"
        ),
    )
    ap.add_argument(
        "--docker",
        action="store_true",
        default=False,
        help="可选：生成 .docker/ 容器编排目录（默认纯本机模式，不生成 .docker/；传 --devcontainer 或 --build-image 时自动启用）",
    )
    ap.add_argument(
        "--devcontainer",
        action="store_true",
        help="可选：生成 .devcontainer/devcontainer.json 并自动启用 --docker，支持 VS Code/Cursor 一键 Reopen in Container",
    )
    ap.add_argument("--git", action="store_true", help="可选：自动初始化 Git 仓库")
    ap.add_argument("--skills", action="store_true", help="可选：同时导出 .agents/skills/ 技能存根（默认不生成）")
    ap.add_argument("--build-image", action="store_true", help="可选：自动启用 --docker 并在宿主机构建所需共享基础镜像")
    ap.add_argument("--archive-existing", action="store_true", help="目标目录已存在时自动存档原有内容，不交互询问")
    ap.add_argument("--archive-dir", default="legacy", help="已有内容存档子目录名（默认 legacy）")
    ap.add_argument("--in-place", action="store_true", help="原位补齐缺失的模板文件与配置，不归档或覆盖已有文件（与 --archive-existing 互斥）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演将执行的操作，不实际创建目录或写入文件")
    return ap


@dataclass
class _InitContext:
    """经前置校验的派生项目上下文，供初始化流水线各阶段共享。"""

    dest_resolved: Path
    template_dir: Path
    name: str
    title: str
    desc: str
    docker_enabled: bool
    in_place: bool
    bridges: list[str]
    selected_entries: list[tuple[str, Path, dict[str, Any], str]]
    selected_ids: list[str]
    tpl_version: str
    base_image: str
    box_base_img: str
    needs_host_fonts: bool
    today: str
    now_ts: str
    existing_entries: list[Path]
    planned_archive_name: str
    uid_gid: tuple[int, int]
    detected_fonts: str


def _resolve_and_validate_init(args: argparse.Namespace) -> _InitContext | None:
    """校验命令行参数、插件契约与目标路径，构造初始化上下文；失败时打印 [FAIL] 并返回 None。"""
    builtin_plugins = plugins.discover_builtin_plugins()

    if not args.dest:
        print("[FAIL] 必须提供 --dest（查看可用插件请运行 `awkit plugin list`）", file=sys.stderr)
        return None
    dest_resolved = args.dest.resolve()
    project_name = args.name.strip() if args.name and args.name.strip() else common.infer_project_name(dest_resolved)
    if not NAME_RE.match(project_name):
        print(f"[FAIL] 非法 --name {project_name!r}（须以小写字母或数字开头，仅含 a-z/0-9/_/-）", file=sys.stderr)
        return None
    if not DIR_NAME_RE.match(args.archive_dir) or args.archive_dir == ".git":
        print(f"[FAIL] 非法 --archive-dir {args.archive_dir!r}（须为有效子目录名且不能为 .git）", file=sys.stderr)
        return None
    if args.in_place and args.archive_existing:
        print("[FAIL] --in-place 与 --archive-existing 不能同时使用", file=sys.stderr)
        return None
    if args.in_place and (dest_resolved / CONFIG_REL).is_file():
        try:
            read_project_config(dest_resolved, strict=True)
        except ValueError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            return None
    docker_enabled = bool(args.docker or args.devcontainer or args.build_image)

    template_dir = common.TEMPLATE_DIR
    repo_root = common.REPO_ROOT
    if not template_dir.is_dir():
        print(f"[FAIL] 未找到模板目录: {template_dir}", file=sys.stderr)
        return None

    try:
        bridges = parse_bridges(args.bridges)
        selected_entries = resolve_plugin_specs(args.plugins, builtin_plugins)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return None

    tpl_version = common.parse_kit_version()
    plugin_errs: list[str] = []
    for _, pdir, _, _ in selected_entries:
        _, errs = validate_plugin_dir(pdir, kit_version=tpl_version)
        plugin_errs.extend(errs)
    plugin_errs.extend(check_plugin_conflicts([(pid, pdir, pdata) for pid, pdir, pdata, _ in selected_entries]))
    if plugin_errs:
        for e in plugin_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return None

    seed_top_levels: set[str] = set()
    for _, _, pdata, _ in selected_entries:
        seeds_cfg = (pdata.get("contributions", {}) or {}).get("workspace_seeds") or {}
        for dst_rel in seeds_cfg.values():
            parts = [p for p in Path(str(dst_rel)).parts if p not in ("", ".")]
            if parts:
                seed_top_levels.add(parts[0])

    reserved_archive_names = (
        {p.name for p in template_dir.iterdir()}
        | {d.split("/")[0] for d in STANDARD_DIRS}
        | {"CLAUDE.md", "GEMINI.md", ".github", ".git", ".docker", ".devcontainer", ".agents"}
        | seed_top_levels
    )
    if args.archive_dir.lower() in {n.lower() for n in reserved_archive_names}:
        print(f"[FAIL] --archive-dir {args.archive_dir!r} 与模板保留目录重名，请更换其他名称", file=sys.stderr)
        return None

    repo_resolved = repo_root.resolve()
    dest_resolved = args.dest.resolve()
    if (
        dest_resolved == repo_resolved
        or repo_resolved in dest_resolved.parents
        or dest_resolved in repo_resolved.parents
        or dest_resolved.parent == dest_resolved
    ):
        print(f"[FAIL] 目标路径不得位于模板仓库内或包含模板仓库: {dest_resolved}", file=sys.stderr)
        return None
    if dest_resolved.exists() and not dest_resolved.is_dir():
        print(f"[FAIL] 目标路径是已存在的文件，无法初始化: {dest_resolved}", file=sys.stderr)
        return None

    selected_ids = [pid for pid, _, _, _ in selected_entries]
    base_image = common.parse_base_image()
    selected_plugins_map = {pid: (pdir, pdata) for pid, pdir, pdata, _ in selected_entries}
    box_base_img = plugins.expected_box_base_image(selected_plugins_map, base_image)
    needs_host_fonts = any(
        bool((pdata.get("contributions", {}) or {}).get("docker", {}).get("needs_host_fonts"))
        for _, _, pdata, _ in selected_entries
    )
    now_bj = datetime.now(get_tz())
    existing_entries: list[Path] = []
    planned_archive_name = ""
    if dest_resolved.is_dir():
        existing_entries = [p for p in sorted(dest_resolved.iterdir()) if p.name != ".git"]
        if existing_entries and not args.in_place:
            planned_archive_name = args.archive_dir
            if (dest_resolved / planned_archive_name).exists():
                planned_archive_name = f"{args.archive_dir}_{now_bj.strftime('%Y%m%d-%H%M%S')}"

    return _InitContext(
        dest_resolved=dest_resolved,
        template_dir=template_dir,
        name=project_name,
        title=args.title or project_name,
        desc=args.desc,
        docker_enabled=docker_enabled,
        in_place=bool(args.in_place),
        bridges=bridges,
        selected_entries=selected_entries,
        selected_ids=selected_ids,
        tpl_version=tpl_version,
        base_image=base_image,
        box_base_img=box_base_img,
        needs_host_fonts=needs_host_fonts,
        today=now_bj.strftime("%Y-%m-%d"),
        now_ts=now_bj.strftime("%Y-%m-%d %H:%M"),
        existing_entries=existing_entries,
        planned_archive_name=planned_archive_name,
        uid_gid=detect_host_uid_gid(),
        detected_fonts=detect_host_fonts_dir() if needs_host_fonts else "",
    )


def _print_dry_run_plan(ctx: _InitContext, args: argparse.Namespace) -> int:
    print(f"[DRY-RUN] 预演派生新项目 -> {ctx.dest_resolved}")
    if ctx.existing_entries:
        if ctx.in_place:
            print(f"  - 原位模式 (--in-place): 保留已有 {len(ctx.existing_entries)} 项内容，仅补齐缺失的模板文件与配置")
        else:
            print(f"  - 存档原有 {len(ctx.existing_entries)} 项内容 -> {ctx.planned_archive_name}/（根目录 .git/ 将保留）")
    if ctx.docker_enabled:
        print("  - 运行模式: Docker 容器沙箱 (--docker，生成 .docker/)")
        img_summary = (
            f"底座基础镜像 {ctx.base_image}, box 镜像 {ctx.box_base_img}"
            if ctx.box_base_img != ctx.base_image
            else f"基础镜像 {ctx.base_image}"
        )
        print(f"  - 复制底座 {ctx.template_dir} (v{ctx.tpl_version}, {img_summary}) -> {ctx.dest_resolved}")
    else:
        print("  - 运行模式: 纯本机模式（默认不生成 .docker/；后续可随时运行 `awkit docker init` 启用）")
        print(f"  - 复制底座 {ctx.template_dir} (v{ctx.tpl_version}) -> {ctx.dest_resolved}")
    plug_disp = [f"{pid} ({src_kind})" for pid, _, _, src_kind in ctx.selected_entries] or ["(无)"]
    print(f"  - 插件: {plug_disp}")
    print(f"  - 工具桥接文件: {ctx.bridges or ['(不生成)']}")
    if args.devcontainer:
        print(f"  - 生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    print(f"  - 创建标准目录: {', '.join(STANDARD_DIRS)}")
    if ctx.docker_enabled:
        print(f"  - 生成自解释本机环境配置: {DOCKER_ENV_REL}")
        if ctx.needs_host_fonts and ctx.detected_fonts:
            print(f"  - 探测宿主机字体目录: {ctx.detected_fonts} -> {DOCKER_ENV_REL}")
        if ctx.uid_gid != (0, 0):
            print(f"  - 探测宿主机 UID/GID: {ctx.uid_gid[0]}:{ctx.uid_gid[1]} -> {DOCKER_ENV_REL}")
    if args.git:
        print("  - 初始化 Git 仓库")
    return 0


def _archive_existing_contents(ctx: _InitContext, archive_existing: bool) -> tuple[str, int] | None:
    """处理非空目标目录的交互确认与归档；用户取消时返回 None。"""
    if not ctx.existing_entries:
        return "", 0
    if not archive_existing:
        print(f"[WARN] 目标目录已存在（含 {len(ctx.existing_entries)} 项原有内容，.git/ 将保留在根目录）: {ctx.dest_resolved}")
        try:
            ans = input(f"是否将原有内容存档至 {ctx.planned_archive_name}/ 并初始化模板？[y/N]: ")
        except EOFError:
            print("[CANCEL] 已取消初始化（检测到无交互输入）；如确认需要存档原目录，请追加 --archive-existing 参数重新运行。")
            return None
        except KeyboardInterrupt:
            print("\n[CANCEL] 已取消初始化，原目录未做任何改动。")
            return None
        if ans.strip().lower() not in ("y", "yes"):
            print("[CANCEL] 已取消初始化，原目录未做任何改动。")
            return None
    archive_path = ctx.dest_resolved / ctx.planned_archive_name
    archive_path.mkdir(parents=True, exist_ok=True)
    for item in ctx.existing_entries:
        shutil.move(str(item), str(archive_path / item.name))
    return ctx.planned_archive_name, len(ctx.existing_entries)


def _copy_template_and_plugins(ctx: _InitContext) -> tuple[list[str], list[str]]:
    """复制模板底座、标准业务目录，并写入混合模式插件配置；--in-place 模式下仅补齐缺失文件。"""
    created_rel: list[str] = []
    skipped_rel: list[str] = []
    if ctx.in_place:
        ctx.dest_resolved.mkdir(parents=True, exist_ok=True)
        for src_fp in sorted(ctx.template_dir.rglob("*")):
            if not src_fp.is_file():
                continue
            rel_parts = src_fp.relative_to(ctx.template_dir).parts
            if "__pycache__" in rel_parts or src_fp.suffix.lower() in (".pyc", ".pyo"):
                continue
            rel_posix = src_fp.relative_to(ctx.template_dir).as_posix()
            dst_fp = ctx.dest_resolved / Path(*rel_parts)
            if dst_fp.exists() or dst_fp.is_symlink():
                skipped_rel.append(rel_posix)
                continue
            dst_fp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_fp, dst_fp)
            created_rel.append(rel_posix)
    else:
        copy_ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        shutil.copytree(ctx.template_dir, ctx.dest_resolved, dirs_exist_ok=True, ignore=copy_ignore)
        for src_fp in sorted(ctx.template_dir.rglob("*")):
            if src_fp.is_file():
                rel_parts = src_fp.relative_to(ctx.template_dir).parts
                if "__pycache__" not in rel_parts and src_fp.suffix.lower() not in (".pyc", ".pyo"):
                    created_rel.append(src_fp.relative_to(ctx.template_dir).as_posix())

    for rel_dir in STANDARD_DIRS:
        (ctx.dest_resolved / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_dir in GITKEEP_DIRS:
        dpath = ctx.dest_resolved / rel_dir
        gk = dpath / ".gitkeep"
        if not gk.exists() and (not ctx.in_place or not any(dpath.iterdir())):
            gk.write_text("", encoding="utf-8")

    builtin_selected_ids = [pid for pid, _, _, src_kind in ctx.selected_entries if src_kind == "builtin"]
    for pid, pdir, _pdata, src_kind in ctx.selected_entries:
        if src_kind == "local":
            dst_pdir = ctx.dest_resolved / PROJECT_PLUGINS_REL / pid
            if dst_pdir.exists():
                if ctx.in_place:
                    skipped_rel.append(f"{PROJECT_PLUGINS_REL}/{pid}/")
                    continue
                shutil.rmtree(dst_pdir)
            shutil.copytree(
                pdir,
                dst_pdir,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
    proj_cfg = read_project_config(ctx.dest_resolved)
    if ctx.in_place:
        if not isinstance(proj_cfg.get("enabled"), list):
            proj_cfg["enabled"] = ["governance"]
        existing_plugins = [
            str(x).strip()
            for x in (proj_cfg.get("enabled_plugins") or [])
            if isinstance(x, str) and str(x).strip()
        ]
        merged_plugins = list(dict.fromkeys([*existing_plugins, *builtin_selected_ids]))
        proj_cfg["enabled_plugins"] = merged_plugins
    else:
        proj_cfg["enabled_plugins"] = builtin_selected_ids
    write_project_config(ctx.dest_resolved, proj_cfg)
    return created_rel, skipped_rel


def _render_workspace_placeholders(
    ctx: _InitContext,
    archive_name_used: str,
    only_files: set[str] | None = None,
) -> bool:
    """按运行模式与归档状态调整 README.md，并全量替换模板占位符。"""
    readme_path = ctx.dest_resolved / "README.md"
    if archive_name_used and readme_path.is_file() and (only_files is None or "README.md" in only_files):
        readme_txt = readme_path.read_text(encoding="utf-8")
        focus_task_txt = (
            f"启动容器，将 `{archive_name_used}/` 中的原有文件按 AGENTS.md B2 归属迁移至对应目录并验证后清理 `{archive_name_used}/`"
            if ctx.docker_enabled
            else f"在项目独立虚拟环境中将 `{archive_name_used}/` 中的原有文件按 AGENTS.md B2 归属迁移至对应目录并验证后清理 `{archive_name_used}/`"
        )
        new_txt = re.sub(
            r"^(- \[ \] )明确首批任务目标与验收标准.*$",
            rf"\g<1>{focus_task_txt}",
            readme_txt,
            count=1,
            flags=re.MULTILINE,
        )
        if new_txt != readme_txt:
            readme_path.write_text(new_txt, encoding="utf-8", newline="\n")

    replacements = {
        "{{PROJECT_NAME}}": ctx.name,
        "{{PROJECT_TITLE}}": ctx.title,
        "{{PROJECT_DESC}}": ctx.desc,
        "{{INIT_DATE}}": ctx.today,
        "{{KIT_VERSION}}": ctx.tpl_version,
    }
    leftovers: list[str] = []
    for fp in ctx.dest_resolved.rglob("*"):
        if not fp.is_file():
            continue
        rel_posix = fp.relative_to(ctx.dest_resolved).as_posix()
        if only_files is not None and rel_posix not in only_files:
            continue
        rel_parts = fp.relative_to(ctx.dest_resolved).parts
        if (
            ".git" in rel_parts
            or "/".join(rel_parts[:2]) == PROJECT_PLUGINS_REL
            or (archive_name_used and rel_parts[0] == archive_name_used)
        ):
            continue
        if fp.suffix.lower() not in TEXT_EXTS and fp.name not in SPECIAL_TEXT_NAMES:
            continue
        txt = fp.read_text(encoding="utf-8")
        for k, v in replacements.items():
            txt = txt.replace(k, v)
        fp.write_text(txt, encoding="utf-8", newline="\n")
        hits = LEFTOVER_RE.findall(txt)
        if hits:
            leftovers.append(f"{fp.relative_to(ctx.dest_resolved)}: {sorted(set(hits))}")

    if leftovers:
        print(f"[FAIL] 存在未替换的模板占位符: {leftovers}", file=sys.stderr)
        return False
    return True


def _write_initial_decisions(
    ctx: _InitContext,
    archive_name_used: str,
    archived_count: int,
) -> None:
    """写入初始 D001 决策记录。"""
    plugins_desc = ", ".join(ctx.selected_ids) if ctx.selected_ids else "无（纯净通用底座）"
    box_img_desc = (
        f"底座镜像 `{ctx.base_image}`、`box` 使用 `{ctx.box_base_img}`"
        if ctx.box_base_img != ctx.base_image
        else f"基础镜像 `{ctx.base_image}`"
    )
    archive_note = f"；原有 {archived_count} 项内容已存档至 `{archive_name_used}/`" if archive_name_used else ""
    if ctx.docker_enabled:
        d001_decision = (
            f"基于模板 v{ctx.tpl_version}（{box_img_desc}，插件：{plugins_desc}）初始化 `{ctx.name}`，"
            f"采用原生 Docker Compose（`{COMPOSE_REL}` 服务 `box`）与 `AGENTS.md` + `docs/dev/` 协作体系{archive_note}。"
        )
    else:
        d001_decision = (
            f"基于模板 v{ctx.tpl_version}（本机无容器模式，插件：{plugins_desc}）初始化 `{ctx.name}`，"
            f"采用独立虚拟环境与 `AGENTS.md` + `docs/dev/` 协作体系{archive_note}。"
        )
    decisions_file = ctx.dest_resolved / DECISIONS_REL
    decisions_file.parent.mkdir(parents=True, exist_ok=True)
    d001_entry = (
        "## D001 初始化项目骨架\n\n"
        f"- **日期**：{ctx.today} ｜ **状态**：生效\n"
        f"- **决策**：{d001_decision}\n"
        "- **原因**：隔离运行环境、固化依赖并保障人机协作与插件工具扩展一致性。\n"
    )
    if decisions_file.is_file():
        existing_txt = decisions_file.read_text(encoding="utf-8-sig").rstrip()
        decisions_txt = f"{existing_txt}\n\n{d001_entry}"
    else:
        decisions_txt = (
            "# 关键决策记录（ADR）\n\n"
            "> 追加式记录，编号 `D001` 起，单条 ≤ 15 行；状态取值：`生效` / `已被 DXXX 替代` / `已废弃`。\n"
            "> **当前生效速查**（条目较多时维护）：暂无。\n\n"
            f"{d001_entry}"
        )
    decisions_file.write_text(decisions_txt, encoding="utf-8", newline="\n")


def _init_git_repo(dest_resolved: Path) -> None:
    if not (dest_resolved / ".git").exists():
        git_res = subprocess.run(
            ["git", "init"],
            cwd=str(dest_resolved),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if git_res.returncode == 0:
            print(f"[OK] 已初始化 Git 仓库: {dest_resolved / '.git'}")
        else:
            print(f"[WARN] git init 失败: {(git_res.stderr or git_res.stdout).strip()}", file=sys.stderr)


def _print_post_init_guidance(
    ctx: _InitContext,
    args: argparse.Namespace,
    written_bridges: list[str],
    written_devcontainer: Path | None,
    archive_name_used: str,
    archived_count: int,
    created_rel: list[str] | None = None,
    skipped_rel: list[str] | None = None,
) -> int:
    print(f"[OK] 新项目已生成 (模板 v{ctx.tpl_version}, plugins={ctx.selected_ids or ['none']}): {ctx.dest_resolved}")
    if ctx.in_place:
        print(f"[INFO] 原位补齐 (--in-place): 新增 {len(created_rel or [])} 个模板文件，保留已有 {len(skipped_rel or [])} 个文件")
    if args.git:
        _init_git_repo(ctx.dest_resolved)
    if not ctx.docker_enabled:
        print("[INFO] 运行模式: 纯本机模式（未生成 .docker/；如需容器编排可随时运行 `awkit docker init`）")
    if written_bridges:
        print(f"[INFO] 已生成工具桥接文件: {written_bridges}")
    if written_devcontainer:
        print(f"[INFO] 已生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    if archive_name_used:
        print(f"[INFO] 原目录 {archived_count} 项内容已原封不动存档至: {ctx.dest_resolved / archive_name_used}")
        dep_migrate_line = (
            "2. 提取原有环境依赖至 .docker/requirements.txt 或 .docker/apt-packages.txt；\n"
            if ctx.docker_enabled
            else "2. 提取原有环境依赖至项目独立虚拟环境（如 requirements.txt / pyproject.toml）；\n"
        )
        print(
            f"\n你可以手动将 `{archive_name_used}/` 中的文件按 AGENTS.md B2 整理至 src/、docs/（及按需只读 reference/），"
            "或复制以下提示词发给任意 AI 工具协助改造：\n"
            "------------------------------------------------------------\n"
            f"请先阅读本项目 README.md 与 AGENTS.md。原项目的历史文件已原样存档在 `{archive_name_used}/` 目录下。\n"
            f"请你先盘点 `{archive_name_used}/` 的全部内容并给出迁移方案（确认后再动手）：\n"
            "1. 按 AGENTS.md B2 的文件归属规则，将正式源码与文档归位至 src/、docs/（外部原始只读参考资料可按需放 reference/）；\n"
            f"{dep_migrate_line}"
            "3. 刷新 README.md「当前进展」与 AGENTS.md Part A（A1–A4）操作规范，并运行 `awkit lint` 校验通过；\n"
            f"4. 经我确认迁移无误后，再清理 `{archive_name_used}/`。\n"
            "------------------------------------------------------------"
        )
    if not ctx.docker_enabled:
        host_steps: list[str] = [
            f"  1) 进入项目并运行基线体检：cd {ctx.dest_resolved} && awkit brief && awkit lint",
        ]
        dep_plugins: list[str] = []
        container_toolchain_plugins: list[str] = []
        for pid, _, pdata, _src_kind in ctx.selected_entries:
            docker_cfg = (pdata.get("contributions") or {}).get("docker") or {}
            if not isinstance(docker_cfg, dict):
                continue
            req_file = docker_cfg.get("requirements_file")
            if isinstance(req_file, str) and req_file.strip():
                dep_plugins.append(pid)
            if docker_cfg.get("base_image") or docker_cfg.get("base_dockerfile"):
                container_toolchain_plugins.append(pid)
        step_idx = 2
        if dep_plugins:
            host_steps.append(
                f"  {step_idx}) 在项目独立虚拟环境中安装插件 ({', '.join(dep_plugins)}) Python 依赖："
                "awkit plugin deps --install（或导出清单：awkit plugin deps -o requirements.txt）"
            )
            step_idx += 1
        if container_toolchain_plugins:
            host_steps.append(
                f"  {step_idx}) 插件 {', '.join(container_toolchain_plugins)} 的纯标准库质检与工具可在本机直接运行；"
                "如需使用完整容器工具链，可运行 `awkit docker init` 启用容器编排并使用对应镜像"
            )
            step_idx += 1
        docker_dep_plugins = [
            pid for pid, _, pdata, _src_kind in ctx.selected_entries if plugin_schema.plugin_requires_docker(pdata)
        ]
        if docker_dep_plugins:
            host_steps.append(
                f"  {step_idx}) 已选插件 {', '.join(docker_dep_plugins)} 依赖 .docker/ 容器编排："
                "如需使用，请运行 `awkit docker init`（或在初始化时追加 `--docker`）"
            )
            step_idx += 1
        print("\n后续步骤（本机无容器模式，建议在项目独立虚拟环境中运行业务代码）：\n" + "\n".join(host_steps))
        return 0

    if args.build_image:
        rc_img = docker_images.cmd_build_image(dest=ctx.dest_resolved, targets=[])
        if rc_img != 0:
            return rc_img

    bootstrap = docker_images.inspect_docker_bootstrap(ctx.dest_resolved)
    guidance = docker_images.format_bootstrap_guidance(
        bootstrap,
        ready_heading=f"\n后续步骤（本机已有 {ctx.box_base_img}）：",
        missing_heading="\n后续步骤：",
        extra_steps=[f"运行基线体检：awkit brief && docker compose -f {COMPOSE_REL} exec box awkit lint"],
    )
    if guidance:
        print("\n".join(guidance))
    return 0


def main(
    argv: list[str] | None = None,
    *,
    prog: str | None = None,
    configure_io: bool = True,
) -> int:
    if configure_io:
        configure_stdio()
    args = build_parser(prog=prog).parse_args(argv)

    ctx = _resolve_and_validate_init(args)
    if ctx is None:
        return 1
    if args.dry_run:
        return _print_dry_run_plan(ctx, args)

    if ctx.in_place:
        archive_name_used, archived_count = "", 0
    else:
        archived = _archive_existing_contents(ctx, args.archive_existing)
        if archived is None:
            return 1
        archive_name_used, archived_count = archived

    created_rel, skipped_rel = _copy_template_and_plugins(ctx)
    only_files = set(created_rel) if ctx.in_place else None
    if not _render_workspace_placeholders(ctx, archive_name_used, only_files=only_files):
        return 1

    written_devcontainer: Path | None = None
    if ctx.docker_enabled and not (ctx.in_place and (ctx.dest_resolved / COMPOSE_REL).is_file()):
        docker_res = docker_images.init_project_docker(
            ctx.dest_resolved,
            project_name=ctx.name,
            force=True,
            devcontainer=args.devcontainer,
            title=ctx.title,
            sync_plugins=False,
        )
        if docker_res.get("devcontainer"):
            written_devcontainer = Path(docker_res["devcontainer"])

    sync_res = sync_project_plugins(ctx.dest_resolved, sync_skills=args.skills)
    if sync_res["errors"]:
        for err in sync_res["errors"]:
            print(f"[FAIL] 插件同步校验失败: {err}", file=sys.stderr)
        return 1

    written_bridges = write_bridge_files(ctx.dest_resolved, ctx.bridges, overwrite=not ctx.in_place)

    if not ctx.in_place or DECISIONS_REL in created_rel:
        _write_initial_decisions(ctx, archive_name_used, archived_count)
    return _print_post_init_guidance(
        ctx,
        args,
        written_bridges,
        written_devcontainer,
        archive_name_used,
        archived_count,
        created_rel=created_rel,
        skipped_rel=skipped_rel,
    )


if __name__ == "__main__":
    raise SystemExit(main())
