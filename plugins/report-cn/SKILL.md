---
name: report-cn
description: "撰写、润色、转换、质检或视觉抽检中文技术报告、学术论文、LaTeX、Word (.docx)、PowerPoint (.pptx)、PDF 及 OOXML/OMML 公式时触发 (Trigger for Chinese technical reports, academic papers, LaTeX/Word/PPT/PDF deliverables, OOXML/OMML formulas, and visual preview)."
---

# 中文技术报告与演示文稿交付工作流（report-cn）

撰写、润色、转换或核验任何对外技术报告、学术论文、图表文案及汇报 PPT 前，按以下流程执行；全部可用脚本与命令可通过 `python ai_src/lint.py --tools` 动态查询。

## 1. 先读写作与去 AI 化规范
- 必读插件内置规范 [技术报告写作与自检规范](./specs/specification-技术报告写作与自检规范.md)；若项目已生成可定制副本 `ai_docs/topics/specification-技术报告写作与自检规范.md`，第 7 章专有口径以项目副本与 `ai_docs/lint_config.json` 为准。
- 严守事实诚实、去 AI 化文风、术语唯一口径、图表与基线数据（如 `results/*.json`）同源，以及“报告图（纵版）与 PPT 图（16:9）分轨同源”原则。
- 研究局限性与待核验项集中单列维护，不散落正文各节末尾。

## 2. 运行环境与排版基础镜像准备
- **Docker 模式（默认）**：
  - 安装本插件后，`python ai_src/lint.py --sync-plugins` 会自动将项目唯一主容器 `box` 切换至排版基础镜像（由 `ai_plugins/report-cn/compose.plugin.yml` 定义，内置 TeX Live / LibreOffice / Pandoc 并保留项目及 `sci-compute` 依赖），同时挂载宿主机字体：
    ```bash
    docker compose -f .docker/compose.yml --profile base build base-image && docker compose -f .docker/compose.yml --profile base build report-base
    docker compose -f .docker/compose.yml up -d --build
    ```
- **本机无容器模式（`--no-docker`）**：
  - 写作规范、4 个文档质检模块及纯标准库 OOXML 脚本（`docx_template.py` / `docx_polish.py` / `docx_ooxml.py`）可直接在宿主机运行 `python ...`。
  - 转换与预览脚本（`tex_to_docx.py` / `latex_to_omml.py` / `render_preview.py`）复用本机已安装的 `pandoc` / `xelatex` / `libreoffice` / `pdftoppm`，也可随时通过 `awkit upgrade --docker` 启用容器化排版环境。

## 3. 文档转换与 OOXML/OMML 精修（统一在 `box` 容器内执行）
- **生成 Word 样式模板**：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/docx_template.py`
- **LaTeX → Word（含可选 PDF）**：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/tex_to_docx.py --tex docs/main.tex`（加 `--with-pdf` 同步编译 PDF）
- **独立 OOXML 精修**：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/docx_polish.py deliverables/raw.docx -o deliverables/out.docx`
- **OOXML 合规审计 / 模板体检**：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/docx_ooxml.py audit deliverables/out.docx`
- **PPT 原生可编辑 OMML 公式**：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/latex_to_omml.py --latex "E = mc^2"`

## 4. 自动化质检门禁
- 按交付物类型运行自动化红线与术语自检（插件检查模块为纯标准库按需触发，既可在 `box` 内执行，也可在宿主机直跑）：
  - `docker compose -f .docker/compose.yml exec box python ai_src/lint.py --tex docs/main.tex`
  - `docker compose -f .docker/compose.yml exec box python ai_src/lint.py --md docs/draft.md`
  - `docker compose -f .docker/compose.yml exec box python ai_src/lint.py --docx deliverables/out.docx`
  - `docker compose -f .docker/compose.yml exec box python ai_src/lint.py --pptx deliverables/slides.pptx`
- 词表告警仅作上下文复核提示，不得为躲避告警而做生硬的机械换词；项目专属词表在 `ai_docs/lint_config.json` 配置。

## 5. 逐页视觉抽检（禁止仅凭退出码 0 判通过）
- 导出逐页 PNG：
  `docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/render_preview.py deliverables/out.docx`
  （支持 `.docx`/`.pptx`/`.pdf`，默认输出至 `.ai-tmp/preview/<文件名>/`）。
- 逐页核查排版断页、公式编号与对齐、图表边界压字及中文字体渲染。

## 关键环境与避坑提示
- **宿主机字体**：`box` 自动挂载 `${HOST_FONTS_DIR}` 至 `/usr/local/share/fonts/hostfonts`；XeLaTeX 优先 `fontset=windows`，无宿主机字体时回退 `Noto CJK`。
- **PyMuPDF 导入**：容器内 `pymupdf` 2.x 统一写 `import pymupdf`，勿用会触发 `FutureWarning` 的 `import fitz`。
- **Windows 文件锁**：若 `deliverables/` 下存在 `~$` 锁文件，说明 Word/PowerPoint 正占用目标文件，须先提示用户关闭后再覆盖写入。
