#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report-cn 自包含插件（sidecar 编排、markdown/tex/docx/pptx 检查与 OOXML/OMML 精修脚本）回归测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    CREATE_SCRIPT,
    PLACEHOLDER_RE,
    PLUGINS_DIR,
    _build_docx,
    _build_pptx,
    _load_module,
    _run,
    _tpl_version_and_series,
)


class ReportCnTests(unittest.TestCase):
    def test_create_project_with_report_cn_plugin_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "doc_proj"
            res = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(dest),
                    "--name",
                    "doc_proj",
                    "--plugins",
                    "report-cn",
                    "--title",
                    "科研报告项目",
                ]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            for fp in dest.rglob("*"):
                if not fp.is_file() or "__pycache__" in fp.parts:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                self.assertFalse(PLACEHOLDER_RE.search(txt), f"存在未替换占位符或插槽: {fp}")

            tpl_ver, series = _tpl_version_and_series()
            # 干净的 3 文件项目根目录 + 底座 Dockerfile 保持轻量 common-ai-base:0.6 + .docker/compose.yml 原生 include sidecar
            root_files = {p.name for p in dest.iterdir() if p.is_file()}
            self.assertEqual(root_files, {".gitignore", "AGENTS.md", "README.md"}, f"派生项目根目录存在多余文件: {root_files}")
            self.assertFalse((dest / "compose.yml").exists())
            self.assertFalse((dest / ".env").exists())
            self.assertIn(f"FROM common-ai-base:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("include:", compose_txt)
            self.assertIn("../ai_plugins/report-cn/compose.plugin.yml", compose_txt)

            sidecar_compose = (dest / "ai_plugins" / "report-cn" / "compose.plugin.yml").read_text(encoding="utf-8")
            self.assertIn("report-base:", sidecar_compose)
            self.assertIn("report:", sidecar_compose)
            self.assertIn(f"common-ai-report:{series}", sidecar_compose)
            self.assertIn("HOST_FONTS_DIR", sidecar_compose)
            self.assertIn("PIP_INDEX_URL: ${PIP_INDEX_URL-", sidecar_compose)
            self.assertNotIn("PIP_INDEX_URL: ${PIP_INDEX_URL:-", sidecar_compose)

            self.assertTrue((dest / ".docker" / ".env").is_file())
            self.assertIn("HOST_FONTS_DIR=", (dest / ".docker" / ".env").read_text(encoding="utf-8"))
            self.assertTrue((dest / "ai_docs" / ".kit-manifest.json").is_file())

            plug_root = dest / "ai_plugins" / "report-cn"
            for rel in (
                "plugin.json",
                "SKILL.md",
                "compose.plugin.yml",
                "docker/empty_fonts/.gitkeep",
                "scripts/render_preview.py",
                "scripts/docx_template.py",
                "scripts/docx_ooxml.py",
                "scripts/docx_polish.py",
                "scripts/tex_to_docx.py",
                "scripts/latex_to_omml.py",
                "checks/terms/general.json",
            ):
                self.assertTrue((plug_root / rel).is_file(), f"缺少 report-cn 插件文件: {rel}")

            # 零侵入验证：AGENTS.md 与 TOOLS.md 不注入插件内容，由 --tools 动态汇总
            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"`v{tpl_ver}`｜基础镜像：`common-ai-base:{series}`", dest_agents)
            self.assertNotIn("docx_polish.py", (dest / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"))
            self.assertTrue((dest / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").is_file())
            self.assertTrue((dest / ".agents" / "skills" / "report-cn" / "SKILL.md").is_file())

            lint_tool = dest / "ai_src" / "lint.py"
            tools_txt = _run([sys.executable, str(lint_tool), "--tools"]).stdout
            for tool_name in ("docx_template.py", "docx_polish.py", "docx_ooxml.py", "render_preview.py"):
                self.assertIn(tool_name, tools_txt)

            list_json = json.loads(_run([sys.executable, str(lint_tool), "--list", "--json"]).stdout)
            check_names = {c["name"] for c in list_json["checks"]}
            for cname in ("governance", "markdown", "tex", "docx", "pptx"):
                self.assertIn(cname, check_names)
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)

            cfg_path = dest / "ai_docs" / "lint_config.json"
            lint_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

            # 1. Markdown：频次阈值 + 白名单 + 硬禁词 + 上下文片段输出 + 学科词不误报
            lint_cfg.setdefault("options", {})["banned_terms"] = ["自定义禁词XYZ"]
            lint_cfg["options"]["allowed_terms"] = ["高度吻合"]
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            ok_md = dest / "docs" / "ok.md"
            ok_md.write_text(
                "# 标题\n\n筑底一次；筑底二次。消融实验、表观参数与重现性正常使用，高度吻合、高度吻合、高度吻合在白名单。\n",
                encoding="utf-8",
            )
            ok_md_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--md", str(ok_md)])
            self.assertEqual(ok_md_res.returncode, 0, msg=ok_md_res.stdout + ok_md_res.stderr)
            self.assertNotIn("[WARN]", ok_md_res.stdout)

            warn_md = dest / "docs" / "warn.md"
            warn_md.write_text("# 标题\n\n第一次筑底，第二次筑底，第三次筑底超限。\n", encoding="utf-8")
            warn_md_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--md", str(warn_md)])
            self.assertEqual(warn_md_res.returncode, 0, msg=warn_md_res.stdout + warn_md_res.stderr)
            self.assertIn("[WARN]", warn_md_res.stdout)
            self.assertIn("共出现 3 次（上限 2", warn_md_res.stdout)
            self.assertIn("【筑底】", warn_md_res.stdout)

            hard_md = dest / "docs" / "hard.md"
            hard_md.write_text("# 标题\n\n此处出现自定义禁词XYZ，误差 1.5e-4。\n", encoding="utf-8")
            hard_md_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--md", str(hard_md)])
            self.assertEqual(hard_md_res.returncode, 1)
            self.assertIn("【自定义禁词XYZ】", hard_md_res.stdout)
            self.assertIn("代码式科学计数法", hard_md_res.stdout)

            lint_cfg["options"]["ai_terms_level"] = "error"
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            err_md_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--md", str(warn_md)])
            self.assertEqual(err_md_res.returncode, 1)
            self.assertIn("【筑底】", err_md_res.stdout)

            # 2. 多文件 LaTeX (\input) 跨章引用 + 英文引号不误报 + 中文语境引号/子文件/缺图校验
            lint_cfg["options"]["ai_terms_level"] = "warn"
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            tex_dir = dest / "docs" / "tex_ok"
            (tex_dir / "figs").mkdir(parents=True)
            (tex_dir / "figs" / "demo.png").write_bytes(b"png")
            (tex_dir / "ch1.tex").write_text(
                "\\section{第一章}\\label{sec:ch1}\nAbstract: ``hello world''.\n\\includegraphics{demo}\n",
                encoding="utf-8",
            )
            (tex_dir / "ch2.tex").write_text("\\section{第二章}\n参见第\\ref{sec:ch1}节，变量 $x + y$。\n", encoding="utf-8")
            ok_main = tex_dir / "main.tex"
            ok_main.write_text("\\graphicspath{{figs/}}\n\\input{ch1}\n\\input{ch2}\n", encoding="utf-8")
            ok_tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(ok_main)])
            self.assertEqual(ok_tex_res.returncode, 0, msg=ok_tex_res.stdout + ok_tex_res.stderr)
            self.assertIn("裸美元符", ok_tex_res.stdout)

            lint_cfg["options"]["tex_forbid_dollar"] = True
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            strict_tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(ok_main)])
            self.assertEqual(strict_tex_res.returncode, 1)
            self.assertIn("裸美元符", strict_tex_res.stdout)
            lint_cfg["options"]["tex_forbid_dollar"] = False
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            self.assertIn("UserInstallation", (plug_root / "scripts" / "render_preview.py").read_text(encoding="utf-8"))

            bad_tex_dir = dest / "docs" / "tex_bad"
            bad_tex_dir.mkdir(parents=True)
            (bad_tex_dir / "ch1.tex").write_text(
                "\\section{第一章}\n筑底一、筑底二、筑底三。中文错位''。\n\\includegraphics{missing_sub_fig}\n",
                encoding="utf-8",
            )
            bad_main = bad_tex_dir / "main.tex"
            bad_main.write_text("\\input{ch1}\n\\input{no_such_ch}\n", encoding="utf-8")
            bad_tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(bad_main)])
            self.assertEqual(bad_tex_res.returncode, 1)
            self.assertIn("缺失引用的子 TeX 文件", bad_tex_res.stdout)
            self.assertIn("ch1.tex:L2", bad_tex_res.stdout)
            self.assertIn("【筑底】", bad_tex_res.stdout)
            self.assertIn("错位双单引号", bad_tex_res.stdout)
            self.assertIn("缺失插图文件", bad_tex_res.stdout)

            # 3. DOCX 正负向（含表格单元格禁词扫描 + 分节横向版心宽图不误报）
            ok_docx = dest / "deliverables" / "ok.docx"
            _build_docx(
                ok_docx,
                '<w:p><w:r><w:t>正常正文内容。</w:t></w:r></w:p>'
                '<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><wp:extent cx="6800000" cy="3000000"/></wp:inline></w:drawing></w:r></w:p>'
                '<w:p><w:pPr><w:sectPr><w:pgSz w:w="16838" w:h="11906"/><w:pgMar w:left="1440" w:right="1440"/></w:sectPr></w:pPr></w:p>'
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:left="1800" w:right="1800"/></w:sectPr>',
            )
            bad_docx = dest / "deliverables" / "bad.docx"
            _build_docx(
                bad_docx,
                '<w:p><m:oMath><m:r><m:t>x\u200by</m:t></m:r></m:oMath></w:p>'
                '<w:p><w:hyperlink w:anchor="missing_bm"><w:r><w:rPr><w:color w:val="000000"/><w:b/></w:rPr><w:t>断链</w:t></w:r></w:hyperlink></w:p>'
                '<w:tbl><w:tblPr><w:tblW w:w="0.0" w:type="pct"/></w:tblPr><w:tr><w:tc><w:p><w:r><w:t>表格含自定义禁词XYZ 1.5e-4</w:t></w:r></w:p></w:tc></w:tr></w:tbl>',
            )
            self.assertEqual(_run([sys.executable, str(lint_tool), "--skip", "governance", "--docx", str(ok_docx)]).returncode, 0)
            bad_docx_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--docx", str(bad_docx)])
            self.assertEqual(bad_docx_res.returncode, 1)
            self.assertIn("U+200B", bad_docx_res.stdout)
            self.assertIn("失效内部超链接", bad_docx_res.stdout)
            self.assertIn("OOXML 子元素顺序违规", bad_docx_res.stdout)
            self.assertIn("非法 tblW pct 值", bad_docx_res.stdout)
            self.assertIn("【自定义禁词XYZ】", bad_docx_res.stdout)
            self.assertIn("T0R1C1", bad_docx_res.stdout)

            # 3b. 一键生成可视化 Word 样式模板并通过 check-template / audit / lint --docx 三重校验
            tpl_script = plug_root / "scripts" / "docx_template.py"
            ooxml_script = plug_root / "scripts" / "docx_ooxml.py"
            tpl_docx = dest / "docs" / "templates" / "样式模板.docx"
            self.assertEqual(_run([sys.executable, str(tpl_script)], cwd=dest).returncode, 0)
            self.assertTrue(tpl_docx.is_file())
            self.assertNotEqual(_run([sys.executable, str(tpl_script)], cwd=dest).returncode, 0)
            self.assertEqual(_run([sys.executable, str(tpl_script), "--overwrite"], cwd=dest).returncode, 0)
            self.assertEqual(_run([sys.executable, str(ooxml_script), "check-template", str(tpl_docx)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(ooxml_script), "audit", str(tpl_docx)]).returncode, 0)
            tpl_lint = _run([sys.executable, str(lint_tool), "--skip", "governance", "--docx", str(tpl_docx)])
            self.assertEqual(tpl_lint.returncode, 0, msg=tpl_lint.stdout + tpl_lint.stderr)

            # 4. PPTX 正负向
            ok_pptx = dest / "deliverables" / "ok.pptx"
            ok_slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:rPr sz="1400"/><a:t>正常幻灯片</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>'
                "</p:sld>"
            )
            _build_pptx(ok_pptx, ok_slide)
            bad_pptx = dest / "deliverables" / "bad.pptx"
            bad_slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:rPr sz="900"/><a:t>过小字号</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>'
                "</p:sld>"
            )
            bad_rels = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                'Target="../media/missing.png"/>'
                "</Relationships>"
            )
            _build_pptx(bad_pptx, bad_slide, bad_rels)
            self.assertEqual(_run([sys.executable, str(lint_tool), "--skip", "governance", "--pptx", str(ok_pptx)]).returncode, 0)
            bad_pptx_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--pptx", str(bad_pptx)])
            self.assertEqual(bad_pptx_res.returncode, 1)
            self.assertIn("缺失内嵌媒体文件", bad_pptx_res.stdout)
            self.assertIn("小于 11pt", bad_pptx_res.stdout)

    def test_tex_to_docx_polish_ooxml_and_omml_helpers(self) -> None:
        scripts_dir = PLUGINS_DIR / "report-cn" / "scripts"
        ooxml_path = scripts_dir / "docx_ooxml.py"
        polish_path = scripts_dir / "docx_polish.py"
        t2d_path = scripts_dir / "tex_to_docx.py"
        omml_path = scripts_dir / "latex_to_omml.py"

        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))

        ooxml = _load_module("docx_ooxml", ooxml_path)
        polish = _load_module("docx_polish", polish_path)
        t2d = _load_module("tex_to_docx", t2d_path)
        omml = _load_module("latex_to_omml", omml_path)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_docx = tmp_dir / "raw.docx"
            out_docx = tmp_dir / "final.docx"
            content_types = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '<Override PartName="/word/styles.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                "</Types>"
            )
            styles_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="MTDisplayEquation"><w:name w:val="MTDisplayEquation"/></w:style>'
                "</w:styles>"
            )
            doc_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<w:body>"
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>1.1 背景</w:t></w:r></w:p>'
                "<w:p><m:oMathPara><m:oMath><m:nary><m:naryPr/><m:sup><m:r><m:t>\u200b</m:t></m:r></m:sup></m:nary><m:r><m:t>x</m:t></m:r></m:oMath></m:oMathPara></w:p>"
                "<w:p><w:r><w:rPr><w:color w:val=\"000000\"/><w:b/></w:rPr><w:t>其中 x\u200b 为状态量。</w:t></w:r></w:p>"
                '<w:tbl><w:tblPr><w:tblW w:w="0.0" w:type="pct"/></w:tblPr>'
                "<w:tr><w:tc><w:p><w:r><w:t>列1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                "<w:sectPr/>"
                "</w:body></w:document>"
            )
            with zipfile.ZipFile(raw_docx, "w") as zf:
                zf.writestr("[Content_Types].xml", content_types)
                zf.writestr("word/styles.xml", styles_xml)
                zf.writestr("word/document.xml", doc_xml)

            self.assertGreaterEqual(len(ooxml.audit_ooxml(raw_docx)), 2)

            stats = polish.finalize_docx(raw_docx, out_docx)
            self.assertEqual(stats["equations"], 1)
            self.assertEqual(stats["eq_expl_fixed"], 1)
            self.assertEqual(stats["tblw_fixed"], 1)
            self.assertEqual(stats["zwsp_removed"], 2)
            self.assertEqual(ooxml.audit_ooxml(out_docx), [])

            cli_out = tmp_dir / "cli_final.docx"
            self.assertEqual(_run([sys.executable, str(ooxml_path), "audit", str(raw_docx)]).returncode, 1)
            self.assertEqual(_run([sys.executable, str(polish_path), str(raw_docx), "-o", str(cli_out)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(ooxml_path), "audit", str(cli_out)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(t2d_path), "--help"]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(omml_path), "--help"]).returncode, 0)

            custom_raw = tmp_dir / "custom_w.docx"
            custom_out = tmp_dir / "custom_w_out.docx"
            custom_doc = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<w:body>"
                "<w:p><m:oMathPara><m:oMath><m:r><m:t>x</m:t></m:r></m:oMath></m:oMathPara></w:p>"
                '<w:sectPr><w:pgSz w:w="10000" w:h="14000"/><w:pgMar w:left="1000" w:right="1000"/></w:sectPr>'
                "</w:body></w:document>"
            )
            with zipfile.ZipFile(custom_raw, "w") as zf:
                zf.writestr("[Content_Types].xml", content_types)
                zf.writestr("word/styles.xml", styles_xml)
                zf.writestr("word/document.xml", custom_doc)
            polish.finalize_docx(custom_raw, custom_out)
            with zipfile.ZipFile(custom_out) as zc:
                cdoc = zc.read("word/document.xml").decode("utf-8")
            self.assertIn('pos="4000"', cdoc)
            self.assertIn('pos="8000"', cdoc)

            with zipfile.ZipFile(out_docx) as zout:
                out_doc_txt = zout.read("word/document.xml").decode("utf-8")
            self.assertIn("(1.1.1)", out_doc_txt)
            self.assertNotIn("\u200b", out_doc_txt)
            self.assertIn("supHide", out_doc_txt)
            self.assertIn('w="5000"', out_doc_txt)
            self.assertIn("tblGrid", out_doc_txt)
            self.assertIn('firstLine="0"', out_doc_txt)

            broken_xml_docx = tmp_dir / "broken_xml.docx"
            with zipfile.ZipFile(broken_xml_docx, "w") as zf:
                zf.writestr("word/document.xml", "<w:document><broken")
            self.assertTrue(any("XML 解析失败" in p for p in ooxml.audit_ooxml(broken_xml_docx)))

            idem_raw = tmp_dir / "idem_raw.docx"
            idem_out1 = tmp_dir / "idem_1.docx"
            idem_out2 = tmp_dir / "idem_2.docx"
            idem_doc = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p><w:sectPr/></w:body></w:document>'
            )
            rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
            with zipfile.ZipFile(idem_raw, "w") as zf:
                zf.writestr("[Content_Types].xml", content_types)
                zf.writestr("word/styles.xml", styles_xml)
                zf.writestr("word/document.xml", idem_doc)
                zf.writestr("word/_rels/document.xml.rels", rels)
            polish.finalize_docx(idem_raw, idem_out1)
            polish.finalize_docx(idem_out1, idem_out2)
            with zipfile.ZipFile(idem_out2) as zf:
                ct2 = zf.read("[Content_Types].xml").decode("utf-8")
                rels2 = zf.read("word/_rels/document.xml.rels").decode("utf-8")
            self.assertEqual(ct2.count("/word/footer_cover.xml"), 1)
            self.assertEqual(rels2.count("footer_cover.xml"), 1)
            self.assertEqual(ooxml.audit_ooxml(idem_out2), [])

            proj_root = tmp_dir / "proj_root"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj_root), "--name", "proj_root", "--plugins", "report-cn"]).returncode,
                0,
            )
            deep_tex = proj_root / "docs" / "sub" / "a" / "main.tex"
            deep_tex.parent.mkdir(parents=True)
            deep_tex.write_text("\\section{测试}\n", encoding="utf-8")
            self.assertEqual(t2d._resolve_project_root(deep_tex), proj_root.resolve())

        om_elem = ET.fromstring(
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<m:r><w:rPr><w:b/></w:rPr><m:t>E</m:t></m:r>"
            "</m:oMath>"
        )
        ap_xml = omml.strip_w_and_inject_arpr(om_elem, 12)
        self.assertIn('sz="1200"', ap_xml)
        self.assertNotIn("w:", ap_xml)

    def test_report_cn_ooxml_omml_tex_pptx_fixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "rep_fix"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "rep_fix", "--plugins", "report-cn"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"
            plug_root = dest / "ai_plugins" / "report-cn"

            ooxml = _load_module("docx_ooxml_fix", plug_root / "scripts" / "docx_ooxml.py")
            polish = _load_module("docx_polish_fix", plug_root / "scripts" / "docx_polish.py")
            omml = _load_module("omml_fix", plug_root / "scripts" / "latex_to_omml.py")

            tex_p = dest / "docs" / "comment_ok.tex"
            tex_p.write_text(
                "\\section{概述}\n正文百分比 10\\% 正常。 % 行尾注释里的 $x$ 与 1.5e-4 以及 筑底筑底筑底 不应误报\n",
                encoding="utf-8",
            )
            tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(tex_p), "--json"])
            self.assertEqual(tex_res.returncode, 0, msg=tex_res.stdout)
            self.assertEqual(json.loads(tex_res.stdout)["warnings"], [])

            raw_docx = tmp_dir / "rep_raw.docx"
            out_docx = tmp_dir / "rep_out.docx"
            ct = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                "</Types>"
            )
            st = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
                'xmlns:w16se="http://schemas.microsoft.com/office/word/2015/wordml/symex" '
                'mc:Ignorable="w16se">'
                '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/></w:style>'
                "</w:styles>"
            )
            doc = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<w:body>"
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>1.1 背景</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading3"/></w:pPr><w:r><w:t>1.1.1 核心假设</w:t></w:r></w:p>'
                "<w:p><m:oMathPara><m:oMath><m:r><m:t>E</m:t></m:r></m:oMath></m:oMathPara></w:p>"
                '<w:tbl><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="8"/><w:bottom w:val="single" w:sz="8"/></w:tblBorders></w:tblPr>'
                '<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
                '<w:sectPr><w:headerReference w:type="even" r:id="rId1"/><w:footerReference w:type="even" r:id="rId2"/><w:headerReference w:type="default" r:id="rId3"/></w:sectPr>'
                "</w:body></w:document>"
            )
            rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
            with zipfile.ZipFile(raw_docx, "w") as zf:
                zf.writestr("[Content_Types].xml", ct)
                zf.writestr("word/styles.xml", st)
                zf.writestr("word/document.xml", doc)
                zf.writestr("word/_rels/document.xml.rels", rels)

            self.assertEqual(ooxml.audit_ooxml(raw_docx), [])
            polish.finalize_docx(raw_docx, out_docx)
            self.assertEqual(ooxml.audit_ooxml(out_docx), [])
            with zipfile.ZipFile(out_docx) as zout:
                out_doc_el = ET.fromstring(zout.read("word/document.xml"))
                out_styles_txt = zout.read("word/styles.xml").decode("utf-8")
            self.assertIn('xmlns:w16se="http://schemas.microsoft.com/office/word/2015/wordml/symex"', out_styles_txt)
            tbl_bdr = out_doc_el.find(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tblBorders")
            assert tbl_bdr is not None
            self.assertIsNone(tbl_bdr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}insideV"))
            self.assertEqual(_run([sys.executable, str(lint_tool), "--skip", "governance", "--docx", str(out_docx)]).returncode, 0)

            om_elem = ET.fromstring(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
                'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<m:r><m:t>flow: x</m:t></m:r></m:oMath>"
            )
            ap_xml = omml.strip_w_and_inject_arpr(om_elem, 12)
            ET.fromstring(
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"{ap_xml}</p:sld>"
            )

            tex_dir = dest / "docs" / "tex_ok2"
            (tex_dir / "chapters").mkdir(parents=True)
            (tex_dir / "tables").mkdir(parents=True)
            (tex_dir / "tables" / "t1.tex").write_text("表格内容 8e3f2a1\n", encoding="utf-8")
            (tex_dir / "chapters" / "ch1.tex").write_text(
                "\\section{参数 \\(\\alpha(t)\\) 分析}\n采用 \\num{1.87e-15} 与 \\input{tables/t1}。\n",
                encoding="utf-8",
            )
            main_tex = tex_dir / "main.tex"
            main_tex.write_text("\\documentclass{article}\n\\input{chapters/ch1}\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(main_tex)]).returncode, 0)

            pptx_p = dest / "deliverables" / "demo.pptx"
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody>'
                '<a:p><a:r><a:rPr sz="1400"/><a:t>加载 fig_1.png 预览</a:t></a:r></a:p>'
                '<a:p><a:r><a:rPr sz="1400"/><a:t>设置max_iter参数</a:t></a:r></a:p>'
                "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            _build_pptx(pptx_p, slide_xml)
            pptx_json = json.loads(_run([sys.executable, str(lint_tool), "--skip", "governance", "--pptx", str(pptx_p), "--json"]).stdout)
            self.assertTrue(pptx_json["ok"])
            self.assertTrue(any("裸下划线" in w for w in pptx_json["warnings"]))

            dc = _load_module("_doc_common_fix", plug_root / "checks" / "_doc_common.py")
            self.assertIsNone(dc.SCI_NOTATION_RE.search("提交 8e3f2a1 完成"))
            self.assertIsNotNone(dc.SCI_NOTATION_RE.search("误差 1.5e-4。"))

    def test_report_cn_omml_tex_to_docx_and_check_tex_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            scripts_dir = PLUGINS_DIR / "report-cn" / "scripts"

            omml_mod = _load_module("omml_t2", scripts_dir / "latex_to_omml.py")
            omath_el = ET.fromstring(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                "<m:r><m:t>x&#x200b;</m:t></m:r>"
                "<m:nary><m:naryPr/><m:sup><m:r><m:t>&#x200b;</m:t></m:r></m:sup>"
                "<m:e><m:r><m:t>f(x)</m:t></m:r></m:e></m:nary>"
                "</m:oMath>"
            )
            omml_out = omml_mod.strip_w_and_inject_arpr(omath_el, 12)
            self.assertNotIn("\u200b", omml_out)
            self.assertIn("supHide", omml_out)
            self.assertIn("f(x)", omml_out)

            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            t2d_mod = _load_module("tex_to_docx_t2", scripts_dir / "tex_to_docx.py")
            for heading_tok in ("目录", "Acknowledgments", "Acknowledgements"):
                self.assertIn(heading_tok, t2d_mod.LUA_FILTER)
            dummy_tex = tmp_dir / "valid_sample.tex"
            dummy_tex.write_text("\\section{Intro}\n", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                t2d_mod.convert_tex_to_docx(tmp_dir / "missing.tex", tmp_dir / "out.docx")
            with self.assertRaises(FileNotFoundError):
                t2d_mod.convert_tex_to_docx(dummy_tex, tmp_dir / "out.docx", bib_path=tmp_dir / "missing.bib")
            with self.assertRaises(FileNotFoundError):
                t2d_mod.convert_tex_to_docx(dummy_tex, tmp_dir / "out.docx", csl_path=tmp_dir / "missing.csl")
            cli_no_tex = _run([sys.executable, str(scripts_dir / "tex_to_docx.py"), "--tex", str(tmp_dir / "missing.tex")])
            self.assertNotEqual(cli_no_tex.returncode, 0)
            self.assertIn("不存在", cli_no_tex.stderr)
            cli_no_bib = _run(
                [sys.executable, str(scripts_dir / "tex_to_docx.py"), "--tex", str(dummy_tex), "--bib", str(tmp_dir / "missing.bib")]
            )
            self.assertNotEqual(cli_no_bib.returncode, 0)
            self.assertIn("不存在", cli_no_bib.stderr)

            tex_proj = tmp_dir / "t2_check_tex"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tex_proj), "--name", "tex_proj", "--plugins", "report-cn"]).returncode,
                0,
            )
            (tex_proj / "docs" / "figs").mkdir(parents=True, exist_ok=True)
            (tex_proj / "docs" / "figs" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            tex_bytes = (
                b"\xef\xbb\xbf"
                b"\\graphicspath{{figs/}}\n"
                b"% non-utf8 comment byte: \xff\n"
                b"\\section{Intro}\n"
                b"\\begin{figure}\n\\includegraphics{pic.png}\n\\label{fig:ok}\n\\end{figure}\n"
                b"% \\begin{figure}\n% \\end{figure}\n"
                b"\\begin{table}\n\\end{table}\n"
                b"% \\begin{table}\n% \\end{table}\n"
                b"See Figure \\ref{fig:ok}.\n"
            )
            (tex_proj / "docs" / "main.tex").write_bytes(tex_bytes)
            tex_lint = _run([sys.executable, str(tex_proj / "ai_src" / "lint.py"), "--only", "tex", "--tex", "docs/main.tex", "--json"], cwd=tex_proj)
            self.assertEqual(tex_lint.returncode, 0, msg=tex_lint.stdout + tex_lint.stderr)
            tex_lint_data = json.loads(tex_lint.stdout)
            self.assertTrue(tex_lint_data["ok"])
            self.assertTrue(any("图=1, 表=1, 标签=1, 引用=1" in ln for ln in tex_lint_data["logs"]), msg=tex_lint_data["logs"])


if __name__ == "__main__":
    unittest.main()
