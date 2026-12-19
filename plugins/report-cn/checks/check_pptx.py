#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PowerPoint (.pptx) OOXML、缺失媒体与字号检查模块。"""
from __future__ import annotations

import argparse
import importlib.util
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from awkit.lint_checks import LintContext


def _load_doc_common():
    common_path = Path(__file__).resolve().parent / "_doc_common.py"
    mod_name = "_report_cn_doc_common"
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "__file__", None) == str(common_path):
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, common_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载插件共享模块: {common_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_doc_common = _load_doc_common()
SCI_NOTATION_RE = _doc_common.SCI_NOTATION_RE
check_deliverable_freshness = _doc_common.check_deliverable_freshness
check_terms_in_units = _doc_common.check_terms_in_units
register_shared_args = _doc_common.register_shared_args
resolve_cli_path = _doc_common.resolve_cli_path

NAME = "pptx"
DESCRIPTION = "检查 PowerPoint (.pptx) OOXML、缺失媒体、字号与禁词"
CLI_TRIGGERS = ("pptx",)


def register_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pptx", type=Path, action="append", default=[], help="待检查的 PowerPoint (.pptx) 文件")
    register_shared_args(parser)


def _lint_single_pptx(
    pptx_path: Path, ctx: LintContext, min_font_pt: float = 11.0
) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    if not pptx_path.is_file():
        return [f"PPTX 文件不存在: {pptx_path}"], warnings

    try:
        z = zipfile.ZipFile(pptx_path)
    except zipfile.BadZipFile:
        return [f"[PPTX:{pptx_path.name}] 非有效 pptx/zip 归档"], warnings

    P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
    R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
    M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
    BARE_US_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+(?![A-Za-z0-9_])")
    FILE_NAME_RE = re.compile(r"[A-Za-z0-9_./\\-]+\.(?:png|jpg|jpeg|pdf|svg|eps|tex|json|csv|py|docx|pptx|xlsx)\b", re.IGNORECASE)

    slide_targets: list[str] = []
    missing_media: list[str] = []
    units: list[tuple[str, str]] = []
    sci_slides: list[int] = []
    zwsp_slides: list[int] = []
    bare_us_slides: list[int] = []
    small_font_slides: list[tuple[int, float]] = []
    frac_font_slides: list[tuple[int, float]] = []

    with z:
        names = set(z.namelist())
        for req in ("ppt/presentation.xml", "ppt/_rels/presentation.xml.rels", "[Content_Types].xml"):
            if req not in names:
                return [f"[PPTX:{pptx_path.name}] 缺少核心 OOXML 文件: {req}"], warnings

        try:
            pres = ET.fromstring(z.read("ppt/presentation.xml"))
            rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
            ct = ET.fromstring(z.read("[Content_Types].xml"))
        except ET.ParseError as exc:
            return [f"[PPTX:{pptx_path.name}] 核心 XML 解析失败: {exc}"], warnings

        rel_ids = [r.attrib.get("Id", "") for r in rels]
        dup_rids = sorted({x for x in rel_ids if rel_ids.count(x) > 1})
        if dup_rids:
            issues.append(f"[PPTX:{pptx_path.name}] presentation.xml.rels 存在重复 Id: {dup_rids[:5]}")

        rmap = {r.attrib.get("Id", ""): r.attrib.get("Target", "") for r in rels}
        sld_els = pres.findall(f".//{{{P_NS}}}sldIdLst/{{{P_NS}}}sldId")
        sids = [s.attrib.get("id", "") for s in sld_els]
        dup_sids = sorted({x for x in sids if sids.count(x) > 1})
        if dup_sids:
            issues.append(f"[PPTX:{pptx_path.name}] 存在重复 sldId: {dup_sids[:5]}")

        pres_rids = [s.attrib.get(f"{{{R_NS}}}id", "") for s in sld_els]
        dup_pres_rids = sorted({x for x in pres_rids if pres_rids.count(x) > 1})
        if dup_pres_rids:
            issues.append(f"[PPTX:{pptx_path.name}] 存在重复 presentation r:id: {dup_pres_rids[:5]}")

        part_names = [el.attrib["PartName"] for el in ct.findall(f"{{{CT_NS}}}Override") if "PartName" in el.attrib]
        dup_ct = sorted({x for x in part_names if part_names.count(x) > 1})
        if dup_ct:
            issues.append(f"[PPTX:{pptx_path.name}] [Content_Types].xml 存在重复 Override: {dup_ct[:5]}")

        missing_slides: list[str] = []
        for rid in pres_rids:
            tgt = rmap.get(rid, "")
            clean_tgt = tgt.replace("\\", "/")
            raw_norm = clean_tgt.lstrip("/") if clean_tgt.startswith("/") else f"ppt/{clean_tgt}"
            norm = posixpath.normpath(raw_norm) if clean_tgt else ""
            if not tgt or norm not in names:
                missing_slides.append(f"{rid}->{tgt}")
            else:
                slide_targets.append(norm)
        if missing_slides:
            issues.append(f"[PPTX:{pptx_path.name}] 缺失幻灯片文件: {missing_slides[:5]}")

        min_sz = int(round(min_font_pt * 100))
        a_t_tag = f"{{{A_NS}}}t"
        m_t_tag = f"{{{M_NS}}}t"
        for s_idx, s_path in enumerate(slide_targets, 1):
            s_dir, s_name = posixpath.split(s_path)
            s_rels_path = f"{s_dir}/_rels/{s_name}.rels" if s_dir else f"_rels/{s_name}.rels"
            if s_rels_path in names:
                try:
                    s_rels = ET.fromstring(z.read(s_rels_path))
                    for rel in s_rels:
                        if rel.attrib.get("TargetMode") == "External":
                            continue
                        tgt = rel.attrib.get("Target", "")
                        if "media/" in tgt:
                            clean = tgt.replace("\\", "/")
                            if clean.startswith("/"):
                                arch_path = posixpath.normpath(clean.lstrip("/"))
                            else:
                                arch_path = posixpath.normpath(posixpath.join(s_dir, clean))
                            if arch_path not in names:
                                missing_media.append(f"S{s_idx}:{tgt}")
                except ET.ParseError as exc:
                    issues.append(f"[PPTX:{pptx_path.name}] S{s_idx} rels XML 解析失败: {exc}")

            try:
                s_root = ET.fromstring(z.read(s_path))
            except ET.ParseError as exc:
                issues.append(f"[PPTX:{pptx_path.name}] S{s_idx} XML 解析失败: {exc}")
                continue

            para_texts: list[str] = []
            seen_mt: set[int] = set()
            for p_el in s_root.findall(f".//{{{A_NS}}}p"):
                parts: list[str] = []
                for node in p_el.iter():
                    if node.tag == a_t_tag:
                        parts.append(node.text or "")
                    elif node.tag == m_t_tag:
                        seen_mt.add(id(node))
                        parts.append(node.text or "")
                pt = "".join(parts)
                if pt.strip():
                    para_texts.append(pt)
            extra_mt = "".join(
                (mt.text or "")
                for mt in s_root.iter(m_t_tag)
                if id(mt) not in seen_mt
            )
            if extra_mt.strip():
                para_texts.append(extra_mt)
            slide_txt = "\n".join(para_texts)
            if slide_txt.strip():
                units.append((f"S{s_idx}", slide_txt))
            if SCI_NOTATION_RE.search(slide_txt):
                sci_slides.append(s_idx)
            if "\u200b" in slide_txt:
                zwsp_slides.append(s_idx)
            cleaned_us_txt = re.sub(r"https?://\S+", "", slide_txt)
            cleaned_us_txt = FILE_NAME_RE.sub("", cleaned_us_txt)
            if BARE_US_RE.findall(cleaned_us_txt):
                bare_us_slides.append(s_idx)

            for r_el in s_root.findall(f".//{{{A_NS}}}r"):
                t_el = r_el.find(f"{{{A_NS}}}t")
                if t_el is None or not (t_el.text or "").strip():
                    continue
                rpr = r_el.find(f"{{{A_NS}}}rPr")
                if rpr is None:
                    continue
                baseline = rpr.attrib.get("baseline", "0")
                if baseline not in ("0", ""):
                    continue
                sz_str = rpr.attrib.get("sz")
                if sz_str and sz_str.isdigit():
                    sz_val = int(sz_str)
                    if sz_val < min_sz:
                        small_font_slides.append((s_idx, sz_val / 100.0))
                    elif sz_val % 100 != 0:
                        frac_font_slides.append((s_idx, sz_val / 100.0))

    if missing_media:
        issues.append(f"[PPTX:{pptx_path.name}] 缺失内嵌媒体文件 {len(missing_media)} 处: {missing_media[:5]}")
    t_iss, t_warn = check_terms_in_units(f"[PPTX:{pptx_path.name}]", units, ctx, check_name=NAME)
    issues.extend(t_iss)
    warnings.extend(t_warn)
    warnings.extend(check_deliverable_freshness(pptx_path, ctx, prefix=f"[PPTX:{pptx_path.name}]", check_name=NAME))
    if sci_slides:
        issues.append(f"[PPTX:{pptx_path.name}] 代码式科学计数法出现于页码 S{sci_slides[:5]}")
    if zwsp_slides:
        issues.append(f"[PPTX:{pptx_path.name}] 含零宽空格 U+200B 出现于页码 S{zwsp_slides[:5]}")
    if bare_us_slides:
        warnings.append(f"[PPTX:{pptx_path.name}] 疑似代码式裸下划线标识符出现于页码 S{bare_us_slides[:5]}")
    if small_font_slides:
        warnings.append(f"[PPTX:{pptx_path.name}] 存在小于 {min_font_pt:g}pt 字号（页码, pt）: {small_font_slides[:5]}")
    if frac_font_slides:
        warnings.append(f"[PPTX:{pptx_path.name}] 存在非整数字号（页码, pt）: {frac_font_slides[:5]}")

    print(f"[PPTX] {pptx_path.name}: 页数={len(slide_targets)}, 缺失媒体={len(missing_media)}")
    return issues, warnings


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    pptx_files = [resolve_cli_path(ctx.root, p) for p in getattr(ctx.args, "pptx", [])]
    if not pptx_files:
        pptx_files = ctx.targets(NAME)
    if not pptx_files:
        reason = "未指定 --pptx 且未配置 .awkit/config.json targets.pptx"
        ctx.mark_skipped(NAME, reason)
        print(f"[SKIP] {NAME}: {reason}")
        return issues, warnings
    min_font_pt = float(ctx.options(NAME).get("pptx_min_font_pt", 11.0))
    for p in pptx_files:
        iss, warn = _lint_single_pptx(p, ctx, min_font_pt=min_font_pt)
        issues.extend(iss)
        warnings.extend(warn)
    return issues, warnings
