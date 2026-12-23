#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用 LaTeX -> Word (.docx) 转换编排工具（Pandoc + Lua filter + 可选 XeLaTeX）。

职责边界（编排层）：
  - 调用 Pandoc + 内嵌中文编号 Lua filter 将 `.tex` 转为 `.docx`；
  - 可选调用 `latexmk`/`xelatex` 同步编译 PDF；
  - 组合调用 `docx_ooxml.check_template`、`docx_polish.finalize_docx`、`docx_ooxml.audit_ooxml`。

用法示例（在 box 容器内执行）：
    docker compose -f .docker/compose.yml exec box awkit run report-cn tex_to_docx -- --tex docs/main.tex
    docker compose -f .docker/compose.yml exec box awkit run report-cn tex_to_docx -- --tex docs/main.tex --template docs/templates/style.docx --with-pdf
    docker compose -f .docker/compose.yml exec box awkit run report-cn tex_to_docx -- --tex docs/main.tex --no-polish
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
try:
    from docx_ooxml import audit_ooxml, check_template
    from docx_polish import finalize_docx
except ImportError:
    if _SCRIPT_DIR not in sys.path:
        sys.path.append(_SCRIPT_DIR)
    from docx_ooxml import audit_ooxml, check_template  # noqa: E402
    from docx_polish import finalize_docx  # noqa: E402

BJ_TZ = timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))

LUA_FILTER = r"""
local ENABLE_CN_HEADING = __ENABLE_CN_HEADING__
local h1, h2, h3, h4 = 0, 0, 0, 0
local fig, tab, eq = 0, 0, 0
local reference_numbers = {}

local CN = {"零","一","二","三","四","五","六","七","八","九"}
local function cn_num(n)
  if n <= 10 then return n == 10 and "十" or CN[n+1] end
  if n < 20 then return "十" .. CN[n-10+1] end
  local tens, ones = math.floor(n/10), n % 10
  return CN[tens+1] .. "十" .. (ones > 0 and CN[ones+1] or "")
end

local function item_number(n)
  return string.format("%d.%d.%d", h1, h2, n)
end

local function prepend_inlines(inlines, text)
  local res = {pandoc.Str(text)}
  for _, el in ipairs(inlines or {}) do
    table.insert(res, el)
  end
  return res
end

local function prepend_caption(blocks, text)
  if not blocks or #blocks == 0 then
    return {pandoc.Plain({pandoc.Str(text)})}
  end
  local first = blocks[1]
  if first and (first.t == "Plain" or first.t == "Para") then
    first.content = prepend_inlines(first.content, text)
    return blocks
  end
  return prepend_inlines(blocks, text)
end

local walk_block

local function walk_inlines(inlines)
  if not inlines then return inlines end
  for _, el in ipairs(inlines) do
    if el.t == "Math" and el.mathtype == "DisplayMath" and el.text then
      eq = eq + 1
      local eq_num = string.format("(%d.%d.%d)", h1, h2, eq)
      for lbl in el.text:gmatch("\\label%{([^%}]+)%}") do
        lbl = lbl:gsub("^%s+", ""):gsub("%s+$", "")
        if lbl ~= "" then
          reference_numbers[lbl] = eq_num
        end
      end
      if el.text:find("\\label{", 1, true) then
        el.text = el.text:gsub("\\label%{[^%}]*%}", "")
      end
      if el.text:find("\\begin{equation}", 1, true) then
        el.text = el.text:gsub("\\begin{equation}", ""):gsub("\\end{equation}", "")
                         :gsub("^%s+", ""):gsub("%s+$", "")
      end
    elseif el.t == "Str" then
      if el.text:find("图\u{00a0}", 1, true) then el.text = el.text:gsub("图\u{00a0}", "图") end
      if el.text:find("表\u{00a0}", 1, true) then el.text = el.text:gsub("表\u{00a0}", "表") end
    elseif el.t == "Link" or el.t == "Cite" or el.t == "Emph" or el.t == "Strong"
        or el.t == "Span" or el.t == "Quoted" or el.t == "Underline"
        or el.t == "Strikeout" or el.t == "Superscript" or el.t == "Subscript"
        or el.t == "SmallCaps" then
      walk_inlines(el.content)
    elseif el.t == "Image" then
      walk_inlines(el.caption)
    elseif el.t == "Note" then
      if el.content then
        for _, sb in ipairs(el.content) do walk_block(sb) end
      end
    end
  end
  return inlines
end

walk_block = function(b)
  if b.t == "Header" then
    local text = pandoc.utils.stringify(b.content):gsub("^%s+", ""):gsub("%s+$", "")
    local text_l = text:lower()
    local is_unnum = (b.classes and b.classes:includes("unnumbered"))
      or text == "参考文献" or text == "References" or text_l == "references"
      or text == "摘要" or text == "Abstract" or text_l == "abstract"
      or text == "致谢" or text == "目录"
      or text == "前言" or text == "序言"
      or text_l == "preface" or text_l == "foreword"
      or text == "Acknowledgments" or text == "Acknowledgements"
      or text_l == "acknowledgments" or text_l == "acknowledgements"
    if is_unnum then
      walk_inlines(b.content); return b
    end
    local sec_num = nil
    if b.level == 1 then
      h1 = h1 + 1; h2 = 0; h3 = 0; h4 = 0; fig = 0; tab = 0; eq = 0
      sec_num = tostring(h1)
      if ENABLE_CN_HEADING then
        b.content = prepend_inlines(b.content, cn_num(h1) .. "、")
      end
    elseif b.level == 2 then
      h2 = h2 + 1; h3 = 0; h4 = 0; fig = 0; tab = 0; eq = 0
      sec_num = string.format("%d.%d", h1, h2)
      if ENABLE_CN_HEADING then
        b.content = prepend_inlines(b.content, string.format("%d.%d ", h1, h2))
      end
    elseif b.level == 3 then
      h3 = h3 + 1; h4 = 0
      sec_num = string.format("%d.%d.%d", h1, h2, h3)
      if ENABLE_CN_HEADING then
        b.content = prepend_inlines(b.content, string.format("%d.%d.%d ", h1, h2, h3))
      end
    elseif b.level == 4 then
      h4 = h4 + 1
      sec_num = string.format("%d.%d.%d.%d", h1, h2, h3, h4)
      if ENABLE_CN_HEADING then
        b.content = prepend_inlines(b.content, string.format("（%d）", h4))
      end
    end
    if sec_num and b.identifier and b.identifier ~= "" then
      reference_numbers[b.identifier] = sec_num
    end
    walk_inlines(b.content)
  elseif b.t == "Para" then
    local is_fig_para = false
    for _, el in ipairs(b.content) do
      if el.t == "Image" and (el.identifier or ""):match("^fig:") then is_fig_para = true end
    end
    if is_fig_para then
      fig = fig + 1
      for _, el in ipairs(b.content) do
        if el.t == "Image" then
          local number = item_number(fig)
          if el.identifier and el.identifier ~= "" then reference_numbers[el.identifier] = number end
          el.caption = prepend_inlines(el.caption, "图" .. number .. " ")
        end
      end
    end
    walk_inlines(b.content)
  elseif b.t == "Plain" then
    walk_inlines(b.content)
  elseif b.t == "Figure" then
    fig = fig + 1
    local number = item_number(fig)
    if b.identifier and b.identifier ~= "" then reference_numbers[b.identifier] = number end
    if b.caption and b.caption.long then
      b.caption.long = prepend_caption(b.caption.long, "图" .. number .. " ")
      for _, sb in ipairs(b.caption.long) do walk_block(sb) end
    end
    if b.content then for _, sb in ipairs(b.content) do walk_block(sb) end end
  elseif b.t == "Table" then
    tab = tab + 1
    local number = item_number(tab)
    if b.identifier and b.identifier ~= "" then reference_numbers[b.identifier] = number end
    local prefix = "表" .. number .. " "
    if b.caption and b.caption.long then
      b.caption.long = prepend_caption(b.caption.long, prefix)
      for _, sb in ipairs(b.caption.long) do walk_block(sb) end
    elseif b.caption and type(b.caption) == "table" then
      b.caption = walk_inlines(prepend_inlines(b.caption, prefix))
    end
  elseif b.t == "BlockQuote" or b.t == "Div" then
    if b.content then for _, sb in ipairs(b.content) do walk_block(sb) end end
  elseif b.t == "BulletList" or b.t == "OrderedList" then
    if b.content then
      for _, item in ipairs(b.content) do
        for _, sb in ipairs(item) do walk_block(sb) end
      end
    end
  elseif b.t == "DefinitionList" then
    if b.content then
      for _, item in ipairs(b.content) do
        walk_inlines(item[1])
        if item[2] then
          for _, def_blocks in ipairs(item[2]) do
            for _, sb in ipairs(def_blocks) do walk_block(sb) end
          end
        end
      end
    end
  end
  return b
end

function Pandoc(doc)
  local kept = {}
  for _, b in ipairs(doc.blocks) do
    table.insert(kept, walk_block(b))
  end
  doc.blocks = kept
  return doc:walk {
    Link = function(el)
      local ref = el.attributes["reference"] or ""
      local rtype = el.attributes["reference-type"] or ""
      if (rtype == "ref" or rtype == "eqref") and reference_numbers[ref] then
        el.content = {pandoc.Str(reference_numbers[ref])}
      end
      return el
    end
  }
end
"""


_ROOT_MARKERS = (".awkit", ".docker", "docs")


def _is_project_root(cand: Path) -> bool:
    return (cand / "AGENTS.md").is_file() and any((cand / m).is_dir() for m in _ROOT_MARKERS)


def _resolve_project_root(tex_path: Path) -> Path:
    resolved_hint = tex_path.resolve()
    cur = resolved_hint if resolved_hint.is_dir() else resolved_hint.parent
    fallback_agents: Path | None = None
    for cand in (cur, *cur.parents):
        if _is_project_root(cand):
            return cand
        if (cand / "AGENTS.md").is_file() and fallback_agents is None:
            fallback_agents = cand
    env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
    if env_root and Path(env_root).is_dir():
        return Path(env_root).resolve()
    resolved = Path(__file__).resolve()
    if len(resolved.parents) >= 5 and resolved.parents[2].name == "plugins" and resolved.parents[3].name == ".awkit":
        cand = resolved.parents[4]
        if (cand / "AGENTS.md").is_file() or (cand / ".awkit").is_dir():
            return cand
    if fallback_agents is not None:
        return fallback_agents
    return Path.cwd().resolve()


def _run_cmd(cmd: list[str], cwd: Path) -> None:
    res = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"命令失败（exit {res.returncode}）: {' '.join(cmd)}\n{res.stdout[-2000:]}")


def convert_tex_to_docx(
    tex_path: Path,
    out_docx: Path,
    template_path: Path | None = None,
    bib_path: Path | None = None,
    csl_path: Path | None = None,
    with_pdf: bool = False,
    pdf_out: Path | None = None,
    cn_heading: bool = True,
    toc: bool = True,
    polish: bool = True,
    polish_only: list[str] | set[str] | str | None = None,
    polish_skip: list[str] | set[str] | str | None = None,
    pandoc_exe: str | None = None,
    project_root: Path | None = None,
) -> dict[str, int]:
    tex_path = Path(tex_path).resolve()
    out_docx = Path(out_docx).resolve()
    template_path = Path(template_path).resolve() if template_path is not None else None
    bib_path = Path(bib_path).resolve() if bib_path is not None else None
    csl_path = Path(csl_path).resolve() if csl_path is not None else None
    pdf_out = Path(pdf_out).resolve() if pdf_out is not None else None

    if not tex_path.is_file():
        raise FileNotFoundError(f"输入 TeX 文件不存在: {tex_path}")
    if bib_path is not None and not bib_path.is_file():
        raise FileNotFoundError(f"参考文献库 .bib 文件不存在: {bib_path}")
    if csl_path is not None and not csl_path.is_file():
        raise FileNotFoundError(f"引用样式 .csl 文件不存在: {csl_path}")
    if template_path is not None and not template_path.is_file():
        raise FileNotFoundError(f"样式模板 .docx 文件不存在: {template_path}")

    pandoc = pandoc_exe or shutil.which("pandoc")
    if not pandoc:
        raise RuntimeError("未找到 pandoc 可执行文件（请在容器内运行或通过 --pandoc 指定）")
    if template_path is not None:
        missing, _ = check_template(template_path)
        if missing:
            print(f"[WARN] 样式模板缺少以下样式（将回退默认值）: {missing}")

    if with_pdf and pdf_out is not None:
        root_dir = Path(project_root).resolve() if project_root is not None else _resolve_project_root(tex_path)
        tmp_tex_dir = root_dir / ".awkit" / "tmp" / "tex_build" / tex_path.stem
        tmp_tex_dir.mkdir(parents=True, exist_ok=True)
        latexmk = shutil.which("latexmk")
        if latexmk:
            _run_cmd(
                [latexmk, "-xelatex", "-interaction=nonstopmode", f"-output-directory={tmp_tex_dir}", tex_path.name],
                cwd=tex_path.parent,
            )
        else:
            xelatex = shutil.which("xelatex")
            if not xelatex:
                raise RuntimeError("未找到 latexmk 或 xelatex，无法编译 PDF")
            _run_cmd([xelatex, "-interaction=nonstopmode", f"-output-directory={tmp_tex_dir}", tex_path.name], cwd=tex_path.parent)
            _run_cmd([xelatex, "-interaction=nonstopmode", f"-output-directory={tmp_tex_dir}", tex_path.name], cwd=tex_path.parent)
        built_pdf = tmp_tex_dir / f"{tex_path.stem}.pdf"
        if not built_pdf.is_file():
            raise RuntimeError(f"PDF 编译完成但未找到产物: {built_pdf}")
        pdf_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(built_pdf), str(pdf_out))

    with tempfile.TemporaryDirectory(prefix="tex_to_docx_") as td:
        td_path = Path(td)
        lua_path = td_path / "format_lua.lua"
        lua_src = LUA_FILTER.replace("__ENABLE_CN_HEADING__", "true" if cn_heading else "false")
        lua_path.write_text(lua_src, encoding="utf-8")
        stage_docx = td_path / "stage.docx"

        cmd = [pandoc, str(tex_path), "-f", "latex", "-t", "docx"]
        if toc:
            cmd.append("--toc")
        if bib_path is not None:
            cmd.extend(["--citeproc", "--bibliography", str(bib_path)])
        if csl_path is not None:
            cmd.extend(["--csl", str(csl_path)])
        if template_path is not None:
            cmd.extend(["--reference-doc", str(template_path)])
        cmd.extend(["--lua-filter", str(lua_path), "-o", str(stage_docx)])
        _run_cmd(cmd, cwd=tex_path.parent)
        if polish:
            return finalize_docx(stage_docx, out_docx, only=polish_only, skip=polish_skip)
        out_docx.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage_docx, out_docx)
        return {}


try:
    from awkit.plugin_sdk import (
        configure_stdio as _configure_stdio,
        load_plugin_config as _load_plugin_config,
        resolve_option as _resolve_option,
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

    def _load_plugin_config() -> dict[str, object]:
        raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _resolve_option(cli_value, config: dict, *keys: str, default=None):
        if cli_value is not None:
            return cli_value
        for key in keys:
            if key in config and config[key] is not None:
                return config[key]
        return default


def _emit_error(msg: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
    else:
        print(f"[FAIL] {msg}", file=sys.stderr)
    return 1


def main() -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description="LaTeX -> Word (.docx) 转换编排工具")
    ap.add_argument("--tex", type=Path, required=True, help="输入 LaTeX 主文件")
    ap.add_argument("-o", "--out", type=Path, help="输出 .docx 路径（覆盖 --outdir/--name）")
    ap.add_argument("--outdir", type=Path, default=None, help="输出目录（默认 docs/）")
    ap.add_argument("--name", help="输出文件名前缀（默认当前北京时间 YYYYMMDD-HHMMSS）")
    ap.add_argument("--template", type=Path, help="可选：Pandoc 样式参考模板 .docx")
    ap.add_argument("--bib", type=Path, help="可选：参考文献库 .bib")
    ap.add_argument("--csl", type=Path, help="可选：引用样式 .csl")
    ap.add_argument("--with-pdf", action="store_true", help="同时编译输出 PDF（临时文件放 .awkit/tmp/）")
    ap.add_argument("--no-cn-heading", action="store_true", help="关闭 Lua filter 自动中文标题编号")
    ap.add_argument("--no-toc", action="store_true", help="不自动生成目录")
    ap.add_argument("--no-polish", action="store_true", help="跳过 docx_polish 后处理精修")
    ap.add_argument("--polish-only", default=None, help="仅执行指定的 docx_polish 精修步骤（逗号分隔）")
    ap.add_argument("--polish-skip", default=None, help="跳过指定的 docx_polish 精修步骤（逗号分隔）")
    ap.add_argument("--overwrite", action="store_true", help="允许覆盖已存在输出文件")
    ap.add_argument("--pandoc", help="显式指定 pandoc 可执行文件路径")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出转换结果")
    args = ap.parse_args()

    pcfg = _load_plugin_config()
    tex_resolved = args.tex.resolve()
    if not tex_resolved.is_file():
        return _emit_error(f"输入 TeX 文件不存在: {tex_resolved}", args.json)
    bib_resolved = args.bib.resolve() if args.bib else None
    if bib_resolved is not None and not bib_resolved.is_file():
        return _emit_error(f"参考文献库 .bib 文件不存在: {bib_resolved}", args.json)
    csl_resolved = args.csl.resolve() if args.csl else None
    if csl_resolved is not None and not csl_resolved.is_file():
        return _emit_error(f"引用样式 .csl 文件不存在: {csl_resolved}", args.json)

    project_root = _resolve_project_root(tex_resolved)
    raw_outdir_val = _resolve_option(args.outdir, pcfg, "outdir", default="docs")
    raw_outdir = raw_outdir_val if isinstance(raw_outdir_val, Path) else Path(str(raw_outdir_val or "docs"))
    outdir = raw_outdir if raw_outdir.is_absolute() else (project_root / raw_outdir)
    stamp = args.name or datetime.now(BJ_TZ).strftime("%Y%m%d-%H%M%S")
    out_docx = (args.out.resolve() if args.out.is_absolute() else (project_root / args.out).resolve()) if args.out else (outdir / f"{stamp}_{args.tex.stem}.docx")
    pdf_out = out_docx.with_suffix(".pdf") if args.out else (outdir / f"{stamp}_{args.tex.stem}.pdf")
    if not args.overwrite and out_docx.exists():
        return _emit_error(f"输出文件已存在（传 --overwrite 允许覆盖）: {out_docx}", args.json)
    if args.with_pdf and not args.overwrite and pdf_out.exists():
        return _emit_error(f"输出 PDF 文件已存在（传 --overwrite 允许覆盖）: {pdf_out}", args.json)

    cfg_tpl = pcfg.get("template")
    if args.template:
        tpl_path = args.template.resolve()
    elif isinstance(cfg_tpl, str) and cfg_tpl.strip():
        cand_tpl = Path(cfg_tpl.strip())
        tpl_path = (cand_tpl if cand_tpl.is_absolute() else (project_root / cand_tpl)).resolve()
    else:
        tpl_path = None
    if tpl_path is None:
        tpl_names = ("样式模板.docx", "style.docx")
        cand_dirs = (project_root / "docs" / "templates", tex_resolved.parent.parent / "docs" / "templates")
        for d in cand_dirs:
            for nm in tpl_names:
                cand = d / nm
                if cand.is_file():
                    tpl_path = cand.resolve()
                    if not args.json:
                        print(f"[INFO] 自动加载样式模板: {tpl_path}")
                    break
            if tpl_path is not None:
                break

    eff_polish_only = args.polish_only
    eff_polish_skip = args.polish_skip
    if eff_polish_only is None and eff_polish_skip is None:
        eff_polish_only = pcfg.get("polish_only")
        eff_polish_skip = pcfg.get("polish_skip")

    try:
        stats = convert_tex_to_docx(
            tex_path=tex_resolved,
            out_docx=out_docx.resolve(),
            template_path=tpl_path,
            bib_path=bib_resolved,
            csl_path=csl_resolved,
            with_pdf=args.with_pdf,
            pdf_out=pdf_out.resolve() if args.with_pdf else None,
            cn_heading=not args.no_cn_heading,
            toc=not args.no_toc,
            polish=not args.no_polish,
            polish_only=eff_polish_only,
            polish_skip=eff_polish_skip,
            pandoc_exe=args.pandoc,
            project_root=project_root,
        )
        problems = audit_ooxml(out_docx)
    except (FileNotFoundError, ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        return _emit_error(str(exc), args.json)

    if args.json:
        payload = {
            "ok": not problems,
            "tex": str(tex_resolved),
            "out": str(out_docx),
            "pdf": str(pdf_out) if args.with_pdf else None,
            "template": str(tpl_path) if tpl_path else None,
            "stats": stats,
            "audit_problems": problems,
        }
        if problems:
            payload["error"] = f"OOXML 体检发现 {len(problems)} 处问题: {problems[:5]}"
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if problems else 0
    print(f"[OK] 生成完成 -> {out_docx}: {stats}")
    if problems:
        print(f"[FAIL] OOXML 体检发现 {len(problems)} 处问题: {problems[:5]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
