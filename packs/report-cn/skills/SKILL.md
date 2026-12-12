---
name: report-cn
description: "中文技术报告、学术论文、LaTeX、Word (.docx)、PowerPoint (.pptx)、OOXML/OMML 公式转换与 PDF 逐页视觉抽检工作流。Use when writing, polishing, converting, linting, or visually verifying Chinese technical reports, academic papers, LaTeX/Word/PPT deliverables, or OOXML/OMML formulas."
---

# 中文技术报告与演示文稿交付工作流（report-cn）

撰写、润色或转换任何对外技术报告、学术论文、图表文案及汇报 PPT 前，按以下四步执行；完整脚本参数索引见 [ai_src/TOOLS.md](../../../ai_src/TOOLS.md)。

## 1. 先读写作与去 AI 化规范
- 必读 [技术报告写作与自检规范](../../../ai_docs/topics/specification-技术报告写作与自检规范.md)：严守事实诚实、去 AI 化文风、术语唯一口径、图表与基线数据同源，以及“报告图（纵版）与 PPT 图（16:9）分轨同源”原则。
- 研究局限性与待核验项集中单列维护，不散落正文各节末尾。

## 2. 文档转换与 OOXML/OMML 精修（容器内执行）
- **生成 Word 样式模板**：`docker compose exec box python ai_src/docx_template.py`
- **LaTeX → Word（含可选 PDF）**：`docker compose exec box python ai_src/tex_to_docx.py --tex docs/main.tex`（加 `--with-pdf` 同步编译 PDF）
- **独立 OOXML 精修**：`docker compose exec box python ai_src/docx_polish.py deliverables/raw.docx -o deliverables/out.docx`
- **OOXML 合规审计 / 模板体检**：`docker compose exec box python ai_src/docx_ooxml.py audit deliverables/out.docx`
- **PPT 原生可编辑 OMML 公式**：`docker compose exec box python ai_src/latex_to_omml.py --latex "E = mc^2"`

## 3. 自动化质检门禁
- 按交付物类型运行自动化红线与术语自检：
  - `docker compose exec box python ai_src/lint.py --tex docs/main.tex`
  - `docker compose exec box python ai_src/lint.py --md docs/draft.md`
  - `docker compose exec box python ai_src/lint.py --docx deliverables/out.docx`
  - `docker compose exec box python ai_src/lint.py --pptx deliverables/slides.pptx`
- 词表告警仅作上下文复核提示，不得为躲避告警而做生硬的机械换词。

## 4. 逐页视觉抽检（禁止仅凭退出码 0 判通过）
- 导出逐页 PNG：`docker compose exec box python ai_src/render_preview.py deliverables/out.docx`（支持 `.docx`/`.pptx`/`.pdf`，输出至 `.ai-tmp/[<track>/]preview/`）。
- 逐页核查排版断页、公式编号与对齐、图表边界压字及中文字体渲染。

## 关键环境与避坑提示
- **宿主机字体**：容器挂载 `/usr/local/share/fonts/hostfonts`；XeLaTeX 优先 `fontset=windows`，无宿主机字体时回退 `Noto CJK`。
- **PyMuPDF 导入**：容器内 `pymupdf` 2.x 统一写 `import pymupdf`，勿用会触发 `FutureWarning` 的 `import fitz`。
- **Windows 文件锁**：若 `deliverables/` 下存在 `~$` 锁文件，说明 Word/PowerPoint 正占用目标文件，须先提示用户关闭后再覆盖写入。
