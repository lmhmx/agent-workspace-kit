#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键生成可视化 Word 样式模板（样式模板.docx，纯 Python 标准库）。

用途：
  - 为 `tex_to_docx.py`（Pandoc `--reference-doc`）生成带全套中文技术报告基础样式的模板；
  - 模板正文内置可视化示范段落与中文说明，用户可直接用 Word / WPS 打开修改样式后保存；
  - 生成后自动执行 `check_template` 与 `audit_ooxml` 双重校验。

用法示例：
    awkit run report-cn docx_template
    awkit run report-cn docx_template -- --out docs/templates/样式模板.docx --overwrite
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
try:
    from docx_ooxml import (
        CT_NS,
        OOXML_ORDER,
        audit_ooxml,
        check_template,
        normalize_children,
        qw,
    )
except ImportError:
    if _SCRIPT_DIR not in sys.path:
        sys.path.append(_SCRIPT_DIR)
    from docx_ooxml import (  # noqa: E402
        CT_NS,
        OOXML_ORDER,
        audit_ooxml,
        check_template,
        normalize_children,
        qw,
    )

DEFAULT_OUT = Path("docs/templates/样式模板.docx")
try:
    from awkit.plugin_sdk import get_project_root as _sdk_get_root
except ImportError:
    def _sdk_get_root(*, script_file: str | Path | None = None, hint_path: Path | None = None) -> Path:
        env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
        if env_root and Path(env_root).is_dir():
            return Path(env_root).resolve()
        return Path.cwd().resolve()


def _resolve_project_root(hint_path: Path | None = None) -> Path:
    return _sdk_get_root(script_file=__file__, hint_path=hint_path)

CONTENT_TYPES_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="{CT_NS}">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>
"""


def _sub(parent: ET.Element, tag: str, **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, qw(tag))
    for k, v in attrs.items():
        el.set(qw(k), v)
    return el


def _add_rfonts(
    rpr: ET.Element,
    *,
    ascii: str | None = None,
    east_asia: str | None = None,
    hansi: str | None = None,
    cs: str | None = None,
) -> ET.Element:
    rf = ET.SubElement(rpr, qw("rFonts"))
    if ascii:
        rf.set(qw("ascii"), ascii)
    if east_asia:
        rf.set(qw("eastAsia"), east_asia)
    if hansi:
        rf.set(qw("hAnsi"), hansi)
    if cs:
        rf.set(qw("cs"), cs)
    return rf


def _make_style(
    styles_root: ET.Element,
    *,
    style_id: str,
    style_type: str,
    name: str,
    based_on: str | None = None,
    next_style: str | None = None,
    default: bool = False,
    ui_priority: str | None = None,
    ppr_fn=None,
    rpr_fn=None,
    tblpr_fn=None,
) -> ET.Element:
    st = ET.SubElement(styles_root, qw("style"))
    st.set(qw("type"), style_type)
    st.set(qw("styleId"), style_id)
    if default:
        st.set(qw("default"), "1")
    _sub(st, "name", val=name)
    if based_on:
        _sub(st, "basedOn", val=based_on)
    if next_style:
        _sub(st, "next", val=next_style)
    if ui_priority:
        _sub(st, "uiPriority", val=ui_priority)
    if ppr_fn is not None:
        ppr = ET.SubElement(st, qw("pPr"))
        ppr_fn(ppr)
        normalize_children(ppr, OOXML_ORDER["pPr"])
    if rpr_fn is not None:
        rpr = ET.SubElement(st, qw("rPr"))
        rpr_fn(rpr)
        normalize_children(rpr, OOXML_ORDER["rPr"])
    if tblpr_fn is not None:
        tblpr = ET.SubElement(st, qw("tblPr"))
        tblpr_fn(tblpr)
        normalize_children(tblpr, OOXML_ORDER["tblPr"])
    return st


def _build_styles_xml() -> bytes:
    root = ET.Element(qw("styles"))

    # docDefaults: Times New Roman + 宋体，12pt 基准
    dd = ET.SubElement(root, qw("docDefaults"))
    rpr_def = ET.SubElement(dd, qw("rPrDefault"))
    rpr0 = ET.SubElement(rpr_def, qw("rPr"))
    _add_rfonts(rpr0, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman", cs="Times New Roman")
    _sub(rpr0, "kern", val="2")
    _sub(rpr0, "sz", val="24")
    _sub(rpr0, "szCs", val="24")
    _sub(rpr0, "lang", val="en-US", eastAsia="zh-CN")
    normalize_children(rpr0, OOXML_ORDER["rPr"])

    ppr_def = ET.SubElement(dd, qw("pPrDefault"))
    ppr0 = ET.SubElement(ppr_def, qw("pPr"))
    _sub(ppr0, "spacing", after="160", line="278", lineRule="auto")
    normalize_children(ppr0, OOXML_ORDER["pPr"])

    # 1. Normal (正文字体/行距/缩进根样式：宋体+Times New Roman 12pt，1.5倍行距，首行缩进2字符)
    _make_style(
        root,
        style_id="Normal",
        style_type="paragraph",
        name="Normal",
        default=True,
        ui_priority="1",
        ppr_fn=lambda p: (
            _sub(p, "spacing", after="0", line="360", lineRule="auto"),
            _sub(p, "ind", firstLineChars="200", firstLine="480"),
            _sub(p, "jc", val="both"),
        ),
        rpr_fn=lambda r: (
            _add_rfonts(r, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman", cs="Times New Roman"),
            _sub(r, "color", val="000000"),
            _sub(r, "sz", val="24"),
            _sub(r, "szCs", val="24"),
        ),
    )

    # 2. 标题 1-6 (统一黑色宋体，无缩进)
    heading_specs = [
        ("Heading1", "heading 1", "0", "160", "80", True, "32"),
        ("Heading2", "heading 2", "1", "160", "80", True, "28"),
        ("Heading3", "heading 3", "2", "160", "80", False, "24"),
        ("Heading4", "heading 4", "3", "160", "80", True, "24"),
        ("Heading5", "heading 5", "4", "80", "40", False, "24"),
        ("Heading6", "heading 6", "5", "80", "40", False, "24"),
    ]
    for sid, nm, lvl, bef, aft, is_bold, sz in heading_specs:
        def _hp(p, _lvl=lvl, _bef=bef, _aft=aft):
            _sub(p, "keepNext")
            _sub(p, "keepLines")
            _sub(p, "spacing", before=_bef, after=_aft)
            _sub(p, "ind", firstLineChars="0", firstLine="0")
            _sub(p, "outlineLvl", val=_lvl)

        def _hr(r, _bold=is_bold, _sz=sz):
            _add_rfonts(r, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman")
            if _bold:
                _sub(r, "b")
            _sub(r, "color", val="000000")
            _sub(r, "sz", val=_sz)
            _sub(r, "szCs", val=_sz)

        _make_style(
            root,
            style_id=sid,
            style_type="paragraph",
            name=nm,
            based_on="Normal",
            next_style="BodyText",
            ui_priority="9",
            ppr_fn=_hp,
            rpr_fn=_hr,
        )

    # 3. 封面样式 (Title / Subtitle / Author / Date)
    _make_style(
        root,
        style_id="Title",
        style_type="paragraph",
        name="Title",
        based_on="Normal",
        ppr_fn=lambda p: (
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
            _sub(p, "jc", val="center"),
            _sub(p, "contextualSpacing"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "b"),
            _sub(r, "sz", val="40"),
            _sub(r, "szCs", val="40"),
        ),
    )
    _make_style(
        root,
        style_id="Subtitle",
        style_type="paragraph",
        name="Subtitle",
        based_on="Title",
        ppr_fn=lambda p: (
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
            _sub(p, "jc", val="center"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "b"),
            _sub(r, "sz", val="28"),
            _sub(r, "szCs", val="28"),
        ),
    )
    for sid in ("Author", "Date"):
        _make_style(
            root,
            style_id=sid,
            style_type="paragraph",
            name=sid,
            based_on="Normal",
            ppr_fn=lambda p: (
                _sub(p, "spacing", after="0", line="360", lineRule="auto"),
                _sub(p, "ind", firstLineChars="200", firstLine="480"),
                _sub(p, "jc", val="both"),
            ),
            rpr_fn=lambda r: (
                _add_rfonts(r, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman"),
                _sub(r, "color", val="000000"),
                _sub(r, "sz", val="24"),
                _sub(r, "szCs", val="24"),
            ),
        )

    # 4. 正文与辅助段落样式
    _make_style(
        root,
        style_id="BodyText",
        style_type="paragraph",
        name="Body Text",
        based_on="Normal",
        ppr_fn=lambda p: (
            _sub(p, "spacing", after="0", line="360", lineRule="auto"),
            _sub(p, "ind", firstLineChars="200", firstLine="480"),
            _sub(p, "jc", val="both"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "sz", val="24"),
            _sub(r, "szCs", val="24"),
        ),
    )
    _make_style(
        root,
        style_id="FirstParagraph",
        style_type="paragraph",
        name="First Paragraph",
        based_on="BodyText",
    )
    _make_style(
        root,
        style_id="Compact",
        style_type="paragraph",
        name="Compact",
        based_on="BodyText",
        ppr_fn=lambda p: (
            _sub(p, "spacing", after="0", line="288", lineRule="auto"),
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
            _sub(p, "jc", val="center"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "sz", val="24"),
            _sub(r, "szCs", val="24"),
        ),
    )
    _make_style(root, style_id="BlockText", style_type="paragraph", name="Block Text", based_on="BodyText")
    _make_style(root, style_id="FootnoteText", style_type="paragraph", name="footnote text", based_on="Normal")
    _make_style(root, style_id="Abstract", style_type="paragraph", name="Abstract", based_on="Normal")
    _make_style(root, style_id="DefinitionTerm", style_type="paragraph", name="Definition Term", based_on="Normal")
    _make_style(root, style_id="Definition", style_type="paragraph", name="Definition", based_on="Normal")

    # 5. 图表题注与图片段落样式
    _make_style(
        root,
        style_id="Caption",
        style_type="paragraph",
        name="caption",
        based_on="Normal",
        ppr_fn=lambda p: (
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
            _sub(p, "jc", val="center"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "sz", val="22"),
            _sub(r, "szCs", val="22"),
        ),
    )
    _make_style(root, style_id="ImageCaption", style_type="paragraph", name="Image Caption", based_on="Caption")
    _make_style(root, style_id="TableCaption", style_type="paragraph", name="Table Caption", based_on="Caption")
    _make_style(
        root,
        style_id="Figure",
        style_type="paragraph",
        name="Figure",
        based_on="Normal",
        ppr_fn=lambda p: (
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
            _sub(p, "jc", val="center"),
        ),
        rpr_fn=lambda r: _sub(r, "sz", val="24"),
    )
    _make_style(root, style_id="CaptionedFigure", style_type="paragraph", name="Captioned Figure", based_on="Figure")

    # 6. 目录样式
    _make_style(
        root,
        style_id="TOCHeading",
        style_type="paragraph",
        name="TOC Heading",
        based_on="Heading1",
        ppr_fn=lambda p: (
            _sub(p, "spacing", before="240", line="259", lineRule="auto"),
            _sub(p, "outlineLvl", val="9"),
        ),
        rpr_fn=lambda r: _sub(r, "b", val="0"),
    )
    for toc_id, toc_nm, left_tw, is_b in (
        ("TOC1", "toc 1", "0", True),
        ("TOC2", "toc 2", "220", True),
        ("TOC3", "toc 3", "440", False),
    ):
        def _toc_ppr(p: ET.Element, _l=left_tw) -> None:
            tabs = ET.SubElement(p, qw("tabs"))
            _sub(tabs, "tab", val="right", leader="dot", pos="9070")
            _sub(p, "spacing", after="100", line="259", lineRule="auto")
            _sub(p, "ind", left=_l)

        _make_style(
            root,
            style_id=toc_id,
            style_type="paragraph",
            name=toc_nm,
            ppr_fn=_toc_ppr,
            rpr_fn=lambda r, _b=is_b: (
                (_sub(r, "b") if _b else None),
                _sub(r, "sz", val="22"),
                _sub(r, "szCs", val="22"),
            ),
        )

    # 7. 参考文献与公式段落样式
    _make_style(
        root,
        style_id="Bibliography",
        style_type="paragraph",
        name="Bibliography",
        based_on="Normal",
        ppr_fn=lambda p: (
            _sub(p, "spacing", line="288", lineRule="auto"),
            _sub(p, "ind", left="480", leftChars="200", hanging="480", hangingChars="200"),
        ),
        rpr_fn=lambda r: (
            _sub(r, "sz", val="24"),
            _sub(r, "szCs", val="24"),
        ),
    )

    def _eq_ppr(p: ET.Element) -> None:
        tabs = ET.SubElement(p, qw("tabs"))
        _sub(tabs, "tab", val="center", pos="4535")
        _sub(tabs, "tab", val="right", pos="9070")
        _sub(p, "ind", firstLineChars="0", firstLine="0")
        _sub(p, "jc", val="left")

    _make_style(
        root,
        style_id="MTDisplayEquation",
        style_type="paragraph",
        name="MTDisplayEquation",
        based_on="BodyText",
        ppr_fn=_eq_ppr,
    )

    # 8. 页眉/页脚与字符样式
    for hf_id in ("header", "footer"):
        def _hfp(p: ET.Element) -> None:
            tabs = ET.SubElement(p, qw("tabs"))
            _sub(tabs, "tab", val="center", pos="4153")
            _sub(tabs, "tab", val="right", pos="8306")
            _sub(p, "spacing", line="240", lineRule="auto")

        _make_style(root, style_id=hf_id.capitalize(), style_type="paragraph", name=hf_id, based_on="Normal", ppr_fn=_hfp)

    _make_style(root, style_id="DefaultParagraphFont", style_type="character", name="Default Paragraph Font", default=True)
    _make_style(
        root,
        style_id="VerbatimChar",
        style_type="character",
        name="Verbatim Char",
        based_on="DefaultParagraphFont",
        rpr_fn=lambda r: (
            _add_rfonts(r, ascii="Consolas", east_asia="宋体", hansi="Consolas"),
            _sub(r, "color", val="000000"),
            _sub(r, "sz", val="22"),
        ),
    )
    _make_style(
        root,
        style_id="FootnoteReference",
        style_type="character",
        name="footnote reference",
        based_on="DefaultParagraphFont",
        rpr_fn=lambda r: _sub(r, "vertAlign", val="superscript"),
    )
    _make_style(
        root,
        style_id="Hyperlink",
        style_type="character",
        name="Hyperlink",
        based_on="DefaultParagraphFont",
        rpr_fn=lambda r: _sub(r, "color", val="000000"),
    )

    # 9. 表格样式 (Normal Table + Table 全框线 100% 宽)
    _make_style(
        root,
        style_id="TableNormal",
        style_type="table",
        name="Normal Table",
        default=True,
        tblpr_fn=lambda tp: _sub(tp, "tblInd", w="0", type="dxa"),
    )

    def _table_tblpr(tp: ET.Element) -> None:
        _sub(tp, "tblW", w="5000", type="pct")
        _sub(tp, "jc", val="center")
        _sub(tp, "tblInd", w="0", type="dxa")
        bd = ET.SubElement(tp, qw("tblBorders"))
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            _sub(bd, edge, val="single", sz="4", space="0", color="auto")
        mar = ET.SubElement(tp, qw("tblCellMar"))
        _sub(mar, "top", w="0", type="dxa")
        _sub(mar, "left", w="108", type="dxa")
        _sub(mar, "bottom", w="0", type="dxa")
        _sub(mar, "right", w="108", type="dxa")

    _make_style(
        root,
        style_id="Table",
        style_type="table",
        name="Table",
        ppr_fn=lambda p: (
            _sub(p, "spacing", after="0", line="240", lineRule="auto"),
            _sub(p, "ind", firstLineChars="0", firstLine="0"),
        ),
        rpr_fn=lambda r: (
            _add_rfonts(r, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman"),
            _sub(r, "color", val="000000"),
        ),
        tblpr_fn=_table_tblpr,
    )

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _add_para(
    body: ET.Element,
    text: str,
    *,
    style: str | None = None,
    note: bool = False,
    section_banner: bool = False,
) -> ET.Element:
    p = ET.SubElement(body, qw("p"))
    ppr = ET.SubElement(p, qw("pPr"))
    if style:
        _sub(ppr, "pStyle", val=style)
    if note or section_banner:
        _sub(ppr, "keepNext")
        _sub(ppr, "spacing", before="120" if section_banner else "60", after="20", line="260", lineRule="auto")
        _sub(ppr, "ind", firstLineChars="0", firstLine="0")
    normalize_children(ppr, OOXML_ORDER["pPr"])

    parts = text.split("\t")
    for idx, part in enumerate(parts):
        if idx > 0:
            ET.SubElement(ET.SubElement(p, qw("r")), qw("tab"))
        r = ET.SubElement(p, qw("r"))
        if note or section_banner:
            rpr = ET.SubElement(r, qw("rPr"))
            _add_rfonts(rpr, ascii="Times New Roman", east_asia="宋体", hansi="Times New Roman")
            if section_banner:
                _sub(rpr, "b")
                _sub(rpr, "color", val="1F4E79")
                _sub(rpr, "sz", val="22")
            else:
                _sub(rpr, "color", val="666666")
                _sub(rpr, "sz", val="19")
            normalize_children(rpr, OOXML_ORDER["rPr"])
        t = ET.SubElement(r, qw("t"))
        t.text = part
    return p


def _add_sample_table(body: ET.Element) -> None:
    tbl = ET.SubElement(body, qw("tbl"))
    tblpr = ET.SubElement(tbl, qw("tblPr"))
    _sub(tblpr, "tblStyle", val="Table")
    _sub(tblpr, "tblW", w="9070", type="dxa")
    _sub(tblpr, "jc", val="center")
    _sub(tblpr, "tblLayout", type="fixed")
    normalize_children(tblpr, OOXML_ORDER["tblPr"])

    grid = ET.SubElement(tbl, qw("tblGrid"))
    col_widths = (3024, 3023, 3023)
    for cw in col_widths:
        _sub(grid, "gridCol", w=str(cw))

    rows = [
        ["参数名称", "符号", "取值与单位"],
        ["仿真步长", "dt", "0.001 s"],
        ["控制增益", "Kp", "1.25"],
    ]
    for r_idx, row_vals in enumerate(rows):
        tr = ET.SubElement(tbl, qw("tr"))
        if r_idx == 0:
            trpr = ET.SubElement(tr, qw("trPr"))
            _sub(trpr, "tblHeader")
            normalize_children(trpr, OOXML_ORDER["trPr"])
        for c_idx, val in enumerate(row_vals):
            tc = ET.SubElement(tr, qw("tc"))
            tcpr = ET.SubElement(tc, qw("tcPr"))
            _sub(tcpr, "tcW", w=str(col_widths[c_idx]), type="dxa")
            _sub(tcpr, "vAlign", val="center")
            normalize_children(tcpr, OOXML_ORDER["tcPr"])
            p = ET.SubElement(tc, qw("p"))
            ppr = ET.SubElement(p, qw("pPr"))
            _sub(ppr, "pStyle", val="Compact")
            normalize_children(ppr, OOXML_ORDER["pPr"])
            r = ET.SubElement(p, qw("r"))
            if r_idx == 0:
                rpr = ET.SubElement(r, qw("rPr"))
                _sub(rpr, "b")
                normalize_children(rpr, OOXML_ORDER["rPr"])
            t = ET.SubElement(r, qw("t"))
            t.text = val


def _build_document_xml(*, title: str, org: str, date_text: str) -> bytes:
    doc = ET.Element(qw("document"))
    body = ET.SubElement(doc, qw("body"))

    _add_para(body, "Word 样式模板（Pandoc 参考格式）", style="Title")
    _add_para(
        body,
        "【使用说明】本文件包含技术报告转换所需的全部 Word 样式。"
        "每一行灰色说明下方即为该样式的实际示范段落；直接在 Word/WPS「开始 → 样式」中右键修改对应样式并保存，即可影响后续 Pandoc 导出结果。",
        note=True,
    )

    _add_para(body, "一、封面样式", section_banner=True)
    _add_para(body, "▍ 封面主标题（Title）｜居中 20pt 宋体加粗", note=True)
    _add_para(body, title, style="Title")
    _add_para(body, "▍ 封面副标题（Subtitle）｜居中 14pt 宋体加粗", note=True)
    _add_para(body, "技术报告", style="Subtitle")
    _add_para(body, "▍ 封面单位（Author）｜12pt 宋体，首行缩进 2 字符", note=True)
    _add_para(body, org, style="Author")
    _add_para(body, "▍ 封面日期（Date）｜12pt 宋体，首行缩进 2 字符", note=True)
    _add_para(body, date_text, style="Date")

    _add_para(body, "二、标题样式", section_banner=True)
    _add_para(body, "▍ 一级标题（heading 1）｜16pt 宋体加粗，段前 160 / 段后 80 twips，无缩进", note=True)
    _add_para(body, "一、引言", style="Heading1")
    _add_para(body, "▍ 二级标题（heading 2）｜14pt 宋体加粗，段前 160 / 段后 80 twips，无缩进", note=True)
    _add_para(body, "1.1 研究背景与基本框架", style="Heading2")
    _add_para(body, "▍ 三级标题（heading 3）｜12pt 宋体常规，段前 160 / 段后 80 twips，无缩进", note=True)
    _add_para(body, "核心模型假设与边界条件", style="Heading3")
    _add_para(body, "▍ 四级标题（heading 4）｜12pt 宋体加粗，段前 160 / 段后 80 twips", note=True)
    _add_para(body, "四级标题样式示例", style="Heading4")

    _add_para(body, "三、正文样式（Normal 为根样式）", section_banner=True)
    _add_para(body, "▍ 正文基准样式（Normal）｜宋体 + Times New Roman 12pt，1.5 倍行距，首行缩进 2 字符", note=True)
    _add_para(body, "这是全部正文的基准样式，修改它会同步影响 Body Text、First Paragraph 与 Compact 等继承样式。", style="Normal")
    _add_para(body, "▍ 正文段落（Body Text）｜继承 Normal：宋体 + Times New Roman 12pt，1.5 倍行距，首行缩进 2 字符", note=True)
    _add_para(body, "这是一段使用 Body Text 样式的正文示例。Pandoc 转换正文段落时会自动应用此样式或 First Paragraph 样式。", style="BodyText")
    _add_para(body, "▍ 章节首段（First Paragraph）｜继承 Body Text，用于章节标题后的首段", note=True)
    _add_para(body, "这是一段使用 First Paragraph 样式的示例段落。", style="FirstParagraph")
    _add_para(body, "▍ 表格单元格文字（Compact）｜居中、无缩进、1.2 倍行距", note=True)
    _add_para(body, "这是表格单元格内使用的 Compact 样式示例。", style="Compact")
    _add_para(body, "▍ 引文块样式（Block Text）｜继承 Body Text", note=True)
    _add_para(body, "这是一段引文块样式示例。", style="BlockText")

    _add_para(body, "四、图表题注与表格样式", section_banner=True)
    _add_para(body, "▍ 图片题注（Image Caption）｜居中 11pt，无首行缩进", note=True)
    _add_para(body, "图 1.1.1 系统结构示意图", style="ImageCaption")
    _add_para(body, "▍ 表格题注（Table Caption）｜居中 11pt，无首行缩进", note=True)
    _add_para(body, "表 1.1.1 关键参数汇总", style="TableCaption")
    _add_para(body, "▍ 表格样式（Table）｜全框线、100% 宽度、居中，单元格采用 Compact 样式", note=True)
    _add_sample_table(body)

    _add_para(body, "五、目录样式", section_banner=True)
    _add_para(body, "▍ 目录标题（TOC Heading）｜基于 heading 1，行距约 1.08 倍", note=True)
    _add_para(body, "目录", style="TOCHeading")
    _add_para(body, "▍ 一/二/三级目录条目（toc 1 / toc 2 / toc 3）｜11pt", note=True)
    _add_para(body, "一、引言\t1", style="TOC1")
    _add_para(body, "1.1 研究背景与基本框架\t2", style="TOC2")
    _add_para(body, "核心模型假设与边界条件\t3", style="TOC3")

    _add_para(body, "六、参考文献与公式样式", section_banner=True)
    _add_para(body, "▍ 参考文献条目（Bibliography）｜12pt，1.2 倍行距，悬挂缩进 2 字符", note=True)
    _add_para(body, "[1] 张三, 李四. 工程系统建模与分析方法[M]. 北京: 科学出版社, 2025.", style="Bibliography")
    _add_para(body, "▍ 独立公式段落（MTDisplayEquation）｜继承 Body Text，带居中与右对齐制表位", note=True)
    eq_p = ET.SubElement(body, qw("p"))
    eq_ppr = ET.SubElement(eq_p, qw("pPr"))
    _sub(eq_ppr, "pStyle", val="MTDisplayEquation")
    normalize_children(eq_ppr, OOXML_ORDER["pPr"])
    ET.SubElement(ET.SubElement(eq_p, qw("r")), qw("tab"))
    ET.SubElement(ET.SubElement(eq_p, qw("r")), qw("t")).text = "独立公式段落样式示例"
    ET.SubElement(ET.SubElement(eq_p, qw("r")), qw("tab"))
    ET.SubElement(ET.SubElement(eq_p, qw("r")), qw("t")).text = "(1.1.1)"

    sect = ET.SubElement(body, qw("sectPr"))
    _sub(sect, "pgSz", w="11906", h="16838")
    _sub(sect, "pgMar", top="1701", right="1418", bottom="1418", left="1418", header="709", footer="709", gutter="0")
    _sub(sect, "cols", space="708")
    _sub(sect, "docGrid", linePitch="360")
    normalize_children(sect, OOXML_ORDER["sectPr"])

    return ET.tostring(doc, encoding="utf-8", xml_declaration=True)


def generate_style_template(
    out_path: Path,
    *,
    title: str = "技术研究报告标题示例",
    org: str = "研发单位名称示例",
    date_text: str = "二零二六年十二月",
) -> Path:
    """生成可直接用于 Pandoc `--reference-doc` 与 Word 可视化调整的样式模板。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", ROOT_RELS_XML.encode("utf-8"))
        zf.writestr("word/_rels/document.xml.rels", DOC_RELS_XML.encode("utf-8"))
        zf.writestr("word/styles.xml", _build_styles_xml())
        zf.writestr("word/document.xml", _build_document_xml(title=title, org=org, date_text=date_text))
    return out_path


try:
    from awkit.plugin_sdk import configure_stdio as _configure_stdio
except ImportError:
    def _configure_stdio() -> None:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if callable(reconf):
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-o", "--out", type=Path, default=None, help=f"输出样式模板路径（默认 <项目根>/{DEFAULT_OUT}）")
    ap.add_argument("--check", type=Path, default=None, help="只读校验已有 Word 样式模板的必需样式与 OOXML 合规性")
    ap.add_argument("--title", default="技术研究报告标题示例", help="封面主标题示例文本")
    ap.add_argument("--org", default="研发单位名称示例", help="封面单位示例文本")
    ap.add_argument("--date", default="二零二六年十二月", help="封面日期示例文本")
    ap.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的样式模板")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = ap.parse_args(argv)

    if args.check is not None:
        tpl_fp = args.check
        if not tpl_fp.is_file():
            msg = f"样式模板文件不存在: {tpl_fp}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "check": str(tpl_fp)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        missing, total = check_template(tpl_fp)
        problems = audit_ooxml(tpl_fp)
        ok = not missing and not problems
        if args.json:
            payload: dict[str, object] = {
                "ok": ok,
                "check": str(tpl_fp),
                "styles": total,
                "missing": missing,
                "audit_problems": problems,
            }
            if not ok:
                payload["error"] = f"模板校验未通过: missing={missing}, audit_problems={problems[:5]}"
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if ok else 1
        if not ok:
            print(f"[FAIL] 样式模板校验未通过 ({tpl_fp}): missing={missing}, problems={problems[:5]}", file=sys.stderr)
            return 1
        print(f"[OK] 样式模板校验通过 -> {tpl_fp}（样式数={total}, OOXML 审计通过）")
        return 0

    eff_title = args.title or "技术研究报告标题示例"
    eff_org = args.org or "研发单位名称示例"
    eff_date = args.date or "二零二六年十二月"

    out_path = args.out if args.out is not None else (_resolve_project_root() / DEFAULT_OUT)
    if out_path.exists() and not args.overwrite:
        msg = f"目标样式模板已存在（传 --overwrite 允许覆盖）: {out_path}"
        if args.json:
            print(json.dumps({"ok": False, "error": msg, "out": str(out_path)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1

    generate_style_template(out_path, title=eff_title, org=eff_org, date_text=eff_date)
    missing, total = check_template(out_path)
    problems = audit_ooxml(out_path)
    ok = not missing and not problems
    if args.json:
        print(
            json.dumps(
                {"ok": ok, "out": str(out_path), "styles": total, "missing": missing, "audit_problems": problems},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if ok else 1
    if not ok:
        print(f"[FAIL] 生成模板校验未通过: missing={missing}, problems={problems[:5]}", file=sys.stderr)
        return 1
    print(f"[OK] 已生成可视化 Word 样式模板 -> {out_path}（样式数={total}, OOXML 审计通过）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
