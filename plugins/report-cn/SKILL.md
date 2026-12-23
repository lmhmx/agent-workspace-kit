---
name: report-cn
description: "撰写、润色、转换、质检或视觉抽检中文技术报告、学术论文、LaTeX、Word (.docx)、PowerPoint (.pptx)、PDF 及 OOXML/OMML 公式时触发 (Trigger for Chinese technical reports, academic papers, LaTeX/Word/PPT/PDF deliverables, OOXML/OMML formulas, and visual preview)."
---

# 中文技术报告与演示文稿交付工作流（report-cn）

撰写、润色、转换或核验任何对外技术报告、学术论文、图表文案及汇报 PPT 前，按以下流程执行；任意工具完整参数可运行 `awkit run report-cn <tool> -- --help` 查询。

## 1. 先读写作与去 AI 化规范
- 必读插件内置规范 [技术报告写作与自检规范](./技术报告写作与自检规范.md)（或项目初始副本 `docs/dev/技术报告写作与自检规范.md`）；第 7 章专有口径以项目副本与 `.awkit/config.json` 为准。
- 严守事实诚实、去 AI 化文风、术语唯一口径、图表与基线数据（如 `results/*.json`）同源，以及“报告图（纵版）与 PPT 图（16:9）分轨同源”原则。
- 研究局限性与待核验项集中单列维护，不散落正文各节末尾。

## 2. 运行环境与排版基础镜像准备
- **Docker 模式（启用 `--docker` 或 `awkit docker init` 时）**：启用本插件后，`awkit plugin sync` 自动将主容器 `box` 切至 `common-ai-report:1`（内置 TeX Live / LibreOffice / Pandoc 并保留项目及 `sci-compute` 依赖）并挂载宿主机字体：
  ```bash
  awkit docker build report-cn --dest . && docker compose -f .docker/compose.yml up -d --build
  ```
- **本机无容器模式（默认）**：写作规范、4 个质检模块与纯标准库 OOXML 脚本（`docx_template` / `docx_polish` / `docx_ooxml`）可直接在宿主机运行；转换与预览脚本复用本机已安装的 `pandoc` / `xelatex` / `libreoffice` / `pdftoppm`，或随时 `awkit docker init` 切回容器模式。

## 3. 工具与常用参数速查表（建议在 `box` 容器内执行）

所有工具均通过 `awkit run report-cn <tool> -- [参数...]` 调用，统一支持 `-o / --out` 与 `--json`（除 `latex_to_omml` 默认输出 JSON）：

| 工具名 | 职责 | 常用参数与说明 |
|---|---|---|
| `docx_template` | 生成可视化 Word 样式母版 | `-o/--out <路径>`（默认 `docs/templates/样式模板.docx`）、`--title`、`--org`、`--date`、`--overwrite`、`--json` |
| `tex_to_docx` | LaTeX → Word（可选 PDF） | `--tex <main.tex>`（必填）、`-o/--out`、`--outdir`、`--name`、`--template <style.docx>`、`--bib <.bib>`、`--csl <.csl>`、`--with-pdf`、`--no-cn-heading`、`--no-toc`、`--no-polish`、`--polish-only <步骤>`、`--polish-skip <步骤>`、`--overwrite`、`--json` |
| `docx_polish` | Word OOXML 分步精修 | `<input.docx>`、`-o/--out <路径>`（默认原地覆盖）、`--only <步骤>`、`--skip <步骤>`、`--list-steps`、`--no-audit`、`--json`；步骤含 `eq,eq_indent,bookmark,table,figure,page,math_space,bib_etal,zwsp,order` |
| `check` | 文档红线、禁词与 OOXML 质检 | `--md`/`--tex`/`--docx`/`--pptx`、`--config <json>`、`--banned 词1,词2`、`--prose-style`、`--check-freshness`、`--forbid-dollar`、`--ai-terms-level warn\|error`、`--min-font-pt 10`、`--only`/`--skip`、`--json` |
| `docx_ooxml` | 样式母版体检与底层原语 | 主要用于 `check-template <template.docx> [--json]`（也保留 `audit <docx> [--json]`；日常 `.docx` 质检统一走 `awkit run report-cn check -- --docx`） |
| `latex_to_omml` | PPT 原生可编辑 OMML 公式 | 单条 `--latex "E=mc^2"` 或批量 `--input <eq.json> -o/--out <omml.json>`；可选 `--sizes 11,12`、`--color 1A1A1A`、`--cjk-font 微软雅黑` |
| `render_preview` | 导出逐页 PNG 视觉抽检 | `<input.docx\|.pptx\|.pdf>`、`-o/--outdir <目录>`（默认 `.awkit/tmp/preview/<文件名>`）、`--dpi 150`、`--pages 1-3,8`、`--json` |

常用示例：
```bash
awkit run report-cn docx_template -- --title "XX技术报告" --overwrite
awkit run report-cn tex_to_docx -- --tex docs/main.tex --template docs/templates/样式模板.docx --bib docs/refs.bib --with-pdf --polish-skip page
awkit run report-cn docx_polish -- .awkit/tmp/raw.docx -o docs/out.docx --skip table,page --json
awkit run report-cn render_preview -- docs/out.docx --pages 1-3,10 --dpi 150
```

## 4. 自动化质检与项目级定制
- 按交付物类型运行自动化红线与术语自检（所有参数通过 CLI 显式传入，或显式传 `--config <json>`）：
  ```bash
  awkit run report-cn check -- --tex docs/main.tex
  awkit run report-cn check -- --md docs/draft.md --prose-style --banned 内部代号A,内部代号B
  awkit run report-cn check -- --config docs/dev/report_check.json --json
  ```
- **JSON 规则文件格式**（按需存放于 `docs/dev/` 等业务可见目录，禁止在顶层写 `files`，待检文件须写入对应格式键的 `files`）：
  ```json
  {
    "banned_terms": ["内部代号A"],
    "allowed_terms": [],
    "check_prose_style": false,
    "check_results_freshness": false,
    "docx": { "files": ["docs/out.docx"], "ai_terms_level": "error" }
  }
  ```
- **单文件覆写定制**：若需项目级微调词表或任意脚本（如 `checks/terms/general.json`、`docx_template.py`），运行 `awkit plugin show report-cn --list` 与 `awkit plugin show report-cn <rel_file>` 查看原文后，直接写入 `.awkit/plugins/report-cn/<rel_file>` 覆写。
- **接入项目验证**：可在 `.awkit/config.json` 的 `verify` 中登记固化命令（如 `"report": "awkit run report-cn check -- --config docs/dev/report_check.json"`）。

## 5. 逐页视觉抽检与避坑提示
- **禁止仅凭退出码 0 判通过**：交付前须用 `render_preview` 导出逐页 PNG（大文档可用 `--pages` 抽检改动页）核查断页、公式对齐、图表压字与中文字体渲染。
- **宿主机字体**：`box` 自动挂载 `${HOST_FONTS_DIR}` 至 `/usr/local/share/fonts/hostfonts`；XeLaTeX 优先 `fontset=windows`，无宿主机字体时回退 `Noto CJK`。
- **PyMuPDF 导入**：容器内 `pymupdf` 2.x 统一写 `import pymupdf`，勿用会触发 `FutureWarning` 的 `import fitz`。
- **Windows 文件锁**：若 `docs/` 下存在 `~$` 锁文件，说明 Word/PowerPoint 正占用目标文件，须先提示用户关闭后再覆盖写入。
