#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 template/ 与可选 packs/ 一键派生新业务项目的生成器（零第三方依赖）。

用法示例：
    python scripts/create_project.py --list-packs
    python scripts/create_project.py --dest ../my_proj --name my_proj
    python scripts/create_project.py --dest ../my_proj --name my_proj --container my_box --packs none
    python scripts/create_project.py --dest ../my_proj --name my_proj --packs sci-compute,report-cn --title "科研报告项目"
    python scripts/create_project.py --dest ../my_proj --name my_proj --bridges all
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

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from kit_common import (  # noqa: E402
    CONTAINER_RE,
    DEVCONTAINER_REL,
    GITKEEP_DIRS,
    LEFTOVER_RE,
    MANIFEST_REL,
    NAME_RE,
    REPO_ROOT,
    STANDARD_DIRS,
    TEMPLATE_DIR,
    append_lines,
    build_manifest,
    check_pack_conflicts,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    discover_packs,
    get_kit_commit,
    get_pack_file_maps,
    get_tz,
    parse_base_image,
    parse_bridges,
    parse_kit_version,
    resolve_pack_selection,
    validate_pack_manifest,
    write_bridge_files,
    write_devcontainer_file,
    write_manifest,
    write_root_env,
)

TEXT_EXTS = {".md", ".yml", ".yaml", ".py", ".json", ".txt"}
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


def _replace_pack_slot(text: str, marker: str, lines: list[str]) -> str:
    if lines:
        return text.replace(marker, "\n".join(lines))
    return re.sub(rf"\r?\n?{re.escape(marker)}", "", text)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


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


def main() -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list-packs", action="store_true", help="列出所有可用能力包并退出")
    ap.add_argument("--dest", type=Path, help="新项目目标目录路径（若已存在，可交互确认或传 --archive-existing 存档后初始化）")
    ap.add_argument("--name", help="新项目名称 / Compose 栈名（小写字母/数字/_/-）")
    ap.add_argument("--container", default="", help="新 Docker 容器名（可选，默认 <name>_box；字母/数字/_/-/.）")
    ap.add_argument("--title", help="项目展示标题（默认同 --name）")
    ap.add_argument("--desc", default="待补充项目一句话介绍。", help="项目一句话介绍")
    ap.add_argument(
        "--packs",
        action="append",
        default=None,
        help="可选：选择能力包（默认生成纯净轻量通用底座；传 all 安装全部包；支持逗号分隔或重复传参自由多选，如 sci-compute,report-cn，亦支持 all,-report-cn 排除语法）",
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
        "--devcontainer",
        action="store_true",
        help="可选：生成 .devcontainer/devcontainer.json 复用根 compose.yml，支持 VS Code/Cursor 一键 Reopen in Container",
    )
    ap.add_argument("--tags", help="可选：自定义日志领域标签，逗号分隔（支持 tag 或 tag:说明）")
    ap.add_argument("--archive-existing", action="store_true", help="目标目录已存在时自动存档原有内容，不交互询问")
    ap.add_argument("--archive-dir", default="legacy", help="已有内容存档子目录名（默认 legacy）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演将执行的操作，不实际创建目录或写入文件")
    args = ap.parse_args()

    available_packs = discover_packs()
    if args.list_packs:
        print("=== 可用能力包 (packs/) ===")
        if not available_packs:
            print("  （暂无能力包）")
        for pname, (_, pdata) in available_packs.items():
            base_img = pdata.get("docker", {}).get("base_layer", {}).get("image", "复用基础镜像")
            ver = pdata.get("version", "1.0.0")
            tag = "默认" if pdata.get("default", True) else "可选"
            print(f"  - {pname} (v{ver}, {tag}) [镜像: {base_img}]: {pdata.get('description', '')}")
        return 0

    if not args.dest or not args.name:
        print("[FAIL] 必须提供 --dest 与 --name（或使用 --list-packs）", file=sys.stderr)
        return 1
    if not NAME_RE.match(args.name):
        print(f"[FAIL] 非法 --name {args.name!r}（须以小写字母或数字开头，仅含 a-z/0-9/_/-）", file=sys.stderr)
        return 1
    container = args.container.strip() or f"{args.name}_box"
    if not CONTAINER_RE.match(container):
        print(f"[FAIL] 非法 --container {container!r}（须以字母或数字开头，仅含字母/数字/_/./-）", file=sys.stderr)
        return 1
    if not CONTAINER_RE.match(args.archive_dir) or args.archive_dir == ".git":
        print(f"[FAIL] 非法 --archive-dir {args.archive_dir!r}（须为有效子目录名且不能为 .git）", file=sys.stderr)
        return 1
    if not TEMPLATE_DIR.is_dir():
        print(f"[FAIL] 未找到模板目录: {TEMPLATE_DIR}", file=sys.stderr)
        return 1

    try:
        bridges = parse_bridges(args.bridges)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    try:
        selected_names = resolve_pack_selection(args.packs, available_packs)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    selected_packs = [(name, *available_packs[name]) for name in selected_names]
    pack_errs: list[str] = []
    for _, pdir, pdata in selected_packs:
        pack_errs.extend(validate_pack_manifest(pdir, pdata))
    pack_errs.extend(check_pack_conflicts(selected_packs))
    if pack_errs:
        for e in pack_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    pack_top_levels: set[str] = set()
    for _, _, pdata in selected_packs:
        p_managed, p_seed = get_pack_file_maps(pdata)
        copy_dirs = pdata.get("docker", {}).get("copy_dirs", {})
        for dst_rel in list(p_managed.values()) + list(p_seed.values()) + list(copy_dirs.values()):
            parts = [p for p in Path(dst_rel).parts if p not in ("", ".")]
            if parts:
                pack_top_levels.add(parts[0])

    reserved_archive_names = (
        {p.name for p in TEMPLATE_DIR.iterdir()}
        | {d.split("/")[0] for d in STANDARD_DIRS}
        | {"CLAUDE.md", "GEMINI.md", ".github", ".git", ".devcontainer", ".agents"}
        | pack_top_levels
    )
    if args.archive_dir.lower() in {n.lower() for n in reserved_archive_names}:
        print(f"[FAIL] --archive-dir {args.archive_dir!r} 与模板保留目录重名，请更换其他名称", file=sys.stderr)
        return 1

    tpl_version = parse_kit_version()
    kit_commit = get_kit_commit()
    base_image = parse_base_image()
    needs_host_fonts = False
    for _, _, pdata in selected_packs:
        docker_cfg = pdata.get("docker", {})
        if docker_cfg.get("needs_host_fonts"):
            needs_host_fonts = True
        bl = docker_cfg.get("base_layer")
        if bl and bl.get("image"):
            base_image = bl["image"]

    repo_resolved = REPO_ROOT.resolve()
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

    has_changelog = "changelog" in selected_names
    if args.tags and not has_changelog:
        print("[FAIL] --tags 仅在启用 changelog 能力包时可用（请追加 --packs changelog）", file=sys.stderr)
        return 1

    preview_tags: dict[str, str] = {}
    if has_changelog:
        for pname, pdir, pdata in selected_packs:
            if pname == "changelog":
                p_managed, p_seed = get_pack_file_maps(pdata)
                for src_rel, dst_rel in list(p_managed.items()) + list(p_seed.items()):
                    if dst_rel == "ai_docs/log_schema.json" and (pdir / src_rel).is_file():
                        preview_tags.update(json.loads((pdir / src_rel).read_text(encoding="utf-8")).get("tags", {}))
        if not preview_tags and (TEMPLATE_DIR / "ai_docs" / "log_schema.json").is_file():
            preview_tags.update(json.loads((TEMPLATE_DIR / "ai_docs" / "log_schema.json").read_text(encoding="utf-8")).get("tags", {}))
        for _, _, pdata in selected_packs:
            preview_tags.update(pdata.get("log_tags", {}))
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
        print(f"  - 复制底座 {TEMPLATE_DIR} (v{tpl_version}, 基础镜像 {base_image}) -> {dest_resolved}")
        print(f"  - 能力包: {selected_names or ['(无)']}")
        print(f"  - 工具桥接文件: {bridges or ['(不生成)']}")
        if args.devcontainer:
            print(f"  - 生成 Dev Container 桥接: {DEVCONTAINER_REL}")
        print(f"  - 创建标准目录: {', '.join(STANDARD_DIRS)}")
        print(f"  - 生成受管清单: {MANIFEST_REL}")
        if needs_host_fonts:
            print(f"  - 探测宿主机字体目录: {detected_fonts} -> .env")
        if uid_gid != (0, 0):
            print(f"  - 探测宿主机 UID/GID: {uid_gid[0]}:{uid_gid[1]} -> .env")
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

    shutil.copytree(
        TEMPLATE_DIR,
        dest_resolved,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    for rel_dir in STANDARD_DIRS:
        (dest_resolved / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_dir in GITKEEP_DIRS:
        gk = dest_resolved / rel_dir / ".gitkeep"
        if not gk.exists():
            gk.write_text("", encoding="utf-8")

    lint_cfg_path = dest_resolved / "ai_docs" / "lint_config.json"
    lint_cfg = json.loads(lint_cfg_path.read_text(encoding="utf-8"))

    b2_lines: list[str] = []
    b4_lines: list[str] = []
    b5_lines: list[str] = []
    tools_lines: list[str] = []
    compose_services_lines: list[str] = []
    compose_volumes_lines: list[str] = []
    pack_added_reqs: dict[str, list[str]] = {}
    pack_added_apts: dict[str, list[str]] = {}

    for pname, pdir, pdata in selected_packs:
        docker_cfg = pdata.get("docker", {})
        bl = docker_cfg.get("base_layer")
        if bl:
            df_src = pdir / bl["dockerfile"]
            df_dst = dest_resolved / ".docker" / "base" / df_src.name
            shutil.copy2(df_src, df_dst)
            for extra in bl.get("extra_files", []):
                ex_src = pdir / extra
                shutil.copy2(ex_src, dest_resolved / ".docker" / "base" / ex_src.name)

        if docker_cfg.get("compose_fragment"):  # legacy (v0.4.x); 新包请使用 compose_services/compose_volumes
            frag_src = pdir / docker_cfg["compose_fragment"]
            shutil.copy2(frag_src, dest_resolved / ".docker" / frag_src.name)

        compose_services_lines.extend(docker_cfg.get("compose_services", []))
        compose_volumes_lines.extend(docker_cfg.get("compose_volumes", []))

        for src_rel, dst_rel in docker_cfg.get("copy_dirs", {}).items():
            dst_dir = dest_resolved / dst_rel
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            shutil.copytree(pdir / src_rel, dst_dir)

        managed_map, seed_map = get_pack_file_maps(pdata)
        for src_rel, dst_rel in list(managed_map.items()) + list(seed_map.items()):
            dst_file = dest_resolved / dst_rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pdir / src_rel, dst_file)

        for mod_name in pdata.get("lint_enable", []):
            if mod_name not in lint_cfg["enabled"]:
                lint_cfg["enabled"].append(mod_name)
        lint_cfg.setdefault("options", {}).update(pdata.get("lint_options", {}))

        added_r = append_lines(dest_resolved / ".docker" / "requirements.txt", pdata.get("project_requirements", []))
        if added_r:
            pack_added_reqs[pname] = [x.strip() for x in added_r if x.strip() and not x.strip().startswith("#")]
        added_a = append_lines(dest_resolved / ".docker" / "apt-packages.txt", pdata.get("project_apt_packages", []))
        if added_a:
            pack_added_apts[pname] = [x.strip() for x in added_a if x.strip() and not x.strip().startswith("#")]
        append_lines(dest_resolved / ".gitignore", pdata.get("gitignore_append", []))
        b2_lines.extend(pdata.get("agents_b2_append", []))
        b4_lines.extend(pdata.get("agents_b4_append", []))
        b5_lines.extend(pdata.get("agents_b5_append", []))
        tools_lines.extend(pdata.get("tools_index_append", []))

    lint_cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    compose_path = dest_resolved / "compose.yml"
    if compose_path.is_file():
        compose_txt = compose_path.read_text(encoding="utf-8")
        compose_txt = _replace_pack_slot(compose_txt, "  # PACK:SERVICES", compose_services_lines)
        compose_txt = _replace_pack_slot(compose_txt, "      # PACK:VOLUMES", compose_volumes_lines)
        compose_path.write_text(compose_txt, encoding="utf-8", newline="\n")

    agents_path = dest_resolved / "AGENTS.md"
    agents_txt = agents_path.read_text(encoding="utf-8")
    agents_txt = _replace_pack_slot(agents_txt, "<!-- PACK:B2 -->", b2_lines)
    agents_txt = _replace_pack_slot(agents_txt, "<!-- PACK:B4 -->", b4_lines)
    agents_txt = _replace_pack_slot(agents_txt, "<!-- PACK:B5 -->", b5_lines)
    if archive_name_used:
        agents_txt = re.sub(
            r"^(- \*\*下一步\*\*：).*$",
            rf"\g<1>启动容器，将 `{archive_name_used}/` 中的原有文件按 A2 归属迁移至对应目录并验证后清理 `{archive_name_used}/`。",
            agents_txt,
            count=1,
            flags=re.MULTILINE,
        )
    agents_path.write_text(agents_txt, encoding="utf-8", newline="\n")

    tools_path = dest_resolved / "ai_src" / "TOOLS.md"
    if tools_path.is_file():
        tools_txt = _replace_pack_slot(tools_path.read_text(encoding="utf-8"), "<!-- PACK:TOOLS -->", tools_lines)
        tools_path.write_text(tools_txt, encoding="utf-8", newline="\n")

    replacements = {
        "{{PROJECT_NAME}}": args.name,
        "{{CONTAINER_NAME}}": container,
        "{{PROJECT_TITLE}}": title,
        "{{PROJECT_DESC}}": args.desc,
        "{{INIT_DATE}}": today,
        "{{BASE_IMAGE}}": base_image,
        "{{PACKS}}": ", ".join(selected_names) if selected_names else "无",
    }

    leftovers: list[str] = []
    for fp in dest_resolved.rglob("*"):
        if not fp.is_file():
            continue
        rel_parts = fp.relative_to(dest_resolved).parts
        if ".git" in rel_parts or (archive_name_used and rel_parts[0] == archive_name_used):
            continue
        if fp.suffix.lower() not in TEXT_EXTS and fp.name not in (".gitignore", "Dockerfile"):
            continue
        txt = fp.read_text(encoding="utf-8")
        for k, v in replacements.items():
            txt = txt.replace(k, v)
        fp.write_text(txt, encoding="utf-8", newline="\n")
        hits = LEFTOVER_RE.findall(txt)
        if hits:
            leftovers.append(f"{fp.relative_to(dest_resolved)}: {sorted(set(hits))}")

    if leftovers:
        print(f"[FAIL] 存在未替换的模板占位符或插槽: {leftovers}", file=sys.stderr)
        return 1

    if needs_host_fonts or uid_gid != (0, 0):
        write_root_env(
            dest_resolved,
            fonts_dir=detected_fonts if needs_host_fonts else None,
            uid_gid=uid_gid,
        )

    written_bridges = write_bridge_files(dest_resolved, bridges)
    written_devcontainer = write_devcontainer_file(dest_resolved, title) if args.devcontainer else None

    packs_desc = ", ".join(selected_names) if selected_names else "无（纯净通用底座）"
    archive_note = f"；原有 {archived_count} 项内容已存档至 `{archive_name_used}/`" if archive_name_used else ""
    decisions_txt = (
        "# 关键决策记录\n\n"
        "> 追加式记录，每条 ≤ 5 行，编号 `D001` 起。决策被替代时不删除原记录，追加新编号并在原条目标注“已被 DXXX 替代”。\n\n"
        "## D001\n\n"
        f"- **日期**：{today}\n"
        f"- **决策**：基于模板 v{tpl_version}（基础镜像 `{base_image}`，能力包：{packs_desc}）初始化 `{args.name}`，采用原生 Docker Compose（服务 `box`）与 `AGENTS.md` + `ai_docs/` 协作体系{archive_note}。\n"
        "- **原因**：隔离运行环境、固化依赖并保障多 AI 协作交接一致性。\n"
    )
    (dest_resolved / "ai_docs" / "decisions.md").write_text(decisions_txt, encoding="utf-8", newline="\n")

    schema_dst = dest_resolved / "ai_docs" / "log_schema.json"
    log_tool_dst = dest_resolved / "ai_src" / "log_tool.py"
    if schema_dst.is_file() and log_tool_dst.is_file():
        schema = json.loads(schema_dst.read_text(encoding="utf-8-sig"))
        schema_tags = schema.setdefault("tags", {})
        for _, _, pdata in selected_packs:
            schema_tags.update(pdata.get("log_tags", {}))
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
        ev_summary = f"基于模板 v{tpl_version} 初始化 {args.name}（packs: {','.join(selected_names) or 'none'}）"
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

        subprocess.run(
            [sys.executable, str(log_tool_dst), "render"],
            check=True,
        )

    manifest = build_manifest(
        dest=dest_resolved,
        kit_version=tpl_version,
        kit_commit=kit_commit,
        project_name=args.name,
        container_name=container,
        project_title=title,
        project_desc=args.desc,
        base_image=base_image,
        selected_packs=selected_packs,
        bridges=bridges,
        pack_added_requirements=pack_added_reqs,
        pack_added_apt_packages=pack_added_apts,
        devcontainer=args.devcontainer,
        applied_migrations=["0.5.0"],
    )
    write_manifest(dest_resolved, manifest)

    print(f"[OK] 新项目已生成 (模板 v{tpl_version}, packs={selected_names or ['none']}): {dest_resolved}")
    if written_bridges:
        print(f"[INFO] 已生成工具桥接文件: {written_bridges}")
    if written_devcontainer:
        print(f"[INFO] 已生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    if archive_name_used:
        print(f"[INFO] 原目录 {archived_count} 项内容已原封不动存档至: {dest_resolved / archive_name_used}")
        print(
            f"\n你可以手动将 `{archive_name_used}/` 中的文件按 AGENTS.md A2 整理至 src/、docs/、reference/、deliverables/，"
            "或复制以下提示词发给任意 AI 工具协助改造：\n"
            "------------------------------------------------------------\n"
            f"请先阅读本项目 AGENTS.md。原项目的历史文件已原样存档在 `{archive_name_used}/` 目录下。\n"
            f"请你先盘点 `{archive_name_used}/` 的全部内容并给出迁移方案（确认后再动手）：\n"
            "1. 按 AGENTS.md A2 的文件归属规则，将代码、文档、原始只读参考资料与交付件分别归位至 src/、docs/、reference/、deliverables/；\n"
            "2. 提取原有环境依赖至 .docker/requirements.txt 或 .docker/apt-packages.txt；\n"
            "3. 刷新 AGENTS.md 的 B1–B3 项目说明与交付线映射，并运行 `python ai_src/lint.py` 校验通过；\n"
            f"4. 经我确认迁移无误后，再清理 `{archive_name_used}/`。\n"
            "------------------------------------------------------------"
        )
    if _docker_image_exists(base_image):
        print(
            f"\n后续步骤（本机已有 {base_image}）：\n"
            f"  1) 启动容器：cd {dest_resolved} && docker compose up -d\n"
            "  2) 运行基线体检：python ai_src/lint.py --brief && docker compose exec box python ai_src/lint.py"
        )
    else:
        build_svc = "report-base" if base_image.startswith("common-ai-report:") else "base-image"
        print(
            "\n后续步骤：\n"
            f"  1) 首次构建共用基础镜像（本机仅需一次）：cd {dest_resolved} && docker compose --profile base build {build_svc}\n"
            "  2) 启动容器：docker compose up -d\n"
            "  3) 运行基线体检：python ai_src/lint.py --brief && docker compose exec box python ai_src/lint.py"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
