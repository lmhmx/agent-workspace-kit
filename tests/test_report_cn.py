#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report-cn 自包含插件（单容器 box 底座扩展、markdown/tex/docx/pptx 检查与 OOXML/OMML 精修脚本）回归测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    PLACEHOLDER_RE,
    PLUGINS_DIR,
    _awkit,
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
            res = _awkit(
                [
                    "init",
                    "--dest",
                    str(dest),
                    "--name",
                    "doc_proj",
                    "--docker",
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
            # 干净的 4 文件项目根目录 + 底座 Dockerfile 通过 ARG BASE_IMAGE 动态继承 + .docker/compose.yml 自动切换 box 底座镜像与字体卷
            root_files = {p.name for p in dest.iterdir() if p.is_file()}
            self.assertEqual(root_files, {".gitattributes", ".gitignore", "AGENTS.md", "README.md"}, f"派生项目根目录存在多余文件: {root_files}")
            self.assertFalse((dest / "compose.yml").exists())
            self.assertFalse((dest / ".env").exists())
            proj_df = (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn(f"ARG BASE_IMAGE=common-ai-base:{series}", proj_df)
            self.assertIn("FROM ${BASE_IMAGE}", proj_df)
            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertNotIn("compose.plugin.yml", compose_txt)
            self.assertIn(f"BASE_IMAGE: common-ai-report:{series}", compose_txt)
            self.assertIn(":/usr/local/share/fonts/hostfonts:ro", compose_txt)

            self.assertTrue((dest / ".docker" / ".env").is_file())
            self.assertIn("HOST_FONTS_DIR=", (dest / ".docker" / ".env").read_text(encoding="utf-8"))
            self.assertFalse((dest / ".awkit" / "manifest.json").exists())

            plug_root = PLUGINS_DIR / "report-cn"
            for rel in (
                "plugin.json",
                "SKILL.md",
                "技术报告写作与自检规范.md",
                "requirements.txt",
                "apt-packages.txt",
                "scripts/render_preview.py",
                "scripts/docx_template.py",
                "scripts/docx_ooxml.py",
                "scripts/docx_polish.py",
                "scripts/tex_to_docx.py",
                "scripts/latex_to_omml.py",
                "checks/terms/general.json",
            ):
                self.assertTrue((plug_root / rel).is_file(), f"缺少 report-cn 插件文件: {rel}")

            self.assertFalse((plug_root / "specs").exists(), "单文件 specs/ 目录应已拍平移除")
            # general.json 已清洗历史/学科特定词，保留通用 AI 套话词
            gen_terms_data = json.loads((plug_root / "checks" / "terms" / "general.json").read_text(encoding="utf-8"))
            all_gen_terms = {t for grp in gen_terms_data.get("categories", {}).values() for t in grp}
            for removed_t in ("容错接管", "全局探索", "均权", "重归一", "内在取舍", "相对消长", "工程可行路径", "补充试验", "早期针对", "原最优解", "联合实测"):
                self.assertNotIn(removed_t, all_gen_terms)
            for kept_t in ("筑底", "赋能", "高度吻合", "本研究"):
                self.assertIn(kept_t, all_gen_terms)
            # 零侵入验证：AGENTS.md 不注入插件内容，由 awkit run --list 动态汇总
            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("# Part A", dest_agents)
            self.assertIn("# Part B", dest_agents)
            self.assertNotIn("common-ai-", dest_agents)
            self.assertTrue((dest / "docs" / "dev" / "技术报告写作与自检规范.md").is_file())

            tools_txt = _awkit(["run", "--list", "--dest", str(dest)]).stdout
            for tool_name in ("check", "docx_template", "docx_polish", "render_preview"):
                self.assertIn(tool_name, tools_txt)
            self.assertNotIn("docx_ooxml", tools_txt)

            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)
            # 无参数调用 check 明确报错
            self.assertEqual(_awkit(["run", "report-cn", "check", "--dest", str(dest)]).returncode, 1)

            rc_cfg_path = dest / "docs" / "dev" / "report_check.json"
            # 1. Markdown：频次阈值 + 白名单 + 硬禁词 + 上下文片段输出 + 学科词不误报
            rc_cfg: dict = {"banned_terms": ["自定义禁词XYZ"], "allowed_terms": ["高度吻合"]}
            rc_cfg_path.write_text(json.dumps(rc_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            ok_md = dest / "docs" / "ok.md"
            ok_md.write_text(
                "# 标题\n\n筑底一次；筑底二次。消融实验、表观参数与重现性正常使用，高度吻合、高度吻合、高度吻合在白名单。\n",
                encoding="utf-8",
            )
            ok_md_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--md", str(ok_md)])
            self.assertEqual(ok_md_res.returncode, 0, msg=ok_md_res.stdout + ok_md_res.stderr)
            self.assertNotIn("[WARN]", ok_md_res.stdout)

            warn_md = dest / "docs" / "warn.md"
            warn_md.write_text("# 标题\n\n第一次筑底，第二次筑底，第三次筑底超限。\n", encoding="utf-8")
            warn_md_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--md", str(warn_md)])
            self.assertEqual(warn_md_res.returncode, 0, msg=warn_md_res.stdout + warn_md_res.stderr)
            self.assertIn("[WARN]", warn_md_res.stdout)
            self.assertIn("共出现 3 次（上限 2", warn_md_res.stdout)
            self.assertIn("【筑底】", warn_md_res.stdout)

            hard_md = dest / "docs" / "hard.md"
            hard_md.write_text("# 标题\n\n此处出现自定义禁词XYZ，误差 1.5e-4。\n", encoding="utf-8")
            hard_md_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--md", str(hard_md)])
            self.assertEqual(hard_md_res.returncode, 1)
            self.assertIn("【自定义禁词XYZ】", hard_md_res.stdout)
            self.assertIn("代码式科学计数法", hard_md_res.stdout)

            # CLI --banned 与 --ai-terms-level 覆盖
            cli_ban_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--banned", "自定义禁词XYZ", "--md", str(hard_md)])
            self.assertEqual(cli_ban_res.returncode, 1)
            self.assertIn("【自定义禁词XYZ】", cli_ban_res.stdout)

            err_md_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--ai-terms-level", "error", "--md", str(warn_md)])
            self.assertEqual(err_md_res.returncode, 1)
            self.assertIn("【筑底】", err_md_res.stdout)

            # 顶层禁止 files 键
            bad_cfg_path = dest / ".awkit" / "tmp" / "bad_rc.json"
            bad_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            bad_cfg_path.write_text(json.dumps({"files": ["docs/ok.md"]}), encoding="utf-8")
            bad_cfg_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(bad_cfg_path), "--json"])
            self.assertEqual(bad_cfg_res.returncode, 1)
            self.assertIn("禁止在顶层设置 'files'", json.loads(bad_cfg_res.stdout)["error"])

            # 2. 多文件 LaTeX (\input) 跨章引用 + 英文引号不误报 + 中文语境引号/子文件/缺图校验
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
            ok_tex_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--tex", str(ok_main)])
            self.assertEqual(ok_tex_res.returncode, 0, msg=ok_tex_res.stdout + ok_tex_res.stderr)
            self.assertIn("裸美元符", ok_tex_res.stdout)

            strict_tex_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--forbid-dollar", "--tex", str(ok_main)])
            self.assertEqual(strict_tex_res.returncode, 1)
            self.assertIn("裸美元符", strict_tex_res.stdout)

            self.assertIn("UserInstallation", (plug_root / "scripts" / "render_preview.py").read_text(encoding="utf-8"))

            bad_tex_dir = dest / "docs" / "tex_bad"
            bad_tex_dir.mkdir(parents=True)
            (bad_tex_dir / "ch1.tex").write_text(
                "\\section{第一章}\n筑底一、筑底二、筑底三。中文错位''。\n\\includegraphics{missing_sub_fig}\n",
                encoding="utf-8",
            )
            bad_main = bad_tex_dir / "main.tex"
            bad_main.write_text("\\input{ch1}\n\\input{no_such_ch}\n", encoding="utf-8")
            bad_tex_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--tex", str(bad_main)])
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
            self.assertEqual(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--docx", str(ok_docx)]).returncode, 0)
            bad_docx_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(rc_cfg_path), "--docx", str(bad_docx)])
            self.assertEqual(bad_docx_res.returncode, 1)
            self.assertIn("U+200B", bad_docx_res.stdout)
            self.assertIn("失效内部超链接", bad_docx_res.stdout)
            self.assertIn("OOXML 子元素顺序违规", bad_docx_res.stdout)
            self.assertIn("非法 tblW pct 值", bad_docx_res.stdout)
            self.assertIn("【自定义禁词XYZ】", bad_docx_res.stdout)
            self.assertIn("T0R1C1", bad_docx_res.stdout)

            # 3b. 一键生成可视化 Word 样式模板并通过 docx_template --check / docx_ooxml / report-cn check 三重校验
            tpl_script = plug_root / "scripts" / "docx_template.py"
            ooxml_script = plug_root / "scripts" / "docx_ooxml.py"
            tpl_docx = dest / "docs" / "templates" / "样式模板.docx"
            self.assertEqual(_run([sys.executable, str(tpl_script)], cwd=dest).returncode, 0)
            self.assertTrue(tpl_docx.is_file())
            self.assertNotEqual(_run([sys.executable, str(tpl_script)], cwd=dest).returncode, 0)
            self.assertEqual(_run([sys.executable, str(tpl_script), "--overwrite"], cwd=dest).returncode, 0)
            chk_tpl_cli = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "--check", str(tpl_docx), "--json"])
            self.assertEqual(chk_tpl_cli.returncode, 0, msg=chk_tpl_cli.stdout + chk_tpl_cli.stderr)
            self.assertTrue(json.loads(chk_tpl_cli.stdout)["ok"])
            bad_tpl_cli = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "--check", str(bad_docx), "--json"])
            self.assertEqual(bad_tpl_cli.returncode, 1)
            self.assertFalse(json.loads(bad_tpl_cli.stdout)["ok"])
            self.assertEqual(_run([sys.executable, str(ooxml_script), "check-template", str(tpl_docx)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(ooxml_script), "audit", str(tpl_docx)]).returncode, 0)
            tpl_chk = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--docx", str(tpl_docx)])
            self.assertEqual(tpl_chk.returncode, 0, msg=tpl_chk.stdout + tpl_chk.stderr)

            # 4. PPTX 正负向（10.5pt 五号字与非整数字号零告警，<10pt 告警）
            ok_pptx = dest / "deliverables" / "ok.pptx"
            ok_slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody>'
                '<a:p><a:r><a:rPr sz="1400"/><a:t>正常幻灯片</a:t></a:r></a:p>'
                '<a:p><a:r><a:rPr sz="1050"/><a:t>五号字说明</a:t></a:r></a:p>'
                "</p:txBody></p:sp></p:spTree></p:cSld>"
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
            ok_pptx_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--pptx", str(ok_pptx), "--json"])
            self.assertEqual(ok_pptx_res.returncode, 0, msg=ok_pptx_res.stdout + ok_pptx_res.stderr)
            self.assertEqual(json.loads(ok_pptx_res.stdout)["warnings"], [])
            bad_pptx_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--pptx", str(bad_pptx)])
            self.assertEqual(bad_pptx_res.returncode, 1)
            self.assertIn("缺失内嵌媒体文件", bad_pptx_res.stdout)
            self.assertIn("小于 10pt", bad_pptx_res.stdout)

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
                _awkit(["init", "--dest", str(proj_root), "--name", "proj_root", "--plugins", "report-cn"]).returncode,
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
                _awkit(["init", "--dest", str(dest), "--name", "rep_fix", "--plugins", "report-cn"]).returncode,
                0,
            )
            plug_root = PLUGINS_DIR / "report-cn"

            ooxml = _load_module("docx_ooxml_fix", plug_root / "scripts" / "docx_ooxml.py")
            polish = _load_module("docx_polish_fix", plug_root / "scripts" / "docx_polish.py")
            omml = _load_module("omml_fix", plug_root / "scripts" / "latex_to_omml.py")

            tex_p = dest / "docs" / "comment_ok.tex"
            tex_p.write_text(
                "\\section{概述}\n正文百分比 10\\% 正常。 % 行尾注释里的 $x$ 与 1.5e-4 以及 筑底筑底筑底 不应误报\n",
                encoding="utf-8",
            )
            tex_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--tex", str(tex_p), "--json"])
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
            self.assertEqual(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--docx", str(out_docx)]).returncode, 0)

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
            self.assertEqual(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--tex", str(main_tex)]).returncode, 0)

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
            pptx_json = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--pptx", str(pptx_p), "--json"]).stdout)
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
                _awkit(["init", "--dest", str(tex_proj), "--name", "tex_proj", "--plugins", "report-cn"]).returncode,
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
            tex_lint = _awkit(["run", "report-cn", "check", "--dest", str(tex_proj), "--", "--only", "tex", "--tex", "docs/main.tex", "--json"])
            self.assertEqual(tex_lint.returncode, 0, msg=tex_lint.stdout + tex_lint.stderr)
            tex_lint_data = json.loads(tex_lint.stdout)
            self.assertTrue(tex_lint_data["ok"])
            self.assertTrue(any("图=1, 表=1, 标签=1, 引用=1" in ln for ln in tex_lint_data["logs"]), msg=tex_lint_data["logs"])

    def test_report_cn_scripts_ooxml_polish_template_and_omml_regressions(self) -> None:
        scripts_dir = PLUGINS_DIR / "report-cn" / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))

        ooxml = _load_module("docx_ooxml_reg", scripts_dir / "docx_ooxml.py")
        polish = _load_module("docx_polish_reg", scripts_dir / "docx_polish.py")
        t2d = _load_module("tex_to_docx_reg", scripts_dir / "tex_to_docx.py")
        rp = _load_module("render_preview_reg", scripts_dir / "render_preview.py")
        dt = _load_module("docx_template_reg", scripts_dir / "docx_template.py")
        omml = _load_module("latex_to_omml_reg", scripts_dir / "latex_to_omml.py")

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) docx_polish.py + docx_ooxml.py 综合回归：
            #    - OMML <m:r><m:rPr>...<w:rPr>...</m:r> 与 DrawingML <a:rPr><a:cs/><a:rtl/></a:rPr> 不误报且不被 finalize_docx 重排破坏
            #    - 自闭合 <Relationships .../> 与 <Types .../>
            #    - 非 SDT TOCHeading + TOC1/TOC2 分节符落点（置于目录项之后、正文标题之前，且 TOCHeading 自身带 pageBreakBefore）
            #    - 合并单元格 gridSpan 表列数计算与 tblGrid 顺序
            #    - 表格单元格内 <m:oMathPara> 不计入正文公式编号
            #    - 跨 <w:t> run 的 "等" + "." -> "et al."（不产生 "et al.."）
            raw_docx = tmp_dir / "polish_reg_raw.docx"
            out_docx = tmp_dir / "polish_reg_out.docx"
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
                '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="TOCHeading"><w:name w:val="TOC Heading"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="TOC2"><w:name w:val="toc 2"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Bibliography"><w:name w:val="Bibliography"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="MTDisplayEquation"><w:name w:val="MTDisplayEquation"/></w:style>'
                "</w:styles>"
            )
            doc_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                "<w:body>"
                '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>报告题目</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="TOCHeading"/></w:pPr><w:r><w:t>目录</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="TOC2"/></w:pPr><w:r><w:t>1.1 背景</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>1.1 背景</w:t></w:r></w:p>'
                '<w:p><m:oMath><m:r><m:rPr><m:sty m:val="p"/></m:rPr><w:rPr><w:b/></w:rPr><m:t>x</m:t></m:r></m:oMath></w:p>'
                '<w:p><w:r><w:drawing><a:rPr><a:cs typeface="Arial"/><a:rtl/></a:rPr></w:drawing></w:r></w:p>'
                "<w:tbl><w:tblPr/>"
                '<w:tr><w:tc><w:tcPr><w:gridSpan w:val="4"/></w:tcPr><w:p><w:r><w:t>总表头</w:t></w:r></w:p></w:tc></w:tr>'
                '<w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
                "<w:p><m:oMathPara><m:oMath><m:r><m:t>t</m:t></m:r></m:oMath></m:oMathPara></w:p></w:tc>"
                '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>数值</w:t></w:r></w:p></w:tc></w:tr>'
                "</w:tbl>"
                "<w:p><m:oMathPara><m:oMath><m:r><m:t>E=mc^2</m:t></m:r></m:oMath></m:oMathPara></w:p>"
                '<w:p><w:pPr><w:pStyle w:val="Bibliography"/></w:pPr>'
                "<w:r><w:t>SMITH J, DOE A, 等</w:t></w:r><w:r><w:t>. Deep Learning</w:t></w:r></w:p>"
                "<w:sectPr/>"
                "</w:body></w:document>"
            )
            self_closing_rels = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
            )
            with zipfile.ZipFile(raw_docx, "w") as zf:
                zf.writestr("[Content_Types].xml", content_types)
                zf.writestr("word/styles.xml", styles_xml)
                zf.writestr("word/document.xml", doc_xml)
                zf.writestr("word/_rels/document.xml.rels", self_closing_rels)

            self.assertEqual(ooxml.audit_ooxml(raw_docx), [])
            stats = polish.finalize_docx(raw_docx, out_docx)
            self.assertEqual(ooxml.audit_ooxml(out_docx), [])
            self.assertEqual(stats["equations"], 1)
            self.assertEqual(stats["bib_etal_fixed"], 1)

            with zipfile.ZipFile(out_docx) as zout:
                out_doc = ET.fromstring(zout.read("word/document.xml"))
                out_rels = ET.fromstring(zout.read("word/_rels/document.xml.rels"))
                out_doc_txt = zout.read("word/document.xml").decode("utf-8")

            # 自闭合 <Relationships .../> 被正确展开并注册 3 个页脚关系
            rel_targets = {el.attrib.get("Target") for el in out_rels}
            self.assertTrue({"footer_cover.xml", "footer_toc.xml", "footer_body.xml"}.issubset(rel_targets), msg=rel_targets)
            # 自闭合 <Types .../> 同样支持 _add_footer
            sc_data = {
                "word/_rels/document.xml.rels": self_closing_rels.encode("utf-8"),
                "[Content_Types].xml": b'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            }
            polish._add_footer(sc_data, "word/footer_sc.xml", "rId200", page_field=True)
            ET.fromstring(sc_data["word/_rels/document.xml.rels"])
            ET.fromstring(sc_data["[Content_Types].xml"])
            self.assertIn(b"/word/footer_sc.xml", sc_data["[Content_Types].xml"])

            # DrawingML <a:rPr><a:cs/><a:rtl/></a:rPr> 顺序完整保留不被损坏
            arpr = out_doc.find(f".//{A}rPr")
            self.assertIsNotNone(arpr)
            assert arpr is not None
            self.assertEqual([ch.tag for ch in arpr], [f"{A}cs", f"{A}rtl"])

            # 非 SDT 目录分节符落点在 TOC2 之后、Heading1 之前，且 TOCHeading 自身带 pageBreakBefore
            body = out_doc.find(f"{W}body")
            assert body is not None
            body_kids = list(body)
            idx_toc_h = next(i for i, el in enumerate(body_kids) if el.tag == f"{W}p" and polish._pstyle(el) == "TOCHeading")
            idx_toc2 = next(i for i, el in enumerate(body_kids) if el.tag == f"{W}p" and polish._pstyle(el) == "TOC2")
            idx_h1 = next(i for i, el in enumerate(body_kids) if el.tag == f"{W}p" and polish._pstyle(el) == "Heading1")
            toc_sect_idx = next(
                i
                for i, el in enumerate(body_kids)
                if el.tag == f"{W}p" and el.find(f"{W}pPr/{W}sectPr/{W}pgNumType[@{W}fmt='lowerRoman']") is not None
            )
            self.assertGreater(toc_sect_idx, idx_toc2)
            self.assertLess(toc_sect_idx, idx_h1)
            self.assertIsNotNone(body_kids[idx_toc_h].find(f"{W}pPr/{W}pageBreakBefore"))

            # gridSpan 合并表格补齐 4 列 tblGrid 且紧随 tblPr
            tbl = out_doc.find(f".//{W}tbl")
            assert tbl is not None
            tbl_kids = [ch.tag for ch in tbl]
            self.assertEqual(tbl_kids[:2], [f"{W}tblPr", f"{W}tblGrid"])
            grid = tbl.find(f"{W}tblGrid")
            assert grid is not None
            self.assertEqual(len(grid.findall(f"{W}gridCol")), 4)
            # 表格内公式未编号，正文公式编号为 (1.1.1)
            self.assertNotIn("(1.1.1)", "".join(t.text or "" for t in tbl.iter(f"{W}t")))
            self.assertIn("(1.1.1)", out_doc_txt)
            self.assertNotIn("(1.1.2)", out_doc_txt)

            # 跨 run "等" + "." -> "et al."（无双点 "et al.."）
            bib_p = next(p for p in body.findall(f"{W}p") if polish._pstyle(p) == "Bibliography")
            bib_txt = "".join(t.text or "" for t in bib_p.iter(f"{W}t"))
            self.assertEqual(bib_txt, "SMITH J, DOE A, et al. Deep Learning")
            self.assertNotIn("et al..", out_doc_txt)

            # 2) docx_template.py 样式值与嵌套 docs/AGENTS.md 不劫持 _resolve_project_root + LUA_FILTER 检查
            tpl_out = tmp_dir / "tpl_reg.docx"
            self.assertEqual(_run([sys.executable, str(scripts_dir / "docx_template.py"), "--out", str(tpl_out)]).returncode, 0)
            with zipfile.ZipFile(tpl_out) as ztpl:
                tpl_styles = ET.fromstring(ztpl.read("word/styles.xml"))
            bib_st = next(s for s in tpl_styles.findall(f".//{W}style") if s.get(f"{W}styleId") == "Bibliography")
            bib_ind = bib_st.find(f"{W}pPr/{W}ind")
            self.assertIsNotNone(bib_ind)
            assert bib_ind is not None
            self.assertEqual(bib_ind.get(f"{W}left"), "480")
            norm_st = next(s for s in tpl_styles.findall(f".//{W}style") if s.get(f"{W}styleId") == "Normal")
            norm_ind = norm_st.find(f"{W}pPr/{W}ind")
            self.assertIsNotNone(norm_ind)
            assert norm_ind is not None
            self.assertEqual(norm_ind.get(f"{W}firstLine"), "480")

            nested_root = tmp_dir / "nested_root_proj"
            (nested_root / ".awkit").mkdir(parents=True)
            (nested_root / "AGENTS.md").write_text("# root agents\n", encoding="utf-8")
            (nested_root / "docs" / "sub").mkdir(parents=True)
            (nested_root / "docs" / "AGENTS.md").write_text("# nested docs agents\n", encoding="utf-8")
            deep_tex = nested_root / "docs" / "sub" / "main.tex"
            deep_tex.write_text("\\section{测试}\n", encoding="utf-8")
            self.assertEqual(t2d._resolve_project_root(deep_tex), nested_root.resolve())
            self.assertEqual(rp._resolve_project_root(deep_tex), nested_root.resolve())
            self.assertEqual(dt._resolve_project_root(deep_tex), nested_root.resolve())

            for lua_tok in (
                "reference_numbers[b.identifier] = sec_num",
                '"BulletList"',
                '"OrderedList"',
                '"DefinitionList"',
                '"Plain"',
                '"Emph"',
                '"Strong"',
            ):
                self.assertIn(lua_tok, t2d.LUA_FILTER)

            # 3) latex_to_omml.py：% 注释与空行剥离、$$ 独立成行、--color "#1A1A1A" 归一、多 <m:oMath> 保留
            self.assertEqual(
                omml._sanitize_latex_math("a + b % inline comment\n\n  c \\% d % trailing\n  \n"),
                "a + b\nc \\% d",
            )
            self.assertEqual(omml._normalize_hex_color("#1a1a1a"), "1A1A1A")
            with self.assertRaises(ValueError):
                omml._normalize_hex_color("#GGGGGG")
            bad_col_cli = _run([sys.executable, str(scripts_dir / "latex_to_omml.py"), "--latex", "x", "--color", "#BAD"])
            self.assertEqual(bad_col_cli.returncode, 1)

            captured_md: list[str] = []

            def _fake_pandoc(cmd, **_kwargs):
                md_in = Path(cmd[1])
                captured_md.append(md_in.read_text(encoding="utf-8"))
                out_idx = cmd.index("-o") + 1
                out_p = Path(cmd[out_idx])
                mock_doc = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                    "<w:body>"
                    "<w:p><w:r><w:t>KEYIDX:0</w:t></w:r></w:p>"
                    "<w:p><m:oMathPara>"
                    "<m:oMath><m:r><m:t>x=1</m:t></m:r></m:oMath>"
                    "<m:oMath><m:r><m:t>y=2</m:t></m:r></m:oMath>"
                    "</m:oMathPara></w:p>"
                    "</w:body></w:document>"
                )
                with zipfile.ZipFile(out_p, "w") as zf:
                    zf.writestr("word/document.xml", mock_doc)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(omml.subprocess, "run", side_effect=_fake_pandoc):
                om_map = omml.build_omml_via_pandoc({"multi": "x = 1 % c1\n\ny = 2 % c2"}, pandoc_exe="fake-pandoc")

            self.assertEqual(len(captured_md), 1)
            self.assertIn("\n$$\nx = 1\ny = 2\n$$\n", captured_md[0])
            self.assertNotIn("% c1", captured_md[0])
            self.assertEqual(om_map["multi"].tag, f"{M}oMathPara")
            self.assertEqual(len(om_map["multi"].findall(f"{M}oMath")), 2)

            ap_xml = omml.strip_w_and_inject_arpr(om_map["multi"], 12, color="#1a1a1a")
            self.assertIn('val="1A1A1A"', ap_xml)
            self.assertIn("x=1", ap_xml)
            self.assertIn("y=2", ap_xml)
            self.assertEqual(ap_xml.count("<m:oMath>"), 2)

    def test_report_cn_checks_tex_markdown_pptx_docx_regressions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "checks_reg"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "checks_reg", "--plugins", "report-cn"]).returncode,
                0,
            )

            # 1) check_tex.py：含点文件主干 sec1.1 / fig1.1、多行 \graphicspath、\\% 注释、\section[short]{long}、嵌套 \qty、标题内 $f(t)$
            tex_dir = dest / "docs" / "tex_reg"
            (tex_dir / "figs").mkdir(parents=True)
            (tex_dir / "extra_figs").mkdir(parents=True)
            (tex_dir / "extra_figs" / "fig1.1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (tex_dir / "sec1.1.tex").write_text(
                "\\section[短标题(含括号)]{长标题正常}\n"
                "\\subsection{函数 $f(t)$ 特性}\n"
                "参数速率为 \\qty{1.5e-4}{m\\cdot s^{-1}}，表格行末尾 a & b \\\\% 1.5e-4 筑底筑底筑底\n"
                "\\includegraphics{fig1.1}\n",
                encoding="utf-8",
            )
            main_ok = tex_dir / "main.tex"
            main_ok.write_text(
                "\\graphicspath{\n  {figs/}\n  {extra_figs/}\n}\n"
                "\\input{sec1.1}\n",
                encoding="utf-8",
            )
            tex_ok = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "tex", "--tex", str(main_ok), "--json"])
            self.assertEqual(tex_ok.returncode, 0, msg=tex_ok.stdout + tex_ok.stderr)
            tex_ok_data = json.loads(tex_ok.stdout)
            self.assertTrue(tex_ok_data["ok"], msg=tex_ok_data)
            self.assertEqual(tex_ok_data["issues"], [], msg=tex_ok_data)

            # 5 项个人排版偏好降级为 WARN（不阻断），裸美元符仍为 WARN
            style_tex = tex_dir / "style_warn.tex"
            style_tex.write_text(
                "\\chapter{绪论}\n"
                "\\section[短标题]{长标题（含中文括号）}\n"
                "\\subsection{子节}\n"
                "\\subsubsection{唯一子节}\n"
                "\\caption{工况对比（单位：MPa）}\n"
                "尺寸 3×3，中文---破折号，换行后裸美元符 \\\\$x$\n",
                encoding="utf-8",
            )
            tex_style = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "tex", "--tex", str(style_tex), "--json"])
            self.assertEqual(tex_style.returncode, 0, msg=tex_style.stdout + tex_style.stderr)
            tex_style_data = json.loads(tex_style.stdout)
            self.assertTrue(tex_style_data["ok"])
            self.assertEqual(tex_style_data["issues"], [])
            for expected_warn in ("小节标题含括号", "图表题注含中文括号", "独生子四级标题", "Unicode 乘号", "中文正文破折号", "裸美元符"):
                self.assertTrue(any(expected_warn in w for w in tex_style_data["warnings"]), msg=(expected_warn, tex_style_data["warnings"]))

            # 硬故障红线仍阻断（verbatim、负空格 \!、科学计数法）
            hard_tex = tex_dir / "hard_redline.tex"
            hard_tex.write_text(
                "\\section{红线}\n"
                "\\begin{verbatim}\ncode\n\\end{verbatim}\n"
                "公式 \\! 间距与 1.5e-4 数值。\n",
                encoding="utf-8",
            )
            tex_hard = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "tex", "--tex", str(hard_tex), "--json"])
            self.assertEqual(tex_hard.returncode, 1, msg=tex_hard.stdout + tex_hard.stderr)
            tex_hard_data = json.loads(tex_hard.stdout)
            for expected_iss in ("verbatim", "负空格", "代码式科学计数法"):
                self.assertTrue(any(expected_iss in iss for iss in tex_hard_data["issues"]), msg=(expected_iss, tex_hard_data["issues"]))

            # 2) check_markdown.py：文风节奏默认关闭，开启 --prose-style 或 JSON 配置生效；孤立“研究”已彻底移除
            md_bold = dest / "docs" / "bold_prose.md"
            md_bold.write_text(
                "# 标题\n\n**结论**：这里包含（第一）（第二）（第三）（第四）四对括号，研究通过该方法验证。\n",
                encoding="utf-8",
            )
            md_default_res = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--md", str(md_bold), "--json"]).stdout)
            self.assertTrue(md_default_res["ok"])
            self.assertEqual(md_default_res["warnings"], [])

            md_bold_res = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--prose-style", "--md", str(md_bold), "--json"]).stdout)
            self.assertTrue(md_bold_res["ok"])
            self.assertTrue(any("中文括号串烧" in w for w in md_bold_res["warnings"]), msg=md_bold_res["warnings"])
            self.assertFalse(any("孤立“研究”" in w for w in md_bold_res["warnings"]), msg=md_bold_res["warnings"])

            # 通过显式 --config JSON 指定 markdown.files
            md_cfg_fp = dest / "docs" / "dev" / "md_cfg.json"
            md_cfg_fp.write_text(json.dumps({"check_prose_style": True, "markdown": {"files": ["docs/bold_prose.md"]}}), encoding="utf-8")
            md_cfg_res = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--config", str(md_cfg_fp), "--json"]).stdout)
            self.assertTrue(md_cfg_res["ok"])
            self.assertTrue(any("中文括号串烧" in w for w in md_cfg_res["warnings"]), msg=md_cfg_res["warnings"])

            md_bt = dest / "docs" / "backticks.md"
            md_bt.write_text(
                "# 标题\n\n"
                "双反引号行内代码 ``1.5e-4`` 不误报。\n\n"
                "行内 ```code``` 不得开启围栏静音后文。\n\n"
                "后文误差 2.5e-3 必须拦截。\n",
                encoding="utf-8",
            )
            md_bt_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--md", str(md_bt), "--json"])
            self.assertEqual(md_bt_res.returncode, 1, msg=md_bt_res.stdout + md_bt_res.stderr)
            md_bt_data = json.loads(md_bt_res.stdout)
            self.assertTrue(any("代码式科学计数法" in iss and "L[7]" in iss for iss in md_bt_data["issues"]), msg=md_bt_data["issues"])

            # 3) check_pptx.py：./slides/slide1.xml 路径规范化 + OMML <m:t> 扫描（捕获 U+200B 与科学计数法）
            pptx_norm = dest / "deliverables" / "rel_norm.pptx"
            pptx_omml = dest / "deliverables" / "omml_bad.pptx"
            ct_pptx = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
                '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                "</Types>"
            )
            pres_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
                "</p:presentation>"
            )
            pres_rels_dot = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                'Target="./slides/slide1.xml"/>'
                "</Relationships>"
            )
            clean_slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:rPr sz="1400"/><a:t>路径归一正常</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>'
                "</p:sld>"
            )
            omml_bad_slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p>'
                "<m:oMath><m:r><m:t>1.5e-4\u200b</m:t></m:r></m:oMath>"
                "</a:p></p:txBody></p:sp></p:spTree></p:cSld>"
                "</p:sld>"
            )
            for out_p, sld_xml in ((pptx_norm, clean_slide), (pptx_omml, omml_bad_slide)):
                out_p.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(out_p, "w") as zf:
                    zf.writestr("[Content_Types].xml", ct_pptx)
                    zf.writestr("ppt/presentation.xml", pres_xml)
                    zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels_dot)
                    zf.writestr("ppt/slides/slide1.xml", sld_xml)

            pptx_norm_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "pptx", "--pptx", str(pptx_norm), "--json"])
            self.assertEqual(pptx_norm_res.returncode, 0, msg=pptx_norm_res.stdout + pptx_norm_res.stderr)
            self.assertTrue(json.loads(pptx_norm_res.stdout)["ok"])

            pptx_omml_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "pptx", "--pptx", str(pptx_omml), "--json"])
            self.assertEqual(pptx_omml_res.returncode, 1, msg=pptx_omml_res.stdout + pptx_omml_res.stderr)
            pptx_omml_data = json.loads(pptx_omml_res.stdout)
            self.assertTrue(any("代码式科学计数法" in iss for iss in pptx_omml_data["issues"]), msg=pptx_omml_data["issues"])
            self.assertTrue(any("U+200B" in iss for iss in pptx_omml_data["issues"]), msg=pptx_omml_data["issues"])

            # 4) check_docx.py：OMML/DrawingML、纯图表格、含空单元格非空表均零误报；空白占位表与 H1/H2 重复编号阻断
            docx_clean = dest / "deliverables" / "ns_tbl_ok.docx"
            _build_docx(
                docx_clean,
                '<w:p><m:oMath><m:r><m:rPr><m:sty m:val="p"/></m:rPr><w:rPr><w:b/></w:rPr><m:t>x</m:t></m:r></m:oMath></w:p>'
                '<w:p><w:r><w:drawing><a:rPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:cs typeface="Arial"/><a:rtl/></a:rPr></w:drawing></w:r></w:p>'
                '<w:tbl><w:tr><w:tc><w:p><w:r><w:drawing>'
                '<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><wp:extent cx="1000000" cy="1000000"/></wp:inline>'
                "</w:drawing></w:r></w:p></w:tc></w:tr></w:tbl>"
                "<w:tbl>"
                '<w:tr><w:tc><w:p><w:r><w:t>非空单元格</w:t></w:r></w:p></w:tc>'
                "<w:tc><w:p/></w:tc></w:tr>"
                "</w:tbl>",
            )
            docx_clean_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "docx", "--docx", str(docx_clean), "--json"])
            self.assertEqual(docx_clean_res.returncode, 0, msg=docx_clean_res.stdout + docx_clean_res.stderr)
            docx_clean_data = json.loads(docx_clean_res.stdout)
            self.assertTrue(docx_clean_data["ok"], msg=docx_clean_data)
            self.assertEqual(docx_clean_data["issues"], [], msg=docx_clean_data)
            self.assertEqual(docx_clean_data["warnings"], [], msg=docx_clean_data)

            docx_dup = dest / "deliverables" / "dup_h1_h2_empty_tbl.docx"
            dup_ct = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                "</Types>"
            )
            dup_styles = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
                "</w:styles>"
            )
            dup_doc = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body>"
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>1 1 重复章标题</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>1.1 1.1 重复节标题</w:t></w:r></w:p>'
                "<w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>"
                "</w:body></w:document>"
            )
            docx_dup.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(docx_dup, "w") as zf:
                zf.writestr("[Content_Types].xml", dup_ct)
                zf.writestr("word/styles.xml", dup_styles)
                zf.writestr("word/document.xml", dup_doc)
            docx_dup_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "docx", "--docx", str(docx_dup), "--json"])
            self.assertEqual(docx_dup_res.returncode, 1, msg=docx_dup_res.stdout + docx_dup_res.stderr)
            docx_dup_data = json.loads(docx_dup_res.stdout)
            self.assertTrue(any("标题含重复编号前缀" in iss and "heading 1" in iss and "heading 2" in iss for iss in docx_dup_data["issues"]), msg=docx_dup_data["issues"])
            self.assertTrue(any("空白占位表" in iss for iss in docx_dup_data["issues"]), msg=docx_dup_data["issues"])

            # 5) results/ 时间戳滞后提醒默认关闭，开启 --check-freshness 后生效，刷新文档后零告警
            import os
            import time

            rep_md = dest / "docs" / "fresh_check.md"
            rep_md.write_text("# 技术报告\n\n基准误差为 1.2%。\n", encoding="utf-8")
            res_old = dest / "results" / "a_older.json"
            res_json = dest / "results" / "z_bench.json"
            res_json.parent.mkdir(parents=True, exist_ok=True)
            res_old.write_text('{"err": 1.1}\n', encoding="utf-8")
            res_json.write_text('{"err": 0.9}\n', encoding="utf-8")
            now_ts = time.time()
            os.utime(rep_md, (now_ts - 60, now_ts - 60))
            os.utime(res_old, (now_ts - 20, now_ts - 20))
            os.utime(res_json, (now_ts, now_ts))

            default_stale = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--md", str(rep_md), "--json"]).stdout)
            self.assertTrue(default_stale["ok"])
            self.assertEqual(default_stale["warnings"], [])

            stale_lint = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--check-freshness", "--md", str(rep_md), "--json"]).stdout)
            self.assertTrue(stale_lint["ok"])
            self.assertTrue(any("results/z_bench.json" in w for w in stale_lint["warnings"]), msg=stale_lint["warnings"])

            os.utime(rep_md, (now_ts + 5, now_ts + 5))
            fresh_lint = json.loads(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--only", "markdown", "--check-freshness", "--md", str(rep_md), "--json"]).stdout)
            self.assertEqual(fresh_lint["warnings"], [])

    def test_plugin_modular_steps_cli_aliases_and_json(self) -> None:
        """回归验证 docx_polish 分步开关、render_preview 页码解析与多脚本 -o/--json 统一接口。"""
        with tempfile.TemporaryDirectory(prefix="kit_modular_cli_") as td:
            root = Path(td)
            dest = root / "proj"
            r = _awkit(["init", "--dest", str(dest), "--name", "mod_cli", "--plugins", "report-cn,sci-compute"])
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)

            # 1) docx_polish --list-steps --json 与 --only/--skip 校验
            list_res = _awkit(["run", "report-cn", "docx_polish", "--", "--list-steps", "--json"], cwd=dest)
            self.assertEqual(list_res.returncode, 0, msg=list_res.stdout + list_res.stderr)
            steps_data = json.loads(list_res.stdout)
            self.assertTrue(steps_data["ok"])
            self.assertIn("table", steps_data["steps"])
            self.assertIn("page", steps_data["steps"])

            # 2) docx_template 支持 -o 别名与 --json；docx_ooxml 支持 --json
            tpl_out = dest / "docs" / "templates" / "custom_tpl.docx"
            tpl_res = _awkit(
                ["run", "report-cn", "docx_template", "--", "-o", str(tpl_out), "--title", "模块化测试", "--json"],
                cwd=dest,
            )
            self.assertEqual(tpl_res.returncode, 0, msg=tpl_res.stdout + tpl_res.stderr)
            tpl_json = json.loads(tpl_res.stdout)
            self.assertTrue(tpl_json["ok"])
            self.assertTrue(tpl_out.is_file())

            chk_res = _awkit(["run", "report-cn", "docx_ooxml", "--", "check-template", str(tpl_out), "--json"], cwd=dest)
            self.assertEqual(chk_res.returncode, 0, msg=chk_res.stdout + chk_res.stderr)
            self.assertTrue(json.loads(chk_res.stdout)["ok"])

            aud_res = _awkit(["run", "report-cn", "docx_ooxml", "--", "audit", str(tpl_out), "--json"], cwd=dest)
            self.assertEqual(aud_res.returncode, 0, msg=aud_res.stdout + aud_res.stderr)
            self.assertTrue(json.loads(aud_res.stdout)["ok"])

            # 3) docx_polish --skip table,page --json 成功，未知步骤 fail-closed 返回 1
            pol_out = dest / ".awkit" / "tmp" / "polished.docx"
            pol_res = _awkit(
                ["run", "report-cn", "docx_polish", "--", str(tpl_out), "-o", str(pol_out), "--skip", "table,page", "--json"],
                cwd=dest,
            )
            self.assertEqual(pol_res.returncode, 0, msg=pol_res.stdout + pol_res.stderr)
            pol_json = json.loads(pol_res.stdout)
            self.assertTrue(pol_json["ok"], msg=pol_json)
            self.assertNotIn("table", pol_json["steps"])
            self.assertNotIn("page", pol_json["steps"])
            self.assertIn("zwsp", pol_json["steps"])

            bad_step = _awkit(
                ["run", "report-cn", "docx_polish", "--", str(tpl_out), "--only", "nonexistent_step", "--json"],
                cwd=dest,
            )
            self.assertEqual(bad_step.returncode, 1)
            self.assertFalse(json.loads(bad_step.stdout)["ok"])

            # 4) render_preview.parse_page_ranges 合法与非法范围
            import importlib.util

            rp_path = PLUGINS_DIR / "report-cn" / "scripts" / "render_preview.py"
            spec = importlib.util.spec_from_file_location("_rp_test_mod", rp_path)
            assert spec is not None and spec.loader is not None
            rp_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(rp_mod)
            self.assertEqual(rp_mod.parse_page_ranges("1-3,5,8-10"), [(1, 3), (5, 5), (8, 10)])
            self.assertEqual(rp_mod.parse_page_ranges(None), [])
            with self.assertRaises(ValueError):
                rp_mod.parse_page_ranges("5-2")
            with self.assertRaises(ValueError):
                rp_mod.parse_page_ranges("0")

            # 5) sci-compute provenance stamp --json
            res_fp = dest / "results" / "bench.json"
            res_fp.parent.mkdir(parents=True, exist_ok=True)
            res_fp.write_text('{"score": 0.99}\n', encoding="utf-8")
            st_res = _awkit(
                ["run", "sci-compute", "provenance", "--", "stamp", str(res_fp), "--note", "模块化测试", "--json"],
                cwd=dest,
            )
            self.assertEqual(st_res.returncode, 0, msg=st_res.stdout + st_res.stderr)
            st_json = json.loads(st_res.stdout)
            self.assertTrue(st_json["ok"])
            self.assertEqual(st_json["_meta"]["note"], "模块化测试")

            # 6) 工具纯 CLI 显式传参，awkit brief 展示工具索引（不含 docx_ooxml）
            brief_txt = _awkit(["brief", "--dest", str(dest)], cwd=dest)
            self.assertEqual(brief_txt.returncode, 0, msg=brief_txt.stdout + brief_txt.stderr)
            self.assertIn("[可用插件工具 (awkit run <plugin> <tool>)]", brief_txt.stdout)
            self.assertIn("report-cn: ", brief_txt.stdout)
            self.assertNotIn("config:", brief_txt.stdout)

            brief_js = _awkit(["brief", "--dest", str(dest), "--json"], cwd=dest)
            self.assertEqual(brief_js.returncode, 0, msg=brief_js.stdout + brief_js.stderr)
            brief_data = json.loads(brief_js.stdout)
            rc_entry = next(p for p in brief_data["plugins"] if p["id"] == "report-cn")
            self.assertNotIn("config_keys", rc_entry)
            self.assertIn("check", rc_entry["tools"])
            self.assertIn("docx_polish", rc_entry["tools"])
            self.assertNotIn("docx_ooxml", rc_entry["tools"])

            # docx_template 显式 --title/--org 生效
            tpl_cli_out = dest / ".awkit" / "tmp" / "style_cli.docx"
            tpl_cli = _awkit(
                ["run", "report-cn", "docx_template", "--", "-o", str(tpl_cli_out), "--title", "显式报告标题", "--org", "显式单位", "--json"],
                cwd=dest,
            )
            self.assertEqual(tpl_cli.returncode, 0, msg=tpl_cli.stdout + tpl_cli.stderr)
            with zipfile.ZipFile(tpl_cli_out, "r") as zf:
                doc_xml = zf.read("word/document.xml").decode("utf-8")
            self.assertIn("显式报告标题", doc_xml)
            self.assertIn("显式单位", doc_xml)

            # 7) tex_to_docx --json 缺失输入与输出冲突返回结构化 {ok: false, error} 且无 stdout 污染
            miss_tex = _awkit(["run", "report-cn", "tex_to_docx", "--", "--tex", str(dest / "missing.tex"), "--json"], cwd=dest)
            self.assertEqual(miss_tex.returncode, 1)
            self.assertFalse(json.loads(miss_tex.stdout)["ok"])

            dummy_tex = dest / "docs" / "dummy.tex"
            dummy_tex.write_text("\\documentclass{article}\\begin{document}hi\\end{document}\n", encoding="utf-8")
            existing_out = dest / "docs" / "exists.docx"
            existing_out.write_bytes(b"PK")
            dup_tex = _awkit(
                ["run", "report-cn", "tex_to_docx", "--", "--tex", str(dummy_tex), "-o", str(existing_out), "--json"],
                cwd=dest,
            )
            self.assertEqual(dup_tex.returncode, 1)
            self.assertFalse(json.loads(dup_tex.stdout)["ok"])

    def test_render_preview_libreoffice_lookup(self) -> None:
        import importlib.util
        from unittest import mock

        rp_path = PLUGINS_DIR / "report-cn" / "scripts" / "render_preview.py"
        spec = importlib.util.spec_from_file_location("render_preview_test_mod", rp_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with mock.patch.object(mod.shutil, "which", side_effect=lambda name: "C:/LO/soffice.exe" if name == "soffice" else None):
            self.assertEqual(mod._find_libreoffice(), "C:/LO/soffice.exe")

        with mock.patch.object(mod.shutil, "which", side_effect=lambda name: "/usr/bin/libreoffice" if name == "libreoffice" else None):
            self.assertEqual(mod._find_libreoffice(), "/usr/bin/libreoffice")

        with mock.patch.object(mod.shutil, "which", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                mod._find_libreoffice()
            self.assertIn("soffice", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
