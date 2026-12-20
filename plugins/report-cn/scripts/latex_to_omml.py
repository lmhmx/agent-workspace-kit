#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用 LaTeX 公式 -> PowerPoint 原生 OMML (<a:p>...<m:oMathPara>) 转换器（零第三方依赖）。

用法示例（在 box 容器内执行）：
    docker compose -f .docker/compose.yml exec box awkit run report-cn latex_to_omml -- --latex "E = mc^2"
    docker compose -f .docker/compose.yml exec box awkit run report-cn latex_to_omml -- --input docs/equations.json --output .awkit/tmp/omml_cache.json --sizes 11,12
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

ET.register_namespace("m", M_NS)
ET.register_namespace("a", A_NS)
ET.register_namespace("w", W_NS)


_UNESCAPED_PCT_RE = re.compile(r"(?<!\\)((?:\\\\)*)%.*$")
_HEX_COLOR_RE = re.compile(r"^[0-9A-Fa-f]{6}$")


def _sanitize_latex_math(tex: str) -> str:
    """清理 LaTeX 公式中的行尾未转义 % 注释与空行，避免破坏 Pandoc $$ 块解析。"""
    cleaned_lines: list[str] = []
    for raw_line in tex.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        no_comment = _UNESCAPED_PCT_RE.sub(r"\1", raw_line).strip()
        if no_comment:
            cleaned_lines.append(no_comment)
    return "\n".join(cleaned_lines)


def _normalize_hex_color(color: str) -> str:
    """规范化并校验 6 位 RGB Hex 颜色值（支持带前导 #）。"""
    norm = color.strip().removeprefix("#").upper()
    if not _HEX_COLOR_RE.match(norm):
        raise ValueError(f"无效的 RGB Hex 颜色值（需要 6 位十六进制，如 1A1A1A 或 #1A1A1A）: {color!r}")
    return norm


def build_omml_via_pandoc(eq_dict: dict[str, str], pandoc_exe: str | None = None) -> dict[str, ET.Element]:
    pandoc = pandoc_exe or shutil.which("pandoc")
    if not pandoc:
        raise RuntimeError("未找到 pandoc 可执行文件（请在容器内运行或通过 --pandoc 指定）")

    with tempfile.TemporaryDirectory(prefix="latex_omml_") as td:
        td_path = Path(td)
        md_path = td_path / "eqs.md"
        docx_path = td_path / "eqs.docx"
        keys = list(eq_dict.keys())
        lines: list[str] = []
        for idx, k in enumerate(keys):
            clean_tex = _sanitize_latex_math(eq_dict[k])
            if not clean_tex:
                raise ValueError(f"公式 {k!r} 清理注释与空行后为空")
            lines.append(f"KEYIDX:{idx}")
            lines.append("")
            lines.append("$$")
            lines.append(clean_tex)
            lines.append("$$")
            lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")

        res = subprocess.run(
            [pandoc, str(md_path), "-f", "markdown-smart", "-t", "docx", "-o", str(docx_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"pandoc 转换失败（exit {res.returncode}）: {res.stderr}")

        with zipfile.ZipFile(docx_path, "r") as zf:
            doc_xml = zf.read("word/document.xml").decode("utf-8")

    root = ET.fromstring(doc_xml)
    body = root.find(f"{{{W_NS}}}body")
    if body is None:
        raise RuntimeError("pandoc 输出缺少 w:body")

    omaths_by_key: dict[str, ET.Element] = {}
    cur_key: str | None = None
    for child in body:
        texts = [t.text for t in child.iter(f"{{{W_NS}}}t") if t.text]
        joined = "".join(texts).strip()
        if joined.startswith("KEYIDX:"):
            idx_str = joined.split("KEYIDX:", 1)[1].strip()
            if idx_str.isdigit() and 0 <= int(idx_str) < len(keys):
                cur_key = keys[int(idx_str)]
            continue
        omp = child.find(f".//{{{M_NS}}}oMathPara")
        oms = omp.findall(f"{{{M_NS}}}oMath") if omp is not None else child.findall(f".//{{{M_NS}}}oMath")
        if oms and cur_key is not None:
            if cur_key not in omaths_by_key:
                if len(oms) == 1:
                    omaths_by_key[cur_key] = oms[0]
                else:
                    wrapper = ET.Element(f"{{{M_NS}}}oMathPara")
                    for om_el in oms:
                        wrapper.append(om_el)
                    omaths_by_key[cur_key] = wrapper
            else:
                prev = omaths_by_key[cur_key]
                if prev.tag != f"{{{M_NS}}}oMathPara":
                    wrapper = ET.Element(f"{{{M_NS}}}oMathPara")
                    wrapper.append(prev)
                    omaths_by_key[cur_key] = wrapper
                    prev = wrapper
                for om_el in oms:
                    prev.append(om_el)

    if len(omaths_by_key) != len(keys):
        raise RuntimeError(f"公式解析数量不匹配: {len(omaths_by_key)}/{len(keys)}")
    return omaths_by_key


def strip_w_and_inject_arpr(
    omath_elem: ET.Element,
    sz_pt: int,
    color: str = "1A1A1A",
    cjk_font: str = "微软雅黑",
) -> str:
    norm_color = _normalize_hex_color(color)
    if omath_elem.tag == f"{{{M_NS}}}oMathPara":
        om_list = [copy.deepcopy(ch) for ch in omath_elem.findall(f"{{{M_NS}}}oMath")]
        if not om_list:
            raise ValueError("oMathPara 中未包含任何 <m:oMath> 子节点")
    else:
        om_list = [copy.deepcopy(omath_elem)]

    sz_val = str(int(sz_pt) * 100)
    raw_parts: list[str] = []
    for om in om_list:
        for parent in list(om.iter()):
            for ch in list(parent):
                if ch.tag.startswith(f"{{{W_NS}}}"):
                    parent.remove(ch)

        parent_map = {c: p for p in om.iter() for c in p}
        empty_runs: list[ET.Element] = []
        for mt in om.iter(f"{{{M_NS}}}t"):
            if mt.text and "\u200b" in mt.text:
                mt.text = mt.text.replace("\u200b", "")
                mr = parent_map.get(mt)
                if mr is not None and mr.tag == f"{{{M_NS}}}r" and mr not in empty_runs:
                    if not any((t.text or "") for t in mr.iter(f"{{{M_NS}}}t")):
                        empty_runs.append(mr)
        for mr in empty_runs:
            par = parent_map.get(mr)
            if par is None:
                continue
            if par.tag == f"{{{M_NS}}}sup":
                gpar = parent_map.get(par)
                if gpar is not None and gpar.tag == f"{{{M_NS}}}nary":
                    par.remove(mr)
                    npr = gpar.find(f"{{{M_NS}}}naryPr")
                    if npr is not None and npr.find(f"{{{M_NS}}}supHide") is None:
                        sh = ET.Element(f"{{{M_NS}}}supHide")
                        sh.set(f"{{{M_NS}}}val", "1")
                        ctrl = npr.find(f"{{{M_NS}}}ctrlPr")
                        if ctrl is not None:
                            npr.insert(list(npr).index(ctrl), sh)
                        else:
                            npr.append(sh)
            elif par.tag in (f"{{{M_NS}}}oMath", f"{{{M_NS}}}e") and len(par) > 1:
                par.remove(mr)

        for mr in om.iter(f"{{{M_NS}}}r"):
            arpr = ET.Element(f"{{{A_NS}}}rPr", {"lang": "en-US", "sz": sz_val, "dirty": "0"})
            sf = ET.SubElement(arpr, f"{{{A_NS}}}solidFill")
            ET.SubElement(sf, f"{{{A_NS}}}srgbClr", {"val": norm_color})
            ET.SubElement(arpr, f"{{{A_NS}}}latin", {"typeface": "Cambria Math"})
            ET.SubElement(arpr, f"{{{A_NS}}}ea", {"typeface": cjk_font})
            ET.SubElement(arpr, f"{{{A_NS}}}cs", {"typeface": "Cambria Math"})
            mrpr = mr.find(f"{{{M_NS}}}rPr")
            if mrpr is not None:
                idx = list(mr).index(mrpr) + 1
                mr.insert(idx, arpr)
            else:
                mr.insert(0, arpr)

        part = ET.tostring(om, encoding="unicode")
        part = re.sub(r'\s+xmlns:[A-Za-z0-9_.-]+="[^"]+"', "", part)
        raw_parts.append(part)

    raw_om = "".join(raw_parts)
    if re.search(r"<w:|</w:|\sw:[A-Za-z0-9_.-]+=", raw_om):
        raise RuntimeError(f"OMML 中残留非法 w: 前缀: {raw_om[:200]}")

    ap_xml = (
        '<a:p><a:pPr algn="ctr"><a:lnSpc><a:spcPct val="108000"/></a:lnSpc>'
        '<a:spcBef><a:spcPts val="0"/></a:spcBef><a:spcAft><a:spcPts val="0"/></a:spcAft>'
        '<a:buNone/></a:pPr>'
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        '<mc:Choice Requires="a14" xmlns:a14="http://schemas.microsoft.com/office/drawing/2010/main">'
        '<a14:m><m:oMathPara xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        '<m:oMathParaPr><m:jc m:val="center"/></m:oMathParaPr>'
        f"{raw_om}"
        "</m:oMathPara></a14:m></mc:Choice></mc:AlternateContent></a:p>"
    )
    test_wrap = (
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f"{ap_xml}</p:sld>"
    )
    ET.fromstring(test_wrap)
    return ap_xml


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, help="输入公式映射 JSON 文件（{key: latex}）")
    ap.add_argument("--latex", help="单条 LaTeX 公式字符串（与 --input 二选一）")
    ap.add_argument("-o", "--out", "--output", dest="output", type=Path, help="输出 OMML 缓存 JSON 路径（--input 时必填）")
    ap.add_argument("--sizes", default="11,12", help="输出字号列表（逗号分隔整数 pt，默认 11,12）")
    ap.add_argument("--color", default="1A1A1A", help="公式 RGB Hex 颜色（默认 1A1A1A）")
    ap.add_argument("--cjk-font", default="微软雅黑", help="公式东亚字体名称（默认 微软雅黑）")
    ap.add_argument("--pandoc", help="显式指定 pandoc 可执行文件路径")
    args = ap.parse_args()

    if bool(args.input) == bool(args.latex):
        print("[FAIL] 请二选一提供 --input 或 --latex", file=sys.stderr)
        return 1

    sizes = [int(s.strip()) for s in args.sizes.split(",") if s.strip()]
    if not sizes:
        print("[FAIL] --sizes 不能为空", file=sys.stderr)
        return 1

    try:
        color = _normalize_hex_color(args.color)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if args.input:
        if not args.output:
            print("[FAIL] 使用 --input 时必须指定 --output", file=sys.stderr)
            return 1
        eq_dict = json.loads(args.input.read_text(encoding="utf-8-sig"))
        omaths = build_omml_via_pandoc(eq_dict, pandoc_exe=args.pandoc)
        cache = {
            k: {str(sz): strip_w_and_inject_arpr(om, sz, color=color, cjk_font=args.cjk_font) for sz in sizes}
            for k, om in omaths.items()
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"[OK] 已生成 {len(cache)} 条 OMML 公式 ({sizes}pt) -> {args.output}")
        return 0

    omaths = build_omml_via_pandoc({"expr": args.latex}, pandoc_exe=args.pandoc)
    result = {str(sz): strip_w_and_inject_arpr(omaths["expr"], sz, color=color, cjk_font=args.cjk_font) for sz in sizes}
    out_text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(out_text + "\n", encoding="utf-8", newline="\n")
        print(f"[OK] 已输出 OMML -> {args.output}")
    else:
        print(out_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
