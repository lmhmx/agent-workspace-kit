#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 template/ 与可选 plugins/ 一键派生新业务项目的生成器（纯标准库）。

架构与阶段流水线（通过 `_InitContext` 顺序串联，避免隐式共享状态）：
1. 参数校验与环境探测（`--no-docker` 与 `--devcontainer` 互斥、插件 ID/字体/UID 探测）；
2. `--dry-run` 预演短路；
3. 可选归档非空目标目录（`--archive-existing` -> `legacy/`）；
4. 拷贝 `template/` 骨架（`--no-docker` 跳过 `.docker/`）与第三方本地插件；
5. 占位符渲染并断言零残留（`LEFTOVER_RE`）；
6. 写入初始 `decisions.md`、`manifest.json`（schema v3）并执行 `sync_project_plugins`；
7. 可选 `--git` 初始化仓库、设置 `core.quotepath false` 并安装 `pre-commit`；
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

from . import common, docker_images, plugins
from .common import (
    COMPOSE_REL,
    CONFIG_REL,
    DECISIONS_REL,
    DEVCONTAINER_REL,
    DIR_NAME_RE,
    DOCKER_ENV_REL,
    GITKEEP_DIRS,
    LEFTOVER_RE,
    MANIFEST_REL,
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
from .migrations import all_migration_ids
from .plugins import (
    PROJECT_PLUGINS_REL,
    check_plugin_conflicts,
    format_plugins_list,
    resolve_plugin_specs,
    sync_project_plugins,
    validate_plugin_dir,
)

TEXT_EXTS = {".md", ".yml", ".yaml", ".py", ".json", ".txt"}
SPECIAL_TEXT_NAMES = {".gitignore", ".dockerignore", "Dockerfile", "Dockerfile.dockerignore"}
BJ_TZ = get_tz()


def _parse_tags(raw_tags: str, existing: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in raw_tags.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            k, desc = item.split(":", 1)
            k, desc = k.strip(), desc.strip() or "待补充该领域说明"
        else:
            k = item
            desc = existing.get(k, "待补充该领域说明")
        if not re.match(r"^[a-z0-9_-]+$", k):
            raise ValueError(f"非法标签名 {k!r}（仅允许小写字母、数字、下划线或连字符）")
        result[k] = desc
    if not result:
        raise ValueError("--tags 解析后不能为空")
    return result


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--dest", type=Path, help="新项目目标目录路径（若已存在，可交互确认或传 --archive-existing 存档后初始化）")
    ap.add_argument("--name", help="新项目名称 / Compose 栈名（小写字母/数字/_/-）")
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
        "--no-docker",
        action="store_true",
        default=False,
        help="可选：纯本机隔离环境模式（不生成 .docker/ 目录与容器编排；日后可随时通过 awkit upgrade --docker 启用）",
    )
    ap.add_argument(
        "--devcontainer",
        action="store_true",
        help="可选：生成 .devcontainer/devcontainer.json 复用 .docker/compose.yml，支持 VS Code/Cursor 一键 Reopen in Container",
    )
    ap.add_argument("--git", action="store_true", help="可选：自动初始化 Git 仓库并安装 pre-commit 治理门禁钩子")
    ap.add_argument("--tags", help="可选：自定义日志领域标签，逗号分隔（仅启用 changelog 插件时可用）")
    ap.add_argument("--skills", action="store_true", help="可选：同时导出 .agents/skills/ 技能存根（默认不生成）")
    ap.add_argument("--build-image", action="store_true", help="可选：初始化后自动在宿主机构建所需共享基础镜像")
    ap.add_argument("--archive-existing", action="store_true", help="目标目录已存在时自动存档原有内容，不交互询问")
    ap.add_argument("--archive-dir", default="legacy", help="已有内容存档子目录名（默认 legacy）")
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
    bridges: list[str]
    selected_entries: list[tuple[str, Path, dict[str, Any], str]]
    selected_ids: list[str]
    tpl_version: str
    kit_commit: str
    kit_source: str
    base_image: str
    box_base_img: str
    needs_host_fonts: bool
    today: str
    now_ts: str
    existing_entries: list[Path]
    planned_archive_name: str
    has_changelog: bool
    preview_tags: dict[str, str]
    uid_gid: tuple[int, int]
    detected_fonts: str


def _resolve_and_validate_init(args: argparse.Namespace) -> _InitContext | None:
    """校验命令行参数、插件契约与目标路径，构造初始化上下文；失败时打印 [FAIL] 并返回 None。"""
    builtin_plugins = plugins.discover_builtin_plugins()

    if not args.dest or not args.name:
        print("[FAIL] 必须提供 --dest 与 --name（查看可用插件请运行 `awkit plugin list`）", file=sys.stderr)
        return None
    if not NAME_RE.match(args.name):
        print(f"[FAIL] 非法 --name {args.name!r}（须以小写字母或数字开头，仅含 a-z/0-9/_/-）", file=sys.stderr)
        return None
    if not DIR_NAME_RE.match(args.archive_dir) or args.archive_dir == ".git":
        print(f"[FAIL] 非法 --archive-dir {args.archive_dir!r}（须为有效子目录名且不能为 .git）", file=sys.stderr)
        return None
    if args.no_docker and args.devcontainer:
        print("[FAIL] --devcontainer 依赖 Docker 容器编排，不能与 --no-docker 同时使用", file=sys.stderr)
        return None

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
        | {"CLAUDE.md", "GEMINI.md", ".github", ".git", ".devcontainer", ".agents"}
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
    has_changelog = "changelog" in selected_ids
    if args.tags and not has_changelog:
        print("[FAIL] --tags 仅在启用 changelog 插件时可用（请追加 --plugins changelog）", file=sys.stderr)
        return None

    preview_tags: dict[str, str] = {}
    if has_changelog:
        for pid, pdir, pdata, _ in selected_entries:
            if pid == "changelog":
                seeds_cfg = (pdata.get("contributions", {}) or {}).get("workspace_seeds") or {}
                for src_rel, dst_rel in seeds_cfg.items():
                    if Path(str(dst_rel).replace("\\", "/")).as_posix() == ".awkit/log_schema.json":
                        sfp = pdir / src_rel
                        if sfp.is_file():
                            preview_tags.update(json.loads(sfp.read_text(encoding="utf-8-sig")).get("tags", {}))
        for _, _, pdata, _ in selected_entries:
            preview_tags.update((pdata.get("contributions", {}) or {}).get("log_tags") or {})
        if args.tags:
            try:
                preview_tags = _parse_tags(args.tags, preview_tags)
            except ValueError as exc:
                print(f"[FAIL] {exc}", file=sys.stderr)
                return None

    base_image = common.parse_base_image()
    selected_plugins_map = {pid: (pdir, pdata) for pid, pdir, pdata, _ in selected_entries}
    box_base_img = plugins.expected_box_base_image(selected_plugins_map, base_image)
    needs_host_fonts = any(
        bool((pdata.get("contributions", {}) or {}).get("docker", {}).get("needs_host_fonts"))
        for _, _, pdata, _ in selected_entries
    )
    now_bj = datetime.now(BJ_TZ)
    existing_entries: list[Path] = []
    planned_archive_name = ""
    if dest_resolved.is_dir():
        existing_entries = [p for p in sorted(dest_resolved.iterdir()) if p.name != ".git"]
        if existing_entries:
            planned_archive_name = args.archive_dir
            if (dest_resolved / planned_archive_name).exists():
                planned_archive_name = f"{args.archive_dir}_{now_bj.strftime('%Y%m%d-%H%M%S')}"

    return _InitContext(
        dest_resolved=dest_resolved,
        template_dir=template_dir,
        name=args.name,
        title=args.title or args.name,
        desc=args.desc,
        docker_enabled=not args.no_docker,
        bridges=bridges,
        selected_entries=selected_entries,
        selected_ids=selected_ids,
        tpl_version=tpl_version,
        kit_commit=common.get_kit_commit(),
        kit_source=common.get_kit_source(),
        base_image=base_image,
        box_base_img=box_base_img,
        needs_host_fonts=needs_host_fonts,
        today=now_bj.strftime("%Y-%m-%d"),
        now_ts=now_bj.strftime("%Y-%m-%d %H:%M"),
        existing_entries=existing_entries,
        planned_archive_name=planned_archive_name,
        has_changelog=has_changelog,
        preview_tags=preview_tags,
        uid_gid=detect_host_uid_gid(),
        detected_fonts=detect_host_fonts_dir() if needs_host_fonts else "",
    )


def _print_dry_run_plan(ctx: _InitContext, args: argparse.Namespace) -> int:
    print(f"[DRY-RUN] 预演派生新项目 -> {ctx.dest_resolved}")
    if ctx.existing_entries:
        print(f"  - 存档原有 {len(ctx.existing_entries)} 项内容 -> {ctx.planned_archive_name}/（根目录 .git/ 将保留）")
    if ctx.docker_enabled:
        print("  - 运行模式: Docker 容器沙箱 (box)")
        img_summary = (
            f"底座基础镜像 {ctx.base_image}, box 镜像 {ctx.box_base_img}"
            if ctx.box_base_img != ctx.base_image
            else f"基础镜像 {ctx.base_image}"
        )
        print(f"  - 复制底座 {ctx.template_dir} (v{ctx.tpl_version}, {img_summary}) -> {ctx.dest_resolved}")
    else:
        print("  - 运行模式: 本机虚拟环境 (--no-docker，不生成 .docker/)")
        print(f"  - 复制底座 {ctx.template_dir} (v{ctx.tpl_version}, 跳过 .docker/) -> {ctx.dest_resolved}")
    plug_disp = [f"{pid} ({src_kind})" for pid, _, _, src_kind in ctx.selected_entries] or ["(无)"]
    print(f"  - 插件: {plug_disp}")
    print(f"  - 工具桥接文件: {ctx.bridges or ['(不生成)']}")
    if args.devcontainer:
        print(f"  - 生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    print(f"  - 创建标准目录: {', '.join(STANDARD_DIRS)}")
    print(f"  - 生成受管清单: {MANIFEST_REL}")
    if ctx.docker_enabled:
        print(f"  - 生成自解释本机环境配置: {DOCKER_ENV_REL}")
        if ctx.needs_host_fonts and ctx.detected_fonts:
            print(f"  - 探测宿主机字体目录: {ctx.detected_fonts} -> {DOCKER_ENV_REL}")
        if ctx.uid_gid != (0, 0):
            print(f"  - 探测宿主机 UID/GID: {ctx.uid_gid[0]}:{ctx.uid_gid[1]} -> {DOCKER_ENV_REL}")
    if ctx.has_changelog:
        print(f"  - 日志 tags: {list(ctx.preview_tags)}")
    if args.git:
        print("  - 初始化 Git 仓库并安装 pre-commit 治理门禁钩子")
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


def _copy_template_and_plugins(ctx: _InitContext) -> None:
    """复制模板底座、标准业务目录，并写入混合模式插件配置。"""
    copy_ignore = (
        shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        if ctx.docker_enabled
        else shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".docker")
    )
    shutil.copytree(ctx.template_dir, ctx.dest_resolved, dirs_exist_ok=True, ignore=copy_ignore)
    for rel_dir in STANDARD_DIRS:
        (ctx.dest_resolved / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_dir in GITKEEP_DIRS:
        gk = ctx.dest_resolved / rel_dir / ".gitkeep"
        if not gk.exists():
            gk.write_text("", encoding="utf-8")

    builtin_selected_ids = [pid for pid, _, _, src_kind in ctx.selected_entries if src_kind == "builtin"]
    for pid, pdir, _pdata, src_kind in ctx.selected_entries:
        if src_kind == "local":
            dst_pdir = ctx.dest_resolved / PROJECT_PLUGINS_REL / pid
            if dst_pdir.exists():
                shutil.rmtree(dst_pdir)
            shutil.copytree(
                pdir,
                dst_pdir,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
    proj_cfg = read_project_config(ctx.dest_resolved)
    proj_cfg["enabled_plugins"] = builtin_selected_ids
    write_project_config(ctx.dest_resolved, proj_cfg)


def _render_workspace_placeholders(ctx: _InitContext, archive_name_used: str) -> bool:
    """按运行模式与归档状态调整 README.md，并全量替换模板占位符。"""
    readme_path = ctx.dest_resolved / "README.md"
    if readme_path.is_file():
        readme_txt = readme_path.read_text(encoding="utf-8")
        readme_changed = False
        if not ctx.docker_enabled:
            host_readme_updates = (
                (
                    r"^(- \*\*最近完成与验证结论\*\*：).*$",
                    r"\g<1>通过模板完成项目初始化（本机无容器模式），基线治理自检待运行。",
                ),
                (
                    r"^(- \*\*阻塞 / 待决\*\*：).*$",
                    r"\g<1>无阻塞；准备项目独立虚拟环境并补充项目约定。",
                ),
            )
            for pat, repl in host_readme_updates:
                new_txt = re.sub(pat, repl, readme_txt, count=1, flags=re.MULTILINE)
                if new_txt != readme_txt:
                    readme_txt = new_txt
                    readme_changed = True
        if archive_name_used:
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
                readme_txt = new_txt
                readme_changed = True
        if readme_changed:
            readme_path.write_text(readme_txt, encoding="utf-8", newline="\n")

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


def _write_initial_decisions_and_changelog(
    ctx: _InitContext,
    tags_raw: str | None,
    archive_name_used: str,
    archived_count: int,
    skip_log_render: bool,
) -> bool:
    """写入初始 D001 决策记录，并在启用 changelog 时初始化事件底账与视图。"""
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
            f"采用原生 Docker Compose（`{COMPOSE_REL}` 服务 `box`）与 `AGENTS.md` + `.awkit/` + `docs/dev/` 协作体系{archive_note}。"
        )
    else:
        d001_decision = (
            f"基于模板 v{ctx.tpl_version}（本机无容器模式，插件：{plugins_desc}）初始化 `{ctx.name}`，"
            f"采用独立虚拟环境与 `AGENTS.md` + `.awkit/` + `docs/dev/` 协作体系{archive_note}。"
        )
    decisions_txt = (
        "# 关键决策记录\n\n"
        "> 追加式记录，每条 ≤ 5 行，编号 `D001` 起。决策被替代时不删除原记录，追加新编号并在原条目标注“已被 DXXX 替代”。\n\n"
        "## D001\n\n"
        f"- **日期**：{ctx.today}\n"
        f"- **决策**：{d001_decision}\n"
        "- **原因**：隔离运行环境、固化依赖并保障多 AI 协作交接与插件扩展一致性。\n"
    )
    decisions_file = ctx.dest_resolved / DECISIONS_REL
    decisions_file.parent.mkdir(parents=True, exist_ok=True)
    decisions_file.write_text(decisions_txt, encoding="utf-8", newline="\n")

    schema_dst = ctx.dest_resolved / ".awkit" / "log_schema.json"
    if not (ctx.has_changelog and schema_dst.is_file()):
        return True

    schema = json.loads(schema_dst.read_text(encoding="utf-8-sig"))
    schema_tags = schema.setdefault("tags", {})
    for _, _, pdata, _ in ctx.selected_entries:
        schema_tags.update((pdata.get("contributions", {}) or {}).get("log_tags") or {})
    if tags_raw:
        schema["tags"] = _parse_tags(tags_raw, schema_tags)
    schema_dst.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    allowed_tags = list(schema.get("tags", {}))
    init_tags = [t for t in ("docs", "env") if t in allowed_tags][:2] or allowed_tags[:1]
    ev_summary = (
        f"基于模板 v{ctx.tpl_version} 接管初始化 {ctx.name}（旧内容已存档至 {archive_name_used}/）"
        if archive_name_used
        else f"基于模板 v{ctx.tpl_version} 初始化 {ctx.name}（plugins: {','.join(ctx.selected_ids) or 'none'}）"
    )
    if len(ev_summary) > 100:
        ev_summary = ev_summary[:97] + "..."
    init_event = {
        "ts": ctx.now_ts,
        "level": "M",
        "action": "feat",
        "tags": init_tags,
        "tool": "create_project",
        "summary": ev_summary,
        "refs": ["D001"],
    }
    (ctx.dest_resolved / ".awkit" / "events.jsonl").write_text(
        json.dumps(init_event, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if not skip_log_render:
        rc_render = plugins.run_plugin_tool(ctx.dest_resolved, "changelog", "log_tool", ["render"])
        if rc_render != 0:
            print("[FAIL] 渲染初始 docs/dev/changelog.md 失败", file=sys.stderr)
            return False
    return True


def _init_git_repo_and_hooks(dest_resolved: Path) -> None:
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
    if (dest_resolved / ".git").exists():
        from . import hook_bus

        hook_bus.install_git_pre_commit_hook(dest_resolved)


def _print_post_init_guidance(
    ctx: _InitContext,
    args: argparse.Namespace,
    written_bridges: list[str],
    written_devcontainer: Path | None,
    archive_name_used: str,
    archived_count: int,
) -> int:
    print(f"[OK] 新项目已生成 (模板 v{ctx.tpl_version}, plugins={ctx.selected_ids or ['none']}): {ctx.dest_resolved}")
    if args.git:
        _init_git_repo_and_hooks(ctx.dest_resolved)
    if not ctx.docker_enabled:
        print("[INFO] 运行模式: 本机虚拟环境 (--no-docker，未生成 .docker/)")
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
                "如需启用其完整容器工具链，可随时执行：awkit upgrade --dest . --docker"
            )
            step_idx += 1
        if "remote-docker" in ctx.selected_ids:
            host_steps.append(
                f"  {step_idx}) 已选插件 remote-docker：如需本机 .docker/compose.yml 与 .docker/.env 配合远程编排，"
                "可执行：awkit upgrade --dest . --docker"
            )
            step_idx += 1
        print("\n后续步骤（本机无容器模式，建议在项目独立虚拟环境中运行业务代码）：\n" + "\n".join(host_steps))
        return 0

    if args.build_image:
        rc_img = docker_images.cmd_build_image(dest=ctx.dest_resolved, targets=[])
        if rc_img != 0:
            return rc_img

    compose_cmd = f"docker compose -f {COMPOSE_REL}"
    registry = docker_images.collect_base_images(ctx.dest_resolved)
    required_specs = docker_images.required_images_for_project(ctx.dest_resolved, registry)
    missing_imgs = [
        spec.name for spec in required_specs
        if docker_images.docker_image_exists(spec.image) is False
    ]
    if not missing_imgs:
        steps = [
            f"  1) 启动容器：cd {ctx.dest_resolved} && {compose_cmd} up -d --build",
            f"  2) 运行基线体检：awkit brief && {compose_cmd} exec box awkit lint",
        ]
        print(f"\n后续步骤（本机已有 {ctx.box_base_img}）：\n" + "\n".join(steps))
    else:
        targets = " ".join(missing_imgs)
        print(
            "\n后续步骤：\n"
            f"  1) 首次构建共用基础镜像（本机仅需一次）：cd {ctx.dest_resolved} && awkit docker build {targets} --dest .\n"
            f"  2) 启动统一工作容器 box：{compose_cmd} up -d --build\n"
            f"  3) 运行基线体检：awkit brief && {compose_cmd} exec box awkit lint"
        )
    return 0


def main(
    argv: list[str] | None = None,
    *,
    prog: str | None = None,
    configure_io: bool = True,
    skip_log_render: bool = False,
) -> int:
    if configure_io:
        configure_stdio()
    args = build_parser(prog=prog).parse_args(argv)

    ctx = _resolve_and_validate_init(args)
    if ctx is None:
        return 1
    if args.dry_run:
        return _print_dry_run_plan(ctx, args)

    archived = _archive_existing_contents(ctx, args.archive_existing)
    if archived is None:
        return 1
    archive_name_used, archived_count = archived

    _copy_template_and_plugins(ctx)
    if not _render_workspace_placeholders(ctx, archive_name_used):
        return 1

    if ctx.docker_enabled:
        write_docker_env(
            ctx.dest_resolved,
            fonts_dir=ctx.detected_fonts if (ctx.needs_host_fonts and ctx.detected_fonts) else None,
            uid_gid=ctx.uid_gid if ctx.uid_gid != (0, 0) else None,
        )

    sync_res = sync_project_plugins(ctx.dest_resolved, sync_skills=args.skills)
    if sync_res["errors"]:
        for err in sync_res["errors"]:
            print(f"[FAIL] 插件同步校验失败: {err}", file=sys.stderr)
        return 1

    written_bridges = write_bridge_files(ctx.dest_resolved, ctx.bridges)
    written_devcontainer = write_devcontainer_file(ctx.dest_resolved, ctx.title) if args.devcontainer else None

    if not _write_initial_decisions_and_changelog(
        ctx, args.tags, archive_name_used, archived_count, skip_log_render
    ):
        return 1

    manifest = common.build_manifest(
        dest=ctx.dest_resolved,
        kit_version=ctx.tpl_version,
        kit_commit=ctx.kit_commit,
        project_name=ctx.name,
        project_title=ctx.title,
        project_desc=ctx.desc,
        base_image=ctx.base_image if ctx.docker_enabled else "",
        enabled_plugins=ctx.selected_ids,
        bridges=ctx.bridges,
        devcontainer=args.devcontainer,
        applied_migrations=all_migration_ids(),
        kit_source=ctx.kit_source or None,
        docker=ctx.docker_enabled,
    )
    common.write_manifest(ctx.dest_resolved, manifest)
    return _print_post_init_guidance(
        ctx, args, written_bridges, written_devcontainer, archive_name_used, archived_count
    )


if __name__ == "__main__":
    raise SystemExit(main())
