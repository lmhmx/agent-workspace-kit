#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LaTeX 多文件树（\\input / \\include）质量检查模块。"""
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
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
check_deliverable_freshness = _doc_common.check_deliverable_freshness
check_terms_in_units = _doc_common.check_terms_in_units
cjk_char_len = _doc_common.cjk_char_len
register_shared_args = _doc_common.register_shared_args
resolve_cli_path = _doc_common.resolve_cli_path

NAME = "tex"
DESCRIPTION = "检查 LaTeX 多文件树（\\input/\\include）引用、缺图、禁词与格式红线"
CLI_TRIGGERS = ("tex",)


def register_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--tex", type=Path, action="append", default=[], help="待检查的 LaTeX 文件")
    register_shared_args(parser)


TEX_FORMAT_REDLINES: list[tuple[str, str]] = [
    (r"(?:[\u4e00-\u9fff]''|''[\u4e00-\u9fff])", "中文语境错位双单引号 ''"),
    (r"\\begin\{verbatim\}", "残留 verbatim 代码块"),
    (r"(?<![A-Za-z0-9_\\])\d+(?:\.\d+)?[eE][+-]?\d+(?![A-Za-z0-9_])", "代码式科学计数法"),
    (r"×", "Unicode 乘号 ×（请用 \\times）"),
    (r"^\s*\\(?:section|subsection|subsubsection)\*?(?:\[[^\]]*\])?\{[^}]*[（(][^}]*\}", "小节标题含括号"),
    (r"\\caption\*?(?:\[[^\]]*\])?\{[^}]*（[^}]*\}", "图表题注含中文括号"),
    (r"[\u4e00-\u9fff]\s*---\s*[\u4e00-\u9fff]", "中文正文破折号 ---"),
    (r"\\!", "LaTeX 负空格 \\!（转 Word OMML 可能产生 U+200B 乱码框）"),
]

_HEADING_CMD_RE = re.compile(r"^\s*\\(chapter|section|subsection|subsubsection|paragraph)(\*)?")
_CAPTION_CMD_RE = re.compile(r"\\caption(\*)?(?![A-Za-z])")
_SIUNITX_ARITIES: dict[str, int] = {
    "num": 1,
    "SI": 2,
    "qty": 2,
    "ang": 1,
    "numrange": 2,
    "qtyrange": 3,
    "SIrange": 3,
}
_PAREN_STRIP_ARITIES: dict[str, int] = {
    "ref": 1,
    "eqref": 1,
    "text": 1,
    "mathrm": 1,
    "textbf": 1,
    "emph": 1,
}


def _preceding_backslashes(text: str, index: int) -> int:
    cnt = 0
    k = index - 1
    while k >= 0 and text[k] == "\\":
        cnt += 1
        k -= 1
    return cnt


def _read_balanced_group(
    text: str, start: int, open_ch: str = "{", close_ch: str = "}"
) -> tuple[str, int] | None:
    """从 text[start] == open_ch 起读取配对分组（支持嵌套与转义），返回 (内容, 闭括号后索引)。"""
    if start >= len(text) or text[start] != open_ch:
        return None
    depth = 0
    brace_depth = 0
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if open_ch != "{" and ch == "{":
            brace_depth += 1
        elif open_ch != "{" and ch == "}" and brace_depth > 0:
            brace_depth -= 1
        elif brace_depth == 0:
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start + 1 : i], i + 1
        i += 1
    return None


def _strip_tex_commands(text: str, cmd_arities: dict[str, int]) -> str:
    """移除指定 LaTeX 命令及其可选 [...] 与 N 个嵌套花括号 {...} 参数。"""
    if not text or "\\" not in text:
        return text
    cmd_re = re.compile(
        r"\\(" + "|".join(re.escape(k) for k in sorted(cmd_arities, key=len, reverse=True)) + r")(?![A-Za-z])"
    )
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = cmd_re.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        if _preceding_backslashes(text, m.start()) % 2 == 1:
            out.append(text[pos : m.end()])
            pos = m.end()
            continue
        out.append(text[pos : m.start()])
        cur = m.end()
        arity = cmd_arities[m.group(1)]
        while cur < n and text[cur].isspace():
            cur += 1
        if cur < n and text[cur] == "[":
            opt = _read_balanced_group(text, cur, "[", "]")
            if opt is None:
                out.append(text[m.start() : m.end()])
                pos = m.end()
                continue
            cur = opt[1]
        ok = True
        for _ in range(arity):
            while cur < n and text[cur].isspace():
                cur += 1
            grp = _read_balanced_group(text, cur, "{", "}")
            if grp is None:
                ok = False
                break
            cur = grp[1]
        if ok:
            pos = cur
        else:
            out.append(text[m.start() : m.end()])
            pos = m.end()
    return "".join(out)


def _strip_inline_dollar(text: str) -> str:
    """移除未被反斜杠转义的 $...$ 与 $$...$$ 单行数学片段。"""
    if "$" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            out.append(text[i : i + 2])
            i += 2
            continue
        if text[i] == "$":
            delim_len = 2 if i + 1 < n and text[i + 1] == "$" else 1
            j = i + delim_len
            found_end = -1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if delim_len == 2:
                    if text[j : j + 2] == "$$":
                        found_end = j + 2
                        break
                elif text[j] == "$":
                    found_end = j + 1
                    break
                j += 1
            if found_end != -1:
                i = found_end
                continue
            out.append(text[i : i + delim_len])
            i += delim_len
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _parse_heading_line(line: str) -> tuple[str, str] | None:
    """解析行首章节命令，支持可选 *、[...] 短标题及嵌套花括号，返回 (层级名, 标题正文)。"""
    m = _HEADING_CMD_RE.match(line)
    if not m:
        return None
    cur = m.end()
    n = len(line)
    if not m.group(2) and cur < n and line[cur].isalpha():
        return None
    while cur < n and line[cur].isspace():
        cur += 1
    if cur < n and line[cur] == "[":
        opt = _read_balanced_group(line, cur, "[", "]")
        if opt is None:
            return None
        cur = opt[1]
        while cur < n and line[cur].isspace():
            cur += 1
    if cur >= n or line[cur] != "{":
        return None
    grp = _read_balanced_group(line, cur, "{", "}")
    if grp is None:
        return m.group(1), line[cur + 1 :]
    return m.group(1), grp[0]


def _extract_caption_texts(line: str) -> list[str]:
    """提取行内所有 \\caption[*][...]{...} 的主标题内容（支持嵌套花括号与可选短标题）。"""
    if r"\caption" not in line:
        return []
    results: list[str] = []
    pos = 0
    n = len(line)
    while pos < n:
        m = _CAPTION_CMD_RE.search(line, pos)
        if not m:
            break
        if _preceding_backslashes(line, m.start()) % 2 == 1:
            pos = m.end()
            continue
        cur = m.end()
        while cur < n and line[cur].isspace():
            cur += 1
        if cur < n and line[cur] == "[":
            opt = _read_balanced_group(line, cur, "[", "]")
            if opt is None:
                pos = m.end()
                continue
            cur = opt[1]
            while cur < n and line[cur].isspace():
                cur += 1
        if cur < n and line[cur] == "{":
            grp = _read_balanced_group(line, cur, "{", "}")
            if grp is not None:
                results.append(grp[0])
                pos = grp[1]
            else:
                results.append(line[cur + 1 :])
                break
        else:
            pos = m.end()
    return results


def _has_heading_paren(line: str) -> bool:
    parsed = _parse_heading_line(line)
    if parsed is None:
        return False
    lvl, title = parsed
    if lvl not in ("section", "subsection", "subsubsection"):
        return False
    clean_title = _strip_tex_for_paren_check(title)
    return "（" in clean_title or "(" in clean_title


def _has_caption_cn_paren(line: str) -> bool:
    return any("（" in cap for cap in _extract_caption_texts(line))


def _strip_siunitx(line: str) -> str:
    return _strip_tex_commands(line, _SIUNITX_ARITIES)


def _strip_tex_comment(line: str) -> str:
    return re.sub(r"(?<!\\)((?:\\\\)*)%.*$", r"\1", line)


def _collect_graphics_paths(tex_files: list[Path], entry_parent: Path, root: Path) -> list[Path]:
    dirs: list[Path] = []
    seen: set[Path] = set()
    for fp in tex_files:
        if not fp.is_file():
            continue
        clean_text = "\n".join(
            _strip_tex_comment(raw_line)
            for raw_line in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        )
        for block in re.findall(
            r"\\graphicspath\s*\{\s*((?:\{[^{}]*\}\s*)+)\}",
            clean_text,
            flags=re.DOTALL,
        ):
            for sub in re.findall(r"\{([^{}]+)\}", block):
                sub = sub.strip()
                if not sub:
                    continue
                for base in (fp.parent, entry_parent, root):
                    cand = (base / sub).resolve()
                    if cand.is_dir() and cand not in seen:
                        seen.add(cand)
                        dirs.append(cand)
    return dirs


def _strip_tex_for_paren_check(line: str) -> str:
    s = re.sub(r"(?<!\\)((?:\\\\)*)\\\(.*?\\\)", r"\1", line)
    s = _strip_inline_dollar(s)
    s = _strip_tex_commands(s, _PAREN_STRIP_ARITIES)
    return s


def _collect_tex_tree(
    tex_path: Path,
    root: Path,
    seen: set[Path] | None = None,
    entry_parent: Path | None = None,
) -> tuple[list[Path], list[str]]:
    if seen is None:
        seen = set()
    if entry_parent is None:
        entry_parent = tex_path.parent
    resolved = tex_path.resolve()
    if resolved in seen or not tex_path.is_file():
        return [], []
    seen.add(resolved)
    files: list[Path] = [tex_path]
    missing: list[str] = []

    base_candidates = list(dict.fromkeys([tex_path.parent, entry_parent, root]))
    for raw_line in tex_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = _strip_tex_comment(raw_line)
        if not line.strip():
            continue
        for inc_raw in re.findall(r"\\(?:input|include)\{([^}]+)\}", line):
            inc_ref = inc_raw.strip()
            if not inc_ref:
                continue
            found: Path | None = None
            for base_dir in base_candidates:
                cand = base_dir / inc_ref
                if cand.is_file():
                    found = cand
                    break
                if cand.suffix.lower() != ".tex":
                    cand_tex = base_dir / f"{inc_ref}.tex"
                    if cand_tex.is_file():
                        found = cand_tex
                        break
            if found is None:
                missing.append(inc_ref)
            else:
                sub_files, sub_missing = _collect_tex_tree(found, root, seen, entry_parent=entry_parent)
                files.extend(sub_files)
                missing.extend(sub_missing)
    return files, missing


def _collect_tex_labels(tex_files: list[Path]) -> set[str]:
    labels: set[str] = set()
    for fp in tex_files:
        if not fp.is_file():
            continue
        for raw_line in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = _strip_tex_comment(raw_line)
            if not line.strip():
                continue
            labels.update(re.findall(r"\\label\{([^}]+)\}", line))
    return labels


def _scan_single_tex(
    fp: Path,
    entry_parent: Path,
    root: Path,
    graphics_paths: list[Path] | None = None,
    forbid_dollar: bool = False,
    has_chapter: bool = True,
) -> tuple[list[str], list[str], int, int]:
    issues: list[str] = []
    warnings: list[str] = []
    txt = fp.read_text(encoding="utf-8-sig", errors="replace")
    raw_lines = txt.splitlines()
    lines = [_strip_tex_comment(l) for l in raw_lines]

    parent_lvl = "subsection" if has_chapter else "subsubsection"
    child_lvl = "subsubsection" if has_chapter else "paragraph"
    reset_lvls = ("chapter", "section", "subsection") if has_chapter else ("section", "subsection", "subsubsection")
    singletons: list[str] = []
    cur_sub: str | None = None
    cnt = 0
    for ln, line in enumerate(lines, 1):
        parsed = _parse_heading_line(line)
        if parsed is None:
            continue
        lvl, title = parsed
        if lvl in reset_lvls:
            if cur_sub is not None and cnt == 1:
                singletons.append(cur_sub)
            cur_sub = f"L{ln}:{title[:24]}" if lvl == parent_lvl else None
            cnt = 0
        elif lvl == child_lvl and cur_sub is not None:
            cnt += 1
    if cur_sub is not None and cnt == 1:
        singletons.append(cur_sub)
    if singletons:
        issues.append(f"[TEX:{fp.name}] 独生子四级标题 {len(singletons)} 处: {singletons}")

    in_lt = False
    has_efh = False
    lt_start = 0
    missing_efh: list[int] = []
    for ln, line in enumerate(lines, 1):
        if r"\begin{longtable}" in line:
            in_lt, has_efh, lt_start = True, False, ln
        elif in_lt:
            if r"\endfirsthead" in line:
                has_efh = True
            if r"\end{longtable}" in line:
                if not has_efh:
                    missing_efh.append(lt_start)
                in_lt = False
    if missing_efh:
        issues.append(f"[TEX:{fp.name}] longtable 缺少 \\endfirsthead: L{missing_efh}")

    for pat_str, name in TEX_FORMAT_REDLINES:
        if name == "小节标题含括号":
            hits = [i for i, l in enumerate(lines, 1) if l.strip() and _has_heading_paren(l)]
        elif name == "图表题注含中文括号":
            hits = [i for i, l in enumerate(lines, 1) if l.strip() and _has_caption_cn_paren(l)]
        elif name == "代码式科学计数法":
            hits = [i for i, l in enumerate(lines, 1) if l.strip() and re.search(pat_str, _strip_siunitx(l))]
        else:
            hits = [i for i, l in enumerate(lines, 1) if l.strip() and re.search(pat_str, l)]
        if hits:
            issues.append(f"[TEX:{fp.name}] 格式红线 [{name}] 出现于 L{hits[:5]}")

    dollar_hits = [i for i, l in enumerate(lines, 1) if l.strip() and re.search(r"(?<!\\)(?:\\\\)*\$", l)]
    if dollar_hits:
        msg = f"[TEX:{fp.name}] 存在裸美元符 $（建议统一用 \\(...\\)）出现于 L{dollar_hits[:5]}"
        if forbid_dollar:
            issues.append(msg)
        else:
            warnings.append(msg)

    long_parens = [
        i for i, l in enumerate(lines, 1)
        if l.strip() and LONG_CN_PAREN_RE.search(_strip_tex_for_paren_check(l))
    ]
    if long_parens:
        warnings.append(f"[TEX:{fp.name}] 超长中文括号（≥25字）共 {len(long_parens)} 行（L{long_parens[:5]}）")

    prose_blocks: list[tuple[int, str]] = []
    cur_start: int | None = None
    cur_parts: list[str] = []
    for ln, l in enumerate(lines, 1):
        s = l.strip()
        if not s or s.startswith("\\") or "&" in s or "\\\\" in s:
            if cur_start is not None:
                prose_blocks.append((cur_start, "".join(cur_parts)))
                cur_start, cur_parts = None, []
            continue
        if cur_start is None:
            cur_start = ln
        cur_parts.append(s)
    if cur_start is not None:
        prose_blocks.append((cur_start, "".join(cur_parts)))

    paren_chains = [
        ln for ln, blk in prose_blocks
        if not blk.startswith(("其中", "式中")) and _strip_tex_for_paren_check(blk).count("（") >= 4
    ]
    if paren_chains:
        warnings.append(f"[TEX:{fp.name}] 中文括号串烧（单段≥4对）共 {len(paren_chains)} 段（L{paren_chains[:5]}）")

    long_paras = [
        ln for ln, blk in prose_blocks
        if cjk_char_len(_strip_tex_for_paren_check(blk)) > 350
    ]
    if long_paras:
        warnings.append(f"[TEX:{fp.name}] 超长自然段（>350字）共 {len(long_paras)} 段（L{long_paras[:5]}）")

    isolated = [
        i for i, l in enumerate(lines, 1)
        if l.strip() and ISOLATED_YANJIU_RE.search(l)
    ]
    if isolated:
        warnings.append(f"[TEX:{fp.name}] 疑似孤立“研究”主语残痕共 {len(isolated)} 行（L{isolated[:5]}）")

    missing_imgs: list[str] = []
    seen_imgs: set[str] = set()
    img_exts = (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")
    for line in lines:
        if not line.strip():
            continue
        for img_raw in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", line):
            img_ref = img_raw.strip()
            if not img_ref or img_ref in seen_imgs:
                continue
            seen_imgs.add(img_ref)
            found = False
            for base_dir in [fp.parent, entry_parent, root, *(graphics_paths or [])]:
                cand = base_dir / img_ref
                if cand.is_file():
                    found = True
                    break
                if cand.suffix.lower() not in img_exts and any(
                    (base_dir / f"{img_ref}{ext}").is_file() for ext in img_exts
                ):
                    found = True
                    break
            if not found:
                missing_imgs.append(img_ref)
    if missing_imgs:
        issues.append(f"[TEX:{fp.name}] 缺失插图文件 {len(missing_imgs)} 处: {missing_imgs[:5]}")

    clean_txt = "\n".join(lines)
    tables = len(re.findall(r"\\begin\{(?:table|longtable)\}", clean_txt))
    figs = len(re.findall(r"\\begin\{figure\}", clean_txt))
    return issues, warnings, figs, tables


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    tex_files = [resolve_cli_path(ctx.root, p) for p in getattr(ctx.args, "tex", [])]
    if not tex_files:
        tex_files = ctx.targets(NAME)
    if not tex_files:
        reason = "未指定 --tex 且未配置 .awkit/config.json targets.tex"
        ctx.mark_skipped(NAME, reason)
        print(f"[SKIP] {NAME}: {reason}")
        return issues, warnings

    trees: dict[Path, list[Path]] = {}
    shared_labels: set[str] = set()

    for tp in tex_files:
        if not tp.is_file():
            issues.append(f"TeX 文件不存在: {tp}")
            continue
        tree_files, missing_includes = _collect_tex_tree(tp, ctx.root)
        if missing_includes:
            issues.append(f"[TEX:{tp.name}] 缺失引用的子 TeX 文件 {len(missing_includes)} 处: {missing_includes[:5]}")
        trees[tp] = tree_files
        shared_labels.update(_collect_tex_labels(tree_files))

    seen_checked: set[Path] = set()
    forbid_dollar = bool(ctx.options(NAME).get("tex_forbid_dollar", False))
    for tp, tree_files in trees.items():
        refs: set[str] = set()
        tree_units: list[tuple[str, str]] = []
        total_figs = 0
        total_tables = 0
        graphics_paths = _collect_graphics_paths(tree_files, tp.parent, ctx.root)
        has_chapter = False
        for fp in tree_files:
            for raw_l in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                clean_l = _strip_tex_comment(raw_l)
                parsed_h = _parse_heading_line(clean_l)
                if (parsed_h is not None and parsed_h[0] == "chapter") or re.search(
                    r"\\documentclass(?:\[[^\]]*\])?\{[^}]*(?:rep|book)\}", clean_l
                ):
                    has_chapter = True
                    break
            if has_chapter:
                break
        for fp in tree_files:
            for ln, raw_line in enumerate(fp.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
                line = _strip_tex_comment(raw_line)
                if line.strip():
                    refs.update(re.findall(r"\\(?:eq)?ref\{([^}]+)\}", line))
                    tree_units.append((f"{fp.name}:L{ln}", line))
            r_fp = fp.resolve()
            if r_fp not in seen_checked:
                seen_checked.add(r_fp)
                f_iss, f_warn, figs, tbls = _scan_single_tex(
                    fp,
                    tp.parent,
                    ctx.root,
                    graphics_paths=graphics_paths,
                    forbid_dollar=forbid_dollar,
                    has_chapter=has_chapter,
                )
                issues.extend(f_iss)
                warnings.extend(f_warn)
                total_figs += figs
                total_tables += tbls

        t_iss, t_warn = check_terms_in_units(f"[TEX:{tp.name}]", tree_units, ctx, check_name=NAME)
        issues.extend(t_iss)
        warnings.extend(t_warn)
        warnings.extend(check_deliverable_freshness(tp, ctx, prefix=f"[TEX:{tp.name}]", check_name=NAME))

        broken = sorted(refs - shared_labels)
        if broken:
            issues.append(f"[TEX:{tp.name}] 断链引用 {len(broken)} 处: {broken[:5]}")

        print(
            f"[TEX] {tp.name}: 文件数={len(tree_files)}, 图={total_figs}, 表={total_tables}, "
            f"标签={len(_collect_tex_labels(tree_files))}, 引用={len(refs)}"
        )
    return issues, warnings
