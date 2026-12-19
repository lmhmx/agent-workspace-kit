#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Word (.docx) OOXML、公式与排版质量检查模块。"""
from __future__ import annotations

import argparse
import importlib.util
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
ISOLATED_YANJIU_RE = _doc_common.ISOLATED_YANJIU_RE
LONG_CN_PAREN_RE = _doc_common.LONG_CN_PAREN_RE
SCI_NOTATION_RE = _doc_common.SCI_NOTATION_RE
check_deliverable_freshness = _doc_common.check_deliverable_freshness
check_terms_in_units = _doc_common.check_terms_in_units
cjk_char_len = _doc_common.cjk_char_len
register_shared_args = _doc_common.register_shared_args
resolve_cli_path = _doc_common.resolve_cli_path

NAME = "docx"
DESCRIPTION = "检查 Word (.docx) OOXML 结构顺序、公式 U+200B、超宽图、断链与禁词"
CLI_TRIGGERS = ("docx",)


def register_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--docx", type=Path, action="append", default=[], help="待检查的 Word (.docx) 文件")
    register_shared_args(parser)


_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if _SCRIPTS_DIR.is_dir() and str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

try:
    from docx_ooxml import OOXML_ORDER, child_rank
except ImportError:
    OOXML_ORDER = {
        "sectPr": ["headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz", "pgMar", "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote", "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange"],
        "pPr": ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc", "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr", "pPrChange"],
        "rPr": ["ins", "del", "moveFrom", "moveTo", "rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline", "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing", "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath"],
        "tblPr": ["tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption", "tblDescription", "tblPrChange"],
        "tcPr": ["cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark", "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange"],
        "trPr": ["cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter", "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden", "ins", "del", "trPrChange"],
    }

    def child_rank(parent_tag: str, child_tag: str, order: list[str] | None = None) -> int | None:
        if parent_tag == "sectPr":
            if child_tag in ("headerReference", "footerReference"):
                return 0
            seq = order if order is not None else OOXML_ORDER["sectPr"]
            return seq.index(child_tag) if child_tag in seq else None
        if parent_tag == "trPr":
            if child_tag in ("cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter", "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden"):
                return 0
            if child_tag == "ins":
                return 1
            if child_tag == "del":
                return 2
            if child_tag == "trPrChange":
                return 3
            return None
        seq = order if order is not None else OOXML_ORDER.get(parent_tag, [])
        return seq.index(child_tag) if child_tag in seq else None


def _lint_single_docx(docx_path: Path, ctx: LintContext) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    if not docx_path.is_file():
        return [f"Word 文件不存在: {docx_path}"], warnings

    try:
        z = zipfile.ZipFile(docx_path)
    except zipfile.BadZipFile:
        return [f"[DOCX:{docx_path.name}] 非有效 docx/zip 归档"], warnings

    with z:
        names = set(z.namelist())
        for req in ("word/document.xml", "word/styles.xml"):
            if req not in names:
                return [f"[DOCX:{docx_path.name}] 缺少核心 OOXML 文件: {req}"], warnings

        try:
            doc = ET.fromstring(z.read("word/document.xml"))
            styles = ET.fromstring(z.read("word/styles.xml"))
        except ET.ParseError as exc:
            return [f"[DOCX:{docx_path.name}] OOXML 解析失败: {exc}"], warnings

        rels_path = "word/_rels/document.xml.rels"
        if rels_path in names:
            try:
                rels = ET.fromstring(z.read(rels_path))
                missing_targets: list[str] = []
                for rel in rels:
                    if rel.attrib.get("TargetMode") == "External":
                        continue
                    target = rel.attrib.get("Target", "")
                    if target and not target.startswith(("#", "/")) and target.startswith("media/"):
                        if f"word/{target}" not in names:
                            missing_targets.append(target)
                if missing_targets:
                    issues.append(f"[DOCX:{docx_path.name}] 缺失内嵌媒体文件: {missing_targets[:5]}")
            except ET.ParseError as exc:
                issues.append(f"[DOCX:{docx_path.name}] document.xml.rels XML 解析失败: {exc}")

    ns = {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
        "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    }
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    sname = {
        st.attrib.get(W + "styleId", ""): (
            st.find("w:name", ns).attrib.get(W + "val", "")
            if st.find("w:name", ns) is not None
            else ""
        )
        for st in styles.findall(".//w:style", ns)
    }

    def _has_active_numpr(ppr_el: ET.Element | None) -> bool:
        if ppr_el is None:
            return False
        np = ppr_el.find("w:numPr", ns)
        if np is None:
            return False
        nid = np.find("w:numId", ns)
        if nid is not None and nid.attrib.get(W + "val", "") == "0":
            return False
        return True

    h3_style_has_numpr = any(
        _has_active_numpr(st.find("w:pPr", ns))
        for st in styles.findall(".//w:style", ns)
        if (st.find("w:name", ns) is not None and st.find("w:name", ns).attrib.get(W + "val", "").strip().lower() == "heading 3")
        or st.attrib.get(W + "styleId", "").lower() in ("heading3", "3")
    )

    def all_text(el: ET.Element) -> str:
        return "".join(n.text for n in el.iter() if n.tag.split("}")[-1] == "t" and n.text)

    imgs = len(doc.findall(".//w:drawing", ns))
    tbls = len(doc.findall(".//w:tbl", ns))
    omaths = len(doc.findall(".//m:oMath", ns))

    dup_num_h3: list[str] = []
    empty_headings: list[str] = []
    broken_eqs: list[str] = []
    units: list[tuple[str, str]] = []
    sci_hits: list[str] = []
    long_paras: list[int] = []
    paren_chains: list[int] = []
    long_parens: list[int] = []
    isolated: list[int] = []
    zwsp_text = 0

    for p_idx, p_el in enumerate(doc.findall(".//w:body/w:p", ns), 1):
        pPr = p_el.find("w:pPr", ns)
        st_el = pPr.find("w:pStyle", ns) if pPr is not None else None
        sid = st_el.attrib.get(W + "val", "") if st_el is not None else ""
        nm = sname.get(sid, sid)
        txt = "".join(t.text or "" for t in p_el.findall(".//w:t", ns)).strip()
        full_txt = all_text(p_el).strip()
        zwsp_text += txt.count("\u200b")

        if nm.lower() == "heading 3":
            has_double_txt = bool(re.match(r"^\d+(?:\.\d+)*\s+\d+(?:\.\d+)*\s+", txt))
            has_numpr_and_txt = bool(re.match(r"^\d+(?:\.\d+)*\s+", txt)) and (
                h3_style_has_numpr or _has_active_numpr(pPr)
            )
            if has_double_txt or has_numpr_and_txt:
                dup_num_h3.append(txt[:40])
        if nm.lower() in ("heading 1", "heading 2", "heading 3", "heading 4") and not full_txt:
            empty_headings.append(f"P{p_idx}:{nm}")
        if "equation" in nm.lower() and "&" in full_txt:
            broken_eqs.append(full_txt[:40])

        if txt:
            units.append((f"P{p_idx}", txt))
            if SCI_NOTATION_RE.search(txt):
                sci_hits.append(f"P{p_idx}")
            if cjk_char_len(txt) > 350:
                long_paras.append(p_idx)
            if txt.count("（") >= 4 and not txt.startswith(("其中", "式中")):
                paren_chains.append(p_idx)
            if LONG_CN_PAREN_RE.search(txt):
                long_parens.append(p_idx)
            if ISOLATED_YANJIU_RE.search(txt):
                isolated.append(p_idx)

    body_tbls = doc.findall(".//w:body/w:tbl", ns)
    for ti, tbl in enumerate(body_tbls):
        for ri, tr in enumerate(tbl.findall("./w:tr", ns), 1):
            for ci, tc in enumerate(tr.findall("./w:tc", ns), 1):
                cell_txt = " ".join(
                    "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
                    for p in tc.findall(".//w:p", ns)
                ).strip()
                if not cell_txt:
                    continue
                loc = f"T{ti}R{ri}C{ci}"
                units.append((loc, cell_txt))
                zwsp_text += cell_txt.count("\u200b")
                if SCI_NOTATION_RE.search(cell_txt):
                    sci_hits.append(loc)

    if dup_num_h3:
        issues.append(f"[DOCX:{docx_path.name}] heading 3 含重复编号前缀: {dup_num_h3[:5]}")
    if empty_headings:
        issues.append(f"[DOCX:{docx_path.name}] 空白标题段落 {len(empty_headings)} 处: {empty_headings[:5]}")
    if broken_eqs:
        issues.append(f"[DOCX:{docx_path.name}] 公式含原始 & 字符 {len(broken_eqs)} 处: {broken_eqs[:5]}")
    t_iss, t_warn = check_terms_in_units(f"[DOCX:{docx_path.name}]", units, ctx, check_name=NAME)
    issues.extend(t_iss)
    warnings.extend(t_warn)
    warnings.extend(check_deliverable_freshness(docx_path, ctx, prefix=f"[DOCX:{docx_path.name}]", check_name=NAME))
    if sci_hits:
        issues.append(f"[DOCX:{docx_path.name}] 代码式科学计数法出现于 {sci_hits[:5]}")
    if zwsp_text:
        issues.append(f"[DOCX:{docx_path.name}] 正文/表格含零宽空格 U+200B 共 {zwsp_text} 处")

    body_el = doc.find("w:body", ns)
    default_sect = doc.find("./w:body/w:sectPr", ns)
    over_imgs: list[float] = []
    if body_el is not None:
        sec_elements: list[ET.Element] = []
        sections: list[tuple[list[ET.Element], ET.Element | None]] = []
        for child in list(body_el):
            tag_local = child.tag.split("}")[-1]
            if tag_local == "sectPr":
                sections.append((sec_elements, child))
                sec_elements = []
                continue
            sec_elements.append(child)
            if tag_local == "p":
                ppr = child.find("w:pPr", ns)
                sec_pr = ppr.find("w:sectPr", ns) if ppr is not None else None
                if sec_pr is not None:
                    sections.append((sec_elements, sec_pr))
                    sec_elements = []
        if sec_elements:
            sections.append((sec_elements, default_sect))

        for elems, sect in sections:
            if sect is None:
                continue
            pgSz = sect.find("w:pgSz", ns)
            pgMar = sect.find("w:pgMar", ns)
            if pgSz is None or pgMar is None:
                continue
            content_tw = (
                int(pgSz.attrib.get(W + "w", 0))
                - int(pgMar.attrib.get(W + "left", 0))
                - int(pgMar.attrib.get(W + "right", 0))
            )
            if content_tw <= 0:
                continue
            max_emu = (content_tw + 57) * 635
            for el in elems:
                for ext in el.findall(".//wp:extent", ns):
                    cx = int(ext.attrib.get("cx", 0))
                    if cx > max_emu:
                        over_imgs.append(round(cx / 360000.0, 2))
    if over_imgs:
        issues.append(f"[DOCX:{docx_path.name}] 有 {len(over_imgs)} 张图片宽度超出所在节正文版心(cm): {over_imgs[:5]}")
    def _has_rich_content(el: ET.Element) -> bool:
        return (
            el.find(".//w:drawing", ns) is not None
            or el.find(".//w:pict", ns) is not None
            or el.find(".//m:oMath", ns) is not None
        )

    def _is_vmerge_continuation(tc: ET.Element) -> bool:
        tc_pr = tc.find("w:tcPr", ns)
        if tc_pr is None:
            return False
        vm = tc_pr.find("w:vMerge", ns)
        if vm is None:
            return False
        return vm.attrib.get(W + "val", "").lower() != "restart"

    empty_tbls: list[int] = []
    empty_cell_tbls: list[tuple[int, int]] = []
    for ti, tbl in enumerate(body_tbls):
        if not all_text(tbl).strip() and not _has_rich_content(tbl):
            empty_tbls.append(ti)
            continue
        empty_cells = sum(
            1
            for tc in tbl.findall(".//w:tc", ns)
            if not _is_vmerge_continuation(tc)
            and not all_text(tc).strip()
            and not _has_rich_content(tc)
        )
        if empty_cells:
            empty_cell_tbls.append((ti, empty_cells))
    if empty_tbls:
        issues.append(f"[DOCX:{docx_path.name}] 存在空白占位表 {len(empty_tbls)} 张: tbl索引 {empty_tbls}")
    if empty_cell_tbls:
        warnings.append(f"[DOCX:{docx_path.name}] 部分表格存在空单元格 (表索引, 空单元数): {empty_cell_tbls[:5]}")

    bms = {bs.attrib.get(W + "name", "") for bs in doc.findall(".//w:bookmarkStart", ns)}
    broken_hl = [
        (hl.attrib.get(W + "anchor", ""), all_text(hl).strip()[:20])
        for hl in doc.findall(".//w:hyperlink", ns)
        if hl.attrib.get(W + "anchor", "") and hl.attrib.get(W + "anchor", "") not in bms
    ]
    if broken_hl:
        issues.append(f"[DOCX:{docx_path.name}] 存在失效内部超链接 {len(broken_hl)} 处: {broken_hl[:5]}")

    zwsp_math = sum((mt.text or "").count("\u200b") for mt in doc.findall(".//m:t", ns))
    if zwsp_math:
        issues.append(f"[DOCX:{docx_path.name}] 公式 <m:t> 含零宽空格 U+200B 共 {zwsp_math} 处（会显示乱码框）")

    order_bad: list[str] = []
    tblw_bad: list[str] = []
    for part_name, xml_root in (("word/document.xml", doc), ("word/styles.xml", styles)):
        for el in xml_root.iter():
            if not isinstance(el.tag, str) or not el.tag.startswith(W):
                continue
            tag = el.tag[len(W):]
            if tag in OOXML_ORDER:
                order = OOXML_ORDER[tag]
                idxs = [
                    r
                    for c in el
                    if isinstance(c.tag, str)
                    and c.tag.startswith(W)
                    and (r := child_rank(tag, c.tag[len(W):], order)) is not None
                ]
                if idxs != sorted(idxs):
                    order_bad.append(f"{part_name}:<{tag}>")
            if tag == "r":
                for idx_c, c in enumerate(list(el)):
                    if c.tag == W + "rPr" and idx_c != 0:
                        order_bad.append(f"{part_name}:<r>")
                        break
            if tag == "tblW":
                typ = el.attrib.get(W + "type")
                wv = el.attrib.get(W + "w")
                if typ == "pct" and (wv is None or "." in wv or not wv.isdigit()):
                    tblw_bad.append(f"{part_name}:w={wv}")
    if order_bad:
        issues.append(f"[DOCX:{docx_path.name}] OOXML 子元素顺序违规 {len(order_bad)} 处（Word 可能报损坏）: {order_bad[:5]}")
    if tblw_bad:
        issues.append(f"[DOCX:{docx_path.name}] 表格存在非法 tblW pct 值 {len(tblw_bad)} 处: {tblw_bad[:5]}")

    if long_paras:
        warnings.append(f"[DOCX:{docx_path.name}] 超长自然段（>350字）共 {len(long_paras)} 处（P{long_paras[:5]}）")
    if paren_chains:
        warnings.append(f"[DOCX:{docx_path.name}] 中文括号串烧（单段≥4对）共 {len(paren_chains)} 处（P{paren_chains[:5]}）")
    if long_parens:
        warnings.append(f"[DOCX:{docx_path.name}] 超长中文括号（≥25字）共 {len(long_parens)} 处（P{long_parens[:5]}）")
    if isolated:
        warnings.append(f"[DOCX:{docx_path.name}] 疑似孤立“研究”主语残痕共 {len(isolated)} 处（P{isolated[:5]}）")

    print(f"[DOCX] {docx_path.name}: 图={imgs}, 表={tbls}, 公式={omaths}")
    return issues, warnings


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    docx_files = [resolve_cli_path(ctx.root, p) for p in getattr(ctx.args, "docx", [])]
    if not docx_files:
        docx_files = ctx.targets(NAME)
    if not docx_files:
        reason = "未指定 --docx 且未配置 .awkit/config.json targets.docx"
        ctx.mark_skipped(NAME, reason)
        print(f"[SKIP] {NAME}: {reason}")
        return issues, warnings
    for p in docx_files:
        iss, warn = _lint_single_docx(p, ctx)
        issues.extend(iss)
        warnings.extend(warn)
    return issues, warnings
