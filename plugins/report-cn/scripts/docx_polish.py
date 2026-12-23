#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Word (.docx) OOXML 后处理精修工具（纯 Python 标准库，低耦合独立模块）。

核心能力（finalize_docx）：
  1. 行间公式居中 + 右对齐 `(章.节.序号)` 制表位；
  2. 公式后“其中/式中/上式中”解释段取消首行缩进；
  3. 清理仅含书签的空段落（迁移书签至下一段）；
  4. 表格垂直居中、表头加粗、缺失框线兜底、修复非法 `tblW pct`、补齐 `tblGrid`、宽表紧凑排版；
  5. 图片段落居中去缩进；
  6. 目录重定位与“目录”汉化、三节页脚与页码、第 2 章起一级标题段前分页；
  7. 清理中文/标点与行内公式间多余空格；
  8. 英文参考文献 `等.` -> `et al.`；
  9. 清除零宽空格 `U+200B`；
  10. 规范化 `rPr`/`sectPr`/`pPr`/`tblPr`/`tcPr`/`trPr` 子元素顺序，防止 Word 报损坏。

独立用法：
    awkit run report-cn docx_polish -- .awkit/tmp/raw.docx -o docs/final.docx
    awkit run report-cn docx_polish -- docs/final.docx --no-audit
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
try:
    from docx_ooxml import (
        OOXML_ORDER,
        R_NS,
        W_NS,
        WP_NS,
        audit_ooxml,
        insert_after,
        insert_before,
        normalize_children,
        ordered_insert,
        qm,
        qr,
        qw,
        strip_math_zwsp,
    )
except ImportError:
    if _SCRIPT_DIR not in sys.path:
        sys.path.append(_SCRIPT_DIR)
    from docx_ooxml import (  # noqa: E402
        OOXML_ORDER,
        R_NS,
        W_NS,
        WP_NS,
        audit_ooxml,
        insert_after,
        insert_before,
        normalize_children,
        ordered_insert,
        qm,
        qr,
        qw,
        strip_math_zwsp,
    )

_XML_SPACE_ATTR = "{http://www.w3.org/XML/1998/namespace}space"


def _iter_body_paragraphs(container: ET.Element):
    """遍历正文级 <w:p>（跳过表格 <w:tbl>/<w:tc> 与绘图/文本框内段落）。"""
    skip_tags = {qw("tbl"), qw("tc"), qw("drawing"), qw("txbxContent")}
    for child in container:
        if child.tag == qw("p"):
            yield child
        elif child.tag not in skip_tags:
            yield from _iter_body_paragraphs(child)


def _row_col_count(tr: ET.Element) -> int:
    """按 <w:gridSpan> 累加计算表格行的有效列数。"""
    total = 0
    for tc in tr.findall(qw("tc")):
        span = 1
        tc_pr = tc.find(qw("tcPr"))
        if tc_pr is not None:
            gs = tc_pr.find(qw("gridSpan"))
            if gs is not None:
                val = gs.get(qw("val"), "")
                try:
                    parsed = int(val)
                    if parsed > 0:
                        span = parsed
                except ValueError:
                    pass
        total += span
    return total


def _ptext(p: ET.Element) -> str:
    return "".join(t.text or "" for t in p.findall(f".//{qw('t')}")).strip()


def _pstyle(p: ET.Element) -> str | None:
    ppr = p.find(qw("pPr"))
    if ppr is None:
        return None
    ps = ppr.find(qw("pStyle"))
    return ps.get(qw("val")) if ps is not None else None


def _set_page_break_before(p: ET.Element) -> None:
    ppr = p.find(qw("pPr"))
    if ppr is None:
        ppr = ET.Element(qw("pPr"))
        p.insert(0, ppr)
    if ppr.find(qw("pageBreakBefore")) is None:
        ordered_insert(ppr, ET.Element(qw("pageBreakBefore")), OOXML_ORDER["pPr"])


def _make_footer_xml(page_field: bool = True) -> bytes:
    root = ET.Element(qw("ftr"))
    p = ET.SubElement(root, qw("p"))
    ppr = ET.SubElement(p, qw("pPr"))
    jc = ET.SubElement(ppr, qw("jc"))
    jc.set(qw("val"), "center")
    if page_field:
        r1 = ET.SubElement(p, qw("r"))
        fld = ET.SubElement(r1, qw("fldChar"))
        fld.set(qw("fldCharType"), "begin")
        r2 = ET.SubElement(p, qw("r"))
        it = ET.SubElement(r2, qw("instrText"))
        it.text = " PAGE "
        r3 = ET.SubElement(p, qw("r"))
        fld = ET.SubElement(r3, qw("fldChar"))
        fld.set(qw("fldCharType"), "end")
    return ET.tostring(root, xml_declaration=True, encoding="UTF-8")


def _add_footer(data: dict[str, bytes], partname: str, relid: str, page_field: bool = True) -> str:
    data[partname] = _make_footer_xml(page_field)
    target_name = partname.split("/")[-1]
    rels_raw = data["word/_rels/document.xml.rels"].decode("utf-8")
    m_existing = re.search(rf'<Relationship[^>]*Id="(rId\d+)"[^>]*Target="{re.escape(target_name)}"', rels_raw)
    if not m_existing:
        m_existing = re.search(rf'<Relationship[^>]*Target="{re.escape(target_name)}"[^>]*Id="(rId\d+)"', rels_raw)
    if m_existing:
        nid = m_existing.group(1)
    else:
        used = set(re.findall(r'Id="(rId\d+)"', rels_raw))
        nid = relid
        while nid in used:
            nid = "rId" + str(int(nid[3:]) + 1)
        new_rel = f'<Relationship Type="{R_NS}/footer" Id="{nid}" Target="{target_name}" />'
        if "</Relationships>" in rels_raw:
            rels_raw = rels_raw.replace("</Relationships>", new_rel + "</Relationships>", 1)
        else:
            rels_raw = re.sub(
                r"(<Relationships\b[^>]*?)\s*/>",
                lambda m: f"{m.group(1)}>{new_rel}</Relationships>",
                rels_raw,
                count=1,
            )
        data["word/_rels/document.xml.rels"] = rels_raw.encode("utf-8")

    ct_raw = data["[Content_Types].xml"].decode("utf-8")
    if f'PartName="/{partname}"' not in ct_raw:
        new_ov = (
            f'<Override PartName="/{partname}" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml" />'
        )
        if "</Types>" in ct_raw:
            ct_raw = ct_raw.replace("</Types>", new_ov + "</Types>", 1)
        else:
            ct_raw = re.sub(
                r"(<Types\b[^>]*?)\s*/>",
                lambda m: f"{m.group(1)}>{new_ov}</Types>",
                ct_raw,
                count=1,
            )
        data["[Content_Types].xml"] = ct_raw.encode("utf-8")
    return nid


def _make_sect(
    base: ET.Element,
    num_fmt: str | None = None,
    start: int | None = None,
    footer_rel: str | None = None,
) -> ET.Element:
    s = copy.deepcopy(base)
    for e in list(s.findall(qw("pgNumType"))):
        s.remove(e)
    if num_fmt or start is not None:
        pgn = ET.Element(qw("pgNumType"))
        if num_fmt:
            pgn.set(qw("fmt"), num_fmt)
        if start is not None:
            pgn.set(qw("start"), str(start))
        ordered_insert(s, pgn, OOXML_ORDER["sectPr"])
    if footer_rel:
        for e in list(s.findall(qw("footerReference"))):
            s.remove(e)
        fr = ET.Element(qw("footerReference"))
        fr.set(qw("type"), "default")
        fr.set(qr("id"), footer_rel)
        ordered_insert(s, fr, OOXML_ORDER["sectPr"])
    return s


def _serialize_xml_preserving_ns(elem: ET.Element, orig_bytes: bytes) -> bytes:
    orig_txt = orig_bytes.decode("utf-8", errors="ignore")
    m_root = re.search(r"<[A-Za-z0-9_:.-]+([^>]*)>", orig_txt)
    orig_ns: dict[str, str] = {}
    if m_root:
        for pfx, uri in re.findall(r'\sxmlns:([A-Za-z0-9_.-]+)="([^"]+)"', m_root.group(1)):
            orig_ns[pfx] = uri
            if pfx not in ("xml", "xmlns"):
                try:
                    ET.register_namespace(pfx, uri)
                except ValueError:
                    pass
    out_txt = ET.tostring(elem, xml_declaration=True, encoding="UTF-8").decode("utf-8")
    m_out = re.search(r"(<[A-Za-z0-9_:.-]+)([^>]*)(>)", out_txt)
    if m_out:
        attrs = m_out.group(2)
        declared = set(re.findall(r'\sxmlns:([A-Za-z0-9_.-]+)=', attrs))
        m_ign = re.search(r'([A-Za-z0-9_.-]+:Ignorable|Ignorable)="([^"]*)"', attrs)
        if m_ign:
            ign_tokens = [tok for tok in m_ign.group(2).split() if tok]
            extra_ns: list[str] = []
            kept_tokens: list[str] = []
            for tok in ign_tokens:
                if tok in declared:
                    kept_tokens.append(tok)
                elif tok in orig_ns:
                    extra_ns.append(f' xmlns:{tok}="{orig_ns[tok]}"')
                    declared.add(tok)
                    kept_tokens.append(tok)
            if extra_ns:
                attrs += "".join(extra_ns)
            new_ign = " ".join(kept_tokens)
            if new_ign:
                attrs = re.sub(
                    r'([A-Za-z0-9_.-]+:Ignorable|Ignorable)="[^"]*"',
                    rf'\1="{new_ign}"',
                    attrs,
                    count=1,
                )
            else:
                attrs = re.sub(r'\s+(?:[A-Za-z0-9_.-]+:)?Ignorable="[^"]*"', "", attrs, count=1)
            out_txt = out_txt[: m_out.start()] + m_out.group(1) + attrs + m_out.group(3) + out_txt[m_out.end() :]
    return out_txt.encode("utf-8")



POLISH_STEPS: dict[str, str] = {
    "eq": "行间公式居中 + 右对齐编号",
    "eq_indent": "公式后解释段落取消首行缩进",
    "bookmark": "清理仅含书签的空段落",
    "table": "表格垂直居中、表头加粗、边框与列宽精修",
    "figure": "图片段落居中并取消首行缩进",
    "page": "目录重定位与三节页码/段前分页",
    "math_space": "清理中文/标点与行内公式间多余空格",
    "bib_etal": "英文参考文献 等. -> et al.",
    "zwsp": "清除零宽空格 U+200B",
    "order": "规范化 OOXML 子元素顺序",
}


def _parse_step_tokens(raw: list[str] | set[str] | tuple[str, ...] | str | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [x.strip().lower() for x in raw.split(",") if x.strip()]
    items: list[str] = []
    for elem in raw:
        for x in str(elem).split(","):
            if x.strip():
                items.append(x.strip().lower())
    return items


def resolve_polish_steps(
    only: list[str] | set[str] | tuple[str, ...] | str | None = None,
    skip: list[str] | set[str] | tuple[str, ...] | str | None = None,
) -> list[str]:
    """解析并校验 --only / --skip 步骤列表，返回按固定顺序排列的启用步骤名。"""
    only_list = _parse_step_tokens(only)
    skip_list = _parse_step_tokens(skip)
    unknown = sorted({s for s in (*only_list, *skip_list) if s not in POLISH_STEPS})
    if unknown:
        raise ValueError(f"未知精修步骤: {unknown}（可选: {', '.join(POLISH_STEPS)}）")
    if only_list:
        return [s for s in POLISH_STEPS if s in only_list and s not in skip_list]
    return [s for s in POLISH_STEPS if s not in skip_list]


def finalize_docx(
    inpath: Path,
    outpath: Path,
    *,
    only: list[str] | set[str] | tuple[str, ...] | str | None = None,
    skip: list[str] | set[str] | tuple[str, ...] | str | None = None,
) -> dict[str, int]:
    """对 Pandoc 导出的 .docx 进行公式右编号、表格精修、分节页码与 OOXML 规范化。"""
    active_steps = set(resolve_polish_steps(only=only, skip=skip))
    with zipfile.ZipFile(inpath) as z:
        data = {n: z.read(n) for n in z.namelist()}

    root = ET.fromstring(data["word/document.xml"])
    body = root.find(qw("body"))
    if body is None:
        raise ValueError(f"无效的 Word 文档（缺少 w:body）: {inpath}")
    base = body.find(qw("sectPr"))

    styles_doc = ET.fromstring(data["word/styles.xml"])
    name2id: dict[str, str] = {}
    for s in styles_doc.findall(f".//{qw('style')}"):
        nm = s.find(qw("name"))
        if nm is not None and nm.get(qw("val")) and s.get(qw("styleId")):
            name2id[nm.get(qw("val"), "").strip().lower()] = s.get(qw("styleId"), "")

    def sid(name: str, fallback: str) -> str:
        return name2id.get(name.strip().lower(), fallback)

    def pnames(p: ET.Element) -> set[str]:
        ps = _pstyle(p)
        if not ps:
            return set()
        for s in styles_doc.findall(f".//{qw('style')}"):
            if s.get(qw("styleId")) == ps:
                nm = s.find(qw("name"))
                if nm is not None and nm.get(qw("val")):
                    return {nm.get(qw("val"), "").strip().lower()}
        return {ps.lower()}

    eq_style = next(
        (x for x in styles_doc.findall(f".//{qw('style')}") if x.get(qw("styleId")) == sid("MTDisplayEquation", "MTDisplayEquation")),
        None,
    )
    if eq_style is not None:
        based = eq_style.find(qw("basedOn"))
        if based is None:
            based = ET.Element(qw("basedOn"))
            nm_el = eq_style.find(qw("name"))
            if nm_el is not None:
                insert_after(eq_style, nm_el, based)
            else:
                eq_style.insert(0, based)
        based.set(qw("val"), sid("Body Text", sid("Normal", "Normal")))
        eq_rpr = eq_style.find(qw("rPr"))
        if eq_rpr is not None:
            for stag in ("sz", "szCs"):
                for size in list(eq_rpr.findall(qw(stag))):
                    eq_rpr.remove(size)

    stats: dict[str, int] = {
        "equations": 0,
        "eq_expl_fixed": 0,
        "empty_bm_removed": 0,
        "tables": 0,
        "tblw_fixed": 0,
        "img_paragraphs": 0,
        "math_sp_removed": 0,
        "bib_etal_fixed": 0,
        "zwsp_removed": 0,
        "order_fixed": 0,
    }

    # 1) 行间公式居中 + 右编号（动态计算正文版心宽）
    if "eq" in active_steps:
        content_tw = 9080
        if base is not None:
            pg_sz = base.find(qw("pgSz"))
            pg_mar = base.find(qw("pgMar"))
            if pg_sz is not None and pg_mar is not None:
                try:
                    w_tw = int(pg_sz.get(qw("w"), "0")) - int(pg_mar.get(qw("left"), "0")) - int(pg_mar.get(qw("right"), "0"))
                    if w_tw > 0:
                        content_tw = w_tw
                except ValueError:
                    pass
        eq_center_pos = str(content_tw // 2)
        eq_right_pos = str(content_tw)

        unnumbered_headings = {
            "参考文献",
            "references",
            "摘要",
            "abstract",
            "致谢",
            "acknowledgments",
            "acknowledgements",
            "目录",
            "table of contents",
            "contents",
            "前言",
            "序言",
            "preface",
            "foreword",
        }
        h1_num_re = re.compile(r"^(?:第[一二三四五六七八九十百零\d]+[章节]|[一二三四五六七八九十百]+、|\d+(?:\s+|、|\.(?!\d)\s*))")
        cn_h1_num_re = re.compile(r"^[一二三四五六七八九十百]+、")
        h2_num_re = re.compile(r"^(\d+)\.(\d+)(?:\s|$)")

        def _is_h1(p_el: ET.Element) -> bool:
            return "heading 1" in pnames(p_el) or _pstyle(p_el) in ("Heading1", "1")

        def _is_h2(p_el: ET.Element) -> bool:
            return "heading 2" in pnames(p_el) or _pstyle(p_el) in ("Heading2", "2")

        body_paras = list(_iter_body_paragraphs(body))
        doc_has_numbered_h1 = any(bool(h1_num_re.match(_ptext(p_el))) for p_el in body_paras if _is_h1(p_el))
        doc_has_cn_h1 = any(bool(cn_h1_num_re.match(_ptext(p_el))) for p_el in body_paras if _is_h1(p_el))
        doc_has_numbered_h2 = any(bool(h2_num_re.match(_ptext(p_el))) for p_el in body_paras if _is_h2(p_el))

        eq = 0
        chapter = section = 0
        for p in body_paras:
            if _is_h1(p):
                h1_txt = _ptext(p).strip()
                if not h1_txt or h1_txt.lower() in unnumbered_headings:
                    continue
                if doc_has_numbered_h1 and not h1_num_re.match(h1_txt):
                    continue
                chapter += 1
                section = eq = 0
            elif _is_h2(p):
                h2_txt = _ptext(p).strip()
                if not h2_txt or h2_txt.lower() in unnumbered_headings:
                    continue
                m = h2_num_re.match(h2_txt)
                if m:
                    chapter, section = map(int, m.groups())
                elif doc_has_numbered_h2 or doc_has_cn_h1:
                    continue
                else:
                    section += 1
                eq = 0
            omp = p.find(qm("oMathPara"))
            if omp is None:
                continue
            if _ptext(p):
                continue
            eq += 1
            stats["equations"] += 1
            ppr = p.find(qw("pPr"))
            if ppr is None:
                ppr = ET.Element(qw("pPr"))
                p.insert(0, ppr)
            ps = ppr.find(qw("pStyle"))
            if ps is None:
                ps = ET.Element(qw("pStyle"))
                ppr.insert(0, ps)
            ps.set(qw("val"), sid("MTDisplayEquation", "MTDisplayEquation"))
            for e in list(ppr.findall(qw("tabs"))):
                ppr.remove(e)
            tabs = ET.Element(qw("tabs"))
            for val, pos in (("center", eq_center_pos), ("right", eq_right_pos)):
                tb = ET.SubElement(tabs, qw("tab"))
                tb.set(qw("val"), val)
                tb.set(qw("pos"), pos)
            ordered_insert(ppr, tabs, OOXML_ORDER["pPr"])
            for tag in ("jc", "ind"):
                for e in list(ppr.findall(qw(tag))):
                    ppr.remove(e)
            ind = ET.Element(qw("ind"))
            ind.set(qw("firstLine"), "0")
            ind.set(qw("firstLineChars"), "0")
            ordered_insert(ppr, ind, OOXML_ORDER["pPr"])
            jc = ET.Element(qw("jc"))
            jc.set(qw("val"), "left")
            ordered_insert(ppr, jc, OOXML_ORDER["pPr"])

            p_children = list(p)
            omp_idx = p_children.index(omp)
            prev = p_children[omp_idx - 1] if omp_idx > 0 else None
            has_lead_tab = prev is not None and prev.tag == qw("r") and prev.find(qw("tab")) is not None
            if not has_lead_tab:
                lead = ET.Element(qw("r"))
                ET.SubElement(lead, qw("tab"))
                insert_before(p, omp, lead)

            r = ET.SubElement(p, qw("r"))
            rpr = ET.SubElement(r, qw("rPr"))
            rf = ET.SubElement(rpr, qw("rFonts"))
            rf.set(qw("ascii"), "Times New Roman")
            rf.set(qw("hAnsi"), "Times New Roman")
            ET.SubElement(r, qw("tab"))
            t = ET.SubElement(r, qw("t"))
            t.text = f"({chapter}.{section}.{eq})"

    # 2) 公式后解释段落去首行缩进
    if "eq_indent" in active_steps:
        body_children = list(body)
        for idx in range(1, len(body_children)):
            prev_el, cur_el = body_children[idx - 1], body_children[idx]
            if prev_el.tag != qw("p") or cur_el.tag != qw("p"):
                continue
            if prev_el.find(f".//{qm('oMathPara')}") is None:
                continue
            cur_txt = "".join(t.text or "" for t in cur_el.iter(qw("t"))).lstrip()
            if cur_txt.startswith(("其中", "式中", "上式中")):
                ppr = cur_el.find(qw("pPr"))
                if ppr is None:
                    ppr = ET.Element(qw("pPr"))
                    cur_el.insert(0, ppr)
                for e in list(ppr.findall(qw("ind"))):
                    ppr.remove(e)
                ind = ET.Element(qw("ind"))
                ind.set(qw("firstLine"), "0")
                ind.set(qw("firstLineChars"), "0")
                ordered_insert(ppr, ind, OOXML_ORDER["pPr"])
                stats["eq_expl_fixed"] += 1

    # 3) 清理仅含书签的空段落
    if "bookmark" in active_steps:
        body_children = list(body)
        for idx, el in enumerate(body_children):
            if el.tag != qw("p"):
                continue
            if "".join(t.text or "" for t in el.iter(qw("t"))).strip():
                continue
            if (
                el.find(f".//{qm('oMath')}") is not None
                or el.find(f".//{{{WP_NS}}}inline") is not None
                or el.find(f".//{{{WP_NS}}}anchor") is not None
                or el.find(f".//{qw('br')}") is not None
            ):
                continue
            ppr = el.find(qw("pPr"))
            if ppr is not None and ppr.find(qw("sectPr")) is not None:
                continue
            bms = [ch for ch in list(el) if ch.tag in (qw("bookmarkStart"), qw("bookmarkEnd"))]
            if not bms:
                continue
            nxt = next((body_children[j] for j in range(idx + 1, len(body_children)) if body_children[j].tag == qw("p")), None)
            if nxt is not None:
                insert_pos = 1 if nxt.find(qw("pPr")) is not None else 0
                for bm in bms:
                    el.remove(bm)
                    nxt.insert(insert_pos, bm)
                    insert_pos += 1
                body.remove(el)
                stats["empty_bm_removed"] += 1

    # 4) 表格精修
    if "table" in active_steps:
        table_has_borders = False
        for s in styles_doc.findall(f".//{qw('style')}"):
            nm = s.find(qw("name"))
            nmv = nm.get(qw("val"), "").strip().lower() if nm is not None else ""
            if s.get(qw("styleId")) == "Table" or nmv in ("table", "normal table"):
                tbl_pr = s.find(qw("tblPr"))
                if tbl_pr is not None and tbl_pr.find(qw("tblBorders")) is not None:
                    table_has_borders = True

        tbls = root.findall(f".//{qw('tbl')}")
        stats["tables"] = len(tbls)
        for tbl in tbls:
            tbl_pr = tbl.find(qw("tblPr"))
            if tbl_pr is None:
                tbl_pr = ET.Element(qw("tblPr"))
                tbl.insert(0, tbl_pr)
            if not table_has_borders and tbl_pr.find(qw("tblBorders")) is None:
                bd = ET.Element(qw("tblBorders"))
                for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
                    el = ET.SubElement(bd, qw(edge))
                    el.set(qw("val"), "single")
                    el.set(qw("sz"), "4")
                    el.set(qw("space"), "0")
                    el.set(qw("color"), "auto")
                ordered_insert(tbl_pr, bd, OOXML_ORDER["tblPr"])
            tw = tbl_pr.find(qw("tblW"))
            if tw is not None:
                wv = tw.get(qw("w"))
                if tw.get(qw("type")) == "pct" and (wv is None or "." in wv or not wv.isdigit()):
                    tw.set(qw("w"), "5000")
                    stats["tblw_fixed"] += 1

            grid = tbl.find(qw("tblGrid"))
            rows = tbl.findall(qw("tr"))
            ncol = max((_row_col_count(r) for r in rows), default=0)
            if grid is None and ncol:
                grid = ET.Element(qw("tblGrid"))
                for _ in range(ncol):
                    ET.SubElement(grid, qw("gridCol")).set(qw("w"), "1800")
                insert_after(tbl, tbl_pr, grid)
            elif grid is not None and len(grid.findall(qw("gridCol"))) == 0 and ncol:
                for _ in range(ncol):
                    ET.SubElement(grid, qw("gridCol")).set(qw("w"), "1800")

            for ri, row in enumerate(tbl.findall(qw("tr"))):
                for tc in row.findall(qw("tc")):
                    tc_pr = tc.find(qw("tcPr"))
                    if tc_pr is None:
                        tc_pr = ET.Element(qw("tcPr"))
                        tc.insert(0, tc_pr)
                    va = tc_pr.find(qw("vAlign"))
                    if va is None:
                        va = ET.Element(qw("vAlign"))
                        ordered_insert(tc_pr, va, OOXML_ORDER["tcPr"])
                    va.set(qw("val"), "center")
                    if ncol >= 8:
                        for old_m in list(tc_pr.findall(qw("tcMar"))):
                            tc_pr.remove(old_m)
                        mar = ET.Element(qw("tcMar"))
                        for side in ("left", "right"):
                            sm = ET.SubElement(mar, qw(side))
                            sm.set(qw("w"), "60")
                            sm.set(qw("type"), "dxa")
                        ordered_insert(tc_pr, mar, OOXML_ORDER["tcPr"])
                    for p in tc.findall(qw("p")):
                        ppr = p.find(qw("pPr"))
                        if ppr is None:
                            ppr = ET.Element(qw("pPr"))
                            p.insert(0, ppr)
                        for tag in ("ind", "jc"):
                            for e in list(ppr.findall(qw(tag))):
                                ppr.remove(e)
                        ind = ET.Element(qw("ind"))
                        ind.set(qw("firstLine"), "0")
                        ind.set(qw("firstLineChars"), "0")
                        ordered_insert(ppr, ind, OOXML_ORDER["pPr"])
                        jc = ET.Element(qw("jc"))
                        jc.set(qw("val"), "center")
                        ordered_insert(ppr, jc, OOXML_ORDER["pPr"])
                        if ri == 0 or ncol >= 8:
                            wide_sz = "16" if ncol >= 9 else ("18" if ncol == 8 else None)
                            for r in p.findall(qw("r")):
                                rpr = r.find(qw("rPr"))
                                if rpr is None:
                                    rpr = ET.Element(qw("rPr"))
                                    r.insert(0, rpr)
                                if ri == 0 and rpr.find(qw("b")) is None:
                                    ordered_insert(rpr, ET.Element(qw("b")), OOXML_ORDER["rPr"])
                                if wide_sz is not None:
                                    for stag in ("sz", "szCs"):
                                        for se in list(rpr.findall(qw(stag))):
                                            rpr.remove(se)
                                        se = ET.Element(qw(stag))
                                        se.set(qw("val"), wide_sz)
                                        ordered_insert(rpr, se, OOXML_ORDER["rPr"])

    # 5) 图片段落居中去缩进
    if "figure" in active_steps:
        for p in root.findall(f".//{qw('p')}"):
            if p.find(f".//{{{WP_NS}}}inline") is None and p.find(f".//{{{WP_NS}}}anchor") is None:
                continue
            stats["img_paragraphs"] += 1
            ppr = p.find(qw("pPr"))
            if ppr is None:
                ppr = ET.Element(qw("pPr"))
                p.insert(0, ppr)
            for tag in ("jc", "ind"):
                for e in list(ppr.findall(qw(tag))):
                    ppr.remove(e)
            ind = ET.Element(qw("ind"))
            ind.set(qw("firstLine"), "0")
            ind.set(qw("firstLineChars"), "0")
            ordered_insert(ppr, ind, OOXML_ORDER["pPr"])
            jc = ET.Element(qw("jc"))
            jc.set(qw("val"), "center")
            ordered_insert(ppr, jc, OOXML_ORDER["pPr"])

    # 6) 目录重定位与三节页码
    if "page" in active_steps:
        children = list(body)
        sdt_toc = next((c for c in children if c.tag == qw("sdt")), None)
        if sdt_toc is not None and children.index(sdt_toc) == 0:
            first_head = next(
                (
                    c for c in children[1:]
                    if c.tag == qw("p") and (pnames(c) & {"heading 1", "heading 2", "heading 3"} or _pstyle(c) in ("Heading1", "Heading2", "Heading3", "1", "2", "3"))
                ),
                None,
            )
            if first_head is not None:
                body.remove(sdt_toc)
                insert_before(body, first_head, sdt_toc)

        def _is_toc_entry(el: ET.Element) -> bool:
            if el.tag != qw("p"):
                return False
            ps = (_pstyle(el) or "").strip()
            if re.fullmatch(r"TOC[1-9]?", ps, flags=re.IGNORECASE):
                return True
            return any(re.fullmatch(r"toc(?:\s*[1-9])?", nm) for nm in pnames(el))

        cover_last = toc_elem = body_elem = None
        for c in list(body):
            if c.tag == qw("p") and (pnames(c) & {"title", "subtitle", "author", "date"}):
                cover_last = c
            elif c.tag == qw("sdt") and toc_elem is None:
                toc_elem = c
            elif c.tag == qw("p") and ((pnames(c) & {"toc heading"}) or _pstyle(c) == "TOCHeading") and toc_elem is None:
                toc_elem = c
            elif toc_elem is not None and c.tag == qw("p") and (pnames(c) & {"heading 1", "heading 2", "heading 3"} or _pstyle(c) in ("Heading1", "Heading2", "Heading3", "1", "2", "3")) and body_elem is None:
                body_elem = c

        if base is not None and "word/_rels/document.xml.rels" in data and "[Content_Types].xml" in data:
            r_cov = _add_footer(data, "word/footer_cover.xml", "rId100", page_field=False)
            r_toc = _add_footer(data, "word/footer_toc.xml", "rId101", page_field=True)
            r_body = _add_footer(data, "word/footer_body.xml", "rId102", page_field=True)
            if cover_last is not None:
                ppr = cover_last.find(qw("pPr"))
                if ppr is None:
                    ppr = ET.Element(qw("pPr"))
                    cover_last.insert(0, ppr)
                for e in list(ppr.findall(qw("sectPr"))):
                    ppr.remove(e)
                ordered_insert(ppr, _make_sect(base, num_fmt="decimal", start=1, footer_rel=r_cov), OOXML_ORDER["pPr"])
            if toc_elem is not None and body_elem is not None:
                body_kids = list(body)
                toc_idx = body_kids.index(toc_elem)
                toc_last_idx = toc_idx
                if toc_elem.tag == qw("p"):
                    body_elem_idx = body_kids.index(body_elem)
                    j = toc_idx + 1
                    while j < body_elem_idx and _is_toc_entry(body_kids[j]):
                        toc_last_idx = j
                        j += 1
                toc_last = body_kids[toc_last_idx]
                nxt_sib = body_kids[toc_last_idx + 1] if toc_last_idx + 1 < len(body_kids) else None
                nxt_ppr = nxt_sib.find(qw("pPr")) if (nxt_sib is not None and nxt_sib.tag == qw("p") and not _ptext(nxt_sib)) else None
                existing_toc_sect = nxt_ppr.find(qw("sectPr")) if nxt_ppr is not None else None
                if existing_toc_sect is not None and nxt_ppr is not None:
                    nxt_ppr.remove(existing_toc_sect)
                    ordered_insert(nxt_ppr, _make_sect(base, num_fmt="lowerRoman", start=1, footer_rel=r_toc), OOXML_ORDER["pPr"])
                else:
                    toc_end = ET.Element(qw("p"))
                    ppr = ET.SubElement(toc_end, qw("pPr"))
                    ppr.append(_make_sect(base, num_fmt="lowerRoman", start=1, footer_rel=r_toc))
                    insert_after(body, toc_last, toc_end)
                toc_p = toc_elem if toc_elem.tag == qw("p") else toc_elem.find(f".//{qw('p')}")
                if toc_p is not None:
                    _set_page_break_before(toc_p)
                _set_page_break_before(body_elem)
                for e in list(base.findall(qw("pgNumType"))):
                    base.remove(e)
                pgn = ET.Element(qw("pgNumType"))
                pgn.set(qw("fmt"), "decimal")
                pgn.set(qw("start"), "1")
                ordered_insert(base, pgn, OOXML_ORDER["sectPr"])
                for e in list(base.findall(qw("footerReference"))):
                    base.remove(e)
                fr = ET.Element(qw("footerReference"))
                fr.set(qw("type"), "default")
                fr.set(qr("id"), r_body)
                ordered_insert(base, fr, OOXML_ORDER["sectPr"])

        h1_seen = 0
        for c in list(body):
            if c.tag == qw("p") and (pnames(c) & {"heading 1"} or _pstyle(c) in ("Heading1", "1")):
                h1_seen += 1
                if h1_seen >= 2:
                    _set_page_break_before(c)

        sdt = body.find(qw("sdt"))
        if sdt is not None:
            for t in sdt.findall(f".//{qw('t')}"):
                if t.text and "Table of Contents" in t.text:
                    t.text = t.text.replace("Table of Contents", "目录")

    # 7) 清理中文/标点与行内公式间多余空格
    if "math_space" in active_steps:
        cjk_punct_re = re.compile(r"[\u4e00-\u9fff，。；：、（）《》“”‘’【】—…]")
        trail_cjk_sp_re = re.compile(r"([\u4e00-\u9fff，。；：、（）《》“”‘’【】—…])[ \u00a0\u3000]+$")
        lead_sp_cjk_re = re.compile(r"^[ \u00a0\u3000]+([\u4e00-\u9fff，。；：、（）《》“”‘’【】—…])")

        def is_ws_only_run(el: ET.Element) -> bool:
            if el.tag != qw("r"):
                return False
            for ch in el:
                if ch.tag not in (qw("rPr"), qw("t")):
                    return False
            txt = "".join(t.text or "" for t in el.findall(qw("t")))
            return len(txt) > 0 and all(c in (" ", "\u00a0", "\u3000") for c in txt)

        for p in root.findall(f".//{qw('p')}"):
            if p.find(qm("oMathPara")) is not None:
                continue
            kids = [c for c in p if c.tag != qw("pPr")]
            to_remove: list[ET.Element] = []
            for idx, ch in enumerate(kids):
                if ch.tag != qm("oMath"):
                    continue
                if idx >= 1:
                    left = kids[idx - 1]
                    if is_ws_only_run(left):
                        prev_el = kids[idx - 2] if idx >= 2 else None
                        if prev_el is not None and prev_el.tag == qw("r"):
                            pt = "".join(t.text or "" for t in prev_el.findall(qw("t")))
                            if pt and cjk_punct_re.match(pt[-1]):
                                to_remove.append(left)
                                stats["math_sp_removed"] += 1
                    elif left.tag == qw("r"):
                        ts = left.findall(qw("t"))
                        if ts and ts[-1].text and trail_cjk_sp_re.search(ts[-1].text):
                            ts[-1].text = trail_cjk_sp_re.sub(r"\1", ts[-1].text)
                            stats["math_sp_removed"] += 1
                if idx + 1 < len(kids):
                    right = kids[idx + 1]
                    if is_ws_only_run(right):
                        next_el = kids[idx + 2] if idx + 2 < len(kids) else None
                        if next_el is not None and next_el.tag == qw("r"):
                            nt = "".join(t.text or "" for t in next_el.findall(qw("t")))
                            if nt and cjk_punct_re.match(nt[0]):
                                to_remove.append(right)
                                stats["math_sp_removed"] += 1
                    elif right.tag == qw("r"):
                        ts = right.findall(qw("t"))
                        if ts and ts[0].text and lead_sp_cjk_re.search(ts[0].text):
                            ts[0].text = lead_sp_cjk_re.sub(r"\1", ts[0].text)
                            stats["math_sp_removed"] += 1
            for el in to_remove:
                if el in list(p):
                    p.remove(el)

    # 8) 英文参考文献 "等." -> "et al."（支持 "等" 与 "." 跨 <w:t> 拆分，避免生成 "et al.."）
    if "bib_etal" in active_steps:
        for p in root.findall(f".//{qw('p')}"):
            if "bibliography" not in pnames(p):
                continue
            ts = p.findall(f".//{qw('t')}")
            if not ts:
                continue
            spans: list[tuple[int, int, ET.Element]] = []
            pos = 0
            for t in ts:
                txt = t.text or ""
                spans.append((pos, pos + len(txt), t))
                pos += len(txt)
            full_t = "".join(t.text or "" for t in ts)
            matches = list(re.finditer(r"[A-Z],\s*(等\.)\s+[A-Za-z]", full_t))
            if not matches:
                continue
            for m in reversed(matches):
                g_start, g_end = m.span(1)
                for s_start, s_end, t in spans:
                    if s_start == s_end or s_end <= g_start or s_start >= g_end:
                        continue
                    txt = t.text or ""
                    ov_start = max(g_start, s_start) - s_start
                    ov_end = min(g_end, s_end) - s_start
                    rep = "et al." if s_start <= g_start < s_end else ""
                    new_txt = txt[:ov_start] + rep + txt[ov_end:]
                    t.text = new_txt
                    if new_txt and (new_txt[0].isspace() or new_txt[-1].isspace()):
                        t.set(_XML_SPACE_ATTR, "preserve")
                stats["bib_etal_fixed"] += 1

    # 9) 清除零宽空格 U+200B
    if "zwsp" in active_steps:
        for t in root.findall(f".//{qw('t')}"):
            if t.text and "\u200b" in t.text:
                stats["zwsp_removed"] += t.text.count("\u200b")
                t.text = t.text.replace("\u200b", "")
        stats["zwsp_removed"] += strip_math_zwsp(root)

    # 10) 规范化 OOXML 元素顺序（严格限定 WordprocessingML W_NS，避免破坏 DrawingML <a:rPr>）
    if "order" in active_steps:
        w_prefix = f"{{{W_NS}}}"
        for xml_root in (root, styles_doc):
            for el in xml_root.iter():
                if not el.tag.startswith(w_prefix):
                    continue
                tag = el.tag[len(w_prefix):]
                if tag in OOXML_ORDER:
                    if normalize_children(el, OOXML_ORDER[tag]):
                        stats["order_fixed"] += 1
                if tag == "r":
                    rpr = el.find(qw("rPr"))
                    if rpr is not None and list(el).index(rpr) != 0:
                        el.remove(rpr)
                        el.insert(0, rpr)
                        stats["order_fixed"] += 1

    data["word/document.xml"] = _serialize_xml_preserving_ns(root, data["word/document.xml"])
    data["word/styles.xml"] = _serialize_xml_preserving_ns(styles_doc, data["word/styles.xml"])

    outpath.parent.mkdir(parents=True, exist_ok=True)
    tmp = outpath.with_suffix(".docx.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in data.items():
                z.writestr(n, b)
        os.replace(tmp, outpath)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return stats


try:
    from awkit.plugin_sdk import (
        configure_stdio as _configure_stdio,
        load_plugin_config as _load_plugin_config,
    )
except ImportError:
    def _configure_stdio() -> None:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if callable(reconf):
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    def _load_plugin_config() -> dict[str, Any]:
        raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description="Word (.docx) OOXML 后处理精修工具")
    ap.add_argument("input", nargs="?", type=Path, help="输入 .docx 路径")
    ap.add_argument("-o", "--out", type=Path, help="输出 .docx 路径（默认原地覆盖）")
    ap.add_argument("--only", default=None, help="仅执行指定精修步骤（逗号分隔，可用 --list-steps 查看）")
    ap.add_argument("--skip", default=None, help="跳过指定精修步骤（逗号分隔，如 table,page）")
    ap.add_argument("--list-steps", action="store_true", help="列出全部可用精修步骤并退出")
    ap.add_argument("--no-audit", action="store_true", help="跳过精修后的 OOXML 合规审计")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = ap.parse_args(argv)

    if args.list_steps:
        if args.json:
            print(json.dumps({"ok": True, "steps": POLISH_STEPS}, ensure_ascii=False, indent=2))
        else:
            print(f"=== docx_polish 可用精修步骤 ({len(POLISH_STEPS)}) ===")
            for k, desc in POLISH_STEPS.items():
                print(f"  - {k}: {desc}")
        return 0

    if args.input is None:
        msg = "请提供输入 .docx 路径（或传 --list-steps 查看步骤列表）"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[docx_polish] {msg}", file=sys.stderr)
        return 2

    if not args.input.exists():
        msg = f"输入文件不存在: {args.input}"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[docx_polish] {msg}", file=sys.stderr)
        return 2

    pcfg = _load_plugin_config()
    eff_only = args.only
    eff_skip = args.skip
    if eff_only is None and eff_skip is None:
        eff_only = pcfg.get("polish_only")
        eff_skip = pcfg.get("polish_skip")

    try:
        steps = resolve_polish_steps(only=eff_only, skip=eff_skip)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[docx_polish] {exc}", file=sys.stderr)
        return 1

    out = args.out or args.input
    stats = finalize_docx(args.input, out, only=eff_only, skip=eff_skip)
    problems = [] if args.no_audit else audit_ooxml(out)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not problems,
                    "input": str(args.input),
                    "out": str(out),
                    "steps": steps,
                    "stats": stats,
                    "audit_problems": problems,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1 if problems else 0
    print(f"[docx_polish] 精修完成 -> {out}: {stats}")
    if problems:
        print(f"[docx_polish] OOXML 审计发现 {len(problems)} 项问题: {problems[:5]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
