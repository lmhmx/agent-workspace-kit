#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将已有派生项目安全升级至当前模板基线、追加/卸载能力包或接管无清单的存量项目（零第三方依赖）。

用法示例：
    python scripts/upgrade_project.py --dest ../my_proj --dry-run
    python scripts/upgrade_project.py --dest ../my_proj --add-pack report-cn
    python scripts/upgrade_project.py --dest ../legacy_proj --adopt
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from kit_common import (  # noqa: E402
    BASE_MANAGED_FILES,
    REPO_ROOT,
    TEMPLATE_DIR,
    append_lines,
    build_manifest,
    check_pack_conflicts,
    collect_managed_rel_paths,
    discover_packs,
    extract_part_a,
    get_kit_commit,
    get_pack_file_maps,
    get_tz,
    load_docker_ctl,
    parse_bridges,
    parse_kit_version,
    sha256_file,
    sha256_text,
    validate_pack_manifest,
    write_bridge_files,
    write_manifest,
)

BJ_TZ = get_tz()


def _infer_legacy_project(dest: Path, available_packs: dict) -> dict:
    agents_path = dest / "AGENTS.md"
    if not agents_path.is_file():
        raise FileNotFoundError(f"无法在目标目录找到 AGENTS.md: {dest}")
    agents_txt = agents_path.read_text(encoding="utf-8")

    m_name = re.search(r"\*\*项目名称\*\*：`([^`]+)`（([^）]+)）", agents_txt)
    name = m_name.group(1) if m_name else dest.name
    title = m_name.group(2) if m_name else name

    m_desc = re.search(r"\*\*项目介绍\*\*：([^\n]+)", agents_txt)
    desc = m_desc.group(1).strip() if m_desc else "待补充项目一句话介绍。"

    container = f"{name}_box"
    compose_path = dest / ".docker" / "docker-compose.yml"
    if compose_path.is_file():
        m_cnt = re.search(r"container_name:\s*(\S+)", compose_path.read_text(encoding="utf-8"))
        if m_cnt:
            container = m_cnt.group(1)

    packs: dict[str, str] = {}
    for pname, (_, pdata) in available_packs.items():
        docker_cfg = pdata.get("docker", {})
        frag = docker_cfg.get("compose_fragment")
        p_managed, _ = get_pack_file_maps(pdata)
        markers: list[str] = []
        if frag:
            markers.append(f".docker/{Path(frag).name}")
        markers.extend(p_managed.values())
        if markers and any((dest / rel).is_file() for rel in markers):
            packs[pname] = pdata.get("version", "1.0.0")

    m_ver = re.search(r"\*\*模板基线\*\*[^`]*`v(\d+\.\d+\.\d+)`", agents_txt)
    inferred_ver = m_ver.group(1) if m_ver else "legacy"

    base_image = "common-ai-base:0.1"
    stack_path = dest / ".docker" / "base" / "stack.json"
    if stack_path.is_file():
        try:
            layers = json.loads(stack_path.read_text(encoding="utf-8")).get("layers", [])
            if layers:
                base_image = layers[-1].get("image", base_image)
        except Exception:
            pass

    pa = extract_part_a(agents_txt)
    part_a_hash = sha256_text(pa[0]) if pa else ""
    managed: dict[str, str] = {}
    for rel in BASE_MANAGED_FILES:
        fp = dest / rel
        if fp.is_file():
            managed[rel] = sha256_file(fp)
    for pname in packs:
        _, pdata = available_packs[pname]
        p_managed, _ = get_pack_file_maps(pdata)
        for rel in p_managed.values():
            fp = dest / rel
            if fp.is_file():
                managed[rel] = sha256_file(fp)

    return {
        "schema_version": 1,
        "kit_version": inferred_ver,
        "kit_commit": "adopted",
        "project": {
            "name": name,
            "container": container,
            "title": title,
            "desc": desc,
            "base_image": base_image,
        },
        "packs": packs,
        "bridges": [],
        "part_a": {"sha256": part_a_hash, "override": None},
        "managed": managed,
    }


def _stage_reference_project(
    stage_dir: Path,
    proj: dict,
    pack_names: list[str],
    bridges: list[str],
) -> None:
    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "create_project.py"),
        "--dest",
        str(stage_dir),
        "--name",
        proj["name"],
        "--container",
        proj["container"],
        "--title",
        proj.get("title") or proj["name"],
        "--desc",
        proj.get("desc") or "待补充项目一句话介绍。",
        "--packs",
        ",".join(pack_names) if pack_names else "none",
    ]
    if bridges:
        cmd.extend(["--bridges", ",".join(bridges)])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"预渲染新版本失败:\n{res.stdout}\n{res.stderr}")


def _append_part_b_bullets(agents_txt: str, section_marker: str, lines: list[str]) -> str:
    if not lines:
        return agents_txt
    existing = {l.strip() for l in agents_txt.splitlines() if l.strip()}
    to_add = [l for l in lines if l.strip() and l.strip() not in existing]
    if not to_add:
        return agents_txt

    idx = agents_txt.find(section_marker)
    if idx < 0:
        return agents_txt
    next_h2 = agents_txt.find("\n## ", idx + len(section_marker))
    insert_pos = next_h2 if next_h2 >= 0 else len(agents_txt)
    before = agents_txt[:insert_pos].rstrip("\n")
    after = agents_txt[insert_pos:]
    return before + "\n" + "\n".join(to_add) + "\n" + after


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dest", required=True, type=Path, help="目标派生项目目录")
    ap.add_argument("--add-pack", default="", help="可选：追加安装的能力包，逗号分隔")
    ap.add_argument("--remove-pack", default="", help="可选：卸载已安装的能力包，逗号分隔")
    ap.add_argument("--bridges", default="", help="可选：补充生成工具桥接文件（all 或 claude,gemini,copilot）")
    ap.add_argument("--adopt", action="store_true", help="接管无 kit_manifest.json 的存量派生项目")
    ap.add_argument("--allow-dirty", action="store_true", help="允许目标项目在存在未提交 Git 改动时继续升级")
    ap.add_argument("--force", action="store_true", help="强制覆盖存在本地修改的 Part A 与受管文件")
    ap.add_argument("--dry-run", action="store_true", help="仅预演变更与冲突，不实际写入目标目录")
    args = ap.parse_args()

    dest = args.dest.resolve()
    if not dest.is_dir():
        print(f"[FAIL] 目标项目目录不存在: {dest}", file=sys.stderr)
        return 1

    available_packs = discover_packs()
    manifest_path = dest / "ai_docs" / "kit_manifest.json"
    adopted_now = False
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    elif args.adopt:
        try:
            manifest = _infer_legacy_project(dest, available_packs)
            adopted_now = True
        except Exception as exc:
            print(f"[FAIL] --adopt 解析失败: {exc}", file=sys.stderr)
            return 1
    else:
        print(
            "[FAIL] 目标目录缺少 ai_docs/kit_manifest.json（若为无清单的存量派生项目，请追加 --adopt 参数）",
            file=sys.stderr,
        )
        return 1

    try:
        extra_bridges = parse_bridges(args.bridges)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    proj = manifest["project"]
    existing_packs = list(manifest.get("packs", {}).keys())
    add_packs = [p.strip() for p in args.add_pack.split(",") if p.strip()]
    remove_packs = [p.strip() for p in args.remove_pack.split(",") if p.strip()]
    overlap_packs = sorted(set(add_packs) & set(remove_packs))
    if overlap_packs:
        print(f"[FAIL] 不能同时 --add-pack 与 --remove-pack 同一能力包: {overlap_packs}", file=sys.stderr)
        return 1
    unknown = [p for p in add_packs if p not in available_packs]
    if unknown:
        print(f"[FAIL] 未知能力包: {unknown}", file=sys.stderr)
        return 1
    not_installed = [p for p in remove_packs if p not in existing_packs]
    if not_installed:
        print(f"[FAIL] 以下能力包未安装，无法卸载: {not_installed}", file=sys.stderr)
        return 1

    all_pack_names = [p for p in existing_packs if p not in remove_packs]
    for p in add_packs:
        if p not in all_pack_names:
            all_pack_names.append(p)
    selected_packs = [(name, *available_packs[name]) for name in all_pack_names if name in available_packs]
    pack_errs: list[str] = []
    for _, pdir, pdata in selected_packs:
        pack_errs.extend(validate_pack_manifest(pdir, pdata))
    pack_errs.extend(check_pack_conflicts(selected_packs))
    if pack_errs:
        for e in pack_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    all_bridges = list(dict.fromkeys(list(manifest.get("bridges", [])) + extra_bridges))
    tpl_version = parse_kit_version()
    kit_commit = get_kit_commit()

    base_stack = json.loads((TEMPLATE_DIR / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
    target_base_image = base_stack["layers"][-1]["image"]
    needs_host_fonts = False
    for _, _, pdata in selected_packs:
        docker_cfg = pdata.get("docker", {})
        if docker_cfg.get("needs_host_fonts"):
            needs_host_fonts = True
        bl = docker_cfg.get("base_layer")
        if bl and bl.get("image"):
            target_base_image = bl["image"]

    actions: list[str] = []
    conflicts: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        _stage_reference_project(stage, proj, all_pack_names, all_bridges)

        # 1. Part A 检查与升级
        cur_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
        new_agents = (stage / "AGENTS.md").read_text(encoding="utf-8")
        new_pa = extract_part_a(new_agents)
        assert new_pa is not None
        cur_pa = extract_part_a(cur_agents)
        expected_pa_hash = manifest.get("part_a", {}).get("sha256", "")
        override_note = manifest.get("part_a", {}).get("override")

        part_a_mode = "update"
        if cur_pa is None:
            if adopted_now or args.force:
                # 旧版 v0.2 没有标记块：查找 '# Part A' .. '# Part B' 进行替换
                m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", cur_agents, re.DOTALL)
                if not m_legacy:
                    part_a_mode = "conflict"
                else:
                    part_a_mode = "legacy_replace"
            else:
                part_a_mode = "conflict"
        else:
            cur_pa_hash = sha256_text(cur_pa[0])
            if (override_note or (expected_pa_hash and cur_pa_hash != expected_pa_hash)) and not args.force:
                part_a_mode = "conflict"

        if part_a_mode in ("update", "legacy_replace"):
            actions.append("更新 AGENTS.md 文首基线与 Part A 🔒（严格保留 Part B ✏️）")
        else:
            conflicts.append("AGENTS.md Part A 🔒 存在本地修改或标记缺失 -> 已生成 AGENTS.md.part-a.new")

        # 2. 受管文件对比
        managed_rels = collect_managed_rel_paths(selected_packs)
        old_managed = manifest.get("managed", {})
        file_plans: list[tuple[str, str]] = []  # (rel, "copy"|"overwrite"|"conflict")
        for rel in managed_rels:
            dst_fp = dest / rel
            if not dst_fp.is_file():
                file_plans.append((rel, "copy"))
                actions.append(f"新增受管文件: {rel}")
                continue
            cur_h = sha256_file(dst_fp)
            exp_h = old_managed.get(rel)
            if args.force or (exp_h and cur_h == exp_h):
                if cur_h != sha256_file(stage / rel):
                    file_plans.append((rel, "overwrite"))
                    actions.append(f"更新受管文件: {rel}")
            else:
                file_plans.append((rel, "conflict"))
                conflicts.append(f"受管文件有本地改动: {rel} -> 生成 {rel}.new")

        # 3. 追加 / 卸载能力包
        new_pack_objs = [(n, pdir, pdata) for n, pdir, pdata in selected_packs if n in add_packs]
        for pname, _, _ in new_pack_objs:
            actions.append(f"装配新能力包: {pname}")

        removed_pack_objs = [(n, *available_packs[n]) for n in remove_packs if n in available_packs]
        remaining_managed_set = set(collect_managed_rel_paths(selected_packs))
        remove_plans: list[tuple[str, str]] = []  # (rel, "delete"|"keep_modified")
        preserved_seeds: list[str] = []
        for pname, _, pdata in removed_pack_objs:
            actions.append(f"卸载能力包: {pname}")
            docker_cfg = pdata.get("docker", {})
            bl = docker_cfg.get("base_layer")
            candidates: list[str] = []
            if bl:
                candidates.append(f".docker/base/{Path(bl['dockerfile']).name}")
                for extra in bl.get("extra_files", []):
                    candidates.append(f".docker/base/{Path(extra).name}")
            if docker_cfg.get("compose_fragment"):
                candidates.append(f".docker/{Path(docker_cfg['compose_fragment']).name}")
            p_managed, p_seed = get_pack_file_maps(pdata)
            candidates.extend(p_managed.values())
            for rel in dict.fromkeys(candidates):
                if rel in remaining_managed_set:
                    continue
                fp = dest / rel
                if not fp.is_file():
                    continue
                exp_h = old_managed.get(rel)
                if args.force or (exp_h and sha256_file(fp) == exp_h):
                    remove_plans.append((rel, "delete"))
                    actions.append(f"移除已卸载能力包受管文件: {rel}")
                else:
                    remove_plans.append((rel, "keep_modified"))
            for dst_rel in p_seed.values():
                if (dest / dst_rel).is_file():
                    preserved_seeds.append(dst_rel)

        # 4. 检查 .docker/Dockerfile FROM 基线镜像是否需要同步
        dockerfile_path = dest / ".docker" / "Dockerfile"
        update_dockerfile_from = False
        if dockerfile_path.is_file():
            df_txt = dockerfile_path.read_text(encoding="utf-8")
            m_from = re.match(r"^FROM\s+(common-ai-[a-z0-9-]+:\S+)", df_txt, re.MULTILINE)
            if m_from and m_from.group(1) != target_base_image:
                update_dockerfile_from = True
                actions.append(f"更新 .docker/Dockerfile FROM 基线镜像: {m_from.group(1)} -> {target_base_image}")

        if args.dry_run:
            print(f"[DRY-RUN] 升级预演: {dest} ({manifest.get('kit_version')} -> {tpl_version})")
            if adopted_now:
                print("  - [--adopt] 已反推存量项目基线")
            for a in actions:
                print(f"  - {a}")
            for rel, mode in remove_plans:
                if mode == "keep_modified":
                    print(f"  - [KEEP] 保留本地修改过的已卸载能力包文件: {rel}")
            for c in conflicts:
                print(f"  - [CONFLICT] {c}")
            return 0

        if (dest / ".git").exists():
            gs = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(dest),
                capture_output=True,
                text=True,
                check=False,
            )
            if gs.returncode == 0 and gs.stdout.strip():
                if not args.allow_dirty:
                    print(
                        "[FAIL] 目标项目存在未提交改动，请先 git commit / stash，或追加 --allow-dirty 继续升级",
                        file=sys.stderr,
                    )
                    return 1
                print("[WARN] 检测到未提交改动，已按 --allow-dirty 继续升级。")

        # 执行写入
        updated_agents = cur_agents
        new_header_line = f"> **模板基线** 🔒：`v{tpl_version}`｜基础镜像：`{target_base_image}`｜能力包：`{', '.join(all_pack_names) if all_pack_names else '无'}`"
        if re.search(r"^> \*\*模板基线\*\*.*$", updated_agents, re.MULTILINE):
            updated_agents = re.sub(r"^> \*\*模板基线\*\*.*$", new_header_line, updated_agents, count=1, flags=re.MULTILINE)

        if part_a_mode == "update":
            live_pa = extract_part_a(updated_agents)
            assert live_pa is not None
            updated_agents = updated_agents[:live_pa[1]] + new_pa[0] + updated_agents[live_pa[2]:]
        elif part_a_mode == "legacy_replace":
            m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", updated_agents, re.DOTALL)
            assert m_legacy is not None
            updated_agents = updated_agents[:m_legacy.start(1)] + new_pa[0] + updated_agents[m_legacy.end(1):]
        else:
            (dest / "AGENTS.md.part-a.new").write_text(new_pa[0] + "\n", encoding="utf-8", newline="\n")

        if update_dockerfile_from:
            df_txt = dockerfile_path.read_text(encoding="utf-8")
            df_txt = re.sub(
                r"^FROM\s+common-ai-[a-z0-9-]+:\S+",
                f"FROM {target_base_image}",
                df_txt,
                count=1,
                flags=re.MULTILINE,
            )
            dockerfile_path.write_text(df_txt, encoding="utf-8", newline="\n")

        today = datetime.now(BJ_TZ).strftime("%Y-%m-%d")
        for _, pdir, pdata in new_pack_objs:
            docker_cfg = pdata.get("docker", {})
            for src_rel, dst_rel in docker_cfg.get("copy_dirs", {}).items():
                dst_dir = dest / dst_rel
                if not dst_dir.exists():
                    shutil.copytree(pdir / src_rel, dst_dir)

            _, seed_map = get_pack_file_maps(pdata)
            for _, dst_rel in seed_map.items():
                dst_fp = dest / dst_rel
                staged_fp = stage / dst_rel
                if not dst_fp.exists() and staged_fp.is_file():
                    dst_fp.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(staged_fp, dst_fp)

            lint_cfg_path = dest / "ai_docs" / "lint_config.json"
            if lint_cfg_path.is_file():
                lcfg = json.loads(lint_cfg_path.read_text(encoding="utf-8"))
                for mod_name in pdata.get("lint_enable", []):
                    if mod_name not in lcfg.setdefault("enabled", []):
                        lcfg["enabled"].append(mod_name)
                opts = lcfg.setdefault("options", {})
                for ok, ov in pdata.get("lint_options", {}).items():
                    opts.setdefault(ok, ov)
                lint_cfg_path.write_text(json.dumps(lcfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            schema_path = dest / "ai_docs" / "log_schema.json"
            if schema_path.is_file():
                s_data = json.loads(schema_path.read_text(encoding="utf-8"))
                for tk, tv in pdata.get("log_tags", {}).items():
                    s_data.setdefault("tags", {}).setdefault(tk, tv)
                schema_path.write_text(json.dumps(s_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            append_lines(dest / ".gitignore", pdata.get("gitignore_append", []))
            append_lines(dest / ".docker" / "requirements.txt", pdata.get("project_requirements", []))
            append_lines(dest / ".docker" / "apt-packages.txt", pdata.get("project_apt_packages", []))

            b2 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b2_append", [])]
            b4 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b4_append", [])]
            b5 = pdata.get("agents_b5_append", [])
            updated_agents = _append_part_b_bullets(updated_agents, "## B2.", b2)
            updated_agents = _append_part_b_bullets(updated_agents, "## B4.", b4)
            updated_agents = _append_part_b_bullets(updated_agents, "## B5.", b5)

        (dest / "AGENTS.md").write_text(updated_agents, encoding="utf-8", newline="\n")

        # 写入受管文件
        conflict_rels: set[str] = set()
        for rel, mode in file_plans:
            src_fp = stage / rel
            dst_fp = dest / rel
            if mode in ("copy", "overwrite"):
                dst_fp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_fp, dst_fp)
            else:
                conflict_rels.add(rel)
                new_fp = dest / f"{rel}.new"
                new_fp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_fp, new_fp)

        for rel, mode in remove_plans:
            fp = dest / rel
            if mode == "delete" and fp.is_file():
                fp.unlink()
            elif mode == "keep_modified":
                print(f"[WARN] 保留本地修改过的已卸载能力包文件: {rel}")

        if removed_pack_objs:
            lint_cfg_path = dest / "ai_docs" / "lint_config.json"
            if lint_cfg_path.is_file():
                lcfg = json.loads(lint_cfg_path.read_text(encoding="utf-8"))
                still_needed = {m for _, _, pd in selected_packs for m in pd.get("lint_enable", [])}
                to_drop = {
                    m for _, _, pd in removed_pack_objs for m in pd.get("lint_enable", [])
                } - still_needed
                lcfg["enabled"] = [m for m in lcfg.get("enabled", []) if m not in to_drop]
                lint_cfg_path.write_text(json.dumps(lcfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            if preserved_seeds:
                print(f"[INFO] 已保留以下能力包种子文档（如需清理请手动移除）: {sorted(set(preserved_seeds))}")

        if extra_bridges:
            write_bridge_files(dest, extra_bridges)

        if needs_host_fonts:
            dctl = load_docker_ctl()
            dctl.write_docker_env(dest, fonts_dir=dctl.detect_host_fonts_dir(), uid_gid=dctl.detect_host_uid_gid())

        new_manifest = build_manifest(
            dest=dest,
            kit_version=tpl_version,
            kit_commit=kit_commit,
            project_name=proj["name"],
            container_name=proj["container"],
            project_title=proj.get("title") or proj["name"],
            project_desc=proj.get("desc") or "",
            base_image=target_base_image,
            selected_packs=selected_packs,
            bridges=all_bridges,
            part_a_override=override_note,
        )
        # 对冲突文件保留旧哈希以便持续提示合并
        if part_a_mode == "conflict" and expected_pa_hash:
            new_manifest["part_a"]["sha256"] = expected_pa_hash
        for rel in conflict_rels:
            if rel in old_managed:
                new_manifest["managed"][rel] = old_managed[rel]
        write_manifest(dest, new_manifest)

    print(f"[OK] 升级完成: {dest} -> v{tpl_version} (packs={all_pack_names or ['none']})")
    if conflicts:
        print("[WARN] 存在以下冲突（已生成 .new 文件，请人工合并）:")
        for c in conflicts:
            print(f"  - {c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
