#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板回归测试共享常量与纯标准库辅助函数（自包含插件架构）。"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
PLUGINS_DIR = REPO_ROOT / "plugins"
SCRIPTS_DIR = REPO_ROOT / "scripts"
CREATE_SCRIPT = SCRIPTS_DIR / "create_project.py"
UPGRADE_SCRIPT = SCRIPTS_DIR / "upgrade_project.py"
LOG_TOOL = PLUGINS_DIR / "changelog" / "scripts" / "log_tool.py"
LINT_TOOL = TEMPLATE_DIR / "ai_src" / "lint.py"

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
PLACEHOLDER_RE = re.compile(
    r"\{\{(?:PROJECT_NAME|CONTAINER_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|KIT_VERSION|BASE_IMAGE|PACKS)\}\}|<!--\s*PACK:[A-Z0-9_]+\s*-->|#\s*PACK:(?:SERVICES|VOLUMES)\b"
)


def _ensure_scripts_on_path() -> None:
    s_dir = str(SCRIPTS_DIR)
    if s_dir not in sys.path:
        sys.path.insert(0, s_dir)
    r_dir = str(REPO_ROOT)
    if r_dir not in sys.path:
        sys.path.insert(0, r_dir)


def _tpl_image_major() -> str:
    txt = (TEMPLATE_DIR / ".docker" / "compose.yml").read_text(encoding="utf-8")
    m = re.search(r"^\s*image:\s*common-ai-base:([A-Za-z0-9._-]+)\s*$", txt, re.MULTILINE)
    assert m is not None, "无法从 template/.docker/compose.yml 解析 common-ai-base 镜像标签"
    return m.group(1)


def _tpl_version_and_series() -> tuple[str, str]:
    pp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8-sig"))
    ver = str((pp.get("project") or {}).get("version") or "").strip()
    assert re.match(r"^\d+\.\d+\.\d+$", ver), f"无法从 pyproject.toml 解析合法语义化版本号: {ver!r}"
    return ver, _tpl_image_major()


def _run(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )


def _awkit(args: list[str], cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    return _run([sys.executable, "-m", "scripts.kit.cli", *args], cwd=cwd, env=env)


def _load_module(mod_name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None, f"无法加载模块: {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_md_links(md_path: Path) -> list[str]:
    raw = md_path.read_text(encoding="utf-8")
    cleaned = re.sub(r"```[\s\S]*?```", "", raw)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
    broken: list[str] = []
    for m in LINK_RE.finditer(cleaned):
        rel = m.group(1).strip()
        if not rel or rel.startswith(("http://", "https://", "mailto:", "#")) or "<" in rel:
            continue
        if not (md_path.parent / rel).resolve().exists():
            broken.append(rel)
    return broken


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        fp.relative_to(root).as_posix(): fp.read_bytes()
        for fp in sorted(root.rglob("*"))
        if fp.is_file() and ".git" not in fp.parts and "__pycache__" not in fp.parts
    }


def _build_docx(path: Path, body_xml: str) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        "</w:styles>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        f"<w:body>{body_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", doc_xml)


def _build_pptx(path: Path, slide_xml: str, slide_rels_xml: str | None = None) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        "</Types>"
    )
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        "</p:presentation>"
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide_xml)
        if slide_rels_xml is not None:
            zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels_xml)
