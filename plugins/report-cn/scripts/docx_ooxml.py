#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Word (.docx) OOXML 公共原语、样式模板体检与合规审计模块（纯 Python 标准库）。

职责边界（低耦合基础层）：
  - 维护 OOXML 命名空间、Pandoc 样式清单与子元素顺序表 `OOXML_ORDER`；
  - 提供节点构造/排序/插入原语，以及 `check_template`、`strip_math_zwsp`、`audit_ooxml`；
  - 供 `docx_polish.py`、`tex_to_docx.py`、`checks/check_docx.py` 复用，也可独立执行。

独立用法：
    awkit run report-cn docx_ooxml -- audit docs/final.docx
    awkit run report-cn docx_ooxml -- check-template docs/templates/style.docx
"""
from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def register_ooxml_namespaces() -> None:
    """注册常见 OOXML 命名空间前缀，避免序列化时出现 ns0/ns1。"""
    for prefix, uri in (
        ("w", W_NS),
        ("r", R_NS),
        ("m", M_NS),
        ("wp", WP_NS),
        ("a", A_NS),
        ("pic", PIC_NS),
        ("mc", MC_NS),
        ("w14", W14_NS),
        ("w15", W15_NS),
    ):
        ET.register_namespace(prefix, uri)


register_ooxml_namespaces()

REQUIRED_STYLES = [
    "Normal",
    "heading 1",
    "heading 2",
    "heading 3",
    "Image Caption",
    "Table Caption",
    "Bibliography",
    "Compact",
    "Table",
    "MTDisplayEquation",
]

OOXML_ORDER: dict[str, list[str]] = {
    "sectPr": [
        "headerReference", "footerReference", "footnotePr", "endnotePr", "type",
        "pgSz", "pgMar", "paperSrc", "pgBorders", "lnNumType", "pgNumType",
        "cols", "formProt", "vAlign", "noEndnote", "titlePg", "textDirection",
        "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange",
    ],
    "pPr": [
        "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr",
        "widowControl", "numPr", "suppressLineNumbers", "pBdr", "shd",
        "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct",
        "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
        "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents",
        "suppressOverlap", "jc", "textDirection", "textAlignment",
        "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
        "sectPr", "pPrChange",
    ],
    "rPr": [
        "ins", "del", "moveFrom", "moveTo",
        "rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps",
        "strike", "dstrike", "outline", "shadow", "emboss", "imprint",
        "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing",
        "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect",
        "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang",
        "eastAsianLayout", "specVanish", "oMath",
    ],
    "tblPr": [
        "tblStyle", "tblpPr", "tblOverlap", "bidiVisual",
        "tblStyleRowBandSize", "tblStyleColBandSize", "tblW", "jc",
        "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout",
        "tblCellMar", "tblLook", "tblCaption", "tblDescription", "tblPrChange",
    ],
    "tcPr": [
        "cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders",
        "shd", "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign",
        "hideMark", "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange",
    ],
    "trPr": [
        "cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
        "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden",
        "ins", "del", "trPrChange",
    ],
}


def qw(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def qr(tag: str) -> str:
    return f"{{{R_NS}}}{tag}"


def qm(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


def localname(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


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


def ordered_insert(parent: ET.Element, child: ET.Element, order: list[str]) -> None:
    w_prefix = f"{{{W_NS}}}"
    ptag = localname(parent.tag)
    tag = localname(child.tag)
    pos = child_rank(ptag, tag, order)
    if pos is None:
        pos = len(order)
    for idx, existing in enumerate(list(parent)):
        if not existing.tag.startswith(w_prefix):
            continue
        etag = existing.tag[len(w_prefix):]
        erank = child_rank(ptag, etag, order)
        if erank is not None and erank > pos:
            parent.insert(idx, child)
            return
    parent.append(child)


def normalize_children(parent: ET.Element, order: list[str]) -> bool:
    w_prefix = f"{{{W_NS}}}"
    if not parent.tag.startswith(w_prefix):
        return False
    ptag = parent.tag[len(w_prefix):]
    kids = list(parent)
    def _key(e: ET.Element) -> int:
        if not e.tag.startswith(w_prefix):
            return len(order)
        r = child_rank(ptag, e.tag[len(w_prefix):], order)
        return r if r is not None else len(order)
    ordered = sorted(kids, key=_key)
    if kids == ordered:
        return False
    for k in kids:
        parent.remove(k)
    for k in ordered:
        parent.append(k)
    return True


def insert_before(parent: ET.Element, ref_child: ET.Element, new_child: ET.Element) -> None:
    idx = list(parent).index(ref_child)
    parent.insert(idx, new_child)


def insert_after(parent: ET.Element, ref_child: ET.Element, new_child: ET.Element) -> None:
    idx = list(parent).index(ref_child) + 1
    parent.insert(idx, new_child)


def check_template(template_path: Path) -> tuple[list[str], int]:
    """读取 Word 样式模板，返回缺失的关键样式名称列表与总样式数。"""
    with zipfile.ZipFile(template_path) as z:
        if "word/styles.xml" not in z.namelist():
            raise ValueError(f"不是有效的 Word 模板（缺 word/styles.xml）: {template_path}")
        st = ET.fromstring(z.read("word/styles.xml"))
    names: set[str] = set()
    for s in st.findall(f".//{qw('style')}"):
        nm = s.find(qw("name"))
        if nm is not None and nm.get(qw("val")):
            names.add(nm.get(qw("val"), "").strip())
    lower = {n.lower() for n in names}
    missing = [s for s in REQUIRED_STYLES if s.lower() not in lower]
    return missing, len(names)


def strip_math_zwsp(nodes: ET.Element | list[ET.Element]) -> int:
    """清除 OMML <m:t> 中的零宽空格 U+200B，避免显示豆腐块乱码框。"""
    roots = list(nodes) if isinstance(nodes, (list, tuple)) else [nodes]
    removed = 0
    for root in roots:
        parent_map = {c: p for p in root.iter() for c in p}
        empty_runs: list[ET.Element] = []
        for mt in root.iter(qm("t")):
            if mt.text and "\u200b" in mt.text:
                removed += mt.text.count("\u200b")
                mt.text = mt.text.replace("\u200b", "")
                mr = parent_map.get(mt)
                if mr is not None and mr.tag == qm("r"):
                    if not any((t.text or "") for t in mr.iter(qm("t"))):
                        empty_runs.append(mr)
        for mr in empty_runs:
            par = parent_map.get(mr)
            if par is None:
                continue
            if par.tag == qm("sup"):
                gpar = parent_map.get(par)
                if gpar is not None and gpar.tag == qm("nary"):
                    par.remove(mr)
                    npr = gpar.find(qm("naryPr"))
                    if npr is not None and npr.find(qm("supHide")) is None:
                        sh = ET.Element(qm("supHide"))
                        sh.set(qm("val"), "1")
                        ctrl = npr.find(qm("ctrlPr"))
                        if ctrl is not None:
                            insert_before(npr, ctrl, sh)
                        else:
                            npr.append(sh)
            elif par.tag in (qm("oMath"), qm("e")) and len(par) > 1:
                par.remove(mr)
    return removed


def audit_ooxml(docx_path: Path) -> list[str]:
    """检查 .docx 内全部 XML 的子元素顺序与 tblW pct 属性合法性。"""
    problems: list[str] = []
    with zipfile.ZipFile(docx_path) as z:
        for part in z.namelist():
            if not part.endswith(".xml"):
                continue
            try:
                root = ET.fromstring(z.read(part))
            except ET.ParseError as exc:
                problems.append(f"{part}: XML 解析失败: {exc}")
                continue
            w_prefix = f"{{{W_NS}}}"
            for el in root.iter():
                if not el.tag.startswith(w_prefix):
                    continue
                tag = el.tag[len(w_prefix):]
                if tag in OOXML_ORDER:
                    order = OOXML_ORDER[tag]
                    idxs = [
                        r
                        for c in el
                        if c.tag.startswith(w_prefix)
                        and (r := child_rank(tag, c.tag[len(w_prefix):], order)) is not None
                    ]
                    if idxs != sorted(idxs):
                        problems.append(f"{part}: <{tag}> 子元素顺序违规")
                if tag == "r":
                    r_kids = list(el)
                    for idx_c, c in enumerate(r_kids):
                        if c.tag == qw("rPr") and idx_c != 0:
                            problems.append(f"{part}: <r> 子元素顺序违规 (rPr 须置于首位)")
                            break
                if tag == "tblW":
                    typ = el.get(qw("type"))
                    wv = el.get(qw("w"))
                    if typ == "pct" and (wv is None or "." in wv or not wv.isdigit()):
                        problems.append(f"{part}: tblW 非法 pct 值 w={wv}")
    return problems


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
    ap = argparse.ArgumentParser(description="Word (.docx) OOXML 样式模板体检与合规审计")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit", help="审计 .docx 的 OOXML 子元素顺序与 tblW 合法性")
    p_audit.add_argument("docx", type=Path, help="待审计 .docx 路径")
    p_audit.add_argument("--json", action="store_true", help="以 JSON 格式输出审计结果")

    p_tpl = sub.add_parser("check-template", help="检查 Word 样式模板是否齐全")
    p_tpl.add_argument("template", type=Path, help="模板 .docx 路径")
    p_tpl.add_argument("--json", action="store_true", help="以 JSON 格式输出体检结果")

    args = ap.parse_args(argv)
    if args.cmd == "audit":
        if not args.docx.exists():
            if args.json:
                print(json.dumps({"ok": False, "error": f"文件不存在: {args.docx}"}, ensure_ascii=False, indent=2))
            else:
                print(f"[docx_ooxml] 文件不存在: {args.docx}", file=sys.stderr)
            return 2
        problems = audit_ooxml(args.docx)
        if args.json:
            print(json.dumps({"ok": not problems, "docx": str(args.docx), "problems": problems}, ensure_ascii=False, indent=2))
            return 1 if problems else 0
        if problems:
            print(f"[docx_ooxml] 发现 {len(problems)} 项 OOXML 合规问题:", file=sys.stderr)
            for item in problems[:30]:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print(f"[docx_ooxml] OOXML 审计通过: {args.docx}")
        return 0

    if not args.template.exists():
        if args.json:
            print(json.dumps({"ok": False, "error": f"模板不存在: {args.template}"}, ensure_ascii=False, indent=2))
        else:
            print(f"[docx_ooxml] 模板不存在: {args.template}", file=sys.stderr)
        return 2
    missing, total = check_template(args.template)
    if args.json:
        print(json.dumps({"ok": not missing, "template": str(args.template), "styles": total, "missing": missing}, ensure_ascii=False, indent=2))
        return 1 if missing else 0
    print(f"[docx_ooxml] 模板样式数: {total}")
    if missing:
        print(f"[docx_ooxml] 缺失关键样式: {', '.join(missing)}", file=sys.stderr)
        return 1
    print("[docx_ooxml] 模板校验通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
