#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 template/ 与可选 plugins/ 一键派生新业务项目的生成器（零第三方依赖）。

用法示例：
    python scripts/create_project.py --list-plugins
    python scripts/create_project.py --dest ../my_proj --name my_proj
    python scripts/create_project.py --dest ../my_proj --name my_proj --plugins none
    python scripts/create_project.py --dest ../my_proj --name my_proj --plugins sci-compute,report-cn --title "科研报告项目"
    python scripts/create_project.py --dest ../my_proj --name my_proj --plugins ./my-local-plugin --bridges claude
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from scripts.kit import common, plugins
from scripts.kit.common import (
    COMPOSE_REL,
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
    sha256_dir,
    write_bridge_files,
    write_devcontainer_file,
    write_docker_env,
)
from scripts.kit.migrations import all_migration_ids
from scripts.kit.plugins import (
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


def _docker_image_exists(image: str) -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    ap.add_argument("--list-plugins", action="store_true", help="列出所有内置可用插件并退出")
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
    ap.add_argument("--tags", help="可选：自定义日志领域标签，逗号分隔（仅启用 changelog 插件时可用）")
    ap.add_argument("--archive-existing", action="store_true", help="目标目录已存在时自动存档原有内容，不交互询问")
    ap.add_argument("--archive-dir", default="legacy", help="已有内容存档子目录名（默认 legacy）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演将执行的操作，不实际创建目录或写入文件")
    return ap


def main(
    argv: list[str] | None = None,
    *,
    prog: str | None = None,
    configure_io: bool = True,
    skip_log_render: bool = False,
) -> int:
    if configure_io:
        configure_stdio()
    ap = build_parser(prog=prog)
    args = ap.parse_args(argv)

    builtin_plugins = plugins.discover_builtin_plugins()
    if args.list_plugins:
        print(format_plugins_list(builtin_plugins))
        return 0

    if not args.dest or not args.name:
        print("[FAIL] 必须提供 --dest 与 --name（或使用 --list-plugins）", file=sys.stderr)
        return 1
    if not NAME_RE.match(args.name):
        print(f"[FAIL] 非法 --name {args.name!r}（须以小写字母或数字开头，仅含 a-z/0-9/_/-）", file=sys.stderr)
        return 1
    if not DIR_NAME_RE.match(args.archive_dir) or args.archive_dir == ".git":
        print(f"[FAIL] 非法 --archive-dir {args.archive_dir!r}（须为有效子目录名且不能为 .git）", file=sys.stderr)
        return 1
    if args.no_docker and args.devcontainer:
        print("[FAIL] --devcontainer 依赖 Docker 容器编排，不能与 --no-docker 同时使用", file=sys.stderr)
        return 1

    docker_enabled = not args.no_docker

    template_dir = common.TEMPLATE_DIR
    repo_root = common.REPO_ROOT
    if not template_dir.is_dir():
        print(f"[FAIL] 未找到模板目录: {template_dir}", file=sys.stderr)
        return 1

    try:
        bridges = parse_bridges(args.bridges)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    try:
        selected_entries = resolve_plugin_specs(args.plugins, builtin_plugins)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    tpl_version = common.parse_kit_version()
    plugin_errs: list[str] = []
    for _, pdir, _, _ in selected_entries:
        _, errs = validate_plugin_dir(pdir, kit_version=tpl_version)
        plugin_errs.extend(errs)
    plugin_errs.extend(check_plugin_conflicts([(pid, pdir, pdata) for pid, pdir, pdata, _ in selected_entries]))
    if plugin_errs:
        for e in plugin_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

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
        return 1

    kit_commit = common.get_kit_commit()
    kit_source = common.get_kit_source()
    base_image = common.parse_base_image()
    selected_plugins_map = {pid: (pdir, pdata) for pid, pdir, pdata, _ in selected_entries}
    box_base_img = plugins.expected_box_base_image(selected_plugins_map, base_image)
    needs_host_fonts = any(
        bool((pdata.get("contributions", {}) or {}).get("docker", {}).get("needs_host_fonts"))
        for _, _, pdata, _ in selected_entries
    )
    selected_ids = [pid for pid, _, _, _ in selected_entries]

    repo_resolved = repo_root.resolve()
    dest_resolved = args.dest.resolve()
    if (
        dest_resolved == repo_resolved
        or repo_resolved in dest_resolved.parents
        or dest_resolved in repo_resolved.parents
        or dest_resolved.parent == dest_resolved
    ):
        print(f"[FAIL] 目标路径不得位于模板仓库内或包含模板仓库: {dest_resolved}", file=sys.stderr)
        return 1
    if dest_resolved.exists() and not dest_resolved.is_dir():
        print(f"[FAIL] 目标路径是已存在的文件，无法初始化: {dest_resolved}", file=sys.stderr)
        return 1

    title = args.title or args.name
    now_bj = datetime.now(BJ_TZ)
    today = now_bj.strftime("%Y-%m-%d")
    now_ts = now_bj.strftime("%Y-%m-%d %H:%M")

    existing_entries: list[Path] = []
    planned_archive_name = ""
    if dest_resolved.is_dir():
        existing_entries = [p for p in sorted(dest_resolved.iterdir()) if p.name != ".git"]
        if existing_entries:
            planned_archive_name = args.archive_dir
            if (dest_resolved / planned_archive_name).exists():
                planned_archive_name = f"{args.archive_dir}_{now_bj.strftime('%Y%m%d-%H%M%S')}"

    has_changelog = "changelog" in selected_ids
    if args.tags and not has_changelog:
        print("[FAIL] --tags 仅在启用 changelog 插件时可用（请追加 --plugins changelog）", file=sys.stderr)
        return 1

    preview_tags: dict[str, str] = {}
    if has_changelog:
        for pid, pdir, pdata, _ in selected_entries:
            if pid == "changelog":
                seeds_cfg = (pdata.get("contributions", {}) or {}).get("workspace_seeds") or {}
                for src_rel, dst_rel in seeds_cfg.items():
                    if Path(str(dst_rel).replace("\\", "/")).as_posix() == "ai_docs/log_schema.json":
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
                return 1

    uid_gid = detect_host_uid_gid()
    detected_fonts = detect_host_fonts_dir() if needs_host_fonts else ""

    if args.dry_run:
        print(f"[DRY-RUN] 预演派生新项目 -> {dest_resolved}")
        if existing_entries:
            print(f"  - 存档原有 {len(existing_entries)} 项内容 -> {planned_archive_name}/（根目录 .git/ 将保留）")
        if docker_enabled:
            print("  - 运行模式: Docker 容器沙箱 (box)")
            img_summary = (
                f"底座基础镜像 {base_image}, box 镜像 {box_base_img}"
                if box_base_img != base_image
                else f"基础镜像 {base_image}"
            )
            print(f"  - 复制底座 {template_dir} (v{tpl_version}, {img_summary}) -> {dest_resolved}")
        else:
            print("  - 运行模式: 本机虚拟环境 (--no-docker，不生成 .docker/)")
            print(f"  - 复制底座 {template_dir} (v{tpl_version}, 跳过 .docker/) -> {dest_resolved}")
        plug_disp = [f"{pid} ({src_kind})" for pid, _, _, src_kind in selected_entries] or ["(无)"]
        print(f"  - 插件: {plug_disp}")
        print(f"  - 工具桥接文件: {bridges or ['(不生成)']}")
        if args.devcontainer:
            print(f"  - 生成 Dev Container 桥接: {DEVCONTAINER_REL}")
        print(f"  - 创建标准目录: {', '.join(STANDARD_DIRS)}")
        print(f"  - 生成受管清单: {MANIFEST_REL}")
        if docker_enabled:
            print(f"  - 生成自解释本机环境配置: {DOCKER_ENV_REL}")
            if needs_host_fonts and detected_fonts:
                print(f"  - 探测宿主机字体目录: {detected_fonts} -> {DOCKER_ENV_REL}")
            if uid_gid != (0, 0):
                print(f"  - 探测宿主机 UID/GID: {uid_gid[0]}:{uid_gid[1]} -> {DOCKER_ENV_REL}")
        if has_changelog:
            print(f"  - 日志 tags: {list(preview_tags)}")
        return 0

    archive_name_used = ""
    archived_count = 0
    if existing_entries:
        if not args.archive_existing:
            print(f"[WARN] 目标目录已存在（含 {len(existing_entries)} 项原有内容，.git/ 将保留在根目录）: {dest_resolved}")
            try:
                ans = input(f"是否将原有内容存档至 {planned_archive_name}/ 并初始化模板？[y/N]: ")
            except EOFError:
                print("[CANCEL] 已取消初始化（检测到无交互输入）；如确认需要存档原目录，请追加 --archive-existing 参数重新运行。")
                return 1
            except KeyboardInterrupt:
                print("\n[CANCEL] 已取消初始化，原目录未做任何改动。")
                return 1
            if ans.strip().lower() not in ("y", "yes"):
                print("[CANCEL] 已取消初始化，原目录未做任何改动。")
                return 1
        archive_path = dest_resolved / planned_archive_name
        archive_path.mkdir(parents=True, exist_ok=True)
        for item in existing_entries:
            shutil.move(str(item), str(archive_path / item.name))
        archive_name_used = planned_archive_name
        archived_count = len(existing_entries)

    copy_ignore = (
        shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        if docker_enabled
        else shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".docker")
    )
    shutil.copytree(
        template_dir,
        dest_resolved,
        dirs_exist_ok=True,
        ignore=copy_ignore,
    )
    for rel_dir in STANDARD_DIRS:
        (dest_resolved / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_dir in GITKEEP_DIRS:
        gk = dest_resolved / rel_dir / ".gitkeep"
        if not gk.exists():
            gk.write_text("", encoding="utf-8")

    # 原子拷贝已选插件至 ai_plugins/<id>/，零侵入 AGENTS.md / TOOLS.md / .gitignore
    for pid, pdir, _pdata, _ in selected_entries:
        dst_pdir = dest_resolved / PROJECT_PLUGINS_REL / pid
        if dst_pdir.exists():
            shutil.rmtree(dst_pdir)
        shutil.copytree(
            pdir,
            dst_pdir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )

    agents_path = dest_resolved / "AGENTS.md"
    if agents_path.is_file():
        agents_txt = agents_path.read_text(encoding="utf-8")
        agents_changed = False
        if not docker_enabled:
            host_b1_updates = (
                (
                    r"^(- \*\*预期交付与验收条件\*\*：).*$",
                    r"\g<1>待首批任务明确预期交付件、验收标准与可执行验证命令（在项目独立虚拟环境中运行 `python ...`）。",
                ),
                (
                    r"^(- \*\*最近完成与验证结论\*\*：).*$",
                    r"\g<1>通过模板完成项目初始化（本机无容器模式），基线治理自检待运行。",
                ),
                (
                    r"^(- \*\*阻塞 / 待决 / 暂缓\*\*：).*$",
                    r"\g<1>无阻塞；准备项目独立虚拟环境并补充项目约定。",
                ),
                (
                    r"^(- \*\*下一步\*\*：).*$",
                    r"\g<1>补充任务验收条件，配置项目独立虚拟环境与定制 `ai_docs/lint_config.json`，开展首批任务。",
                ),
            )
            for pat, repl in host_b1_updates:
                new_txt = re.sub(pat, repl, agents_txt, count=1, flags=re.MULTILINE)
                if new_txt != agents_txt:
                    agents_txt = new_txt
                    agents_changed = True
        if archive_name_used:
            next_step_txt = (
                f"启动容器，将 `{archive_name_used}/` 中的原有文件按 A2 归属迁移至对应目录并验证后清理 `{archive_name_used}/`。"
                if docker_enabled
                else f"在项目独立虚拟环境中将 `{archive_name_used}/` 中的原有文件按 A2 归属迁移至对应目录并验证后清理 `{archive_name_used}/`。"
            )
            new_txt = re.sub(
                r"^(- \*\*下一步\*\*：).*$",
                rf"\g<1>{next_step_txt}",
                agents_txt,
                count=1,
                flags=re.MULTILINE,
            )
            if new_txt != agents_txt:
                agents_txt = new_txt
                agents_changed = True
        if agents_changed:
            agents_path.write_text(agents_txt, encoding="utf-8", newline="\n")

    replacements = {
        "{{PROJECT_NAME}}": args.name,
        "{{PROJECT_TITLE}}": title,
        "{{PROJECT_DESC}}": args.desc,
        "{{INIT_DATE}}": today,
        "{{KIT_VERSION}}": tpl_version,
    }

    leftovers: list[str] = []
    for fp in dest_resolved.rglob("*"):
        if not fp.is_file():
            continue
        rel_parts = fp.relative_to(dest_resolved).parts
        if (
            ".git" in rel_parts
            or rel_parts[0] == PROJECT_PLUGINS_REL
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
            leftovers.append(f"{fp.relative_to(dest_resolved)}: {sorted(set(hits))}")

    if leftovers:
        print(f"[FAIL] 存在未替换的模板占位符: {leftovers}", file=sys.stderr)
        return 1

    # Docker 模式下生成带完整顶部说明的自解释 .docker/.env（保留人类配置区并写入宿主机探测项）
    if docker_enabled:
        write_docker_env(
            dest_resolved,
            fonts_dir=detected_fonts if (needs_host_fonts and detected_fonts) else None,
            uid_gid=uid_gid if uid_gid != (0, 0) else None,
        )

    # 统一执行插件宿主同步（技能存根、.docker/compose.yml 插件编排区块、缺失 workspace_seeds、log_tags、.docker/.env 幂等校验）
    sync_res = sync_project_plugins(dest_resolved)
    if sync_res["errors"]:
        for err in sync_res["errors"]:
            print(f"[FAIL] 插件同步校验失败: {err}", file=sys.stderr)
        return 1

    written_bridges = write_bridge_files(dest_resolved, bridges)
    written_devcontainer = write_devcontainer_file(dest_resolved, title) if args.devcontainer else None

    plugins_desc = ", ".join(selected_ids) if selected_ids else "无（纯净通用底座）"
    box_img_desc = (
        f"底座镜像 `{base_image}`、`box` 使用 `{box_base_img}`"
        if box_base_img != base_image
        else f"基础镜像 `{base_image}`"
    )
    archive_note = f"；原有 {archived_count} 项内容已存档至 `{archive_name_used}/`" if archive_name_used else ""
    if docker_enabled:
        d001_decision = (
            f"基于模板 v{tpl_version}（{box_img_desc}，插件：{plugins_desc}）初始化 `{args.name}`，"
            f"采用原生 Docker Compose（`{COMPOSE_REL}` 服务 `box`）与 `AGENTS.md` + `ai_docs/` + `ai_plugins/` 协作体系{archive_note}。"
        )
    else:
        d001_decision = (
            f"基于模板 v{tpl_version}（本机无容器模式，插件：{plugins_desc}）初始化 `{args.name}`，"
            f"采用独立虚拟环境与 `AGENTS.md` + `ai_docs/` + `ai_plugins/` 协作体系{archive_note}。"
        )
    decisions_txt = (
        "# 关键决策记录\n\n"
        "> 追加式记录，每条 ≤ 5 行，编号 `D001` 起。决策被替代时不删除原记录，追加新编号并在原条目标注“已被 DXXX 替代”。\n\n"
        "## D001\n\n"
        f"- **日期**：{today}\n"
        f"- **决策**：{d001_decision}\n"
        "- **原因**：隔离运行环境、固化依赖并保障多 AI 协作交接与插件扩展一致性。\n"
    )
    (dest_resolved / "ai_docs" / "decisions.md").write_text(decisions_txt, encoding="utf-8", newline="\n")

    schema_dst = dest_resolved / "ai_docs" / "log_schema.json"
    log_tool_dst = dest_resolved / PROJECT_PLUGINS_REL / "changelog" / "scripts" / "log_tool.py"
    if has_changelog and schema_dst.is_file() and log_tool_dst.is_file():
        schema = json.loads(schema_dst.read_text(encoding="utf-8-sig"))
        schema_tags = schema.setdefault("tags", {})
        for _, _, pdata, _ in selected_entries:
            schema_tags.update((pdata.get("contributions", {}) or {}).get("log_tags") or {})
        if args.tags:
            schema["tags"] = _parse_tags(args.tags, schema_tags)
        schema_dst.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        allowed_tags = list(schema.get("tags", {}))
        init_tags = [t for t in ("docs", "env") if t in allowed_tags][:2]
        if not init_tags:
            init_tags = allowed_tags[:1]
        ev_summary = f"基于模板 v{tpl_version} 初始化 {args.name}（plugins: {','.join(selected_ids) or 'none'}）"
        if archive_name_used:
            ev_summary = f"基于模板 v{tpl_version} 接管初始化 {args.name}（旧内容已存档至 {archive_name_used}/）"
        if len(ev_summary) > 100:
            ev_summary = ev_summary[:97] + "..."
        init_event = {
            "ts": now_ts,
            "level": "M",
            "action": "feat",
            "tags": init_tags,
            "tool": "create_project",
            "summary": ev_summary,
            "refs": ["D001"],
        }
        (dest_resolved / "ai_docs" / "events.jsonl").write_text(
            json.dumps(init_event, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        if not skip_log_render:
            render_res = subprocess.run(
                [sys.executable, str(log_tool_dst), "--root", str(dest_resolved), "render"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if render_res.returncode != 0:
                print(
                    f"[FAIL] 渲染初始 changelog.md 失败:\n{render_res.stdout}{render_res.stderr}",
                    file=sys.stderr,
                )
                return 1

    plugins_meta = {
        pid: {
            "version": str(pdata["version"]),
            "source": src_kind,
            "digest": sha256_dir(dest_resolved / PROJECT_PLUGINS_REL / pid),
        }
        for pid, _, pdata, src_kind in selected_entries
    }
    manifest = common.build_manifest(
        dest=dest_resolved,
        kit_version=tpl_version,
        kit_commit=kit_commit,
        project_name=args.name,
        project_title=title,
        project_desc=args.desc,
        base_image=base_image if docker_enabled else "",
        plugins_meta=plugins_meta,
        bridges=bridges,
        devcontainer=args.devcontainer,
        applied_migrations=all_migration_ids(),
        kit_source=kit_source or None,
        docker=docker_enabled,
    )
    common.write_manifest(dest_resolved, manifest)

    print(f"[OK] 新项目已生成 (模板 v{tpl_version}, plugins={selected_ids or ['none']}): {dest_resolved}")
    if not docker_enabled:
        print("[INFO] 运行模式: 本机虚拟环境 (--no-docker，未生成 .docker/)")
    if written_bridges:
        print(f"[INFO] 已生成工具桥接文件: {written_bridges}")
    if written_devcontainer:
        print(f"[INFO] 已生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    if archive_name_used:
        print(f"[INFO] 原目录 {archived_count} 项内容已原封不动存档至: {dest_resolved / archive_name_used}")
        dep_migrate_line = (
            "2. 提取原有环境依赖至 .docker/requirements.txt 或 .docker/apt-packages.txt；\n"
            if docker_enabled
            else "2. 提取原有环境依赖至项目独立虚拟环境（如 requirements.txt / pyproject.toml）；\n"
        )
        print(
            f"\n你可以手动将 `{archive_name_used}/` 中的文件按 AGENTS.md A2 整理至 src/、docs/、reference/、deliverables/，"
            "或复制以下提示词发给任意 AI 工具协助改造：\n"
            "------------------------------------------------------------\n"
            f"请先阅读本项目 AGENTS.md。原项目的历史文件已原样存档在 `{archive_name_used}/` 目录下。\n"
            f"请你先盘点 `{archive_name_used}/` 的全部内容并给出迁移方案（确认后再动手）：\n"
            "1. 按 AGENTS.md A2 的文件归属规则，将代码、文档、原始只读参考资料与交付件分别归位至 src/、docs/、reference/、deliverables/；\n"
            f"{dep_migrate_line}"
            "3. 刷新 AGENTS.md 的 B1–B3 项目说明与交付线映射，并运行 `python ai_src/lint.py` 校验通过；\n"
            f"4. 经我确认迁移无误后，再清理 `{archive_name_used}/`。\n"
            "------------------------------------------------------------"
        )
    if not docker_enabled:
        host_steps: list[str] = [
            f"  1) 进入项目并运行基线体检：cd {dest_resolved} && python ai_src/lint.py --brief && python ai_src/lint.py",
        ]
        req_paths: list[str] = []
        container_toolchain_plugins: list[str] = []
        for pid, _, pdata, _ in selected_entries:
            docker_cfg = (pdata.get("contributions") or {}).get("docker") or {}
            if not isinstance(docker_cfg, dict):
                continue
            req_file = docker_cfg.get("requirements_file")
            if isinstance(req_file, str) and req_file.strip():
                norm_req = req_file.strip().replace("\\", "/")
                req_paths.append(f"{PROJECT_PLUGINS_REL}/{pid}/{norm_req}")
            if docker_cfg.get("base_image") or docker_cfg.get("compose_file"):
                container_toolchain_plugins.append(pid)
        step_idx = 2
        if req_paths:
            pip_cmds = " && ".join(f"pip install -r {p}" for p in req_paths)
            host_steps.append(f"  {step_idx}) 在项目独立虚拟环境中安装插件 Python 依赖：{pip_cmds}")
            step_idx += 1
        if container_toolchain_plugins:
            host_steps.append(
                f"  {step_idx}) 插件 {', '.join(container_toolchain_plugins)} 的纯标准库质检与工具可在本机直接运行；"
                "如需启用其完整容器工具链，可随时执行：awkit upgrade --dest . --docker"
            )
            step_idx += 1
        if "remote-docker" in selected_ids:
            host_steps.append(
                f"  {step_idx}) 已选插件 remote-docker：如需本机 .docker/compose.yml 与 .docker/.env 配合远程编排，"
                "可执行：awkit upgrade --dest . --docker"
            )
            step_idx += 1
        print("\n后续步骤（本机无容器模式，建议在项目独立虚拟环境中运行业务代码）：\n" + "\n".join(host_steps))
        return 0
    compose_cmd = f"docker compose -f {COMPOSE_REL}"
    box_base_svc = ""
    if box_base_img != base_image:
        for _, pdir, pdata, _ in selected_entries:
            dinfo = plugins.extract_plugin_docker_info(pdir, pdata)
            for item in dinfo["base_services"]:
                if item["image"] == box_base_img:
                    box_base_svc = item["service"]
                    break
            if box_base_svc:
                break

    if _docker_image_exists(box_base_img):
        steps = [
            f"  1) 启动容器：cd {dest_resolved} && {compose_cmd} up -d --build",
            f"  2) 运行基线体检：python ai_src/lint.py --brief && {compose_cmd} exec box python ai_src/lint.py",
        ]
        print(f"\n后续步骤（本机已有 {box_base_img}）：\n" + "\n".join(steps))
    else:
        build_cmds: list[str] = []
        if box_base_img == base_image:
            build_cmds.append(f"{compose_cmd} --profile base build base-image")
        elif box_base_svc:
            if not _docker_image_exists(base_image):
                build_cmds.append(f"{compose_cmd} --profile base build base-image")
            build_cmds.append(f"{compose_cmd} --profile base build {box_base_svc}")
        if build_cmds:
            build_cmd = " && ".join(build_cmds)
            step1 = f"  1) 首次构建共用基础镜像（本机仅需一次）：cd {dest_resolved} && {build_cmd}"
        else:
            step1 = f"  1) 先构建或拉取插件所需基础镜像 `{box_base_img}` 后进入项目目录：cd {dest_resolved}"
        print(
            "\n后续步骤：\n"
            f"{step1}\n"
            f"  2) 启动统一工作容器 box：{compose_cmd} up -d --build\n"
            f"  3) 运行基线体检：python ai_src/lint.py --brief && {compose_cmd} exec box python ai_src/lint.py"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
