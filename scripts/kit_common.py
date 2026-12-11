#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（纯标准库）。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
from datetime import timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
PACKS_DIR = REPO_ROOT / "packs"

STANDARD_DIRS = (
    "src",
    "docs",
    "reference",
    "deliverables",
    "ai_docs/reports",
    "ai_docs/tasks",
    "ai_docs/topics",
    ".ai-tmp",
)
GITKEEP_DIRS = tuple(d for d in STANDARD_DIRS if d != ".ai-tmp")

BASE_MANAGED_FILES: tuple[str, ...] = (
    "ai_src/lint.py",
    "ai_src/lint_checks/__init__.py",
    "ai_src/lint_checks/check_governance.py",
    "ai_src/log_tool.py",
    "ai_src/task_ctl.py",
    "ai_src/docker_ctl.py",
    "ai_docs/.gitattributes",
    ".docker/docker-compose.yml",
    ".docker/base/stack.json",
    ".docker/base/Dockerfile.base",
    ".docker/base/requirements.base.txt",
)

BRIDGE_SPECS: dict[str, tuple[str, str]] = {
    "claude": (
        "CLAUDE.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "gemini": (
        "GEMINI.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "copilot": (
        ".github/copilot-instructions.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n请先完整阅读根目录 `AGENTS.md` 并严格遵守其中的全部规范。\n",
    ),
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
CONTAINER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
LEFTOVER_RE = re.compile(
    r"\{\{(?:PROJECT_NAME|CONTAINER_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|BASE_IMAGE|PACKS)\}\}|<!--\s*PACK:[A-Z0-9_]+\s*-->"
)
PART_A_RE = re.compile(r"(<!--\s*KIT:PART-A BEGIN[^>]*-->.*?<!--\s*KIT:PART-A END\s*-->)", re.DOTALL)
TOOLS_MANAGED_RE = re.compile(
    r"(<!--\s*KIT:TOOLS-MANAGED BEGIN\s*-->.*?<!--\s*KIT:TOOLS-MANAGED END\s*-->)",
    re.DOTALL,
)


def get_tz() -> timezone:
    return timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def load_docker_ctl():
    spec = importlib.util.spec_from_file_location("docker_ctl", TEMPLATE_DIR / "ai_src" / "docker_ctl.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 template/ai_src/docker_ctl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_kit_version() -> str:
    txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*模板基线\*\*[^`]*`v(\d+\.\d+\.\d+)`", txt)
    if not m:
        raise RuntimeError("无法从 template/AGENTS.md 文首解析模板基线版本号")
    return m.group(1)


def get_kit_commit() -> str:
    if not (REPO_ROOT / ".git").exists():
        return "unknown"
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return "unknown"
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return "unknown"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    try:
        return sha256_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_part_a(agents_text: str) -> tuple[str, int, int] | None:
    m = PART_A_RE.search(agents_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


def extract_sec0_normalized(agents_text: str) -> str:
    m = PART_A_RE.search(agents_text)
    if m:
        head = agents_text[: m.start(1)]
    else:
        m_pa = re.search(r"^# Part A\b", agents_text, re.MULTILINE)
        head = agents_text[: m_pa.start()] if m_pa else agents_text
    head = re.sub(r"^> \*\*模板基线\*\*.*$", "> **模板基线**", head, count=1, flags=re.MULTILINE)
    return head.replace("\r\n", "\n").strip()


def extract_tools_managed(tools_text: str) -> tuple[str, int, int] | None:
    m = TOOLS_MANAGED_RE.search(tools_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


def discover_packs() -> dict[str, tuple[Path, dict]]:
    packs: dict[str, tuple[Path, dict]] = {}
    if not PACKS_DIR.is_dir():
        return packs
    for manifest in sorted(PACKS_DIR.glob("*/pack.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        name = data.get("name", manifest.parent.name)
        packs[name] = (manifest.parent, data)
    return packs


def resolve_pack_selection(
    raw_packs: list[str] | None,
    available_packs: dict[str, tuple[Path, dict]],
) -> list[str]:
    """解析能力包选择：省略参数时默认全选（default=True）；支持 none、all、逗号/多次传参自由多选及 -pack 排除。"""
    default_names = [name for name, (_, pdata) in available_packs.items() if pdata.get("default", True)]
    if not raw_packs:
        return default_names

    tokens = [tok.strip() for item in raw_packs for tok in item.split(",") if tok.strip()]
    if not tokens:
        return default_names

    if "none" in tokens:
        if any(t != "none" for t in tokens):
            raise ValueError("不能将 none 与其他能力包混用")
        return []

    positives: list[str] = []
    excludes: list[str] = []
    for tok in tokens:
        if tok.startswith("-"):
            ex = tok[1:].strip()
            if not ex:
                raise ValueError("非法排除语法 '-'（请指定能力包名）")
            excludes.append(ex)
        else:
            positives.append(tok)

    unknown = [p for p in positives if p != "all" and p not in available_packs]
    unknown.extend(ex for ex in excludes if ex not in available_packs)
    if unknown:
        raise ValueError(f"未知能力包: {sorted(set(unknown))}（可用: {list(available_packs)}）")

    if "all" in positives:
        selected = list(available_packs.keys())
    elif positives:
        selected = []
    else:
        selected = list(default_names)

    for p in positives:
        if p != "all" and p not in selected:
            selected.append(p)
    exclude_set = set(excludes)
    return [p for p in selected if p not in exclude_set]


def get_pack_file_maps(pdata: dict) -> tuple[dict[str, str], dict[str, str]]:
    """兼容 v1 (copy_files) 与 v2 (managed_files + seed_files)。"""
    managed = dict(pdata.get("managed_files", {}))
    seed = dict(pdata.get("seed_files", {}))
    for k, v in pdata.get("copy_files", {}).items():
        if k not in managed and k not in seed:
            managed[k] = v
    return managed, seed


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", ver.strip().lstrip("v"))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def validate_pack_manifest(pdir: Path, pdata: dict) -> list[str]:
    errs: list[str] = []
    if not isinstance(pdata.get("name"), str) or not pdata["name"].strip():
        errs.append(f"{pdir.name}/pack.json 缺少有效的 name")
    if not isinstance(pdata.get("description"), str):
        errs.append(f"{pdir.name}/pack.json 缺少 description")
    req_kit = str(pdata.get("requires_kit", "")).strip()
    if req_kit:
        m_req = re.match(r"^(>=|>|==)\s*(.+)$", req_kit)
        if not m_req:
            errs.append(f"{pdir.name}/pack.json requires_kit 格式非法: {req_kit!r}")
        else:
            op, ver_str = m_req.group(1), m_req.group(2).strip()
            req_ver = _parse_semver(ver_str)
            cur_ver = _parse_semver(parse_kit_version())
            if not req_ver or not cur_ver:
                errs.append(f"{pdir.name}/pack.json requires_kit 版本号无法解析: {req_kit!r}")
            elif (
                (op == ">=" and cur_ver < req_ver)
                or (op == ">" and cur_ver <= req_ver)
                or (op == "==" and cur_ver != req_ver)
            ):
                errs.append(f"{pdir.name}/pack.json 要求模板版本 {req_kit}，当前基线为 v{parse_kit_version()}")
    managed, seed = get_pack_file_maps(pdata)
    for src_rel in list(managed) + list(seed):
        if not (pdir / src_rel).is_file():
            errs.append(f"{pdir.name}/pack.json 引用了不存在的文件: {src_rel}")
    docker_cfg = pdata.get("docker", {})
    frag = docker_cfg.get("compose_fragment")
    if frag and not (pdir / frag).is_file():
        errs.append(f"{pdir.name}/pack.json compose_fragment 不存在: {frag}")
    bl = docker_cfg.get("base_layer")
    if bl:
        df = bl.get("dockerfile")
        if not df or not (pdir / df).is_file():
            errs.append(f"{pdir.name}/pack.json base_layer.dockerfile 不存在: {df}")
        for extra in bl.get("extra_files", []):
            if not (pdir / extra).is_file():
                errs.append(f"{pdir.name}/pack.json extra_files 不存在: {extra}")
    return errs


def check_pack_conflicts(selected_packs: list[tuple[str, Path, dict]]) -> list[str]:
    errs: list[str] = []
    heavy_layers: list[tuple[str, str]] = []
    seen_targets: dict[str, str] = {}
    seen_fragments: dict[str, str] = {}
    seen_lint_opts: dict[str, str] = {}

    for pname, _, pdata in selected_packs:
        docker_cfg = pdata.get("docker", {})
        bl = docker_cfg.get("base_layer")
        if bl and bl.get("image"):
            heavy_layers.append((pname, bl["image"]))
        frag = docker_cfg.get("compose_fragment")
        if frag:
            frag_name = Path(frag).name
            if frag_name in seen_fragments:
                errs.append(f"能力包 compose_fragment 目标文件名冲突 ({frag_name}): {seen_fragments[frag_name]} vs {pname}")
            seen_fragments[frag_name] = pname

        managed, seed = get_pack_file_maps(pdata)
        for dst in list(managed.values()) + list(seed.values()):
            if dst in seen_targets:
                errs.append(f"能力包目标文件路径冲突 ({dst}): {seen_targets[dst]} vs {pname}")
            seen_targets[dst] = pname

        for opt_k in pdata.get("lint_options", {}):
            if opt_k in seen_lint_opts:
                errs.append(f"能力包 lint_options 键冲突 ({opt_k}): {seen_lint_opts[opt_k]} vs {pname}")
            seen_lint_opts[opt_k] = pname

    distinct_heavy = sorted({img for _, img in heavy_layers})
    if len(distinct_heavy) > 1:
        errs.append(f"所选能力包请求了互不兼容的重型基础镜像层: {heavy_layers}")
    return errs


def parse_bridges(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    tokens = [x.strip().lower() for x in raw.split(",") if x.strip()]
    if "all" in tokens:
        return list(BRIDGE_SPECS.keys())
    unknown = [t for t in tokens if t not in BRIDGE_SPECS]
    if unknown:
        raise ValueError(f"未知工具桥接选项 {unknown}（可选: all 或 {list(BRIDGE_SPECS)}）")
    return list(dict.fromkeys(tokens))


def write_bridge_files(dest: Path, bridges: list[str]) -> list[str]:
    written: list[str] = []
    for key in bridges:
        rel, content = BRIDGE_SPECS[key]
        fp = dest / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8", newline="\n")
        written.append(rel)
    return written


def append_lines(path: Path, lines: list[str]) -> list[str]:
    if not lines:
        return []
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    existing_set = {l.strip() for l in old.splitlines() if l.strip()}
    to_add = [l for l in lines if not l.strip() or l.strip() not in existing_set]
    if not any(l.strip() for l in to_add):
        return []
    sep = "\n" if old and not old.endswith("\n") else ""
    extra = ("\n" if old.strip() else "") + "\n".join(to_add) + "\n"
    path.write_text(old + sep + extra, encoding="utf-8", newline="\n")
    return to_add


def collect_managed_rel_paths(selected_packs: list[tuple[str, Path, dict]]) -> list[str]:
    paths: list[str] = list(BASE_MANAGED_FILES)
    for _, _, pdata in selected_packs:
        docker_cfg = pdata.get("docker", {})
        bl = docker_cfg.get("base_layer")
        if bl:
            paths.append(f".docker/base/{Path(bl['dockerfile']).name}")
            for extra in bl.get("extra_files", []):
                paths.append(f".docker/base/{Path(extra).name}")
        if docker_cfg.get("compose_fragment"):
            paths.append(f".docker/{Path(docker_cfg['compose_fragment']).name}")
        managed, _ = get_pack_file_maps(pdata)
        paths.extend(managed.values())
    return list(dict.fromkeys(paths))


def build_manifest(
    dest: Path,
    kit_version: str,
    kit_commit: str,
    project_name: str,
    container_name: str,
    project_title: str,
    project_desc: str,
    base_image: str,
    selected_packs: list[tuple[str, Path, dict]],
    bridges: list[str],
    part_a_override: str | None = None,
    resolved_conflicts: dict[str, dict] | None = None,
    pack_added_requirements: dict[str, list[str]] | None = None,
    pack_added_apt_packages: dict[str, list[str]] | None = None,
) -> dict:
    agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8")
    pa = extract_part_a(agents_txt)
    part_a_hash = sha256_text(pa[0]) if pa else ""
    sec0_hash = sha256_text(extract_sec0_normalized(agents_txt))

    managed_hashes: dict[str, str] = {}
    for rel in collect_managed_rel_paths(selected_packs):
        fp = dest / rel
        if fp.is_file():
            managed_hashes[rel] = sha256_file(fp)

    return {
        "schema_version": 1,
        "kit_version": kit_version,
        "kit_commit": kit_commit,
        "project": {
            "name": project_name,
            "container": container_name,
            "title": project_title,
            "desc": project_desc,
            "base_image": base_image,
        },
        "packs": {pname: pdata.get("version", "1.0.0") for pname, _, pdata in selected_packs},
        "bridges": list(bridges),
        "part_a": {
            "sha256": part_a_hash,
            "sec0_sha256": sec0_hash,
            "override": part_a_override,
        },
        "managed": managed_hashes,
        "upgrade_status": "complete",
        "pending_conflicts": [],
        "resolved_conflicts": dict(resolved_conflicts or {}),
        "pack_added_requirements": dict(pack_added_requirements or {}),
        "pack_added_apt_packages": dict(pack_added_apt_packages or {}),
    }


def write_manifest(dest: Path, manifest: dict) -> Path:
    mp = dest / "ai_docs" / "kit_manifest.json"
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return mp
