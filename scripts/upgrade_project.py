#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将已有派生项目安全升级至当前模板基线、追加/卸载能力包或接管无清单的存量项目（零第三方依赖）。

用法示例：
    python scripts/upgrade_project.py --dest ../my_proj --dry-run
    python scripts/upgrade_project.py --dest ../my_proj --diff
    python scripts/upgrade_project.py --dest ../my_proj --check
    python scripts/upgrade_project.py --dest ../my_proj --add-pack report-cn
    python scripts/upgrade_project.py --dest ../legacy_proj --adopt
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from kit_common import (  # noqa: E402
    BASE_MANAGED_FILES,
    BRIDGE_SPECS,
    CONTAINER_RE,
    DEVCONTAINER_REL,
    LEGACY_MANIFEST_REL,
    MANIFEST_REL,
    NAME_RE,
    REPO_ROOT,
    STANDARD_DIRS,
    TEMPLATE_DIR,
    _parse_semver,
    append_lines,
    build_devcontainer_json,
    build_manifest,
    check_pack_conflicts,
    collect_managed_rel_paths,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    discover_packs,
    extract_part_a,
    extract_sec0_normalized,
    extract_tools_managed,
    get_kit_commit,
    get_pack_file_maps,
    get_tz,
    parse_base_image,
    parse_bridges,
    parse_kit_version,
    read_root_env,
    resolve_manifest_path,
    sha256_file,
    sha256_text,
    validate_pack_manifest,
    write_bridge_files,
    write_devcontainer_file,
    write_manifest,
    write_root_env,
)

BJ_TZ = get_tz()


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _infer_legacy_project(dest: Path, available_packs: dict) -> dict:
    agents_path = dest / "AGENTS.md"
    if not agents_path.is_file():
        raise FileNotFoundError(f"无法在目标目录找到 AGENTS.md: {dest}")
    agents_txt = agents_path.read_text(encoding="utf-8")

    m_name = re.search(r"\*\*项目名称\*\*：`([^`]+)`（([^）]+)）", agents_txt)
    raw_name = m_name.group(1) if m_name else dest.name
    name = raw_name if NAME_RE.match(raw_name) else (re.sub(r"[^a-z0-9_-]+", "-", raw_name.lower()).strip("-_") or "adopted_proj")
    title = m_name.group(2) if m_name else raw_name

    m_desc = re.search(r"\*\*项目介绍\*\*：([^\n]+)", agents_txt)
    desc = m_desc.group(1).strip() if m_desc else "待补充项目一句话介绍。"

    container = f"{name}_box"
    for compose_rel in ("compose.yml", ".docker/docker-compose.yml"):
        compose_path = dest / compose_rel
        if compose_path.is_file():
            m_cnt = re.search(r"container_name:\s*(\S+)", compose_path.read_text(encoding="utf-8"))
            if m_cnt:
                raw_cnt = m_cnt.group(1)
                m_def = re.match(r"^\$\{CONTAINER_NAME:-([^}]+)\}$", raw_cnt)
                cand_cnt = m_def.group(1) if m_def else raw_cnt
                if CONTAINER_RE.match(cand_cnt):
                    container = cand_cnt
                    break
    if not CONTAINER_RE.match(container):
        container = "adopted_box"

    packs: dict[str, str] = {}
    m_hdr_packs = re.search(r"能力包：`([^`]+)`", agents_txt)
    if m_hdr_packs and m_hdr_packs.group(1).strip() != "无":
        for tok in m_hdr_packs.group(1).split(","):
            pname = tok.strip()
            if pname in available_packs:
                packs[pname] = available_packs[pname][1].get("version", "1.0.0")

    schema_tags: set[str] = set()
    schema_path = dest / "ai_docs" / "log_schema.json"
    if schema_path.is_file():
        try:
            schema_tags = set(json.loads(schema_path.read_text(encoding="utf-8-sig")).get("tags", {}).keys())
        except Exception:
            schema_tags = set()

    req_pkgs: set[str] = set()
    req_path = dest / ".docker" / "requirements.txt"
    if req_path.is_file():
        for raw in req_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                req_pkgs.add(line)

    for pname, (_, pdata) in available_packs.items():
        if pname in packs:
            continue
        docker_cfg = pdata.get("docker", {})
        frag = docker_cfg.get("compose_fragment")  # legacy (v0.4.x)
        bl = docker_cfg.get("base_layer")
        p_managed, _ = get_pack_file_maps(pdata)
        markers: list[str] = []
        if frag:
            markers.append(f".docker/{Path(frag).name}")
        if bl and bl.get("dockerfile"):
            markers.append(f".docker/base/{Path(bl['dockerfile']).name}")
        markers.extend(p_managed.values())
        if markers and any((dest / rel).is_file() for rel in markers):
            packs[pname] = pdata.get("version", "1.0.0")
            continue
        if not markers:
            p_tags = set(pdata.get("log_tags", {}).keys())
            p_reqs = set(pdata.get("project_requirements", []))
            if (p_tags and p_tags.issubset(schema_tags)) or (p_reqs and p_reqs.issubset(req_pkgs)):
                packs[pname] = pdata.get("version", "1.0.0")

    if "parallel" in available_packs and "parallel" not in packs and (dest / "ai_src" / "task_ctl.py").is_file():
        packs["parallel"] = available_packs["parallel"][1].get("version", "1.0.0")
    if "changelog" in available_packs and "changelog" not in packs and (dest / "ai_src" / "log_tool.py").is_file():
        packs["changelog"] = available_packs["changelog"][1].get("version", "1.0.0")
    if (
        "report-cn" in available_packs
        and "report-cn" not in packs
        and ((dest / "ai_src" / "render_preview.py").is_file() or (dest / ".docker" / "base" / "Dockerfile.report").is_file())
    ):
        packs["report-cn"] = available_packs["report-cn"][1].get("version", "1.0.0")

    m_ver = re.search(r"\*\*模板基线\*\*[^`]*`v(\d+\.\d+\.\d+)`", agents_txt)
    inferred_ver = m_ver.group(1) if m_ver else "legacy"

    base_image = parse_base_image()
    stack_path = dest / ".docker" / "base" / "stack.json"
    if stack_path.is_file():
        try:
            layers = json.loads(stack_path.read_text(encoding="utf-8-sig")).get("layers", [])
            if layers:
                base_image = layers[-1].get("image", base_image)
        except Exception:
            pass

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
        "devcontainer": (dest / DEVCONTAINER_REL).is_file(),
        "applied_migrations": [],
        "part_a": {"sha256": "", "sec0_sha256": "", "override": None},
        "managed": {},
        "resolved_conflicts": {},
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
        f"--title={proj.get('title') or proj['name']}",
        f"--desc={proj.get('desc') or '待补充项目一句话介绍。'}",
        "--packs",
        ",".join(pack_names) if pack_names else "none",
    ]
    if bridges:
        cmd.extend(["--bridges", ",".join(bridges)])
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        raise RuntimeError(f"预渲染新版本失败:\n{res.stdout}\n{res.stderr}")


def _append_part_b_bullets(agents_txt: str, section_marker: str, lines: list[str]) -> str:
    if not lines:
        return agents_txt
    m_pb = re.search(r"^# Part B\b", agents_txt, re.MULTILINE)
    if m_pb:
        pb_start = m_pb.start()
    else:
        pa = extract_part_a(agents_txt)
        pb_start = pa[2] if pa is not None else 0

    part_b = agents_txt[pb_start:]
    existing_exact = {l.strip() for l in part_b.splitlines() if l.strip()}
    existing_norm = {_strip_date_suffix(l) for l in part_b.splitlines() if l.strip()}
    to_add = [
        l
        for l in lines
        if l.strip() and l.strip() not in existing_exact and _strip_date_suffix(l) not in existing_norm
    ]
    if not to_add:
        return agents_txt

    m_sec = re.search(rf"^{re.escape(section_marker)}", part_b, re.MULTILINE)
    if not m_sec:
        return agents_txt
    idx = pb_start + m_sec.start()
    m_next_h2 = re.search(r"^## ", agents_txt[idx + len(section_marker) :], re.MULTILINE)
    insert_pos = (idx + len(section_marker) + m_next_h2.start()) if m_next_h2 else len(agents_txt)
    if section_marker == "## B5." and any(l.lstrip().startswith("|") for l in to_add):
        sec_lines = agents_txt[idx:insert_pos].splitlines(keepends=True)
        last_pipe_idx = -1
        for i, sl in enumerate(sec_lines):
            if sl.lstrip().startswith("|"):
                last_pipe_idx = i
        if last_pipe_idx >= 0:
            abs_pos = idx + sum(len(sl) for sl in sec_lines[: last_pipe_idx + 1])
            before = agents_txt[:abs_pos].rstrip("\n")
            after = agents_txt[abs_pos:]
            return before + "\n" + "\n".join(to_add) + "\n" + after
    before = agents_txt[:insert_pos].rstrip("\n")
    after = agents_txt[insert_pos:]
    if after and not after.startswith("\n"):
        return before + "\n" + "\n".join(to_add) + "\n\n" + after
    return before + "\n" + "\n".join(to_add) + "\n" + after


def _strip_date_suffix(line: str) -> str:
    return re.sub(r"（(?:\d{4}-\d{2}-\d{2}|\{\{INIT_DATE\}\})）[。.]?\s*$", "", line.strip()).strip()


def _remove_part_b_bullets(agents_txt: str, templates: list[str]) -> str:
    if not templates:
        return agents_txt
    norm_targets = {_strip_date_suffix(t) for t in templates if t.strip()}
    out_lines: list[str] = []
    for line in agents_txt.splitlines():
        stripped = line.strip()
        if "[U]" not in stripped and _strip_date_suffix(stripped) in norm_targets:
            continue
        out_lines.append(line)
    return "\n".join(out_lines) + ("\n" if agents_txt.endswith("\n") else "")


def _migrate_v04_part_b(agents_txt: str, all_pack_names: list[str]) -> str:
    m_pb = re.search(r"^# Part B\b", agents_txt, re.MULTILINE)
    if m_pb:
        split_idx = m_pb.start()
    else:
        pa = extract_part_a(agents_txt)
        if pa is None:
            return agents_txt
        split_idx = pa[2]
    head = agents_txt[:split_idx]
    part_b = agents_txt[split_idx:]
    in_b5 = False
    has_changelog = "changelog" in all_pack_names
    out_lines: list[str] = []
    for line in part_b.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("## "):
            in_b5 = stripped.startswith("## B5.")
        if "[U]" in line:
            out_lines.append(line)
            continue
        if not has_changelog and in_b5 and stripped.startswith("|") and "(ai_docs/changelog.md)" in line:
            continue
        line = line.replace(
            "[requirements.txt](.docker/requirements.txt) / [apt-packages.txt](.docker/apt-packages.txt) / [stack.json](.docker/base/stack.json)",
            "[compose.yml](compose.yml) / [requirements.txt](.docker/requirements.txt) / [apt-packages.txt](.docker/apt-packages.txt)",
        )
        line = line.replace("[stack.json](.docker/base/stack.json)", "[compose.yml](compose.yml)")
        line = line.replace("ai_docs/kit_manifest.json", "ai_docs/.kit-manifest.json")
        line = line.replace("kit_manifest.json", ".kit-manifest.json")
        line = line.replace(".docker/compose.local.yml", "compose.override.yml")
        out_lines.append(line)
    return head + "".join(out_lines)


def _has_v04_legacy_artifacts(dest: Path) -> bool:
    for rel in (
        ".docker/base/stack.json",
        ".docker/.env",
        ".docker/docker-compose.yml",
        "ai_src/docker_ctl.py",
        LEGACY_MANIFEST_REL,
    ):
        if (dest / rel).is_file():
            return True
    agents_path = dest / "AGENTS.md"
    if agents_path.is_file():
        agents_txt = agents_path.read_text(encoding="utf-8-sig")
        if any(tok in agents_txt for tok in ("stack.json", "kit_manifest.json", ".docker/compose.local.yml")):
            return True
    return False


def _plan_migrate_0_5_0(
    *,
    dest: Path,
    available_packs: dict,
    all_pack_names: list[str],
    add_packs: list[str],
    remove_packs: list[str],
    adopted_now: bool,
) -> dict:
    del adopted_now
    mig_actions: list[str] = []
    remove_untouched_changelog_files: list[str] = []

    events_path = dest / "ai_docs" / "events.jsonl"
    if events_path.is_file():
        non_empty_events = [l for l in events_path.read_text(encoding="utf-8-sig").splitlines() if l.strip()]
        has_non_init_event = False
        has_only_init_event = len(non_empty_events) <= 1
        for raw_ev in non_empty_events:
            try:
                ev_obj = json.loads(raw_ev)
            except Exception:
                has_only_init_event = False
                continue
            if isinstance(ev_obj, dict) and ev_obj.get("tool") != "create_project":
                has_non_init_event = True
            elif not isinstance(ev_obj, dict):
                has_only_init_event = False
        if (
            "changelog" in available_packs
            and "changelog" not in remove_packs
            and "changelog" not in all_pack_names
            and (len(non_empty_events) > 1 or has_non_init_event)
        ):
            all_pack_names.append("changelog")
            add_packs.append("changelog")
        elif has_only_init_event and not has_non_init_event and "changelog" not in all_pack_names:
            remove_untouched_changelog_files = [
                rel
                for rel in ("ai_docs/events.jsonl", "ai_docs/changelog.md", "ai_docs/log_schema.json")
                if (dest / rel).is_file()
            ]
            if remove_untouched_changelog_files:
                mig_actions.append(f"清理未使用的 v0.4.0 日志模板文件: {', '.join(remove_untouched_changelog_files)}")

    tasks_dir = dest / "ai_docs" / "tasks"
    if (
        "parallel" in available_packs
        and "parallel" not in remove_packs
        and "parallel" not in all_pack_names
        and tasks_dir.is_dir()
        and any(tasks_dir.rglob("*.md"))
    ):
        all_pack_names.append("parallel")
        add_packs.append("parallel")

    legacy_empty_dirs: list[str] = []
    if "parallel" not in all_pack_names:
        for legacy_dir in ("ai_docs/reports", "ai_docs/tasks"):
            dp = dest / legacy_dir
            if dp.is_dir() and not [p for p in dp.iterdir() if p.name != ".gitkeep"]:
                legacy_empty_dirs.append(legacy_dir)
                mig_actions.append(f"清理 v0.4.0 遗留空目录: {legacy_dir}")

    migrate_legacy_env = (dest / ".docker" / ".env").is_file()
    if migrate_legacy_env:
        mig_actions.append("迁移 .docker/.env 至根目录 .env")

    agents_path = dest / "AGENTS.md"
    final_packs_snapshot = list(all_pack_names)
    if agents_path.is_file():
        cur_txt = agents_path.read_text(encoding="utf-8")
        if _migrate_v04_part_b(cur_txt, final_packs_snapshot) != cur_txt:
            mig_actions.append("迁移 AGENTS.md Part B 中的 v0.4 历史引用与链接")

    return {
        "actions": mig_actions,
        "remove_untouched_changelog_files": remove_untouched_changelog_files,
        "legacy_empty_dirs": legacy_empty_dirs,
        "migrate_legacy_env": migrate_legacy_env,
        "migrate_part_b": True,
        "transform_agents": lambda txt, packs=final_packs_snapshot: _migrate_v04_part_b(txt, packs),
    }


def _apply_migrate_0_5_0(
    *,
    dest: Path,
    plan: dict,
    guard: _RollbackGuard,
    updated_agents: str,
    all_pack_names: list[str],
) -> str:
    if plan.get("migrate_part_b"):
        updated_agents = _migrate_v04_part_b(updated_agents, all_pack_names)

    for rel in plan.get("remove_untouched_changelog_files", []):
        fp = dest / rel
        if fp.is_file():
            guard.snapshot(fp)
            fp.unlink()

    for drel in plan.get("legacy_empty_dirs", []):
        dp = dest / drel
        if dp.is_dir():
            entries = [p for p in dp.iterdir() if p.name != ".gitkeep"]
            if not entries:
                guard.snapshot_dir_remove(dp)
                shutil.rmtree(dp)

    legacy_env_path = dest / ".docker" / ".env"
    if plan.get("migrate_legacy_env") and legacy_env_path.is_file():
        legacy_data: dict[str, str] = {}
        for raw in legacy_env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            legacy_data[k] = v
        root_data = read_root_env(dest)
        merged_env = {**legacy_data, **root_data}
        guard.snapshot(dest / ".env")
        guard.snapshot(legacy_env_path)
        if merged_env or (dest / ".env").is_file():
            env_lines = ["# AUTO-GENERATED/UPDATED by create_project.py / upgrade_project.py (machine-local, gitignored)"]
            env_lines.extend(f"{k}={v}" for k, v in merged_env.items())
            (dest / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8", newline="\n")
        legacy_env_path.unlink()

    return updated_agents


# 声明式有序版本迁移表：(目标语义版本, 迁移 ID, 规划函数, 执行函数)
MIGRATIONS: list[tuple[tuple[int, int, int], str, Callable[..., dict], Callable[..., str]]] = [
    ((0, 5, 0), "0.5.0", _plan_migrate_0_5_0, _apply_migrate_0_5_0),
]


def _compute_planned_agents(
    *,
    cur_agents: str,
    new_agents: str,
    new_pa: tuple[str, int, int],
    part_a_mode: str,
    header_ver: str,
    target_base_image: str,
    all_pack_names: list[str],
    pending_migrations: list[tuple[str, dict, Callable[..., str]]],
    new_pack_objs: list[tuple[str, Path, dict]],
    removed_pack_objs: list[tuple[str, Path, dict]],
    selected_packs: list[tuple[str, Path, dict]],
    today: str,
) -> str:
    planned = cur_agents
    if part_a_mode == "update":
        live_pa = extract_part_a(planned)
        assert live_pa is not None
        planned = new_agents[: new_pa[2]] + planned[live_pa[2] :]
    elif part_a_mode == "legacy_replace":
        m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", planned, re.DOTALL)
        assert m_legacy is not None
        planned = new_agents[: new_pa[2]] + planned[m_legacy.end(1) :]

    new_header_line = (
        f"> **模板基线** 🔒：`v{header_ver}`｜基础镜像：`{target_base_image}`｜"
        f"能力包：`{', '.join(all_pack_names) if all_pack_names else '无'}`"
    )
    if re.search(r"^> \*\*模板基线\*\*.*$", planned, re.MULTILINE):
        planned = re.sub(r"^> \*\*模板基线\*\*.*$", new_header_line, planned, count=1, flags=re.MULTILINE)

    for _, plan, _ in pending_migrations:
        transform = plan.get("transform_agents")
        if callable(transform):
            planned = transform(planned)

    for _, _, pdata in new_pack_objs:
        b2 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b2_append", [])]
        b4 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b4_append", [])]
        b5 = pdata.get("agents_b5_append", [])
        planned = _append_part_b_bullets(planned, "## B2.", b2)
        planned = _append_part_b_bullets(planned, "## B4.", b4)
        planned = _append_part_b_bullets(planned, "## B5.", b5)

    if removed_pack_objs:
        still_b2 = {l for _, _, pd in selected_packs for l in pd.get("agents_b2_append", [])}
        still_b4 = {l for _, _, pd in selected_packs for l in pd.get("agents_b4_append", [])}
        still_b5 = {l for _, _, pd in selected_packs for l in pd.get("agents_b5_append", [])}
        rm_bullets = [
            *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b2_append", []) if l not in still_b2],
            *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b4_append", []) if l not in still_b4],
            *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b5_append", []) if l not in still_b5],
        ]
        planned = _remove_part_b_bullets(planned, rm_bullets)

    return planned


def _strip_pack_lines(path: Path, lines_to_remove: list[str]) -> bool:
    if not path.is_file() or not lines_to_remove:
        return False
    remove_set = {l.strip() for l in lines_to_remove if l.strip()}
    old_lines = path.read_text(encoding="utf-8").splitlines()
    new_lines = [l for l in old_lines if l.strip() not in remove_set]
    if new_lines == old_lines:
        return False
    content = ("\n".join(new_lines) + "\n") if new_lines else ""
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def _format_unified_diff(
    old_text: str,
    new_text: str,
    fromfile: str,
    tofile: str,
    tofiledate: str = "",
) -> str:
    old_lines = old_text.replace("\r\n", "\n").splitlines()
    new_lines = new_text.replace("\r\n", "\n").splitlines()
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=fromfile,
            tofile=tofile,
            tofiledate=tofiledate,
            lineterm="",
        )
    )
    if not diff_lines:
        return ""
    return "\n".join(diff_lines) + "\n"


def _build_upgrade_diffs(
    *,
    dest: Path,
    stage: Path,
    cur_agents: str,
    new_agents: str,
    planned_agents: str,
    cur_pa: tuple[str, int, int] | None,
    new_pa: tuple[str, int, int],
    part_a_mode: str,
    tools_mode: str,
    cur_tools_txt: str,
    new_tools_txt: str,
    cur_tm: tuple[str, int, int] | None,
    new_tm: tuple[str, int, int] | None,
    update_dockerfile_from: bool,
    cur_dockerfile_txt: str,
    planned_dockerfile_txt: str,
    pending_bridges: list[str],
    add_devcontainer: bool,
    planned_devcontainer_txt: str,
    file_plans: list[tuple[str, str]],
    remove_plans: list[tuple[str, str]],
) -> list[str]:
    chunks: list[str] = []

    if part_a_mode == "conflict":
        d_direct = _format_unified_diff(cur_agents, planned_agents, "a/AGENTS.md", "b/AGENTS.md")
        if d_direct:
            chunks.append(d_direct)
        to_note = "[conflict -> AGENTS.md.part-a.new]"
        if cur_pa is not None:
            target_agents = new_agents[: new_pa[2]] + cur_agents[cur_pa[2] :]
            d = _format_unified_diff(cur_agents, target_agents, "a/AGENTS.md", "b/AGENTS.md", to_note)
        else:
            m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", cur_agents, re.DOTALL)
            if m_legacy:
                target_agents = new_agents[: new_pa[2]] + cur_agents[m_legacy.end(1) :]
                d = _format_unified_diff(cur_agents, target_agents, "a/AGENTS.md", "b/AGENTS.md", to_note)
            else:
                d = _format_unified_diff(cur_agents, new_pa[0] + "\n", "a/AGENTS.md", "b/AGENTS.md.part-a.new", to_note)
        if d:
            chunks.append(d)
    else:
        d = _format_unified_diff(cur_agents, planned_agents, "a/AGENTS.md", "b/AGENTS.md")
        if d:
            chunks.append(d)

    if tools_mode in ("copy", "overwrite", "patch", "conflict"):
        if tools_mode == "copy":
            d = _format_unified_diff("", new_tools_txt, "/dev/null", "b/ai_src/TOOLS.md")
        elif tools_mode == "patch" and cur_tm is not None and new_tm is not None:
            patched_tools = cur_tools_txt[: cur_tm[1]] + new_tm[0] + cur_tools_txt[cur_tm[2]:]
            d = _format_unified_diff(cur_tools_txt, patched_tools, "a/ai_src/TOOLS.md", "b/ai_src/TOOLS.md")
        else:
            to_note = "[conflict -> ai_src/TOOLS.md.new]" if tools_mode == "conflict" else ""
            d = _format_unified_diff(cur_tools_txt, new_tools_txt, "a/ai_src/TOOLS.md", "b/ai_src/TOOLS.md", to_note)
        if d:
            chunks.append(d)

    if update_dockerfile_from:
        d = _format_unified_diff(
            cur_dockerfile_txt,
            planned_dockerfile_txt,
            "a/.docker/Dockerfile",
            "b/.docker/Dockerfile",
        )
        if d:
            chunks.append(d)

    for rel, mode in file_plans:
        if mode not in ("copy", "overwrite", "conflict"):
            continue
        src_fp = stage / rel
        dst_fp = dest / rel
        to_note = f"[conflict -> {rel}.new]" if mode == "conflict" else ""
        try:
            new_txt = src_fp.read_text(encoding="utf-8")
            old_txt = "" if mode == "copy" else dst_fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            chunks.append(f"Binary files a/{rel} and b/{rel} differ ({mode})\n")
            continue
        from_label = "/dev/null" if mode == "copy" else f"a/{rel}"
        d = _format_unified_diff(old_txt, new_txt, from_label, f"b/{rel}", to_note)
        if d:
            chunks.append(d)

    for bk in pending_bridges:
        brel, bcontent = BRIDGE_SPECS[bk]
        d = _format_unified_diff("", bcontent, "/dev/null", f"b/{brel}")
        if d:
            chunks.append(d)

    if add_devcontainer:
        d = _format_unified_diff("", planned_devcontainer_txt, "/dev/null", f"b/{DEVCONTAINER_REL}")
        if d:
            chunks.append(d)

    for rel, mode in remove_plans:
        if mode == "delete":
            chunks.append(f"[DELETE] 将移除已卸载/已退役受管文件: {rel}\n")
        elif mode == "keep_modified":
            chunks.append(f"[KEEP] 保留本地修改过的已卸载/已退役受管文件: {rel}\n")

    return chunks


class _RollbackGuard:
    """在写入目标项目前备份原文件与目录，异常中断时自动回滚。"""

    def __init__(self, dest: Path) -> None:
        self.dest = dest
        self._saved: dict[Path, bytes | None] = {}
        self._created_dirs: list[Path] = []
        self._removed_dirs: list[tuple[Path, Path]] = []
        self._backup_tmp = tempfile.TemporaryDirectory(prefix="kit_rollback_")

    def snapshot(self, path: Path) -> None:
        if path in self._saved:
            return
        self._saved[path] = path.read_bytes() if path.is_file() else None

    def snapshot_dir_create(self, dir_path: Path) -> None:
        if not dir_path.exists():
            self._created_dirs.append(dir_path)

    def ensure_parent(self, file_path: Path) -> None:
        missing: list[Path] = []
        cur = file_path.parent
        while cur != self.dest and not cur.exists():
            missing.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
        for d in reversed(missing):
            if d not in self._created_dirs:
                self._created_dirs.append(d)
        file_path.parent.mkdir(parents=True, exist_ok=True)

    def snapshot_dir_remove(self, dir_path: Path) -> None:
        if dir_path.is_dir():
            bk = Path(self._backup_tmp.name) / f"dir_{len(self._removed_dirs)}"
            shutil.copytree(dir_path, bk)
            self._removed_dirs.append((dir_path, bk))

    def rollback(self) -> None:
        for path, data in reversed(list(self._saved.items())):
            if data is None:
                if path.is_file():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        for d in reversed(self._created_dirs):
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
        for orig_dir, bk_dir in reversed(self._removed_dirs):
            if not orig_dir.exists() and bk_dir.is_dir():
                shutil.copytree(bk_dir, orig_dir)
        self._backup_tmp.cleanup()

    def cleanup(self) -> None:
        self._backup_tmp.cleanup()


def main() -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dest", required=True, type=Path, help="目标派生项目目录")
    ap.add_argument("--add-pack", default="", help="可选：追加安装的能力包，逗号分隔")
    ap.add_argument("--remove-pack", default="", help="可选：卸载已安装的能力包，逗号分隔")
    ap.add_argument(
        "--bridges",
        default="",
        help="可选：补充生成工具桥接文件（现代主流客户端已原生读取 AGENTS.md；可选 claude,gemini 供旧版或串联 CLAUDE.local.md，copilot 仅旧版兼容，亦可传 all）",
    )
    ap.add_argument(
        "--devcontainer",
        action="store_true",
        help="可选：补充生成 .devcontainer/devcontainer.json 复用根 compose.yml",
    )
    ap.add_argument("--adopt", action="store_true", help="接管无 .kit-manifest.json 的存量派生项目")
    ap.add_argument("--allow-dirty", action="store_true", help="允许目标项目在存在未提交 Git 改动时继续升级")
    ap.add_argument("--resolve", action="store_true", help="确认已人工合并 .new / Part A 冲突，将当前合并结果登记为已解决基线并清理 .new")
    ap.add_argument("--force", action="store_true", help="强制覆盖存在本地修改的 Part A 与受管文件")
    ap.add_argument("--dry-run", action="store_true", help="仅预演变更与冲突，不实际写入目标目录")
    ap.add_argument("--diff", action="store_true", help="输出待更新的 Part A、TOOLS.md 与受管文件的 unified diff，不写入磁盘")
    ap.add_argument("--check", action="store_true", help="CI 检查模式：存在待升级、漂移或冲突时退出码返回 1，完全同步返回 0，不写入磁盘")
    args = ap.parse_args()

    dest = args.dest.resolve()
    if not dest.is_dir():
        print(f"[FAIL] 目标项目目录不存在: {dest}", file=sys.stderr)
        return 1

    available_packs = discover_packs()
    manifest_path = resolve_manifest_path(dest)
    adopted_now = False
    if manifest_path is not None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    elif args.adopt:
        try:
            manifest = _infer_legacy_project(dest, available_packs)
            adopted_now = True
        except Exception as exc:
            print(f"[FAIL] --adopt 解析失败: {exc}", file=sys.stderr)
            return 1
    else:
        print(
            f"[FAIL] 目标目录缺少 {MANIFEST_REL}（若为无清单的存量派生项目，请追加 --adopt 参数）",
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

    already_installed = [p for p in add_packs if p in existing_packs]
    if already_installed:
        print(f"[INFO] 以下能力包已安装，跳过重复追加: {already_installed}")
        add_packs = [p for p in add_packs if p not in existing_packs]

    all_pack_names = [p for p in existing_packs if p not in remove_packs]
    for p in add_packs:
        if p not in all_pack_names:
            all_pack_names.append(p)

    old_ver = _parse_semver(str(manifest.get("kit_version", "")))
    tpl_version = parse_kit_version()
    kit_commit = get_kit_commit()

    new_ver = _parse_semver(tpl_version)
    if old_ver and new_ver and new_ver < old_ver and not args.force:
        print(
            f"[FAIL] 拒绝降级升级（目标项目当前为 v{manifest.get('kit_version')}，当前模板为 v{tpl_version}；如需强制降级请传 --force）",
            file=sys.stderr,
        )
        return 1

    is_legacy_manifest = manifest_path is not None and manifest_path == dest / LEGACY_MANIFEST_REL
    applied_migrations: list[str] = (
        [] if is_legacy_manifest else list(dict.fromkeys(manifest.get("applied_migrations", [])))
    )
    pending_migrations: list[tuple[str, dict, Callable[..., str]]] = []
    has_v04_artifacts = _has_v04_legacy_artifacts(dest) if adopted_now else False
    for mig_ver, mig_id, plan_fn, apply_fn in MIGRATIONS:
        if mig_id in applied_migrations:
            continue
        should_run = (old_ver is not None and old_ver < mig_ver) or (
            adopted_now and mig_ver == (0, 5, 0) and has_v04_artifacts
        )
        if should_run:
            plan = plan_fn(
                dest=dest,
                available_packs=available_packs,
                all_pack_names=all_pack_names,
                add_packs=add_packs,
                remove_packs=remove_packs,
                adopted_now=adopted_now,
            )
            pending_migrations.append((mig_id, plan, apply_fn))

    missing_packs = [p for p in all_pack_names if p not in available_packs]
    if missing_packs:
        print(f"[FAIL] 已安装能力包在当前模板中不存在（可先传 --remove-pack 移除）: {missing_packs}", file=sys.stderr)
        return 1
    selected_packs = [(name, *available_packs[name]) for name in all_pack_names]
    pack_errs: list[str] = []
    for _, pdir, pdata in selected_packs:
        pack_errs.extend(validate_pack_manifest(pdir, pdata))
    pack_errs.extend(check_pack_conflicts(selected_packs))
    if pack_errs:
        for e in pack_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    all_bridges = list(dict.fromkeys(list(manifest.get("bridges", [])) + extra_bridges))
    use_devcontainer = bool(manifest.get("devcontainer", False) or args.devcontainer)
    add_devcontainer = bool(args.devcontainer and not (dest / DEVCONTAINER_REL).is_file())
    project_title = proj.get("title") or proj["name"]
    planned_devcontainer_txt = build_devcontainer_json(project_title) if add_devcontainer else ""

    target_base_image = parse_base_image()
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
        try:
            _stage_reference_project(stage, proj, all_pack_names, all_bridges)
        except RuntimeError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            return 1

        # 1. Part A 检查与升级
        cur_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
        new_agents = (stage / "AGENTS.md").read_text(encoding="utf-8")
        new_pa = extract_part_a(new_agents)
        assert new_pa is not None
        cur_pa = extract_part_a(cur_agents)
        expected_pa_hash = manifest.get("part_a", {}).get("sha256", "")
        expected_sec0_hash = manifest.get("part_a", {}).get("sec0_sha256", "")
        override_note = manifest.get("part_a", {}).get("override")
        old_resolved: dict[str, dict] = dict(manifest.get("resolved_conflicts", {}))
        new_resolved: dict[str, dict] = {}

        new_sec0_norm = extract_sec0_normalized(new_agents)
        cur_sec0_norm = extract_sec0_normalized(cur_agents)
        new_sec0_hash = sha256_text(new_sec0_norm)
        cur_sec0_hash = sha256_text(cur_sec0_norm)
        new_pa_hash = sha256_text(new_pa[0])

        part_a_mode = "update"
        if cur_pa is None:
            pa_res = old_resolved.get("AGENTS.md")
            pa_upstream_key = f"{new_sec0_hash}:{new_pa_hash}"
            pa_merged_key = sha256_text(cur_agents)
            if args.force:
                m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", cur_agents, re.DOTALL)
                part_a_mode = "legacy_replace" if m_legacy else "conflict"
            elif pa_res and pa_res.get("upstream_sha256") == pa_upstream_key and pa_res.get("merged_sha256") == pa_merged_key:
                part_a_mode = "resolved_noop"
                new_resolved["AGENTS.md"] = pa_res
            elif args.resolve:
                part_a_mode = "resolved"
                override_note = override_note or "manual-resolve"
                new_resolved["AGENTS.md"] = {"upstream_sha256": pa_upstream_key, "merged_sha256": pa_merged_key}
            else:
                part_a_mode = "conflict"
        else:
            cur_pa_hash = sha256_text(cur_pa[0])
            pa_matches_new = (cur_pa_hash == new_pa_hash) and (cur_sec0_norm == new_sec0_norm)
            pa_unmodified = (
                bool(expected_pa_hash)
                and (cur_pa_hash == expected_pa_hash)
                and (not expected_sec0_hash or cur_sec0_hash == expected_sec0_hash)
                and not override_note
            )
            pa_res = old_resolved.get("AGENTS.md")
            pa_upstream_key = f"{new_sec0_hash}:{new_pa_hash}"
            pa_merged_key = f"{cur_sec0_hash}:{cur_pa_hash}"
            if pa_matches_new:
                part_a_mode = "noop"
                if args.force:
                    override_note = None
            elif args.force or pa_unmodified:
                part_a_mode = "update"
                if args.force:
                    override_note = None
            elif pa_res and pa_res.get("upstream_sha256") == pa_upstream_key and pa_res.get("merged_sha256") == pa_merged_key:
                part_a_mode = "resolved_noop"
                new_resolved["AGENTS.md"] = pa_res
            elif args.resolve:
                part_a_mode = "resolved"
                override_note = override_note or "manual-resolve"
                new_resolved["AGENTS.md"] = {"upstream_sha256": pa_upstream_key, "merged_sha256": pa_merged_key}
            else:
                part_a_mode = "conflict"

        if part_a_mode in ("update", "legacy_replace"):
            actions.append("更新 AGENTS.md 文首基线与 Part A 🔒（严格保留 Part B ✏️）")
        elif part_a_mode == "resolved":
            actions.append("确认已人工合并 AGENTS.md Part A 冲突并同步基线")
        elif part_a_mode == "conflict":
            conflicts.append("AGENTS.md Part A 🔒 存在本地修改或标记缺失 -> 已生成 AGENTS.md.part-a.new")

        # 2. 受管文件对比
        managed_rels = collect_managed_rel_paths(selected_packs)
        old_managed = manifest.get("managed", {})
        file_plans: list[tuple[str, str]] = []  # (rel, "copy"|"overwrite"|"synced"|"resolved"|"resolved_noop"|"conflict")
        for rel in managed_rels:
            dst_fp = dest / rel
            if not dst_fp.is_file():
                file_plans.append((rel, "copy"))
                actions.append(f"新增受管文件: {rel}")
                continue
            cur_h = sha256_file(dst_fp)
            stage_h = sha256_file(stage / rel)
            exp_h = old_managed.get(rel)
            f_res = old_resolved.get(rel)
            if cur_h == stage_h:
                if (dest / f"{rel}.new").is_file() or exp_h != cur_h:
                    file_plans.append((rel, "synced"))
            elif args.force or (exp_h and cur_h == exp_h):
                file_plans.append((rel, "overwrite"))
                actions.append(f"更新受管文件: {rel}")
            elif f_res and f_res.get("upstream_sha256") == stage_h and f_res.get("merged_sha256") == cur_h:
                file_plans.append((rel, "resolved_noop"))
                new_resolved[rel] = f_res
            elif args.resolve:
                file_plans.append((rel, "resolved"))
                new_resolved[rel] = {"upstream_sha256": stage_h, "merged_sha256": cur_h}
                actions.append(f"确认合并冲突基线: {rel}")
            else:
                file_plans.append((rel, "conflict"))
                conflicts.append(f"受管文件有本地改动: {rel} -> 生成 {rel}.new")

        # 2b. TOOLS.md 受管区局部升级（保留项目自定义工具区）
        tools_mode = "none"
        tools_dst = dest / "ai_src" / "TOOLS.md"
        tools_stage = stage / "ai_src" / "TOOLS.md"
        cur_tools_txt = ""
        cur_tm: tuple[str, int, int] | None = None
        new_tools_txt = tools_stage.read_text(encoding="utf-8")
        new_tm = extract_tools_managed(new_tools_txt)
        if not tools_dst.is_file():
            tools_mode = "copy"
            actions.append("新增工具索引: ai_src/TOOLS.md")
        else:
            cur_tools_txt = tools_dst.read_text(encoding="utf-8")
            cur_tm = extract_tools_managed(cur_tools_txt)
            if cur_tm is None:
                t_res = old_resolved.get("ai_src/TOOLS.md")
                t_up_h = sha256_text(new_tools_txt)
                t_cur_h = sha256_text(cur_tools_txt)
                if args.force:
                    tools_mode = "overwrite"
                    actions.append("更新工具索引受管区: ai_src/TOOLS.md")
                elif t_res and t_res.get("upstream_sha256") == t_up_h and t_res.get("merged_sha256") == t_cur_h:
                    tools_mode = "resolved_noop"
                    new_resolved["ai_src/TOOLS.md"] = t_res
                elif args.resolve:
                    tools_mode = "resolved"
                    new_resolved["ai_src/TOOLS.md"] = {"upstream_sha256": t_up_h, "merged_sha256": t_cur_h}
                    actions.append("确认合并工具索引冲突基线: ai_src/TOOLS.md")
                else:
                    tools_mode = "conflict"
                    conflicts.append("ai_src/TOOLS.md 缺少 KIT:TOOLS-MANAGED 标记 -> 生成 ai_src/TOOLS.md.new")
            elif new_tm is not None and cur_tm[0] != new_tm[0]:
                tools_mode = "patch"
                actions.append("更新 ai_src/TOOLS.md 受管工具表（保留项目自定义工具区）")

        # 3. 追加 / 卸载能力包
        new_pack_objs = [(n, pdir, pdata) for n, pdir, pdata in selected_packs if n in add_packs]
        for pname, _, _ in new_pack_objs:
            actions.append(f"装配新能力包: {pname}")

        removed_pack_objs = [(n, *available_packs[n]) for n in remove_packs if n in available_packs]
        remaining_managed_set = set(collect_managed_rel_paths(selected_packs))
        remaining_copy_dirs = {
            dst_rel
            for _, _, pd in selected_packs
            for dst_rel in pd.get("docker", {}).get("copy_dirs", {}).values()
        }
        remove_plans: list[tuple[str, str]] = []  # (rel, "delete"|"keep_modified")
        remove_dirs: list[str] = []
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
            if docker_cfg.get("compose_fragment"):  # legacy (v0.4.x)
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
            for dst_rel in docker_cfg.get("copy_dirs", {}).values():
                if dst_rel not in remaining_copy_dirs and (dest / dst_rel).is_dir():
                    remove_dirs.append(dst_rel)
                    actions.append(f"清理已卸载能力包空目录: {dst_rel}")
            for dst_rel in p_seed.values():
                if (dest / dst_rel).is_file():
                    preserved_seeds.append(dst_rel)

        scheduled_remove_rels = {r for r, _ in remove_plans}
        for rel, exp_h in old_managed.items():
            if rel in remaining_managed_set or rel in scheduled_remove_rels:
                continue
            fp = dest / rel
            if not fp.is_file():
                continue
            if args.force or (exp_h and sha256_file(fp) == exp_h):
                remove_plans.append((rel, "delete"))
                actions.append(f"清理已退役受管文件: {rel}")
            else:
                remove_plans.append((rel, "keep_modified"))

        for _, mig_plan, _ in pending_migrations:
            actions.extend(mig_plan.get("actions", []))

        # 4. 检查 .docker/Dockerfile FROM 基线镜像是否需要同步
        dockerfile_path = dest / ".docker" / "Dockerfile"
        update_dockerfile_from = False
        cur_dockerfile_txt = ""
        planned_dockerfile_txt = ""
        if dockerfile_path.is_file():
            cur_dockerfile_txt = dockerfile_path.read_text(encoding="utf-8")
            m_from = re.search(r"^FROM\s+(common-ai-[a-z0-9-]+:\S+)", cur_dockerfile_txt, re.MULTILINE)
            if m_from and m_from.group(1) != target_base_image:
                update_dockerfile_from = True
                planned_dockerfile_txt = re.sub(
                    r"^FROM\s+common-ai-[a-z0-9-]+:\S+",
                    f"FROM {target_base_image}",
                    cur_dockerfile_txt,
                    count=1,
                    flags=re.MULTILINE,
                )
                actions.append(f"更新 .docker/Dockerfile FROM 基线镜像: {m_from.group(1)} -> {target_base_image}")

        # 5. 检查待新增桥接文件、Dev Container 与旧清单路径迁移
        pending_bridges: list[str] = []
        for bk in extra_bridges:
            brel = BRIDGE_SPECS[bk][0]
            if not (dest / brel).is_file():
                pending_bridges.append(bk)
                actions.append(f"新增工具桥接文件: {brel}")

        if add_devcontainer:
            actions.append(f"生成 Dev Container 桥接: {DEVCONTAINER_REL}")

        legacy_manifest_path = dest / LEGACY_MANIFEST_REL
        if legacy_manifest_path.is_file():
            actions.append(f"迁移旧清单路径: {LEGACY_MANIFEST_REL} -> {MANIFEST_REL}")

        today = datetime.now(BJ_TZ).strftime("%Y-%m-%d")
        header_ver = manifest.get("kit_version", tpl_version) if conflicts else tpl_version
        planned_agents = _compute_planned_agents(
            cur_agents=cur_agents,
            new_agents=new_agents,
            new_pa=new_pa,
            part_a_mode=part_a_mode,
            header_ver=header_ver,
            target_base_image=target_base_image,
            all_pack_names=all_pack_names,
            pending_migrations=pending_migrations,
            new_pack_objs=new_pack_objs,
            removed_pack_objs=removed_pack_objs,
            selected_packs=selected_packs,
            today=today,
        )
        if planned_agents != cur_agents and not any("AGENTS.md" in a for a in actions):
            actions.append("更新 AGENTS.md 文首基线或 Part B 内容")

        if args.dry_run or args.diff or args.check:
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

            if args.diff:
                diff_chunks = _build_upgrade_diffs(
                    dest=dest,
                    stage=stage,
                    cur_agents=cur_agents,
                    new_agents=new_agents,
                    planned_agents=planned_agents,
                    cur_pa=cur_pa,
                    new_pa=new_pa,
                    part_a_mode=part_a_mode,
                    tools_mode=tools_mode,
                    cur_tools_txt=cur_tools_txt,
                    new_tools_txt=new_tools_txt,
                    cur_tm=cur_tm,
                    new_tm=new_tm,
                    update_dockerfile_from=update_dockerfile_from,
                    cur_dockerfile_txt=cur_dockerfile_txt,
                    planned_dockerfile_txt=planned_dockerfile_txt,
                    pending_bridges=pending_bridges,
                    add_devcontainer=add_devcontainer,
                    planned_devcontainer_txt=planned_devcontainer_txt,
                    file_plans=file_plans,
                    remove_plans=remove_plans,
                )
                if diff_chunks:
                    sys.stdout.write("".join(diff_chunks))
                elif not args.check and not args.dry_run:
                    print(f"[OK] 无待更新的文本差异 (v{tpl_version})")

            if args.check:
                out_of_sync = (
                    bool(actions)
                    or bool(conflicts)
                    or adopted_now
                    or manifest.get("upgrade_status") == "pending_merge"
                    or manifest.get("kit_version") != tpl_version
                )
                if out_of_sync:
                    print(
                        f"[OUT-OF-SYNC] 项目未与当前基线同步: {dest} "
                        f"(当前 {manifest.get('kit_version')} -> 基线 v{tpl_version})"
                    )
                    if adopted_now:
                        print("  - [--adopt] 目标项目尚缺少受管清单")
                    if manifest.get("upgrade_status") == "pending_merge":
                        print("  - [PENDING] 存在未收口的待合并冲突 (upgrade_status=pending_merge)")
                    for a in actions:
                        print(f"  - {a}")
                    for rel, mode in remove_plans:
                        if mode == "keep_modified":
                            print(f"  - [KEEP] 保留本地修改过的已卸载能力包文件: {rel}")
                    for c in conflicts:
                        print(f"  - [CONFLICT] {c}")
                    return 1
                print(f"[OK] 项目已是最新基线 (v{tpl_version})")
                return 0

            return 0

        if (dest / ".git").exists():
            try:
                gs = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
            except OSError:
                gs = None
            if gs is not None and gs.returncode == 0 and gs.stdout.strip():
                if not args.allow_dirty:
                    print(
                        "[FAIL] 目标项目存在未提交改动，请先 git commit / stash，或追加 --allow-dirty 继续升级",
                        file=sys.stderr,
                    )
                    return 1
                print("[WARN] 检测到未提交改动，已按 --allow-dirty 继续升级。")

        # 执行写入（带异常回滚保护）
        guard = _RollbackGuard(dest)
        try:
            updated_agents = cur_agents
            pending_conflict_paths: list[str] = []
            pa_new_path = dest / "AGENTS.md.part-a.new"
            if part_a_mode in ("noop", "resolved", "resolved_noop"):
                if pa_new_path.is_file():
                    guard.snapshot(pa_new_path)
                    pa_new_path.unlink()
            elif part_a_mode == "update":
                live_pa = extract_part_a(updated_agents)
                assert live_pa is not None
                updated_agents = new_agents[: new_pa[2]] + updated_agents[live_pa[2]:]
                if pa_new_path.is_file():
                    guard.snapshot(pa_new_path)
                    pa_new_path.unlink()
            elif part_a_mode == "legacy_replace":
                m_legacy = re.search(r"(# Part A.*?)(?=\n---\s*\n+# Part B|\n# Part B)", updated_agents, re.DOTALL)
                assert m_legacy is not None
                updated_agents = new_agents[: new_pa[2]] + updated_agents[m_legacy.end(1):]
                if pa_new_path.is_file():
                    guard.snapshot(pa_new_path)
                    pa_new_path.unlink()
            else:
                guard.snapshot(pa_new_path)
                pa_new_path.write_text(new_pa[0] + "\n", encoding="utf-8", newline="\n")
                pending_conflict_paths.append("AGENTS.md")

            new_header_line = f"> **模板基线** 🔒：`v{header_ver}`｜基础镜像：`{target_base_image}`｜能力包：`{', '.join(all_pack_names) if all_pack_names else '无'}`"
            if re.search(r"^> \*\*模板基线\*\*.*$", updated_agents, re.MULTILINE):
                updated_agents = re.sub(r"^> \*\*模板基线\*\*.*$", new_header_line, updated_agents, count=1, flags=re.MULTILINE)

            for _, mig_plan, mig_apply_fn in pending_migrations:
                updated_agents = mig_apply_fn(
                    dest=dest,
                    plan=mig_plan,
                    guard=guard,
                    updated_agents=updated_agents,
                    all_pack_names=all_pack_names,
                )

            if update_dockerfile_from:
                guard.snapshot(dockerfile_path)
                dockerfile_path.write_text(planned_dockerfile_txt, encoding="utf-8", newline="\n")

            pack_added_reqs: dict[str, list[str]] = dict(manifest.get("pack_added_requirements", {}))
            pack_added_apts: dict[str, list[str]] = dict(manifest.get("pack_added_apt_packages", {}))
            reqs_changed = False
            for pname, pdir, pdata in new_pack_objs:
                docker_cfg = pdata.get("docker", {})
                for src_rel, dst_rel in docker_cfg.get("copy_dirs", {}).items():
                    dst_dir = dest / dst_rel
                    if not dst_dir.exists():
                        guard.snapshot_dir_create(dst_dir)
                        shutil.copytree(pdir / src_rel, dst_dir)

                _, seed_map = get_pack_file_maps(pdata)
                for _, dst_rel in seed_map.items():
                    dst_fp = dest / dst_rel
                    staged_fp = stage / dst_rel
                    if not dst_fp.exists() and staged_fp.is_file():
                        guard.snapshot(dst_fp)
                        guard.ensure_parent(dst_fp)
                        shutil.copy2(staged_fp, dst_fp)

                lint_cfg_path = dest / "ai_docs" / "lint_config.json"
                if lint_cfg_path.is_file():
                    guard.snapshot(lint_cfg_path)
                    lcfg = json.loads(lint_cfg_path.read_text(encoding="utf-8-sig"))
                    for mod_name in pdata.get("lint_enable", []):
                        if mod_name not in lcfg.setdefault("enabled", []):
                            lcfg["enabled"].append(mod_name)
                    opts = lcfg.setdefault("options", {})
                    for ok, ov in pdata.get("lint_options", {}).items():
                        opts.setdefault(ok, ov)
                    lint_cfg_path.write_text(json.dumps(lcfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

                schema_path = dest / "ai_docs" / "log_schema.json"
                if schema_path.is_file():
                    guard.snapshot(schema_path)
                    s_data = json.loads(schema_path.read_text(encoding="utf-8-sig"))
                    for tk, tv in pdata.get("log_tags", {}).items():
                        s_data.setdefault("tags", {}).setdefault(tk, tv)
                    schema_path.write_text(json.dumps(s_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

                for extra_fp in (dest / ".gitignore", dest / ".docker" / "requirements.txt", dest / ".docker" / "apt-packages.txt"):
                    guard.snapshot(extra_fp)
                append_lines(dest / ".gitignore", pdata.get("gitignore_append", []))
                added_r = append_lines(dest / ".docker" / "requirements.txt", pdata.get("project_requirements", []))
                if added_r:
                    pack_added_reqs[pname] = [x.strip() for x in added_r if x.strip() and not x.strip().startswith("#")]
                    reqs_changed = True
                else:
                    pack_added_reqs.setdefault(pname, [])
                added_a = append_lines(dest / ".docker" / "apt-packages.txt", pdata.get("project_apt_packages", []))
                if added_a:
                    pack_added_apts[pname] = [x.strip() for x in added_a if x.strip() and not x.strip().startswith("#")]
                else:
                    pack_added_apts.setdefault(pname, [])

                b2 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b2_append", [])]
                b4 = [l.replace("{{INIT_DATE}}", today) for l in pdata.get("agents_b4_append", [])]
                b5 = pdata.get("agents_b5_append", [])
                updated_agents = _append_part_b_bullets(updated_agents, "## B2.", b2)
                updated_agents = _append_part_b_bullets(updated_agents, "## B4.", b4)
                updated_agents = _append_part_b_bullets(updated_agents, "## B5.", b5)

            if removed_pack_objs:
                still_b2 = {l for _, _, pd in selected_packs for l in pd.get("agents_b2_append", [])}
                still_b4 = {l for _, _, pd in selected_packs for l in pd.get("agents_b4_append", [])}
                still_b5 = {l for _, _, pd in selected_packs for l in pd.get("agents_b5_append", [])}
                rm_bullets = [
                    *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b2_append", []) if l not in still_b2],
                    *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b4_append", []) if l not in still_b4],
                    *[l for _, _, pd in removed_pack_objs for l in pd.get("agents_b5_append", []) if l not in still_b5],
                ]
                updated_agents = _remove_part_b_bullets(updated_agents, rm_bullets)

                still_reqs = {r for _, _, pd in selected_packs for r in pd.get("project_requirements", [])}
                still_apts = {a for _, _, pd in selected_packs for a in pd.get("project_apt_packages", [])}
                rm_reqs: list[str] = []
                rm_apts: list[str] = []
                for pname, _, pd in removed_pack_objs:
                    src_reqs = pack_added_reqs.pop(pname) if pname in pack_added_reqs else pd.get("project_requirements", [])
                    src_apts = pack_added_apts.pop(pname) if pname in pack_added_apts else pd.get("project_apt_packages", [])
                    rm_reqs.extend(r for r in src_reqs if r not in still_reqs)
                    rm_apts.extend(a for a in src_apts if a not in still_apts)
                guard.snapshot(dest / ".docker" / "requirements.txt")
                guard.snapshot(dest / ".docker" / "apt-packages.txt")
                if _strip_pack_lines(dest / ".docker" / "requirements.txt", rm_reqs):
                    reqs_changed = True
                _strip_pack_lines(dest / ".docker" / "apt-packages.txt", rm_apts)

            if reqs_changed and (dest / ".docker" / "requirements.lock").is_file():
                print("[WARN] 检测到 .docker/requirements.lock 已存在且依赖清单已变更；请重建容器后执行 `docker compose exec -T box pip freeze > .docker/requirements.lock` 刷新锁文件。")

            guard.snapshot(dest / "AGENTS.md")
            (dest / "AGENTS.md").write_text(updated_agents, encoding="utf-8", newline="\n")

            tools_new = dest / "ai_src" / "TOOLS.md.new"
            if tools_mode in ("copy", "overwrite"):
                guard.snapshot(tools_dst)
                guard.ensure_parent(tools_dst)
                shutil.copy2(tools_stage, tools_dst)
            elif tools_mode == "patch" and new_tm is not None:
                guard.snapshot(tools_dst)
                cur_tools_txt = tools_dst.read_text(encoding="utf-8")
                cur_tm = extract_tools_managed(cur_tools_txt)
                assert cur_tm is not None
                patched_tools = cur_tools_txt[:cur_tm[1]] + new_tm[0] + cur_tools_txt[cur_tm[2]:]
                tools_dst.write_text(patched_tools, encoding="utf-8", newline="\n")
            elif tools_mode == "conflict":
                guard.snapshot(tools_new)
                guard.ensure_parent(tools_new)
                shutil.copy2(tools_stage, tools_new)
                pending_conflict_paths.append("ai_src/TOOLS.md")

            if tools_mode != "conflict" and tools_new.is_file():
                guard.snapshot(tools_new)
                tools_new.unlink()

            conflict_rels: set[str] = set()
            resolved_file_rels: set[str] = set()
            for rel, mode in file_plans:
                src_fp = stage / rel
                dst_fp = dest / rel
                new_fp = dest / f"{rel}.new"
                if mode in ("copy", "overwrite"):
                    guard.snapshot(dst_fp)
                    guard.ensure_parent(dst_fp)
                    shutil.copy2(src_fp, dst_fp)
                    if new_fp.is_file():
                        guard.snapshot(new_fp)
                        new_fp.unlink()
                elif mode in ("synced", "resolved", "resolved_noop"):
                    if mode in ("resolved", "resolved_noop"):
                        resolved_file_rels.add(rel)
                    if new_fp.is_file():
                        guard.snapshot(new_fp)
                        new_fp.unlink()
                else:
                    conflict_rels.add(rel)
                    pending_conflict_paths.append(rel)
                    guard.snapshot(new_fp)
                    guard.ensure_parent(new_fp)
                    shutil.copy2(src_fp, new_fp)

            if "changelog" in add_packs:
                schema_path = dest / "ai_docs" / "log_schema.json"
                if schema_path.is_file():
                    guard.snapshot(schema_path)
                    s_data = json.loads(schema_path.read_text(encoding="utf-8-sig"))
                    s_tags = s_data.setdefault("tags", {})
                    for _, _, pd in selected_packs:
                        for tk, tv in pd.get("log_tags", {}).items():
                            s_tags.setdefault(tk, tv)
                    schema_path.write_text(json.dumps(s_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            protected_prune_dirs: set[Path] = {
                dest,
                dest / ".docker",
                dest / ".docker" / "base",
                dest / "ai_src",
                dest / "ai_src" / "lint_checks",
                dest / "ai_docs",
            }
            for sd in STANDARD_DIRS:
                cur_sd = dest / sd
                while cur_sd != dest and cur_sd.parent != cur_sd:
                    protected_prune_dirs.add(cur_sd)
                    cur_sd = cur_sd.parent

            deleted_files: list[Path] = []
            for rel, mode in remove_plans:
                fp = dest / rel
                if mode == "delete" and fp.is_file():
                    guard.snapshot(fp)
                    fp.unlink()
                    deleted_files.append(fp)
                elif mode == "keep_modified":
                    print(f"[WARN] 保留本地修改过的已卸载能力包文件: {rel}")

            for fp in deleted_files:
                parent = fp.parent
                while parent != dest and parent.parent != parent:
                    if dest not in parent.parents or parent in protected_prune_dirs:
                        break
                    if not parent.is_dir() or any(parent.iterdir()):
                        break
                    guard.snapshot_dir_remove(parent)
                    parent.rmdir()
                    parent = parent.parent

            for drel in remove_dirs:
                dp = dest / drel
                if dp.is_dir():
                    entries = [p for p in dp.iterdir() if p.name != ".gitkeep"]
                    if not entries:
                        guard.snapshot_dir_remove(dp)
                        shutil.rmtree(dp)

            if removed_pack_objs:
                lint_cfg_path = dest / "ai_docs" / "lint_config.json"
                if lint_cfg_path.is_file():
                    guard.snapshot(lint_cfg_path)
                    lcfg = json.loads(lint_cfg_path.read_text(encoding="utf-8-sig"))
                    still_needed = {m for _, _, pd in selected_packs for m in pd.get("lint_enable", [])}
                    to_drop = {
                        m for _, _, pd in removed_pack_objs for m in pd.get("lint_enable", [])
                    } - still_needed
                    lcfg["enabled"] = [m for m in lcfg.get("enabled", []) if m not in to_drop]
                    still_opt_keys = {k for _, _, pd in selected_packs for k in pd.get("lint_options", {})}
                    opts = lcfg.get("options", {})
                    for _, _, pd in removed_pack_objs:
                        for ok, ov in pd.get("lint_options", {}).items():
                            if ok not in still_opt_keys and opts.get(ok) == ov:
                                opts.pop(ok, None)
                    lint_cfg_path.write_text(json.dumps(lcfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
                if preserved_seeds:
                    print(f"[INFO] 已保留以下能力包种子文档（如需清理请手动移除）: {sorted(set(preserved_seeds))}")
                if any(pd.get("gitignore_append") for _, _, pd in removed_pack_objs):
                    print("[INFO] 已保守保留 .gitignore 中由已卸载能力包追加的忽略规则（如需清理请手动编辑）。")
                if (dest / "ai_docs" / "log_schema.json").is_file() and any(
                    pd.get("log_tags") for _, _, pd in removed_pack_objs
                ):
                    print("[INFO] 历史事件可能引用已卸载能力包标签，已保守保留 ai_docs/log_schema.json 中的既有 tags。")

            if extra_bridges:
                for bk in extra_bridges:
                    bfp = dest / BRIDGE_SPECS[bk][0]
                    guard.snapshot(bfp)
                    guard.ensure_parent(bfp)
                write_bridge_files(dest, extra_bridges)

            if add_devcontainer:
                dc_fp = dest / DEVCONTAINER_REL
                guard.snapshot(dc_fp)
                guard.ensure_parent(dc_fp)
                write_devcontainer_file(dest, project_title)

            uid_gid = detect_host_uid_gid()
            cur_env = read_root_env(dest)
            fonts_to_write = (
                detect_host_fonts_dir() if (needs_host_fonts and not cur_env.get("HOST_FONTS_DIR")) else None
            )
            uid_gid_to_write: tuple[int, int] | None = None
            if uid_gid != (0, 0) and (not cur_env.get("HOST_UID") or not cur_env.get("HOST_GID")):
                cur_uid = cur_env.get("HOST_UID")
                cur_gid = cur_env.get("HOST_GID")
                resolved_uid = int(cur_uid) if cur_uid and cur_uid.isdigit() else uid_gid[0]
                resolved_gid = int(cur_gid) if cur_gid and cur_gid.isdigit() else uid_gid[1]
                uid_gid_to_write = (resolved_uid, resolved_gid)
            if fonts_to_write is not None or uid_gid_to_write is not None:
                guard.snapshot(dest / ".env")
                write_root_env(
                    dest,
                    fonts_dir=fonts_to_write,
                    uid_gid=uid_gid_to_write,
                )
            if not needs_host_fonts and (dest / ".env").is_file():
                env_path = dest / ".env"
                env_data = read_root_env(dest)
                if "HOST_FONTS_DIR" in env_data:
                    guard.snapshot(env_path)
                    env_data.pop("HOST_FONTS_DIR", None)
                    only_zero_uid_gid = (
                        env_data.get("HOST_UID", "0") == "0"
                        and env_data.get("HOST_GID", "0") == "0"
                        and set(env_data.keys()).issubset({"HOST_UID", "HOST_GID"})
                    )
                    if not env_data or only_zero_uid_gid:
                        env_path.unlink()
                    else:
                        env_lines = ["# AUTO-GENERATED/UPDATED by create_project.py / upgrade_project.py (machine-local, gitignored)"]
                        env_lines.extend(f"{k}={v}" for k, v in env_data.items())
                        env_path.write_text("\n".join(env_lines) + "\n", encoding="utf-8", newline="\n")

            final_applied_migrations = list(applied_migrations)
            for mig_id, _, _ in pending_migrations:
                if mig_id not in final_applied_migrations:
                    final_applied_migrations.append(mig_id)
            for mig_ver, mig_id, _, _ in MIGRATIONS:
                if mig_id not in final_applied_migrations:
                    if (old_ver is not None and old_ver >= mig_ver) or (
                        not conflicts and new_ver is not None and new_ver >= mig_ver
                    ):
                        final_applied_migrations.append(mig_id)

            new_manifest = build_manifest(
                dest=dest,
                kit_version=tpl_version,
                kit_commit=kit_commit,
                project_name=proj["name"],
                container_name=proj["container"],
                project_title=project_title,
                project_desc=proj.get("desc") or "",
                base_image=target_base_image,
                selected_packs=selected_packs,
                bridges=all_bridges,
                part_a_override=override_note,
                resolved_conflicts=new_resolved,
                pack_added_requirements=pack_added_reqs,
                pack_added_apt_packages=pack_added_apts,
                devcontainer=use_devcontainer,
                applied_migrations=final_applied_migrations,
            )
            if part_a_mode == "conflict":
                new_manifest["part_a"]["sha256"] = expected_pa_hash
                new_manifest["part_a"]["sec0_sha256"] = expected_sec0_hash
            elif part_a_mode in ("resolved", "resolved_noop"):
                new_manifest["part_a"]["sha256"] = new_pa_hash
                new_manifest["part_a"]["sec0_sha256"] = new_sec0_hash
            for rel in resolved_file_rels:
                new_manifest["managed"][rel] = sha256_file(stage / rel)
            for rel in conflict_rels:
                if rel in old_managed:
                    new_manifest["managed"][rel] = old_managed[rel]
                else:
                    new_manifest["managed"].pop(rel, None)

            sorted_pending = sorted(dict.fromkeys(pending_conflict_paths))
            if conflicts:
                new_manifest["kit_version"] = manifest.get("kit_version", tpl_version)
                new_manifest["target_kit_version"] = tpl_version
                new_manifest["upgrade_status"] = "pending_merge"
                new_manifest["pending_conflicts"] = sorted_pending
            else:
                new_manifest["upgrade_status"] = "complete"
                new_manifest["pending_conflicts"] = []

            new_manifest_path = dest / MANIFEST_REL
            guard.snapshot(new_manifest_path)
            guard.ensure_parent(new_manifest_path)
            write_manifest(dest, new_manifest)
            legacy_manifest_path = dest / LEGACY_MANIFEST_REL
            if legacy_manifest_path.is_file():
                guard.snapshot(legacy_manifest_path)
                legacy_manifest_path.unlink()
            guard.cleanup()
        except BaseException as exc:
            guard.rollback()
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"[FAIL] 升级写入中途失败，已自动回滚变更: {exc}", file=sys.stderr)
            return 1

    if conflicts:
        print(f"[WARN] 升级尚未完全完成（存在待合并冲突，退出码 2）: {dest} -> 目标 v{tpl_version}")
        for c in conflicts:
            print(f"  - {c}")
        print("[INFO] 请人工合并上述 .new 文件后重新运行 upgrade_project.py（若保留本地定制请附加 --resolve，或使用 --force 覆盖）以完成基线同步。")
        return 2

    print(f"[OK] 升级完成: {dest} -> v{tpl_version} (packs={all_pack_names or ['none']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
