#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板外层治理、通用底座、能力包派生与模块化质检纯标准库回归测试（零 Docker 依赖）。"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
PACKS_DIR = REPO_ROOT / "packs"
CREATE_SCRIPT = REPO_ROOT / "scripts" / "create_project.py"
UPGRADE_SCRIPT = REPO_ROOT / "scripts" / "upgrade_project.py"
LOG_TOOL = PACKS_DIR / "changelog" / "scripts" / "log_tool.py"
TASK_TOOL = PACKS_DIR / "parallel" / "scripts" / "task_ctl.py"
LINT_TOOL = TEMPLATE_DIR / "ai_src" / "lint.py"


def _tpl_version_and_series() -> tuple[str, str]:
    txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"> \*\*模板基线\*\* 🔒：`v(\d+\.\d+\.\d+)`", txt)
    assert m is not None, "无法解析 template/AGENTS.md 版本号"
    ver = m.group(1)
    return ver, ".".join(ver.split(".")[:2])

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
PLACEHOLDER_RE = re.compile(
    r"\{\{(?:PROJECT_NAME|CONTAINER_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|BASE_IMAGE|PACKS)\}\}|<!--\s*PACK:[A-Z0-9_]+\s*-->|#\s*PACK:(?:SERVICES|VOLUMES)\b"
)


def _run(
    cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )


def _check_md_links(md_path: Path) -> list[str]:
    raw = md_path.read_text(encoding="utf-8")
    cleaned = re.sub(r"```[\s\S]*?```", "", raw)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
    broken: list[str] = []
    for m in LINK_RE.finditer(cleaned):
        rel = m.group(1).strip()
        if not rel or rel.startswith(("http://", "https://", "mailto:", "#")) or "<" in rel:
            continue
        if not (md_path.parent / rel).resolve().exists():
            broken.append(rel)
    return broken


def _build_docx(path: Path, body_xml: str) -> None:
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
        "</w:styles>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        f"<w:body>{body_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", doc_xml)


def _build_pptx(path: Path, slide_xml: str, slide_rels_xml: str | None = None) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        "</Types>"
    )
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        "</p:presentation>"
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide_xml)
        if slide_rels_xml is not None:
            zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels_xml)


class TemplateRegressionTests(unittest.TestCase):
    def test_outer_governance(self) -> None:
        agents = REPO_ROOT / "AGENTS.md"
        readme = REPO_ROOT / "README.md"
        self.assertTrue(agents.is_file())
        self.assertTrue(readme.is_file())
        self.assertLessEqual(len(agents.read_text(encoding="utf-8").splitlines()), 150)
        self.assertEqual(_check_md_links(agents), [], "外层 AGENTS.md 存在断链")
        self.assertEqual(_check_md_links(readme), [], "外层 README.md 存在断链")

        res = _run([sys.executable, str(LOG_TOOL), "--root", str(REPO_ROOT), "validate"])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        ai_src_dir = str(TEMPLATE_DIR / "ai_src")
        if ai_src_dir not in sys.path:
            sys.path.insert(0, ai_src_dir)
        gov_spec = importlib.util.spec_from_file_location(
            "check_governance_outer", TEMPLATE_DIR / "ai_src" / "lint_checks" / "check_governance.py"
        )
        assert gov_spec is not None and gov_spec.loader is not None
        gov_mod = importlib.util.module_from_spec(gov_spec)
        gov_spec.loader.exec_module(gov_mod)
        dec_issues = gov_mod._lint_decisions(REPO_ROOT / "ai_docs" / "decisions.md", 5)
        self.assertEqual(dec_issues, [], f"外层 ai_docs/decisions.md 不合规: {dec_issues}")

    def test_template_base_baseline(self) -> None:
        res = _run([sys.executable, str(LINT_TOOL)])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        list_res = _run([sys.executable, str(LINT_TOOL), "--list"])
        self.assertEqual(list_res.returncode, 0)
        self.assertIn("governance [enabled]", list_res.stdout)

        self.assertFalse((TEMPLATE_DIR / "ai_src" / "lint_report.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "render_preview.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "docker_ctl.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "task_ctl.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "log_tool.py").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "base" / "stack.json").exists())
        self.assertTrue((TEMPLATE_DIR / "compose.yml").is_file())
        self.assertFalse((TEMPLATE_DIR / "ai_docs" / "template_version.json").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "empty_fonts").exists())
        self.assertFalse((TEMPLATE_DIR / "CLAUDE.md").exists())
        self.assertIn("AGENTS.md", (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8"))
        self.assertFalse((TEMPLATE_DIR / ".gitattributes").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_docs" / ".gitattributes").exists())
        self.assertTrue((PACKS_DIR / "changelog" / "gitattributes").is_file())
        self.assertIn("merge=union", (PACKS_DIR / "changelog" / "gitattributes").read_text(encoding="utf-8"))
        self.assertIn("KIT:TOOLS-MANAGED", (TEMPLATE_DIR / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"))
        tpl_agents_txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("KIT:PART-A BEGIN", tpl_agents_txt)
        self.assertIn("KIT:PART-A END", tpl_agents_txt)
        self.assertIn("人类定制规则入口", tpl_agents_txt)
        self.assertIn("### 常规开工、收工与文档自维护", tpl_agents_txt)
        self.assertIn("子 Agent", tpl_agents_txt)
        self.assertIn("对外单一出口", tpl_agents_txt)
        json_res = _run([sys.executable, str(LINT_TOOL), "--json"])
        self.assertEqual(json_res.returncode, 0, msg=json_res.stdout + json_res.stderr)
        json_data = json.loads(json_res.stdout)
        self.assertTrue(json_data["ok"])
        self.assertIn("governance", json_data["checks"])

        for fp in TEMPLATE_DIR.rglob("*"):
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("test_container_project", txt, f"残留母版项目名: {fp}")
            self.assertNotIn("agent-project-kit", txt, f"残留母版仓库名: {fp}")
            self.assertNotIn("agent-workspace-kit", txt, f"残留母版仓库名: {fp}")
            self.assertNotIn("test_project_box", txt, f"残留母版容器名: {fp}")
            self.assertNotIn("HOST_FONTS_DIR", txt, f"通用底座不应含字体挂载变量: {fp}")

    def test_version_and_docker_stack_alignment(self) -> None:
        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        m_ver = re.search(r"> \*\*模板基线\*\* 🔒：`v(\d+\.\d+\.\d+)`", tpl_agents)
        assert m_ver is not None
        tpl_ver = m_ver.group(1)
        series = ".".join(tpl_ver.split(".")[:2])
        self.assertTrue(tpl_ver.startswith("0."))

        base_img = f"common-ai-base:{series}"
        tpl_compose = (TEMPLATE_DIR / "compose.yml").read_text(encoding="utf-8")
        self.assertIn(f"image: {base_img}", tpl_compose)

        base_df = (TEMPLATE_DIR / ".docker" / "base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn(f'LABEL template.docker_series="{series}"', base_df)
        self.assertGreater(base_df.index("LABEL template.docker_series="), base_df.index("WORKDIR /workspace"))

        base_req = (TEMPLATE_DIR / ".docker" / "base" / "requirements.base.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {base_img}", base_req)

        self.assertFalse((PACKS_DIR / "doc-cn").exists())
        doc_pack = json.loads((PACKS_DIR / "report-cn" / "pack.json").read_text(encoding="utf-8"))
        doc_img = doc_pack["docker"]["base_layer"]["image"]
        self.assertEqual(doc_img, f"common-ai-report:{series}")

        doc_df = (PACKS_DIR / "report-cn" / "docker" / "Dockerfile.report").read_text(encoding="utf-8")
        self.assertIn(f"FROM {base_img}", doc_df)
        self.assertIn(f'LABEL template.docker_series="{series}"', doc_df)
        self.assertGreater(doc_df.index("LABEL template.docker_series="), doc_df.index("WORKDIR /workspace"))

        doc_req = (PACKS_DIR / "report-cn" / "docker" / "requirements.report.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {doc_img}", doc_req)

        # 多包可组合入口：report-cn compose_services 不覆写 command，Dockerfile.base 定义 kit-entrypoint.sh
        self.assertIn("kit-entrypoint.sh", base_df)
        self.assertIn("ENTRYPOINT", base_df)
        self.assertIn("10-fonts.sh", doc_df)
        doc_services_txt = "\n".join(doc_pack["docker"].get("compose_services", []))
        self.assertIn(doc_img, doc_services_txt)
        self.assertNotIn("command:", doc_services_txt)

    def test_kit_common_env_and_font_helpers(self) -> None:
        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common

        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Windows", env={"WINDIR": r"D:\Windows"}, exists_fn=lambda p: p == "D:/Windows/Fonts"),
            "D:/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/mnt/c/Windows/Fonts"),
            "/mnt/c/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/usr/share/fonts"),
            "/usr/share/fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Darwin", env={}, exists_fn=lambda p: p == "/System/Library/Fonts"),
            "/System/Library/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda _p: False),
            "./.docker/empty_fonts",
        )
        self.assertEqual(kit_common.detect_host_uid_gid(system="Windows"), (0, 0))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            env_path.write_text('\ufeffAPT_MIRROR="example.org"\nHOST_FONTS_DIR=\'old\'\n', encoding="utf-8")
            parsed = kit_common.read_root_env(root)
            self.assertEqual(parsed["APT_MIRROR"], "example.org")
            self.assertEqual(parsed["HOST_FONTS_DIR"], "old")

            kit_common.write_root_env(root, fonts_dir="D:/Fonts", uid_gid=(1000, 1000))
            env_data = kit_common.read_root_env(root)
            self.assertEqual(env_data["APT_MIRROR"], "example.org")
            self.assertEqual(env_data["HOST_FONTS_DIR"], "D:/Fonts")
            self.assertEqual(env_data["HOST_UID"], "1000")
            self.assertEqual(env_data["HOST_GID"], "1000")

    def test_create_project_base_only_e2e(self) -> None:
        list_res = _run([sys.executable, str(CREATE_SCRIPT), "--list-packs"])
        self.assertEqual(list_res.returncode, 0)
        self.assertIn("sci-compute", list_res.stdout)
        self.assertIn("report-cn", list_res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dry_dest = tmp_dir / "dry_proj"
            dry_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dry_dest), "--name", "dry_proj", "--container", "dry_box", "--dry-run"]
            )
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertFalse(dry_dest.exists())

            bad_name = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad1"), "--name", "BadName", "--container", "bad_box"]
            )
            self.assertNotEqual(bad_name.returncode, 0)

            bad_pack = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad2"), "--name", "ok_name", "--container", "ok_box", "--packs", "unknown-pack"]
            )
            self.assertNotEqual(bad_pack.returncode, 0)

            dest = tmp_dir / "base_proj"
            ok_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "base_proj", "--container", "base_box", "--packs", "none"]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)

            tpl_ver, series = _tpl_version_and_series()
            for rel in ("src", "docs", "reference", "deliverables", "ai_docs/topics", ".ai-tmp"):
                self.assertTrue((dest / rel).is_dir(), f"缺少标准目录: {rel}")
            self.assertFalse((dest / "ai_docs" / "reports").exists())
            self.assertFalse((dest / "ai_docs" / "tasks").exists())
            self.assertTrue((dest / "reference" / ".gitkeep").is_file())

            for fp in dest.rglob("*"):
                if not fp.is_file() or "__pycache__" in fp.parts:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                self.assertFalse(PLACEHOLDER_RE.search(txt), f"存在未替换占位符或插槽: {fp}")

            self.assertFalse((dest / ".docker" / ".env").exists())
            if (dest / ".env").is_file():
                self.assertNotIn("HOST_FONTS_DIR", (dest / ".env").read_text(encoding="utf-8"))
            self.assertFalse((dest / "CLAUDE.md").exists())
            self.assertFalse((dest / "GEMINI.md").exists())
            self.assertFalse((dest / "ai_src" / "render_preview.py").exists())
            self.assertFalse((dest / "ai_src" / "docker_ctl.py").exists())
            self.assertFalse((dest / "ai_src" / "task_ctl.py").exists())
            self.assertFalse((dest / "ai_src" / "log_tool.py").exists())
            self.assertFalse((dest / "ai_docs" / "events.jsonl").exists())
            self.assertFalse((dest / "ai_docs" / "template_version.json").exists())
            self.assertFalse((dest / "ai_docs" / "kit_manifest.json").exists())
            self.assertTrue((dest / "ai_docs" / ".kit-manifest.json").is_file())
            self.assertFalse((dest / ".gitattributes").exists())
            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"`v{tpl_ver}`｜基础镜像：`common-ai-base:{series}`｜能力包：`无`", dest_agents)

            df_txt = (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn(f"FROM common-ai-base:{series}", df_txt)
            compose_txt = (dest / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("image: ${COMPOSE_PROJECT_NAME:-base_proj}-box:local", compose_txt)
            self.assertNotIn("HOST_FONTS_DIR", compose_txt)

            base_tools = (dest / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
            self.assertNotIn("docker_ctl.py", base_tools)
            self.assertNotIn("task_ctl.py", base_tools)
            self.assertNotIn("log_tool.py", base_tools)
            self.assertNotIn("tex_to_docx.py", base_tools)

            lint_res = _run([sys.executable, str(dest / "ai_src" / "lint.py")])
            self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)

            brief_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--brief"])
            self.assertEqual(brief_res.returncode, 0, msg=brief_res.stdout + brief_res.stderr)
            self.assertIn("开工状态快照", brief_res.stdout)
            brief_json_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--brief", "--json"])
            self.assertEqual(brief_json_res.returncode, 0, msg=brief_json_res.stdout + brief_json_res.stderr)
            brief_data = json.loads(brief_json_res.stdout)
            self.assertTrue(brief_data["ok"])
            self.assertIn("container", brief_data)

            # 传递未安装模块的参数应由 argparse 报 unrecognized arguments
            missing_mod_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--tex", "docs/a.tex"])
            self.assertNotEqual(missing_mod_res.returncode, 0)

            # 项目可自由新增自定义 lint 模块（含自定义 CLI 参数）并脱离母版版本自治运行
            (dest / "ai_src" / "lint_checks" / "check_custom.py").write_text(
                'NAME = "custom"\n'
                'DESCRIPTION = "自定义检查"\n'
                'CLI_TRIGGERS = ("custom_flag",)\n'
                'def register_args(parser):\n'
                '    parser.add_argument("--custom-flag", default="")\n'
                'def run(ctx):\n'
                '    val = getattr(ctx.args, "custom_flag", "")\n'
                '    return [f"自定义检查触发:{val}"], []\n',
                encoding="utf-8",
            )
            cfg_path = dest / "ai_docs" / "lint_config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["enabled"].append("custom")
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            custom_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "custom", "--custom-flag", "abc"])
            self.assertEqual(custom_res.returncode, 1)
            self.assertIn("自定义检查触发:abc", custom_res.stdout)

            # 启用 parallel,changelog 装配 log_tool.py 与 task_ctl.py 并验证全生命周期
            par_dest = tmp_dir / "par_proj"
            par_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(par_dest), "--name", "par_proj", "--packs", "parallel,changelog"]
            )
            self.assertEqual(par_res.returncode, 0, msg=par_res.stdout + par_res.stderr)

            # 强制 --tool 校验
            dest_log_tool = par_dest / "ai_src" / "log_tool.py"
            clean_env = {k: v for k, v in os.environ.items() if k != "AI_TOOL_NAME"}
            no_tool_res = _run(
                [sys.executable, str(dest_log_tool), "add", "-l", "C", "-a", "feat", "-t", "code", "-m", "缺工具名"],
                env=clean_env,
            )
            self.assertNotEqual(no_tool_res.returncode, 0)
            with_tool_res = _run(
                [sys.executable, str(dest_log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "-m", "完成模块"]
            )
            self.assertEqual(with_tool_res.returncode, 0, msg=with_tool_res.stdout + with_tool_res.stderr)

            # 并行轨道 --track（延迟渲染 changelog）与 task_ctl.py 全生命周期
            bad_track_res = _run(
                [sys.executable, str(dest_log_tool), "add", "--tool", "Codex", "--track", "bad track", "-l", "C", "-a", "feat", "-t", "code", "-m", "非法track"]
            )
            self.assertNotEqual(bad_track_res.returncode, 0)

            dest_task_tool = par_dest / "ai_src" / "task_ctl.py"
            new_task = _run(
                [sys.executable, str(dest_task_tool), "new", "solver-a", "--tool", "Codex", "--files", "src/solver/**", "--goal", "实现求解器"]
            )
            self.assertEqual(new_task.returncode, 0, msg=new_task.stdout + new_task.stderr)
            overlap_task = _run(
                [sys.executable, str(dest_task_tool), "new", "solver-b", "--tool", "Codex", "--files", "src/solver/core.py", "--goal", "冲突任务"]
            )
            self.assertNotEqual(overlap_task.returncode, 0)

            track_res = _run(
                [sys.executable, str(dest_log_tool), "add", "--tool", "Codex", "--track", "solver-a", "-l", "C", "-a", "feat", "-t", "code", "-m", "并行求解模块"]
            )
            self.assertEqual(track_res.returncode, 0, msg=track_res.stdout + track_res.stderr)
            # 并行期间默认延迟渲染 changelog.md，但 governance 门禁不阻断
            self.assertNotIn("[@solver-a]", (par_dest / "ai_docs" / "changelog.md").read_text(encoding="utf-8"))
            task_lint_ok = _run([sys.executable, str(par_dest / "ai_src" / "lint.py"), "--only", "governance"])
            self.assertEqual(task_lint_ok.returncode, 0, msg=task_lint_ok.stdout + task_lint_ok.stderr)
            self.assertIn("[TASKS]", task_lint_ok.stdout)
            self.assertIn("solver-a", task_lint_ok.stdout)

            # close 归档任务卡并统一渲染 changelog.md
            close_res = _run([sys.executable, str(dest_task_tool), "close", "solver-a"])
            self.assertEqual(close_res.returncode, 0, msg=close_res.stdout + close_res.stderr)
            self.assertIn("[@solver-a]", (par_dest / "ai_docs" / "changelog.md").read_text(encoding="utf-8"))
            self.assertEqual(_run([sys.executable, str(dest_log_tool), "validate"]).returncode, 0)

            # task_ctl.py **/*.py 零层深匹配与中文路径边界校验
            t_spec = importlib.util.spec_from_file_location("task_ctl", dest_task_tool)
            assert t_spec is not None and t_spec.loader is not None
            t_mod = importlib.util.module_from_spec(t_spec)
            t_spec.loader.exec_module(t_mod)
            self.assertTrue(t_mod._path_matches_patterns("src/main.py", ["src/**/*.py"]))
            self.assertTrue(t_mod._patterns_overlap("src/**/*.py", "src/main.py"))

            self.assertEqual(_run(["git", "init"], cwd=par_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=par_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=par_dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=par_dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: baseline"], cwd=par_dest).returncode, 0)
            self.assertEqual(
                _run([sys.executable, str(dest_task_tool), "new", "cn-doc", "--tool", "Codex", "--files", "docs/**", "--goal", "中文路径"]).returncode,
                0,
            )
            (par_dest / "docs" / "技术报告.md").write_text("# 测试\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(dest_task_tool), "check", "--track", "cn-doc"]).returncode, 0)
            (par_dest / "src" / "越界.py").write_text("x = 1\n", encoding="utf-8")
            cn_bad = _run([sys.executable, str(dest_task_tool), "check", "--track", "cn-doc"])
            self.assertNotEqual(cn_bad.returncode, 0)
            self.assertIn("检测到边界外改动", cn_bad.stdout + cn_bad.stderr)
            (par_dest / "src" / "越界.py").unlink()
            (par_dest / "docs" / "技术报告.md").unlink()
            self.assertEqual(_run([sys.executable, str(dest_task_tool), "close", "cn-doc"]).returncode, 0)

            # 断链任务卡阻断
            task_card = par_dest / "ai_docs" / "tasks" / "broken-t.md"
            task_card.write_text("# broken-t\n\nfiles: src/**\n- 断链：[x](no_such_file.md)\n", encoding="utf-8")
            task_lint_bad = _run([sys.executable, str(par_dest / "ai_src" / "lint.py"), "--only", "governance"])
            self.assertEqual(task_lint_bad.returncode, 1)
            self.assertIn("断链", task_lint_bad.stdout)

    def test_create_project_with_doc_cn_pack_e2e(self) -> None:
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
                    "--container",
                    "doc_box",
                    "--packs",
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
            self.assertIn(f"FROM common-ai-report:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            compose_txt = (dest / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"common-ai-report:{series}", compose_txt)
            self.assertIn("HOST_FONTS_DIR", compose_txt)

            self.assertTrue((dest / ".env").is_file())
            self.assertIn("HOST_FONTS_DIR=", (dest / ".env").read_text(encoding="utf-8"))
            self.assertFalse((dest / ".docker" / ".env").exists())
            self.assertTrue((dest / ".docker" / "empty_fonts" / ".gitkeep").is_file())
            self.assertTrue((dest / "ai_docs" / ".kit-manifest.json").is_file())
            self.assertTrue((dest / "ai_src" / "render_preview.py").is_file())
            self.assertTrue((dest / "ai_src" / "docx_template.py").is_file())
            self.assertTrue((dest / "ai_src" / "docx_ooxml.py").is_file())
            self.assertTrue((dest / "ai_src" / "docx_polish.py").is_file())
            self.assertTrue((dest / "ai_src" / "tex_to_docx.py").is_file())
            self.assertTrue((dest / "ai_src" / "latex_to_omml.py").is_file())
            self.assertTrue((dest / "ai_src" / "lint_checks" / "terms" / "general.json").is_file())
            doc_tools = (dest / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
            self.assertIn("docx_template.py", doc_tools)
            self.assertIn("docx_polish.py", doc_tools)
            self.assertIn("docx_ooxml.py", doc_tools)
            self.assertIn("pdftoppm", doc_tools)
            self.assertFalse((dest / "ai_docs" / "banned_terms.txt").exists())
            self.assertTrue((dest / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").is_file())
            self.assertFalse((dest / "ai_docs" / "template_version.json").exists())
            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"`v{tpl_ver}`｜基础镜像：`common-ai-report:{series}`｜能力包：`report-cn`", dest_agents)

            cfg_path = dest / "ai_docs" / "lint_config.json"
            lint_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(lint_cfg["enabled"], ["governance", "markdown", "tex", "docx", "pptx"])
            self.assertEqual(lint_cfg["options"]["ai_terms_level"], "warn")
            self.assertEqual(lint_cfg["options"]["ai_terms_max_count"], 2)
            self.assertEqual(lint_cfg["options"]["allowed_terms"], [])
            self.assertEqual(lint_cfg["options"]["banned_terms"], [])
            self.assertEqual(lint_cfg["options"]["term_max_counts"], {})

            lint_tool = dest / "ai_src" / "lint.py"
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)

            # 1. Markdown：频次阈值 + 白名单 + 硬禁词 + 上下文片段输出 + 学科词不误报
            lint_cfg["options"]["banned_terms"] = ["自定义禁词XYZ"]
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

            # 切换 ai_terms_level 为 error 时，超频词也阻断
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

            # 启用 tex_forbid_dollar 时裸 $ 阻断
            lint_cfg["options"]["tex_forbid_dollar"] = True
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            strict_tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(ok_main)])
            self.assertEqual(strict_tex_res.returncode, 1)
            self.assertIn("裸美元符", strict_tex_res.stdout)
            lint_cfg["options"]["tex_forbid_dollar"] = False
            cfg_path.write_text(json.dumps(lint_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            # render_preview 使用独立 UserInstallation 防止并行 LibreOffice 撞锁
            self.assertIn("UserInstallation", (dest / "ai_src" / "render_preview.py").read_text(encoding="utf-8"))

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
            tpl_script = dest / "ai_src" / "docx_template.py"
            ooxml_script = dest / "ai_src" / "docx_ooxml.py"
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

    def test_create_project_archive_existing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "existing_proj"
            (dest / "notes").mkdir(parents=True)
            (dest / ".git").mkdir()
            (dest / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (dest / "old_script.py").write_text('MSG = "{{PROJECT_NAME}}"\n', encoding="utf-8")
            (dest / "notes" / "memo.txt").write_text("原有笔记内容\n", encoding="utf-8")

            dry_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--container", "ex_box", "--dry-run"]
            )
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertIn("legacy/", dry_res.stdout)
            self.assertFalse((dest / "legacy").exists())
            self.assertTrue((dest / "old_script.py").is_file())

            cancel_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--container", "ex_box"],
                input_text="n\n",
            )
            self.assertNotEqual(cancel_res.returncode, 0)
            self.assertFalse((dest / "legacy").exists())
            self.assertTrue((dest / "old_script.py").is_file())

            eof_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--container", "ex_box"],
                input_text="",
            )
            self.assertNotEqual(eof_res.returncode, 0)
            self.assertIn("--archive-existing", eof_res.stdout)

            ok_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--container", "ex_box", "--packs", "none"],
                input_text="y\n",
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((dest / ".git" / "HEAD").is_file())
            self.assertFalse((dest / "legacy" / ".git").exists())
            self.assertEqual((dest / "legacy" / "old_script.py").read_text(encoding="utf-8"), 'MSG = "{{PROJECT_NAME}}"\n')
            self.assertEqual((dest / "legacy" / "notes" / "memo.txt").read_text(encoding="utf-8"), "原有笔记内容\n")
            self.assertIn("legacy/", (dest / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn("legacy/", ok_res.stdout)
            self.assertIn("AGENTS.md", ok_res.stdout)
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)

            # 目标目录已存在且已有 legacy/ 时，--archive-existing 应自动生成带时间戳目录而不覆盖
            (dest / "extra_new.txt").write_text("新文件\n", encoding="utf-8")
            re_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--container", "ex_box", "--packs", "none", "--archive-existing"]
            )
            self.assertEqual(re_res.returncode, 0, msg=re_res.stdout + re_res.stderr)
            ts_archives = [p for p in dest.iterdir() if p.is_dir() and p.name.startswith("legacy_")]
            self.assertEqual(len(ts_archives), 1)
            self.assertTrue((ts_archives[0] / "extra_new.txt").is_file())
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)

    def test_doc_cn_tex_to_docx_and_omml_helpers(self) -> None:
        import xml.etree.ElementTree as ET

        ooxml_path = PACKS_DIR / "report-cn" / "scripts" / "docx_ooxml.py"
        ooxml_spec = importlib.util.spec_from_file_location("docx_ooxml", ooxml_path)
        assert ooxml_spec is not None and ooxml_spec.loader is not None
        ooxml = importlib.util.module_from_spec(ooxml_spec)
        ooxml_spec.loader.exec_module(ooxml)

        polish_path = PACKS_DIR / "report-cn" / "scripts" / "docx_polish.py"
        polish_spec = importlib.util.spec_from_file_location("docx_polish", polish_path)
        assert polish_spec is not None and polish_spec.loader is not None
        polish = importlib.util.module_from_spec(polish_spec)
        polish_spec.loader.exec_module(polish)

        t2d_path = PACKS_DIR / "report-cn" / "scripts" / "tex_to_docx.py"
        t2d_spec = importlib.util.spec_from_file_location("tex_to_docx", t2d_path)
        assert t2d_spec is not None and t2d_spec.loader is not None
        t2d = importlib.util.module_from_spec(t2d_spec)
        t2d_spec.loader.exec_module(t2d)

        omml_spec = importlib.util.spec_from_file_location("latex_to_omml", PACKS_DIR / "report-cn" / "scripts" / "latex_to_omml.py")
        assert omml_spec is not None and omml_spec.loader is not None
        omml = importlib.util.module_from_spec(omml_spec)
        omml_spec.loader.exec_module(omml)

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

            raw_probs = ooxml.audit_ooxml(raw_docx)
            self.assertGreaterEqual(len(raw_probs), 2)

            stats = polish.finalize_docx(raw_docx, out_docx)
            self.assertEqual(stats["equations"], 1)
            self.assertEqual(stats["eq_expl_fixed"], 1)
            self.assertEqual(stats["tblw_fixed"], 1)
            self.assertEqual(stats["zwsp_removed"], 2)
            self.assertEqual(ooxml.audit_ooxml(out_docx), [])

            # 独立 CLI 验证（无需读取全套脚本源码即可按 TOOLS.md 调用）
            cli_out = tmp_dir / "cli_final.docx"
            self.assertEqual(_run([sys.executable, str(ooxml_path), "audit", str(raw_docx)]).returncode, 1)
            self.assertEqual(_run([sys.executable, str(polish_path), str(raw_docx), "-o", str(cli_out)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(ooxml_path), "audit", str(cli_out)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(t2d_path), "--help"]).returncode, 0)
            self.assertEqual(
                _run([sys.executable, str(PACKS_DIR / "report-cn" / "scripts" / "latex_to_omml.py"), "--help"]).returncode,
                0,
            )

            # 验证 polish 根据自定义 sectPr 页宽动态计算公式制表位（10000 - 1000 - 1000 = 8000 -> 4000 / 8000）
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

        # 测试 latex_to_omml.strip_w_and_inject_arpr
        om_elem = ET.fromstring(
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<m:r><w:rPr><w:b/></w:rPr><m:t>E</m:t></m:r>"
            "</m:oMath>"
        )
        ap_xml = omml.strip_w_and_inject_arpr(om_elem, 12)
        self.assertIn('sz="1200"', ap_xml)
        self.assertNotIn("w:", ap_xml)

    def test_governance_v2_gates_and_bridges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "gov_proj"
            ok_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "gov_proj", "--container", "gov_box", "--packs", "changelog", "--bridges", "all"]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / "GEMINI.md").is_file())
            self.assertTrue((dest / ".github" / "copilot-instructions.md").is_file())
            lint_tool = dest / "ai_src" / "lint.py"
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)

            # 1. Part A 防篡改拦截 + override 放行
            agents_p = dest / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(orig_agents.replace("小步修改", "篡改测试"), encoding="utf-8")
            tamper_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(tamper_res.returncode, 1)
            self.assertIn("Part A 🔒 哈希与 .kit-manifest.json 不一致", tamper_res.stdout)

            manifest_p = dest / "ai_docs" / ".kit-manifest.json"
            mdata = json.loads(manifest_p.read_text(encoding="utf-8"))
            mdata["part_a"]["override"] = "项目特殊安全豁免"
            manifest_p.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")
            override_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(override_res.returncode, 0)
            self.assertIn("已被定制", override_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8")
            mdata["part_a"]["override"] = None
            manifest_p.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")

            # 2. 桥接文件写胖阻断
            (dest / "CLAUDE.md").write_text("\n".join(f"line {i}" for i in range(8)) + "\nAGENTS.md\n", encoding="utf-8")
            bridge_bad = _run([sys.executable, str(lint_tool)])
            self.assertEqual(bridge_bad.returncode, 1)
            self.assertIn("工具桥接文件 CLAUDE.md", bridge_bad.stdout)
            (dest / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

            # 3. topics/ 前缀非法阻断 + 孤儿专题告警
            (dest / "ai_docs" / "topics" / "bad_name.md").write_text("# bad\n", encoding="utf-8")
            (dest / "ai_docs" / "topics" / "reference-orphan.md").write_text("# orphan\n", encoding="utf-8")
            topic_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(topic_res.returncode, 1)
            self.assertIn("缺少规范前缀", topic_res.stdout)
            self.assertIn("孤儿专题", topic_res.stdout)
            (dest / "ai_docs" / "topics" / "bad_name.md").unlink()
            (dest / "ai_docs" / "topics" / "reference-orphan.md").unlink()

            # 4. decisions.md 编号跳号 / 超行阻断
            dec_p = dest / "ai_docs" / "decisions.md"
            orig_dec = dec_p.read_text(encoding="utf-8")
            dec_p.write_text(orig_dec + "\n## D003\n\n- **日期**：2026-12-11\n- **决策**：跳号\n- **原因**：test\n", encoding="utf-8")
            dec_bad = _run([sys.executable, str(lint_tool)])
            self.assertEqual(dec_bad.returncode, 1)
            self.assertIn("决策编号不连续", dec_bad.stdout)
            dec_p.write_text(orig_dec, encoding="utf-8")

            # 5. .gitignore 缺敏感规则阻断（仅写 .docker/.env 不能绕过根目录 .env 检查）
            gi_p = dest / ".gitignore"
            orig_gi = gi_p.read_text(encoding="utf-8")
            gi_p.write_text(".docker/.env\n*.pem\n*.key\n", encoding="utf-8")
            gi_bad = _run([sys.executable, str(lint_tool)])
            self.assertEqual(gi_bad.returncode, 1)
            self.assertIn(".gitignore 缺少敏感密钥兜底忽略规则", gi_bad.stdout)
            gi_p.write_text(orig_gi, encoding="utf-8")

            # 6. AGENTS.md 代码块中的示例链接不误报断链
            agents_p.write_text(orig_agents + "\n```markdown\n[demo](nonexistent.md)\n```\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 7. events.jsonl 已有业务变更但 B1 仍为初始化状态时发出过期告警
            self.assertEqual(
                _run([sys.executable, str(dest / "ai_src" / "log_tool.py"), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "-m", "新增模块"]).returncode,
                0,
            )
            stale_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(stale_res.returncode, 0)
            self.assertIn("AGENTS.md B1 仍为初始化状态", stale_res.stdout)

            # 8. B2/B4 缺日期与超长条目告警
            agents_p.write_text(
                orig_agents.replace(
                    "## B4. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## B4. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- " + ("超长且无日期测试条目" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            b4_warn_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(b4_warn_res.returncode, 0)
            self.assertIn("过长条目", b4_warn_res.stdout)
            self.assertIn("标注日期", b4_warn_res.stdout)

            # [U] 人类条目免受日期与长度格式告警
            agents_p.write_text(
                orig_agents.replace(
                    "## B4. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## B4. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- [U] " + ("人类自定义长期规则" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            u_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(u_res.returncode, 0)
            self.assertNotIn("过长条目", u_res.stdout)
            self.assertNotIn("标注日期", u_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 9. Git pre-commit 钩子安装、保留自定义内容与卸载
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            hook_path = dest / ".git" / "hooks" / "pre-commit"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\necho user-custom-hook\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--install-hook"]).returncode, 0)
            hook_txt = hook_path.read_text(encoding="utf-8")
            self.assertIn("user-custom-hook", hook_txt)
            self.assertIn("KIT:PRE-COMMIT BEGIN", hook_txt)
            # 幂等重复安装
            self.assertEqual(_run([sys.executable, str(lint_tool), "--install-hook"]).returncode, 0)
            self.assertEqual(hook_path.read_text(encoding="utf-8").count("KIT:PRE-COMMIT BEGIN"), 1)
            # 卸载后保留用户原有内容
            self.assertEqual(_run([sys.executable, str(lint_tool), "--uninstall-hook"]).returncode, 0)
            self.assertTrue(hook_path.is_file())
            self.assertIn("user-custom-hook", hook_path.read_text(encoding="utf-8"))
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

    def test_upgrade_project_add_pack_conflict_and_adopt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "up_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "up_proj", "--container", "up_box", "--packs", "none"]).returncode,
                0,
            )

            # 在 TOOLS.md 自定义区登记项目脚本，升级时应无冲突保留
            tools_p = dest / "ai_src" / "TOOLS.md"
            tools_p.write_text(
                tools_p.read_text(encoding="utf-8") + "| 自定义任务 | `my_helper.py` | 业务辅助 | `python ai_src/my_helper.py` |\n",
                encoding="utf-8",
            )

            # 在 Part B 写入自定义内容，验证升级严格保留
            agents_p = dest / "AGENTS.md"
            agents_txt = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(agents_txt.replace("尚无业务交付件。", "定制交付件 v9。"), encoding="utf-8")

            # 制造一个受管文件本地改动冲突
            lint_p = dest / "ai_src" / "lint.py"
            lint_p.write_text(lint_p.read_text(encoding="utf-8") + "\n# local custom tweak\n", encoding="utf-8")

            dry_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--add-pack", "report-cn", "--dry-run"])
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertIn("装配新能力包: report-cn", dry_res.stdout)
            self.assertNotIn("HOST_FONTS_DIR", (dest / "compose.yml").read_text(encoding="utf-8"))

            up_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--add-pack", "report-cn", "--bridges", "claude"])
            self.assertEqual(up_res.returncode, 2, msg=up_res.stdout + up_res.stderr)
            up_manifest = json.loads((dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(up_manifest.get("upgrade_status"), "pending_merge")
            self.assertEqual(up_manifest.get("pending_conflicts"), ["ai_src/lint.py"])
            self.assertIn("定制交付件 v9。", agents_p.read_text(encoding="utf-8"))
            self.assertIn("HOST_FONTS_DIR", (dest / "compose.yml").read_text(encoding="utf-8"))
            self.assertTrue((dest / "ai_src" / "render_preview.py").is_file())
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / "ai_src" / "lint.py.new").is_file())
            self.assertIn("# local custom tweak", lint_p.read_text(encoding="utf-8"))
            self.assertFalse((dest / "ai_src" / "TOOLS.md.new").exists())
            tools_after = tools_p.read_text(encoding="utf-8")
            self.assertIn("my_helper.py", tools_after)
            self.assertIn("docx_polish.py", tools_after)

            # 验证 Part A 标记块未因行首变长而偏移错位、Dockerfile FROM 已同步、seed_files 占位符已渲染
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance"]).returncode, 0)
            _, series = _tpl_version_and_series()
            self.assertIn(f"FROM common-ai-report:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            spec_txt = (dest / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").read_text(encoding="utf-8")
            self.assertIn("up_proj", spec_txt)
            self.assertNotIn("{{CONTAINER_NAME}}", spec_txt)

            # 脏 Git 工作区默认阻断升级，--allow-dirty 放行；--remove-pack report-cn 卸载能力包
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            dirty_blocked = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--remove-pack", "report-cn"])
            self.assertNotEqual(dirty_blocked.returncode, 0)
            self.assertIn("--allow-dirty", dirty_blocked.stderr)

            rm_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--remove-pack", "report-cn", "--allow-dirty"])
            self.assertEqual(rm_res.returncode, 2, msg=rm_res.stdout + rm_res.stderr)
            self.assertNotIn("HOST_FONTS_DIR", (dest / "compose.yml").read_text(encoding="utf-8"))
            self.assertFalse((dest / "ai_src" / "render_preview.py").exists())
            self.assertIn(f"FROM common-ai-base:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            self.assertTrue((dest / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").is_file())
            self.assertNotIn("docx", json.loads((dest / "ai_docs" / "lint_config.json").read_text(encoding="utf-8"))["enabled"])
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)

            # 模拟无清单的存量项目，测试 --adopt 接管（含纯配置包 sci-compute 反推与卸载清理）
            legacy = tmp_dir / "legacy_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(legacy), "--name", "legacy_proj", "--container", "leg_box", "--packs", "sci-compute,report-cn"]).returncode,
                0,
            )
            (legacy / "ai_docs" / ".kit-manifest.json").unlink()
            adopt_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(legacy), "--adopt"])
            self.assertEqual(adopt_res.returncode, 0, msg=adopt_res.stdout + adopt_res.stderr)
            self.assertTrue((legacy / "ai_docs" / ".kit-manifest.json").is_file())
            adopted_manifest = json.loads((legacy / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertIn("report-cn", adopted_manifest["packs"])
            self.assertIn("sci-compute", adopted_manifest["packs"])
            self.assertEqual(_run([sys.executable, str(legacy / "ai_src" / "lint.py")]).returncode, 0)

            # 卸载 sci-compute 应清理其注入的 requirements 与 AGENTS B2/B4 条目
            rm_sci = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(legacy), "--remove-pack", "sci-compute"])
            self.assertEqual(rm_sci.returncode, 0, msg=rm_sci.stdout + rm_sci.stderr)
            self.assertNotIn("numpy", (legacy / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertNotIn("300 DPI", (legacy / "AGENTS.md").read_text(encoding="utf-8"))

    def test_multi_pack_conflict_detection(self) -> None:
        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common

        with tempfile.TemporaryDirectory() as tmp:
            p1_dir = Path(tmp) / "p1"
            p2_dir = Path(tmp) / "p2"
            p1_dir.mkdir()
            p2_dir.mkdir()
            p1 = {"name": "p1", "docker": {"compose_fragment": "docker/compose.extra.yml"}, "managed_files": {"a.py": "ai_src/a.py"}}
            p2_bad = {"name": "p2", "docker": {"compose_fragment": "docker/compose.extra.yml"}, "managed_files": {"b.py": "ai_src/a.py"}}
            p2_ok = {"name": "p2", "docker": {"compose_fragment": "docker/compose.p2.yml"}, "managed_files": {"b.py": "ai_src/b.py"}}

            errs = kit_common.check_pack_conflicts([("p1", p1_dir, p1), ("p2", p2_dir, p2_bad)])
            self.assertGreaterEqual(len(errs), 2)
            self.assertEqual(kit_common.check_pack_conflicts([("p1", p1_dir, p1), ("p2", p2_dir, p2_ok)]), [])

            # requires_kit 版本门禁校验
            p_future = {"name": "future", "description": "requires future kit", "requires_kit": ">=99.0.0"}
            req_errs = kit_common.validate_pack_manifest(p1_dir, p_future)
            self.assertTrue(any("requires_kit" in e or "99.0.0" in e for e in req_errs))

    def test_multi_pack_e2e_composition_isolated(self) -> None:
        import shutil
        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common
        import create_project
        import upgrade_project

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_packs = tmp_dir / "packs"
            shutil.copytree(PACKS_DIR, fake_packs)
            extra_dir = fake_packs / "extra-pack"
            (extra_dir / "checks").mkdir(parents=True)
            (extra_dir / "checks" / "check_extra.py").write_text(
                'NAME = "extra"\n'
                'DESCRIPTION = "extra pack check"\n'
                'CLI_TRIGGERS = ("extra_val",)\n'
                'def register_args(parser):\n'
                '    parser.add_argument("--extra-val", default="")\n'
                'def run(ctx):\n'
                '    return [], []\n',
                encoding="utf-8",
            )
            (extra_dir / "pack.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "name": "extra-pack",
                        "version": "1.0.0",
                        "description": "synthetic second pack",
                        "docker": {
                            "compose_services": [
                                "  extra-svc:",
                                "    image: busybox:latest",
                                "    ports:",
                                '      - "8899:8899"',
                            ],
                            "compose_volumes": [
                                "      - ./extra_data:/workspace/extra_data:ro",
                            ],
                        },
                        "managed_files": {"checks/check_extra.py": "ai_src/lint_checks/check_extra.py"},
                        "lint_enable": ["extra"],
                        "log_tags": {"extra": "extra tag"},
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            orig_packs_dir = kit_common.PACKS_DIR
            kit_common.PACKS_DIR = fake_packs
            try:
                dest = tmp_dir / "multi_proj"
                orig_argv = sys.argv
                try:
                    sys.argv = [
                        "create_project.py",
                        "--dest", str(dest),
                        "--name", "multi_proj",
                        "--container", "multi_box",
                        "--packs", "report-cn,extra-pack",
                    ]
                    self.assertEqual(create_project.main(), 0)
                finally:
                    sys.argv = orig_argv

                compose_txt = (dest / "compose.yml").read_text(encoding="utf-8")
                self.assertIn("report-base:", compose_txt)
                self.assertIn("extra-svc:", compose_txt)
                self.assertIn("8899:8899", compose_txt)
                self.assertIn("./extra_data:/workspace/extra_data:ro", compose_txt)
                self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--extra-val", "ok"]).returncode, 0)

                try:
                    sys.argv = ["upgrade_project.py", "--dest", str(dest), "--remove-pack", "extra-pack"]
                    self.assertEqual(upgrade_project.main(), 0)
                finally:
                    sys.argv = orig_argv
                compose_after = (dest / "compose.yml").read_text(encoding="utf-8")
                self.assertNotIn("extra-svc:", compose_after)
                self.assertNotIn("8899:8899", compose_after)
                self.assertIn("report-base:", compose_after)
            finally:
                kit_common.PACKS_DIR = orig_packs_dir

    def test_sci_compute_and_report_cn_combo_e2e(self) -> None:
        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common

        # 验证 resolve_pack_selection 支持 default=False 与自由组合/排除语法
        fake_avail = {
            "a": (Path("a"), {"default": True}),
            "b": (Path("b"), {"default": True}),
            "opt": (Path("opt"), {"default": False}),
        }
        self.assertEqual(kit_common.resolve_pack_selection(None, fake_avail), ["a", "b"])
        self.assertEqual(kit_common.resolve_pack_selection(["all"], fake_avail), ["a", "b", "opt"])
        self.assertEqual(kit_common.resolve_pack_selection(["none"], fake_avail), [])
        self.assertEqual(kit_common.resolve_pack_selection(["a", "opt"], fake_avail), ["a", "opt"])
        self.assertEqual(kit_common.resolve_pack_selection(["all,-b"], fake_avail), ["a", "opt"])
        self.assertEqual(kit_common.resolve_pack_selection(["-a"], fake_avail), ["b"])
        with self.assertRaises(ValueError):
            kit_common.resolve_pack_selection(["none,a"], fake_avail)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            _, series = _tpl_version_and_series()

            # 1. 省略 --packs 时默认生成纯净通用轻量底座（common-ai-base:0.2）
            def_dest = tmp_dir / "default_base"
            def_res = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(def_dest),
                    "--name",
                    "default_base",
                    "--container",
                    "def_box",
                ]
            )
            self.assertEqual(def_res.returncode, 0, msg=def_res.stdout + def_res.stderr)
            self.assertIn(f"FROM common-ai-base:{series}", (def_dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            self.assertNotIn("numpy", (def_dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertNotIn("HOST_FONTS_DIR", (def_dest / "compose.yml").read_text(encoding="utf-8"))

            # 2. --packs all 装配全部能力包（sci-compute + report-cn + parallel + changelog）
            dest = tmp_dir / "default_combo"
            res = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(dest),
                    "--name",
                    "default_combo",
                    "--container",
                    "combo_box",
                    "--packs",
                    "all",
                ]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            self.assertIn("numpy", (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertIn("matplotlib", (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertIn(f"FROM common-ai-report:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            self.assertIn("HOST_FONTS_DIR", (dest / "compose.yml").read_text(encoding="utf-8"))

            schema = json.loads((dest / "ai_docs" / "log_schema.json").read_text(encoding="utf-8"))
            for tag in ("calc", "plot", "report", "ppt"):
                self.assertIn(tag, schema["tags"])

            lint_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--json"])
            self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
            data = json.loads(lint_res.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["warnings"], [])

            # 2. 重复 --packs 传参等价于逗号分隔
            rep_dest = tmp_dir / "repeat_packs"
            rep_res = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(rep_dest),
                    "--name",
                    "repeat_packs",
                    "--container",
                    "rep_box",
                    "--packs",
                    "sci-compute",
                    "--packs",
                    "report-cn",
                ]
            )
            self.assertEqual(rep_res.returncode, 0, msg=rep_res.stdout + rep_res.stderr)
            rep_manifest = json.loads((rep_dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(list(rep_manifest["packs"].keys()), ["sci-compute", "report-cn"])

            # 3. 排除语法 all,-report-cn 仅装配 sci-compute,parallel,changelog（轻量底座 + numpy）
            ex_dest = tmp_dir / "exclude_pack"
            ex_res = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(ex_dest),
                    "--name",
                    "exclude_pack",
                    "--container",
                    "ex_box",
                    "--packs",
                    "all,-report-cn",
                ]
            )
            self.assertEqual(ex_res.returncode, 0, msg=ex_res.stdout + ex_res.stderr)
            self.assertIn(f"FROM common-ai-base:{series}", (ex_dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            self.assertIn("numpy", (ex_dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertNotIn("HOST_FONTS_DIR", (ex_dest / "compose.yml").read_text(encoding="utf-8"))

            # 4. none 与其他包混用应报错
            bad_mix = _run(
                [
                    sys.executable,
                    str(CREATE_SCRIPT),
                    "--dest",
                    str(tmp_dir / "bad_mix"),
                    "--name",
                    "bad_mix",
                    "--container",
                    "bad_box",
                    "--packs",
                    "none,sci-compute",
                ]
            )
            self.assertNotEqual(bad_mix.returncode, 0)

    def test_v030_reliability_and_false_green_fixes(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "rel_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "rel_proj", "--container", "rel_box", "--packs", "report-cn,parallel,changelog"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"
            cfg_path = dest / "ai_docs" / "lint_config.json"

            # 1. 无参运行全套 report-cn：governance 实际执行并 OK，tex/md/docx/pptx 进入 skipped 且不污染 warnings
            base_json = json.loads(_run([sys.executable, str(lint_tool), "--json"]).stdout)
            self.assertTrue(base_json["ok"])
            self.assertEqual(base_json["executed"], ["governance"])
            self.assertEqual(len(base_json["skipped"]), 4)
            self.assertEqual(base_json["warnings"], [])

            # 仅运行无目标文档模块必须失败，杜绝零检查假绿灯
            only_tex = _run([sys.executable, str(lint_tool), "--only", "tex", "--json"])
            self.assertEqual(only_tex.returncode, 1)
            self.assertFalse(json.loads(only_tex.stdout)["ok"])

            # 配置中存在拼写错误/未安装模块直接报错
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            orig_enabled = list(cfg["enabled"])
            cfg["enabled"] = ["governance", "governance_typo"]
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            typo_res = _run([sys.executable, str(lint_tool), "--json"])
            self.assertEqual(typo_res.returncode, 1)
            self.assertFalse(json.loads(typo_res.stdout)["ok"])
            self.assertIn("governance_typo", typo_res.stdout)

            # 配置 targets 后无参运行自动命中文档检查
            bad_md = dest / "docs" / "target_bad.md"
            bad_md.write_text("# 标题\n\n行内代码 `1.5e-4` 不误报，但正文 2.5e-3 必须拦截。\n", encoding="utf-8")
            cfg["enabled"] = orig_enabled
            cfg["targets"] = {"markdown": ["docs/target_bad.md"]}
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            tgt_res = _run([sys.executable, str(lint_tool), "--json"])
            self.assertEqual(tgt_res.returncode, 1)
            tgt_data = json.loads(tgt_res.stdout)
            self.assertIn("markdown", tgt_data["executed"])
            self.assertIn("代码式科学计数法", tgt_res.stdout)
            bad_md.write_text("# 标题\n\n行内代码 `1.5e-4` 不误报。\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            cfg["targets"] = {}
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            # 2. TeX 行尾注释剥离：行尾 % 注释内的 $ / 1e-5 / 禁词不误报
            tex_p = dest / "docs" / "comment_ok.tex"
            tex_p.write_text(
                "\\section{概述}\n正文百分比 10\\% 正常。 % 行尾注释里的 $x$ 与 1.5e-4 以及 筑底筑底筑底 不应误报\n",
                encoding="utf-8",
            )
            tex_res = _run([sys.executable, str(lint_tool), "--skip", "governance", "--tex", str(tex_p), "--json"])
            self.assertEqual(tex_res.returncode, 0, msg=tex_res.stdout)
            self.assertEqual(json.loads(tex_res.stdout)["warnings"], [])

            # 3. lint --brief 汇总 topics/task-*.md 勾选进度
            (dest / "ai_docs" / "topics" / "task-roadmap.md").write_text(
                "# 阶段计划\n\n- [x] 已完成\n- [ ] 待办一\n- [ ] 待办二\n",
                encoding="utf-8",
            )
            brief_data = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"]).stdout)
            self.assertEqual(len(brief_data["topic_tasks"]), 1)
            self.assertEqual(brief_data["topic_tasks"][0]["open"], 2)
            self.assertEqual(brief_data["topic_tasks"][0]["done"], 1)

            # 4. check_governance 扫描 ai_src 自定义脚本硬编码路径
            custom_ai = dest / "ai_src" / "custom_job.py"
            custom_ai.write_text('PATH = "C:\\\\Users\\\\demo\\\\data.txt"\n', encoding="utf-8")
            gov_abs = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"])
            self.assertTrue(any("custom_job.py" in w for w in json.loads(gov_abs.stdout)["warnings"]))
            custom_ai.unlink()

            # 5. task_ctl 精确路径匹配、碰撞检测、worktree 自动绑定、--staged 与 prune/drop
            tctl_path = dest / "ai_src" / "task_ctl.py"
            t_spec = importlib.util.spec_from_file_location("task_ctl_v030", tctl_path)
            assert t_spec is not None and t_spec.loader is not None
            tmod = importlib.util.module_from_spec(t_spec)
            t_spec.loader.exec_module(tmod)
            self.assertTrue(tmod._path_matches_patterns("src/a.py", ["src/*"]))
            self.assertFalse(tmod._path_matches_patterns("src/deep/a.py", ["src/*"]))
            self.assertTrue(tmod._patterns_overlap("src/a*.py", "src/*b.py"))
            self.assertFalse(tmod._patterns_overlap("src/*.py", "src/*.md"))
            self.assertFalse(tmod._patterns_overlap("src/*", "src/deep/*"))

            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: init"], cwd=dest).returncode, 0)

            self.assertEqual(
                _run([sys.executable, str(tctl_path), "new", "wt-a", "--tool", "Codex", "--files", "src/**", "--goal", "开发"]).returncode,
                0,
            )
            # 即使未设置 AI_TRACK，在当前 worktree 下 --staged 仅检查暂存区且自动绑定 wt-a
            (dest / "docs" / "unstaged.md").write_text("未暂存文件\n", encoding="utf-8")
            (dest / "src" / "ok.py").write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(_run(["git", "add", "src/ok.py"], cwd=dest).returncode, 0)
            clean_env = {k: v for k, v in os.environ.items() if k != "AI_TRACK"}
            self.assertEqual(_run([sys.executable, str(tctl_path), "check", "--staged"], cwd=dest, env=clean_env).returncode, 0)
            self.assertEqual(_run(["git", "add", "docs/unstaged.md"], cwd=dest).returncode, 0)
            bad_staged = _run([sys.executable, str(tctl_path), "check", "--staged"], cwd=dest, env=clean_env)
            self.assertNotEqual(bad_staged.returncode, 0)
            self.assertIn("检测到边界外改动", bad_staged.stderr)

            # drop 强制释放异常轨道
            self.assertEqual(_run([sys.executable, str(tctl_path), "drop", "wt-a"], cwd=dest).returncode, 0)
            self.assertFalse((dest / "ai_docs" / "tasks" / "wt-a.md").exists())

            # 6. Dockerfile 清理未使用 APT_MIRROR 且支持 requirements.lock
            df_txt = (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8")
            self.assertNotIn("APT_MIRROR", df_txt)
            self.assertIn("requirements.lock", df_txt)

            # 7. upgrade_project 冲突退出码 2 后用 --force 完成同步
            (dest / "ai_src" / "log_tool.py").write_text(
                (dest / "ai_src" / "log_tool.py").read_text(encoding="utf-8") + "\n# custom\n",
                encoding="utf-8",
            )
            c_up = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"])
            self.assertEqual(c_up.returncode, 2, msg=c_up.stdout + c_up.stderr)
            gov_pending = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"])
            self.assertTrue(any("待人工合并" in w for w in json.loads(gov_pending.stdout)["warnings"]))
            f_up = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty", "--force"])
            self.assertEqual(f_up.returncode, 0, msg=f_up.stdout + f_up.stderr)
            f_manifest = json.loads((dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(f_manifest["upgrade_status"], "complete")
            self.assertEqual(f_manifest["pending_conflicts"], [])

    def test_v030_deep_audit_hardening(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "audit_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "audit_proj", "--container", "audit_box", "--packs", "report-cn,parallel,changelog"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"

            # 0. 新建项目 .kit-manifest.json 包含统一字段
            init_manifest = json.loads((dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(init_manifest.get("upgrade_status"), "complete")
            self.assertEqual(init_manifest.get("pending_conflicts"), [])

            # 1. 宿主机插件加载故障隔离：含容器专属依赖的插件不阻塞 --brief / --only governance / --list
            broken_plugin = dest / "ai_src" / "lint_checks" / "check_container_only.py"
            broken_plugin.write_text(
                "import _nonexistent_container_only_pkg\nNAME = 'container_only'\ndef run(ctx):\n    return [], []\n",
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(lint_tool), "--brief"]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 0)
            list_res = _run([sys.executable, str(lint_tool), "--list", "--json"])
            self.assertEqual(list_res.returncode, 0)
            self.assertIn("container_only", json.loads(list_res.stdout)["load_errors"])
            bad_only = _run([sys.executable, str(lint_tool), "--only", "container_only", "--json"])
            self.assertEqual(bad_only.returncode, 1)
            self.assertFalse(json.loads(bad_only.stdout)["ok"])
            broken_plugin.unlink()

            # 2. --brief 交接提醒不受 10 条截断与空格路径影响
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: baseline"], cwd=dest).returncode, 0)
            for idx in range(12):
                (dest / "src" / f"file with space {idx:02d}.py").write_text("x = 1\n", encoding="utf-8")
            brief_warn = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"]).stdout)
            self.assertTrue(brief_warn["handoff_reminder"])
            (dest / "AGENTS.md").write_text((dest / "AGENTS.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
            brief_ok = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"]).stdout)
            self.assertFalse(brief_ok["handoff_reminder"])

            # 3. task_ctl 点文件前导点保留 + 裸目录与 ** 交集判定
            t_spec = importlib.util.spec_from_file_location("task_ctl_audit", dest / "ai_src" / "task_ctl.py")
            assert t_spec is not None and t_spec.loader is not None
            tmod = importlib.util.module_from_spec(t_spec)
            t_spec.loader.exec_module(tmod)
            self.assertEqual(tmod._norm_pattern(".docker/Dockerfile"), ".docker/Dockerfile")
            self.assertEqual(tmod._norm_pattern("./.github/workflows/ci.yml"), ".github/workflows/ci.yml")
            self.assertTrue(tmod._patterns_overlap("src/**/core.py", "src/solver/sub"))

            # 4. upgrade_project 冲突自愈：手动用 .new 覆盖原文件后不传 --force 应恢复 complete 并清理 .new
            log_p = dest / "ai_src" / "log_tool.py"
            log_p.write_text(log_p.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8")
            c_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"])
            self.assertEqual(c_res.returncode, 2)
            new_p = dest / "ai_src" / "log_tool.py.new"
            self.assertTrue(new_p.is_file())
            shutil.copy2(new_p, log_p)
            heal_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"])
            self.assertEqual(heal_res.returncode, 0, msg=heal_res.stdout + heal_res.stderr)
            self.assertFalse(new_p.exists())
            heal_manifest = json.loads((dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(heal_manifest["upgrade_status"], "complete")
            self.assertEqual(heal_manifest["pending_conflicts"], [])

            # 5. docx_ooxml 损坏 XML 不静默放行 & docx_polish 连续两次幂等
            ooxml_spec = importlib.util.spec_from_file_location("docx_ooxml_audit", dest / "ai_src" / "docx_ooxml.py")
            assert ooxml_spec is not None and ooxml_spec.loader is not None
            ooxml = importlib.util.module_from_spec(ooxml_spec)
            ooxml_spec.loader.exec_module(ooxml)

            polish_spec = importlib.util.spec_from_file_location("docx_polish_audit", dest / "ai_src" / "docx_polish.py")
            assert polish_spec is not None and polish_spec.loader is not None
            polish = importlib.util.module_from_spec(polish_spec)
            polish_spec.loader.exec_module(polish)

            broken_xml_docx = tmp_dir / "broken_xml.docx"
            with zipfile.ZipFile(broken_xml_docx, "w") as zf:
                zf.writestr("word/document.xml", "<w:document><broken")
            probs = ooxml.audit_ooxml(broken_xml_docx)
            self.assertTrue(any("XML 解析失败" in p for p in probs))

            idem_raw = tmp_dir / "idem_raw.docx"
            idem_out1 = tmp_dir / "idem_1.docx"
            idem_out2 = tmp_dir / "idem_2.docx"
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
                '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                "</w:styles>"
            )
            doc = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、引言</w:t></w:r></w:p><w:sectPr/></w:body></w:document>'
            )
            rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
            with zipfile.ZipFile(idem_raw, "w") as zf:
                zf.writestr("[Content_Types].xml", ct)
                zf.writestr("word/styles.xml", st)
                zf.writestr("word/document.xml", doc)
                zf.writestr("word/_rels/document.xml.rels", rels)
            polish.finalize_docx(idem_raw, idem_out1)
            polish.finalize_docx(idem_out1, idem_out2)
            with zipfile.ZipFile(idem_out2) as zf:
                ct2 = zf.read("[Content_Types].xml").decode("utf-8")
                rels2 = zf.read("word/_rels/document.xml.rels").decode("utf-8")
            self.assertEqual(ct2.count("/word/footer_cover.xml"), 1)
            self.assertEqual(rels2.count("footer_cover.xml"), 1)
            self.assertEqual(ooxml.audit_ooxml(idem_out2), [])

            # 6. tex_to_docx._resolve_project_root 正确定位深层 TeX 所属项目根
            t2d_spec = importlib.util.spec_from_file_location("tex_to_docx_audit", dest / "ai_src" / "tex_to_docx.py")
            assert t2d_spec is not None and t2d_spec.loader is not None
            t2d = importlib.util.module_from_spec(t2d_spec)
            t2d_spec.loader.exec_module(t2d)
            deep_tex = dest / "docs" / "sub" / "a" / "main.tex"
            deep_tex.parent.mkdir(parents=True)
            deep_tex.write_text("\\section{测试}\n", encoding="utf-8")
            self.assertEqual(t2d._resolve_project_root(deep_tex), dest.resolve())

    def test_v040_precommit_encoding_and_fail_closed_gates(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "v040_gov"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "v040_gov", "--container", "v040_box", "--packs", "parallel,changelog"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"
            log_tool = dest / "ai_src" / "log_tool.py"

            # 1. pre-commit 钩子插入到 exit 0 之前且治理失败返回非 0
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            hook_path = dest / ".git" / "hooks" / "pre-commit"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\necho before\nexit 0\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--install-hook"]).returncode, 0)
            hook_txt = hook_path.read_text(encoding="utf-8")
            self.assertLess(hook_txt.index("KIT:PRE-COMMIT BEGIN"), hook_txt.index("exit 0"))
            self.assertIn("|| exit 1", hook_txt)

            # 2. GBK 管道下输出含 🔒 / ⚠️ 不崩溃且 log_tool 事务完整
            agents_p = dest / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(orig_agents.replace("小步修改", "篡改测试"), encoding="utf-8")
            gbk_env = {**os.environ, "PYTHONIOENCODING": "gbk", "PYTHONUTF8": "0"}
            gbk_lint = subprocess.run([sys.executable, str(lint_tool)], cwd=str(dest), env=gbk_env, capture_output=True, check=False)
            self.assertEqual(gbk_lint.returncode, 1)
            self.assertNotIn("UnicodeEncodeError", gbk_lint.stderr.decode("gbk", errors="replace"))
            gbk_brief = subprocess.run([sys.executable, str(lint_tool), "--brief"], cwd=str(dest), env=gbk_env, capture_output=True, check=False)
            self.assertEqual(gbk_brief.returncode, 0)
            gbk_log = subprocess.run(
                [sys.executable, str(log_tool), "add", "--tool", "Codex", "-l", "M", "-a", "breaking", "-t", "code", "-m", "破坏性变更"],
                cwd=str(dest),
                env=gbk_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(gbk_log.returncode, 0, msg=gbk_log.stderr.decode("gbk", errors="replace"))
            self.assertEqual(_run([sys.executable, str(log_tool), "validate"]).returncode, 0)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 3. UTF-8 BOM 容忍与根目录 .env 引号剥离
            for jp in (dest / "ai_docs" / "lint_config.json", dest / "ai_docs" / ".kit-manifest.json"):
                jp.write_text("\ufeff" + jp.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            (dest / ".env").write_text('\ufeffPIP_INDEX_URL="https://pypi.example.com/simple"\n', encoding="utf-8")
            scripts_dir = REPO_ROOT / "scripts"
            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            import kit_common
            self.assertEqual(kit_common.read_root_env(dest)["PIP_INDEX_URL"], "https://pypi.example.com/simple")

            # 4. 中文路径 + linked worktree + task_ctl 边界/重命名/劫持防护
            cn_main = tmp_dir / "测试主仓"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(cn_main), "--name", "cn_proj", "--container", "cn_box", "--packs", "parallel,changelog"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=cn_main).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=cn_main).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=cn_main).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=cn_main).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: init"], cwd=cn_main).returncode, 0)
            wt1 = tmp_dir / "修复1"
            wt2 = tmp_dir / "功能1"
            self.assertEqual(_run(["git", "worktree", "add", "-b", "br-fix1", str(wt1)], cwd=cn_main).returncode, 0)
            self.assertEqual(_run(["git", "worktree", "add", "-b", "br-feat1", str(wt2)], cwd=cn_main).returncode, 0)

            t_spec = importlib.util.spec_from_file_location("task_ctl_v040", cn_main / "ai_src" / "task_ctl.py")
            assert t_spec is not None and t_spec.loader is not None
            tmod = importlib.util.module_from_spec(t_spec)
            t_spec.loader.exec_module(tmod)
            self.assertTrue(tmod._patterns_overlap("src/solver", "src/*/x.py"))
            self.assertFalse(tmod._patterns_overlap("src/**/*.py", "src/README.md"))

            self.assertEqual(
                _run([sys.executable, str(wt1 / "ai_src" / "task_ctl.py"), "new", "trk1", "--tool", "Codex", "--files", "src/solver", "--goal", "修复"]).returncode,
                0,
            )
            # 另一 worktree 禁止复用同名轨道劫持注册表
            hijack = _run([sys.executable, str(wt2 / "ai_src" / "task_ctl.py"), "new", "trk1", "--tool", "Codex", "--files", "docs/**", "--goal", "劫持"])
            self.assertNotEqual(hijack.returncode, 0)
            # git mv 越界重命名必须被 check --staged 拦截
            (wt1 / "src" / "solver").mkdir(parents=True, exist_ok=True)
            self.assertEqual(_run(["git", "mv", "AGENTS.md", "src/solver/stolen.md"], cwd=wt1).returncode, 0)
            mv_bad = _run([sys.executable, str(wt1 / "ai_src" / "task_ctl.py"), "check", "--staged"], cwd=wt1)
            self.assertNotEqual(mv_bad.returncode, 0)

            # 5. fail-closed 治理门禁
            # 5a) 缺 .kit-manifest.json 阻断
            manifest_p = dest / "ai_docs" / ".kit-manifest.json"
            saved_manifest = manifest_p.read_text(encoding="utf-8")
            manifest_p.unlink()
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            manifest_p.write_text(saved_manifest, encoding="utf-8")

            # 5b) 篡改 Section 0 与夹带缝隙内容阻断
            agents_p.write_text(orig_agents.replace("新会话或切换任务阶段", "篡改阅读须知"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents.replace("<!-- KIT:PART-A END -->", "<!-- KIT:PART-A END -->\n夹带未授权规则"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 5c) 缺 .gitignore 阻断
            gi_p = dest / ".gitignore"
            saved_gi = gi_p.read_text(encoding="utf-8")
            gi_p.unlink()
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            gi_p.write_text(saved_gi, encoding="utf-8")

            # 5d) decisions.md 非法标题阻断
            dec_p = dest / "ai_docs" / "decisions.md"
            saved_dec = dec_p.read_text(encoding="utf-8")
            dec_p.write_text(saved_dec.replace("## D001", "## D001 附带标题"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            dec_p.write_text(saved_dec, encoding="utf-8")

            # 5e) 大小写不匹配链接阻断
            agents_p.write_text(orig_agents + "\n- 大小写测试：[readme](readme.md)\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 5f) topics/INDEX.md 路由不误报互引
            (dest / "ai_docs" / "topics" / "specification-demo.md").write_text("# demo\n", encoding="utf-8")
            (dest / "ai_docs" / "topics" / "INDEX.md").write_text("# 索引\n\n- [demo](specification-demo.md)\n", encoding="utf-8")
            agents_p.write_text(
                orig_agents.rstrip("\n") + "\n| 索引 | [INDEX](ai_docs/topics/INDEX.md) |\n",
                encoding="utf-8",
            )
            self.assertIn("INDEX.md", agents_p.read_text(encoding="utf-8"))
            idx_json = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"]).stdout)
            self.assertTrue(idx_json["ok"])
            self.assertFalse(any("横向互引" in w for w in idx_json["warnings"]))
            self.assertFalse(any("孤儿专题" in w for w in idx_json["warnings"]))
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 5g) 自定义插件不得顶替 governance
            hijack_plug = dest / "ai_src" / "lint_checks" / "check_zz.py"
            hijack_plug.write_text('NAME = "governance"\ndef run(ctx):\n    return [], []\n', encoding="utf-8")
            plug_list = json.loads(_run([sys.executable, str(lint_tool), "--list", "--json"]).stdout)
            self.assertIn("check_zz", plug_list["load_errors"])
            hijack_plug.unlink()

    def test_v040_upgrade_adopt_resolve_and_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # 1. create_project 禁止包含仓库的 dest 与碰撞 archive-dir
            parent_dest = REPO_ROOT.parent
            bad_parent = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(parent_dest), "--name", "badp", "--container", "badp_box"])
            self.assertNotEqual(bad_parent.returncode, 0)
            bad_arch = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "arch_bad"), "--name", "ab", "--container", "ab_box", "--archive-dir", "ai_src"])
            self.assertNotEqual(bad_arch.returncode, 0)

            # 2. --adopt 不覆盖存量项目中被修改过的受管文件、Part A 与无标记 TOOLS.md
            leg = tmp_dir / "adopt_mod"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(leg), "--name", "adopt_mod", "--container", "ad_box", "--packs", "none"]).returncode,
                0,
            )
            (leg / "ai_docs" / ".kit-manifest.json").unlink()
            (leg / "ai_src" / "lint.py").write_text((leg / "ai_src" / "lint.py").read_text(encoding="utf-8") + "\n# legacy edit\n", encoding="utf-8")
            (leg / "AGENTS.md").write_text((leg / "AGENTS.md").read_text(encoding="utf-8").replace("小步修改", "存量定制步骤"), encoding="utf-8")
            (leg / "ai_src" / "TOOLS.md").write_text("# 工具索引\n\n| 自定义 | `my_custom.py` | 存量脚本 | `python ai_src/my_custom.py` |\n", encoding="utf-8")

            ad_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg), "--adopt"])
            self.assertEqual(ad_res.returncode, 2, msg=ad_res.stdout + ad_res.stderr)
            self.assertIn("# legacy edit", (leg / "ai_src" / "lint.py").read_text(encoding="utf-8"))
            self.assertIn("存量定制步骤", (leg / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn("my_custom.py", (leg / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"))
            self.assertTrue((leg / "ai_src" / "lint.py.new").is_file())
            self.assertTrue((leg / "AGENTS.md.part-a.new").is_file())
            self.assertTrue((leg / "ai_src" / "TOOLS.md.new").is_file())

            # 3. H1 回归：未登记文件冲突在二次升级时仍保留本地版本
            proj = tmp_dir / "h1_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "h1_proj", "--container", "h1_box", "--packs", "none"]).returncode,
                0,
            )
            (proj / "ai_src" / "render_preview.py").write_text("# user pre-existing preview\n", encoding="utf-8")
            r1 = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--add-pack", "report-cn"])
            self.assertEqual(r1.returncode, 2)
            self.assertIn("# user pre-existing preview", (proj / "ai_src" / "render_preview.py").read_text(encoding="utf-8"))
            r2 = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)])
            self.assertEqual(r2.returncode, 2)
            self.assertIn("# user pre-existing preview", (proj / "ai_src" / "render_preview.py").read_text(encoding="utf-8"))

            # 4. --resolve 合并后保留本地改动并完成收口
            res_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--resolve"])
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertFalse((proj / "ai_src" / "render_preview.py.new").exists())
            self.assertIn("# user pre-existing preview", (proj / "ai_src" / "render_preview.py").read_text(encoding="utf-8"))
            m_after = json.loads((proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_after["upgrade_status"], "complete")
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)]).returncode, 0)

            # 5. 重复 --add-pack 不重复写 B2/B4、用户已有 numpy 不被 --remove-pack 误删、降级保护与带注释 Dockerfile FROM 更新
            (proj / ".docker" / "requirements.txt").write_text("numpy\n", encoding="utf-8")
            (proj / ".docker" / "Dockerfile").write_text("# syntax=docker/dockerfile:1\n" + (proj / ".docker" / "Dockerfile").read_text(encoding="utf-8"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--add-pack", "sci-compute"]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--add-pack", "sci-compute"]).returncode, 0)
            agents_txt = (proj / "AGENTS.md").read_text(encoding="utf-8")
            self.assertEqual(agents_txt.count("300 DPI"), 1)
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--remove-pack", "sci-compute"]).returncode, 0)
            self.assertIn("numpy", (proj / ".docker" / "requirements.txt").read_text(encoding="utf-8"))

            # 降级拒绝
            m_after = json.loads((proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m_after["kit_version"] = "9.9.9"
            (proj / "ai_docs" / ".kit-manifest.json").write_text(json.dumps(m_after, ensure_ascii=False, indent=2), encoding="utf-8")
            dg_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)])
            self.assertEqual(dg_res.returncode, 1)

    def test_v040_report_cn_fixes(self) -> None:
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "rep_v040"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "rep_v040", "--container", "rep_box", "--packs", "report-cn"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"

            ooxml_spec = importlib.util.spec_from_file_location("docx_ooxml_v040", dest / "ai_src" / "docx_ooxml.py")
            assert ooxml_spec is not None and ooxml_spec.loader is not None
            ooxml = importlib.util.module_from_spec(ooxml_spec)
            ooxml_spec.loader.exec_module(ooxml)

            polish_spec = importlib.util.spec_from_file_location("docx_polish_v040", dest / "ai_src" / "docx_polish.py")
            assert polish_spec is not None and polish_spec.loader is not None
            polish = importlib.util.module_from_spec(polish_spec)
            polish_spec.loader.exec_module(polish)

            omml_spec = importlib.util.spec_from_file_location("omml_v040", dest / "ai_src" / "latex_to_omml.py")
            assert omml_spec is not None and omml_spec.loader is not None
            omml = importlib.util.module_from_spec(omml_spec)
            omml_spec.loader.exec_module(omml)

            # 1. 公式编号 run 中 rPr 在首位，audit_ooxml 拦截 rPr 后置；sectPr 交错页眉页脚与 trPr 放行；Ignorable 保留；三线表框线保留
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
            # 三线表仅保留 top/bottom，未被换成 insideV
            tbl_bdr = out_doc_el.find(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tblBorders")
            assert tbl_bdr is not None
            self.assertIsNone(tbl_bdr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}insideV"))
            # check_docx 放行无 numPr 的 1.1.1 三级标题
            self.assertEqual(_run([sys.executable, str(lint_tool), "--skip", "governance", "--docx", str(out_docx)]).returncode, 0)

            # 2. latex_to_omml 生成的片段在无 xmlns:m 的 <p:sld> 中可独立解析且允许 flow:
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

            # 3. check_tex: 行内数学括号、\num{}、主文件目录 \input 与 article 层级
            tex_dir = dest / "docs" / "tex_v040"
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

            # 4. check_pptx: 中文紧贴裸下划线检出 + fig_1.png 不误报
            pptx_p = dest / "deliverables" / "v040.pptx"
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

            # 5. _doc_common SCI_NOTATION_RE 不误报十六进制哈希
            dc_spec = importlib.util.spec_from_file_location("_doc_common_v040", dest / "ai_src" / "lint_checks" / "_doc_common.py")
            assert dc_spec is not None and dc_spec.loader is not None
            dc = importlib.util.module_from_spec(dc_spec)
            dc_spec.loader.exec_module(dc)
            self.assertIsNone(dc.SCI_NOTATION_RE.search("提交 8e3f2a1 完成"))
            self.assertIsNotNone(dc.SCI_NOTATION_RE.search("误差 1.5e-4。"))

    def test_v050_zero_overhead_packs_and_v04_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 省略 --container 默认生成且 2) 默认 --packs none 零冗余文件
            zero_dest = tmp_dir / "zero_proj"
            z_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(zero_dest), "--name", "zero_proj"])
            self.assertEqual(z_res.returncode, 0, msg=z_res.stdout + z_res.stderr)
            self.assertTrue((zero_dest / "compose.yml").is_file())
            self.assertTrue((zero_dest / "ai_docs" / ".kit-manifest.json").is_file())
            for absent in (
                zero_dest / "ai_src" / "log_tool.py",
                zero_dest / "ai_src" / "task_ctl.py",
                zero_dest / "ai_src" / "docker_ctl.py",
                zero_dest / "ai_docs" / "events.jsonl",
            ):
                self.assertFalse(absent.exists(), f"零开销底座不应包含 {absent}")
            self.assertEqual(_run([sys.executable, str(zero_dest / "ai_src" / "lint.py")]).returncode, 0)
            brief_res = _run([sys.executable, str(zero_dest / "ai_src" / "lint.py"), "--brief", "--json"])
            self.assertEqual(brief_res.returncode, 0, msg=brief_res.stdout + brief_res.stderr)
            brief_data = json.loads(brief_res.stdout)
            self.assertTrue(brief_data["container"]["configured"])

            # 3) 未启用 changelog 包时 --tags 必须 fail-closed 报错
            bad_tags = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad_tags"), "--name", "bad_tags", "--tags", "foo:bar"]
            )
            self.assertNotEqual(bad_tags.returncode, 0)

            # 4) 先启用 sci-compute，再 --add-pack parallel,changelog 验证注入与 log_tags 合并及卸载清理
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(zero_dest), "--add-pack", "sci-compute"]).returncode, 0)
            add_pc = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(zero_dest), "--add-pack", "parallel,changelog"])
            self.assertEqual(add_pc.returncode, 0, msg=add_pc.stdout + add_pc.stderr)
            for present in (
                zero_dest / "ai_src" / "task_ctl.py",
                zero_dest / "ai_src" / "log_tool.py",
                zero_dest / "ai_docs" / ".gitattributes",
                zero_dest / "ai_docs" / "log_schema.json",
                zero_dest / "ai_docs" / "events.jsonl",
                zero_dest / "ai_docs" / "changelog.md",
            ):
                self.assertTrue(present.is_file(), f"缺少能力包文件: {present}")
            schema = json.loads((zero_dest / "ai_docs" / "log_schema.json").read_text(encoding="utf-8"))
            self.assertIn("calc", schema["tags"])
            self.assertIn("plot", schema["tags"])
            tools_txt = (zero_dest / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
            self.assertIn("task_ctl.py", tools_txt)
            self.assertIn("log_tool.py", tools_txt)
            agents_txt = (zero_dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("task_ctl.py", agents_txt)
            self.assertIn("log_tool.py", agents_txt)
            self.assertIn("changelog.md", agents_txt)

            # 5) changelog.md 失步时 governance 仅告警不阻断，log_tool.py validate 返回 1
            (zero_dest / "ai_docs" / "changelog.md").write_text("# out of sync\n", encoding="utf-8")
            gov_warn = _run([sys.executable, str(zero_dest / "ai_src" / "lint.py"), "--only", "governance", "--json"])
            self.assertEqual(gov_warn.returncode, 0, msg=gov_warn.stdout + gov_warn.stderr)
            self.assertTrue(any("changelog.md" in w for w in json.loads(gov_warn.stdout)["warnings"]))
            val_fail = _run([sys.executable, str(zero_dest / "ai_src" / "log_tool.py"), "validate"])
            self.assertEqual(val_fail.returncode, 1)

            # 卸载 parallel,changelog 清理受管文件但保留种子历史
            rm_pc = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(zero_dest), "--remove-pack", "parallel,changelog"])
            self.assertEqual(rm_pc.returncode, 0, msg=rm_pc.stdout + rm_pc.stderr)
            self.assertFalse((zero_dest / "ai_src" / "task_ctl.py").exists())
            self.assertFalse((zero_dest / "ai_src" / "log_tool.py").exists())
            self.assertFalse((zero_dest / "ai_docs" / ".gitattributes").exists())
            self.assertTrue((zero_dest / "ai_docs" / "events.jsonl").is_file())
            self.assertTrue((zero_dest / "ai_docs" / "changelog.md").is_file())

            # 6) 模拟 v0.4.0 项目平滑升级至 v0.5.0
            v04_dest = tmp_dir / "v04_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(v04_dest), "--name", "v04_proj", "--container", "v04_box", "--packs", "none"]).returncode,
                0,
            )
            scripts_dir = REPO_ROOT / "scripts"
            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            import kit_common

            # 构造 v0.4.0 布局：kit_manifest.json、.docker/docker-compose.yml、.docker/.env、ai_src/docker_ctl.py、.docker/base/stack.json
            (v04_dest / "compose.yml").unlink()
            (v04_dest / ".docker" / "docker-compose.yml").write_text("name: v04_proj\nservices:\n  toolbox:\n    image: x\n", encoding="utf-8")
            (v04_dest / ".docker" / ".env").write_text("APT_MIRROR=mirrors.example.com\n", encoding="utf-8")
            dctl_stub = "# v0.4.0 docker_ctl stub\n"
            (v04_dest / "ai_src" / "docker_ctl.py").write_text(dctl_stub, encoding="utf-8")
            (v04_dest / ".docker" / "base" / "stack.json").write_text('{"layers": []}\n', encoding="utf-8")

            m04 = json.loads((v04_dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m04["kit_version"] = "0.4.0"
            m04["managed"]["ai_src/docker_ctl.py"] = kit_common.sha256_text(dctl_stub)
            m04["managed"][".docker/base/stack.json"] = kit_common.sha256_text((v04_dest / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
            m04["managed"][".docker/docker-compose.yml"] = kit_common.sha256_text((v04_dest / ".docker" / "docker-compose.yml").read_text(encoding="utf-8"))
            (v04_dest / "ai_docs" / ".kit-manifest.json").unlink()
            (v04_dest / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m04, ensure_ascii=False, indent=2), encoding="utf-8")

            mig_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_dest)])
            self.assertEqual(mig_res.returncode, 0, msg=mig_res.stdout + mig_res.stderr)
            self.assertFalse((v04_dest / "ai_docs" / "kit_manifest.json").exists())
            self.assertTrue((v04_dest / "ai_docs" / ".kit-manifest.json").is_file())
            self.assertFalse((v04_dest / ".docker" / ".env").exists())
            self.assertIn("APT_MIRROR=mirrors.example.com", (v04_dest / ".env").read_text(encoding="utf-8"))
            self.assertFalse((v04_dest / "ai_src" / "docker_ctl.py").exists())
            self.assertFalse((v04_dest / ".docker" / "base" / "stack.json").exists())
            self.assertFalse((v04_dest / ".docker" / "docker-compose.yml").exists())
            self.assertTrue((v04_dest / "compose.yml").is_file())
            self.assertEqual(_run([sys.executable, str(v04_dest / "ai_src" / "lint.py")]).returncode, 0)

    def test_v050_polish_stale_refs_compose_and_brief(self) -> None:
        # a) template/ 与 packs/ 全量扫描零退役引用
        for root_dir in (TEMPLATE_DIR, PACKS_DIR):
            for fp in root_dir.rglob("*"):
                if not fp.is_file() or "__pycache__" in fp.parts or fp.suffix in (".pyc", ".pyo"):
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                for stale in ("docker_ctl.py", "stack.json", "compose.report-cn.yml"):
                    self.assertNotIn(stale, txt, f"{fp} 仍包含已退役引用: {stale}")

        # b) template/compose.yml 使用单横杠 ${VAR-default}
        tpl_compose = (TEMPLATE_DIR / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("APT_MIRROR: ${APT_MIRROR-", tpl_compose)
        self.assertNotIn("APT_MIRROR: ${APT_MIRROR:-", tpl_compose)
        self.assertIn("PIP_INDEX_URL: ${PIP_INDEX_URL-", tpl_compose)
        self.assertNotIn("PIP_INDEX_URL: ${PIP_INDEX_URL:-", tpl_compose)

        # e) 外层 log_tool.py validate 在仓库根目录无需 --root . 即可执行
        val_outer = _run([sys.executable, str(LOG_TOOL), "validate"], cwd=REPO_ROOT)
        self.assertEqual(val_outer.returncode, 0, msg=val_outer.stdout + val_outer.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # b) report-cn compose.yml 含 report-base additional_contexts 与单横杠 PIP_INDEX_URL
            rc_dest = tmp_dir / "rc_compose"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rc_dest), "--name", "rc_compose", "--packs", "report-cn"]).returncode,
                0,
            )
            rc_compose = (rc_dest / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("report-base:", rc_compose)
            self.assertIn("additional_contexts:", rc_compose)
            self.assertIn("common-ai-base:0.5: service:base-image", rc_compose)
            self.assertIn("PIP_INDEX_URL: ${PIP_INDEX_URL-", rc_compose)
            self.assertNotIn("PIP_INDEX_URL: ${PIP_INDEX_URL:-", rc_compose)

            # c) --packs none 下 lint.py --brief 纯文本零冗余且不提及 events.jsonl（含 handoff_reminder 触发场景）
            zero_dest = tmp_dir / "zero_brief"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(zero_dest), "--name", "zero_brief", "--packs", "none"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=zero_dest).returncode, 0)
            (zero_dest / "src").mkdir(exist_ok=True)
            (zero_dest / "src" / "dirty.py").write_text("x = 1\n", encoding="utf-8")

            brief_txt = _run([sys.executable, str(zero_dest / "ai_src" / "lint.py"), "--brief"], cwd=zero_dest)
            self.assertEqual(brief_txt.returncode, 0, msg=brief_txt.stdout + brief_txt.stderr)
            self.assertNotIn("[并行任务卡]", brief_txt.stdout)
            self.assertNotIn("[最近事件]", brief_txt.stdout)
            self.assertIn("AGENTS.md B1", brief_txt.stdout)
            self.assertNotIn("events.jsonl", brief_txt.stdout)

            brief_json_res = _run([sys.executable, str(zero_dest / "ai_src" / "lint.py"), "--brief", "--json"], cwd=zero_dest)
            self.assertEqual(brief_json_res.returncode, 0, msg=brief_json_res.stdout + brief_json_res.stderr)
            brief_json = json.loads(brief_json_res.stdout)
            self.assertTrue(brief_json["handoff_reminder"])

    def test_v050_worktree_env_sync_and_manifest_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            main_dir = tmp_dir / "wt_main"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(main_dir), "--name", "wt_proj", "--packs", "parallel"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=main_dir).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=main_dir).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=main_dir).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=main_dir).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=main_dir).returncode, 0)
            (main_dir / ".env").write_text("HOST_UID=1000\nHOST_GID=1000\n", encoding="utf-8")

            wt_dir = tmp_dir / "wt_feat"
            wt_add = _run(["git", "worktree", "add", str(wt_dir), "-b", "feat/wt1"], cwd=main_dir)
            self.assertEqual(wt_add.returncode, 0, msg=wt_add.stdout + wt_add.stderr)
            try:
                self.assertFalse((wt_dir / ".env").exists())
                b_txt = _run([sys.executable, str(wt_dir / "ai_src" / "lint.py"), "--brief"], cwd=wt_dir)
                self.assertEqual(b_txt.returncode, 0, msg=b_txt.stdout + b_txt.stderr)
                self.assertIn("git worktree", b_txt.stdout)
                self.assertIn(".env", b_txt.stdout)

                b_json = json.loads(_run([sys.executable, str(wt_dir / "ai_src" / "lint.py"), "--brief", "--json"], cwd=wt_dir).stdout)
                self.assertTrue(b_json["worktree_env_reminder"])

                new_res = _run(
                    [
                        sys.executable,
                        str(wt_dir / "ai_src" / "task_ctl.py"),
                        "new",
                        "feat_wt1",
                        "--tool",
                        "Codex",
                        "--files",
                        "src/a.py",
                        "--goal",
                        "test worktree",
                    ],
                    cwd=wt_dir,
                )
                self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
                self.assertTrue((wt_dir / ".env").is_file())
                self.assertIn("HOST_UID=1000", (wt_dir / ".env").read_text(encoding="utf-8"))

                b_json2 = json.loads(_run([sys.executable, str(wt_dir / "ai_src" / "lint.py"), "--brief", "--json"], cwd=wt_dir).stdout)
                self.assertFalse(b_json2["worktree_env_reminder"])

                wt_manifest_p = wt_dir / "ai_docs" / ".kit-manifest.json"
                saved_wt_manifest = wt_manifest_p.read_text(encoding="utf-8")
                wt_manifest_p.write_text(saved_wt_manifest + "\n", encoding="utf-8")
                chk_res = _run(
                    [sys.executable, str(wt_dir / "ai_src" / "task_ctl.py"), "check", "--track", "feat_wt1"],
                    cwd=wt_dir,
                )
                self.assertEqual(chk_res.returncode, 1, msg=chk_res.stdout + chk_res.stderr)
                self.assertIn("并行禁止直接改动治理文档", chk_res.stderr)
                self.assertIn(".kit-manifest.json", chk_res.stderr)
                wt_manifest_p.write_text(saved_wt_manifest, encoding="utf-8")
            finally:
                _run(["git", "worktree", "remove", "--force", str(wt_dir)], cwd=main_dir)

    def test_v050_authentic_v04_migration_and_conflict_header(self) -> None:
        tpl_ver, _ = _tpl_version_and_series()
        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common

        def _make_authentic_v04(dest: Path, name: str) -> None:
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", name, "--container", f"{name}_box", "--packs", "none"]).returncode,
                0,
            )
            (dest / "compose.yml").unlink()
            (dest / ".docker" / "docker-compose.yml").write_text(f"name: {name}\nservices:\n  toolbox:\n    image: x\n", encoding="utf-8")
            (dest / ".docker" / ".env").write_text("APT_MIRROR=mirrors.example.com\n", encoding="utf-8")
            dctl_stub = "# v0.4.0 docker_ctl stub\n"
            (dest / "ai_src" / "docker_ctl.py").write_text(dctl_stub, encoding="utf-8")
            (dest / ".docker" / "base" / "stack.json").write_text('{"layers": []}\n', encoding="utf-8")

            # 构造真实 v0.4.0 Part B：含 stack.json、B5 中的 changelog.md/log_schema.json 行，及仅 1 行 create_project 的 events.jsonl 与 .gitkeep-only reports/tasks
            agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8")
            agents_txt = agents_txt.replace(f"`v{tpl_ver}`", "`v0.4.0`")
            b5_header = "| 什么时候读 | 文件 |\n|---|---|\n"
            self.assertIn(b5_header, agents_txt)
            agents_txt = agents_txt.replace(
                b5_header,
                b5_header + "| 变更日志 | [changelog.md](ai_docs/changelog.md) / [log_schema.json](ai_docs/log_schema.json) |\n",
                1,
            )
            self.assertIn("changelog.md", agents_txt)
            agents_txt += "\n- 技术栈：[stack.json](.docker/base/stack.json)\n"
            (dest / "AGENTS.md").write_text(agents_txt, encoding="utf-8")

            (dest / "ai_docs" / "events.jsonl").write_text(
                '{"id":"E0001","ts":"2026-01-01 00:00","tool":"create_project","level":"B","action":"init","tags":["init"],"msg":"初始化项目"}\n',
                encoding="utf-8",
            )
            (dest / "ai_docs" / "changelog.md").write_text("# Changelog\n", encoding="utf-8")
            (dest / "ai_docs" / "log_schema.json").write_text('{"tags": {}}\n', encoding="utf-8")
            (dest / "ai_docs" / "reports").mkdir(parents=True, exist_ok=True)
            (dest / "ai_docs" / "reports" / ".gitkeep").write_text("", encoding="utf-8")
            (dest / "ai_docs" / "tasks").mkdir(parents=True, exist_ok=True)
            (dest / "ai_docs" / "tasks" / ".gitkeep").write_text("", encoding="utf-8")

            m04 = json.loads((dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m04["kit_version"] = "0.4.0"
            m04["managed"]["ai_src/docker_ctl.py"] = kit_common.sha256_text(dctl_stub)
            m04["managed"][".docker/base/stack.json"] = kit_common.sha256_text((dest / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
            m04["managed"][".docker/docker-compose.yml"] = kit_common.sha256_text((dest / ".docker" / "docker-compose.yml").read_text(encoding="utf-8"))
            (dest / "ai_docs" / ".kit-manifest.json").unlink()
            (dest / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m04, ensure_ascii=False, indent=2), encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # f) 真实 v0.4.0 项目平滑升级至 v0.5.0
            v04_auth = tmp_dir / "v04_auth"
            _make_authentic_v04(v04_auth, "v04_auth")
            mig_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_auth)])
            self.assertEqual(mig_res.returncode, 0, msg=mig_res.stdout + mig_res.stderr)
            self.assertEqual(_check_md_links(v04_auth / "AGENTS.md"), [])
            self.assertNotIn("changelog.md", (v04_auth / "AGENTS.md").read_text(encoding="utf-8"))
            for removed in (
                v04_auth / "ai_docs" / "events.jsonl",
                v04_auth / "ai_docs" / "changelog.md",
                v04_auth / "ai_docs" / "log_schema.json",
                v04_auth / "ai_docs" / "reports",
                v04_auth / "ai_docs" / "tasks",
            ):
                self.assertFalse(removed.exists(), f"v0.4 升级后不应残留孤儿文件或空目录: {removed}")
            lint_json_res = _run([sys.executable, str(v04_auth / "ai_src" / "lint.py"), "--json"])
            self.assertEqual(lint_json_res.returncode, 0, msg=lint_json_res.stdout + lint_json_res.stderr)
            lint_data = json.loads(lint_json_res.stdout)
            self.assertTrue(lint_data["ok"])
            self.assertEqual(lint_data["warnings"], [])

            # g1) 升级存在未解决冲突时 AGENTS.md 头部版本号保持旧 kit_version，--resolve 后更新
            v04_conf = tmp_dir / "v04_conf"
            _make_authentic_v04(v04_conf, "v04_conf")
            (v04_conf / "ai_src" / "TOOLS.md").write_text("# local modified TOOLS.md\n", encoding="utf-8")
            conf_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_conf)])
            self.assertEqual(conf_res.returncode, 2, msg=conf_res.stdout + conf_res.stderr)
            agents_conf = (v04_conf / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("`v0.4.0`", agents_conf)
            self.assertNotIn(f"`v{tpl_ver}`", agents_conf)
            m_conf = json.loads((v04_conf / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_conf["kit_version"], "0.4.0")
            self.assertEqual(m_conf.get("target_kit_version"), tpl_ver)

            res_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_conf), "--resolve"])
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertIn(f"`v{tpl_ver}`", (v04_conf / "AGENTS.md").read_text(encoding="utf-8"))

            # g2) --remove-pack report-cn 自动清理 .env 中的 HOST_FONTS_DIR
            rc_rm_dest = tmp_dir / "rc_rm"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rc_rm_dest), "--name", "rc_rm", "--packs", "report-cn"]).returncode,
                0,
            )
            (rc_rm_dest / ".env").write_text("HOST_UID=1000\nHOST_FONTS_DIR=/tmp/fonts\n", encoding="utf-8")
            rm_rc = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(rc_rm_dest), "--remove-pack", "report-cn"])
            self.assertEqual(rm_rc.returncode, 0, msg=rm_rc.stdout + rm_rc.stderr)
            env_after = (rc_rm_dest / ".env").read_text(encoding="utf-8")
            self.assertNotIn("HOST_FONTS_DIR", env_after)
            self.assertIn("HOST_UID=1000", env_after)

    def test_v050_tier1_benchmark_enhancements(self) -> None:
        # 1) template/compose.yml 安全基线 + template/.gitignore 本地覆写 + template/AGENTS.md 精简与 A2 task-
        tpl_compose = (TEMPLATE_DIR / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("\n  box:\n", tpl_compose)
        box_sec = tpl_compose.split("\n  box:\n", 1)[1]
        self.assertIn("init: true", box_sec)
        self.assertIn("no-new-privileges:true", box_sec)
        self.assertIn("pids_limit: 2048", box_sec)
        self.assertNotIn("cap_drop", tpl_compose)

        tpl_gi_lines = {ln.strip() for ln in (TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()}
        for local_pat in ("AGENTS.local.md", "CLAUDE.local.md", ".claude/settings.local.json"):
            self.assertIn(local_pat, tpl_gi_lines)

        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(tpl_agents.splitlines()), 105)
        a2_m = re.search(r"## A2\..*?(?=\n## A3\.)", tpl_agents, re.DOTALL)
        self.assertIsNotNone(a2_m)
        assert a2_m is not None
        self.assertIn("task-", a2_m.group(0))

        tpl_lint_cfg = json.loads((TEMPLATE_DIR / "ai_docs" / "lint_config.json").read_text(encoding="utf-8"))
        opts = tpl_lint_cfg["options"]
        self.assertEqual(opts["agents_warn_lines"], 160)
        self.assertEqual(opts["part_b_warn_lines"], 90)
        self.assertEqual(opts["agents_warn_chars"], 10000)
        self.assertEqual(opts["nested_agents_max_lines"], 80)

        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common

        def _snapshot_tree(root: Path) -> dict[str, bytes]:
            return {
                fp.relative_to(root).as_posix(): fp.read_bytes()
                for fp in sorted(root.rglob("*"))
                if fp.is_file() and ".git" not in fp.parts and "__pycache__" not in fp.parts
            }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 2) lint.py --brief recent_commits（含非 Git、0-commit 与 5 条上限）+ 已完结 topics/task-*.md 归档提醒
            proj = tmp_dir / "t1_brief_gov"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "t1_brief_gov", "--packs", "none"]).returncode,
                0,
            )
            lint_tool = proj / "ai_src" / "lint.py"

            nongit_b = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertFalse(nongit_b["git"]["is_git"])
            self.assertEqual(nongit_b["git"]["recent_commits"], [])

            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=proj).returncode, 0)

            zero_commit_json_res = _run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj)
            self.assertEqual(zero_commit_json_res.returncode, 0, msg=zero_commit_json_res.stdout + zero_commit_json_res.stderr)
            zero_commit_data = json.loads(zero_commit_json_res.stdout)
            self.assertTrue(zero_commit_data["git"]["is_git"])
            self.assertEqual(zero_commit_data["git"]["recent_commits"], [])
            zero_commit_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj)
            self.assertEqual(zero_commit_txt.returncode, 0, msg=zero_commit_txt.stdout + zero_commit_txt.stderr)
            self.assertNotIn("最近提交:", zero_commit_txt.stdout)

            self.assertEqual(_run(["git", "add", "."], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: commit-1"], cwd=proj).returncode, 0)
            for idx in range(2, 7):
                self.assertEqual(
                    _run(["git", "commit", "--allow-empty", "-m", f"chore: commit-{idx}"], cwd=proj).returncode,
                    0,
                )

            commits_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            recent = commits_json["git"]["recent_commits"]
            self.assertEqual(len(recent), 5)
            self.assertIn("commit-6", recent[0])
            self.assertIn("commit-2", recent[-1])
            self.assertFalse(any("commit-1" in c for c in recent))
            commits_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj)
            self.assertEqual(commits_txt.returncode, 0)
            self.assertIn("最近提交:", commits_txt.stdout)
            self.assertIn("commit-6", commits_txt.stdout)

            topics_dir = proj / "ai_docs" / "topics"
            done_topic = topics_dir / "task-done.md"
            wip_topic = topics_dir / "task-wip.md"
            empty_topic = topics_dir / "task-empty.md"
            done_topic.write_text("# 已完结计划\n\n- [x] 步骤一\n- [X] 步骤二\n", encoding="utf-8")
            wip_topic.write_text("# 进行中计划\n\n- [x] 步骤一\n- [ ] 步骤二\n", encoding="utf-8")
            empty_topic.write_text("# 无勾选项计划\n\n仅记录背景。\n", encoding="utf-8")

            tt_brief_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertEqual(tt_brief_json["completed_topic_tasks"], ["task-done.md"])
            tt_brief_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj)
            self.assertEqual(tt_brief_txt.returncode, 0)
            reminder_lines = [ln for ln in tt_brief_txt.stdout.splitlines() if "ai_docs/topics/archive/" in ln]
            self.assertEqual(len(reminder_lines), 1, msg=tt_brief_txt.stdout)
            self.assertIn("task-done.md", reminder_lines[0])
            self.assertNotIn("task-wip.md", reminder_lines[0])
            self.assertNotIn("task-empty.md", reminder_lines[0])

            tt_gov_res = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
            self.assertEqual(tt_gov_res.returncode, 0, msg=tt_gov_res.stdout + tt_gov_res.stderr)
            tt_gov = json.loads(tt_gov_res.stdout)
            self.assertTrue(tt_gov["ok"])
            self.assertTrue(any("task-done.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            self.assertFalse(any("task-wip.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            self.assertFalse(any("task-empty.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            done_topic.unlink()
            wip_topic.unlink()
            empty_topic.unlink()

            # 3) check_governance.py: 软阈值 [WARN] (160/90/10000) + 子目录 **/AGENTS.md 校验与 legacy 忽略
            agents_p = proj / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            pad_lines = "\n".join(f"  - 软阈值填充条目 {i:02d}：" + ("甲" * 60) for i in range(68))
            soft_agents = orig_agents.replace("\n## B4.", f"\n{pad_lines}\n\n## B4.", 1)
            agents_p.write_text(soft_agents, encoding="utf-8", newline="\n")
            soft_res = _run([sys.executable, str(lint_tool), "--only", "governance"], cwd=proj)
            self.assertEqual(soft_res.returncode, 0, msg=soft_res.stdout + soft_res.stderr)
            self.assertIn("[WARN]", soft_res.stdout)
            self.assertIn("AGENTS.md 全文行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md Part B 行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md 全文字符数接近上限", soft_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8", newline="\n")

            (proj / "src" / "helper.py").write_text("x = 1\n", encoding="utf-8")
            nested_p = proj / "src" / "AGENTS.md"
            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            nested_ok = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
            self.assertEqual(nested_ok.returncode, 0, msg=nested_ok.stdout + nested_ok.stderr)
            nested_ok_data = json.loads(nested_ok.stdout)
            self.assertTrue(nested_ok_data["ok"])
            self.assertTrue(any("AGENTS-NESTED" in ln for ln in nested_ok_data["logs"]))

            nested_cases = [
                ("# 过长局部规则\n" + "\n".join(f"- 规则 {i}" for i in range(81)) + "\n", "行数超限"),
                ("# 断链测试\n\n- [缺失](missing.py)\n", "断链"),
                ("# Part A 重复\n\n- 非法复制\n", "# Part A"),
                ("# 交接重复\n\n## B1. 局部交接\n", "## B1."),
            ]
            for body, expected_kw in nested_cases:
                nested_p.write_text(body, encoding="utf-8")
                bad_nested = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
                self.assertEqual(bad_nested.returncode, 1, msg=f"应拦截 {expected_kw}: {bad_nested.stdout}")
                bad_issues = json.loads(bad_nested.stdout)["issues"]
                self.assertTrue(
                    any("src/AGENTS.md" in iss and expected_kw in iss for iss in bad_issues),
                    msg=f"未命中预期错误 {expected_kw}: {bad_issues}",
                )

            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            bad_legacy_body = "# Part A\n## B1. 重复\n[断](no_such.md)\n" + ("\n".join(f"line {i}" for i in range(90))) + "\n"
            for ign_dir in ("legacy", "legacy_20261212-000000"):
                (proj / ign_dir).mkdir(parents=True, exist_ok=True)
                (proj / ign_dir / "AGENTS.md").write_text(bad_legacy_body, encoding="utf-8")
            ign_res = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
            self.assertEqual(ign_res.returncode, 0, msg=ign_res.stdout + ign_res.stderr)
            self.assertTrue(json.loads(ign_res.stdout)["ok"])

            # 4) upgrade_project.py: --diff / --check / --diff --check 联合，严格零磁盘写入
            up_proj = tmp_dir / "t1_upgrade"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(up_proj), "--name", "t1_upgrade", "--packs", "none"]).returncode,
                0,
            )
            snap_synced = _snapshot_tree(up_proj)
            chk_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--check"])
            self.assertEqual(chk_ok.returncode, 0, msg=chk_ok.stdout + chk_ok.stderr)
            self.assertIn("[OK]", chk_ok.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_synced)

            diff_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--diff"])
            self.assertEqual(diff_ok.returncode, 0, msg=diff_ok.stdout + diff_ok.stderr)
            self.assertEqual(_snapshot_tree(up_proj), snap_synced)

            both_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--diff", "--check"])
            self.assertEqual(both_ok.returncode, 0, msg=both_ok.stdout + both_ok.stderr)
            self.assertIn("[OK]", both_ok.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_synced)

            # 构造落后受管文件（compose.yml -> overwrite）+ 本地漂移（ai_src/lint.py -> conflict）
            compose_p = up_proj / "compose.yml"
            orig_compose = compose_p.read_text(encoding="utf-8")
            compose_p.write_text(orig_compose + "# old-managed-line\n", encoding="utf-8", newline="\n")
            manifest_p = up_proj / "ai_docs" / ".kit-manifest.json"
            orig_manifest_txt = manifest_p.read_text(encoding="utf-8")
            m_obj = json.loads(orig_manifest_txt)
            m_obj["managed"]["compose.yml"] = kit_common.sha256_file(compose_p)
            manifest_p.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            up_lint_p = up_proj / "ai_src" / "lint.py"
            orig_up_lint = up_lint_p.read_text(encoding="utf-8")
            up_lint_p.write_text(orig_up_lint + "\n# local-drift-comment\n", encoding="utf-8", newline="\n")

            snap_drifted = _snapshot_tree(up_proj)
            diff_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--diff"])
            self.assertEqual(diff_res.returncode, 0, msg=diff_res.stdout + diff_res.stderr)
            self.assertIn("--- a/compose.yml", diff_res.stdout)
            self.assertIn("+++ b/compose.yml", diff_res.stdout)
            self.assertIn("@@ ", diff_res.stdout)
            self.assertIn("-# old-managed-line", diff_res.stdout)
            self.assertIn("--- a/ai_src/lint.py", diff_res.stdout)
            self.assertIn("[conflict -> ai_src/lint.py.new]", diff_res.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_drifted)

            chk_fail = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--check"])
            self.assertEqual(chk_fail.returncode, 1, msg=chk_fail.stdout + chk_fail.stderr)
            self.assertIn("[OUT-OF-SYNC]", chk_fail.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_drifted)

            both_fail = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--diff", "--check"])
            self.assertEqual(both_fail.returncode, 1, msg=both_fail.stdout + both_fail.stderr)
            self.assertIn("--- a/compose.yml", both_fail.stdout)
            self.assertIn("@@ ", both_fail.stdout)
            self.assertIn("[OUT-OF-SYNC]", both_fail.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_drifted)

            # 仅版本号落后也应触发 --check 退出码 1 且零写入
            compose_p.write_text(orig_compose, encoding="utf-8", newline="\n")
            up_lint_p.write_text(orig_up_lint, encoding="utf-8", newline="\n")
            m_behind = json.loads(orig_manifest_txt)
            m_behind["kit_version"] = "0.4.9"
            manifest_p.write_text(json.dumps(m_behind, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            snap_behind = _snapshot_tree(up_proj)
            chk_ver = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(up_proj), "--check"])
            self.assertEqual(chk_ver.returncode, 1, msg=chk_ver.stdout + chk_ver.stderr)
            self.assertIn("[OUT-OF-SYNC]", chk_ver.stdout)
            self.assertEqual(_snapshot_tree(up_proj), snap_behind)

            # 5) task_ctl.py: .worktreeinclude 同步/过滤/安全拦截 + close 浮出实质 ## 待升格决策
            wt_main = tmp_dir / "t1_wt_main"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(wt_main), "--name", "t1_wt_proj", "--packs", "parallel"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=wt_main).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=wt_main).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=wt_main).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=wt_main).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=wt_main).returncode, 0)

            (wt_main / ".env").write_text("COMPOSE_PROJECT_NAME=main_stack\nHOST_UID=1000\n", encoding="utf-8")
            (wt_main / "AGENTS.local.md").write_text("# 本机个人偏好\n", encoding="utf-8")
            (wt_main / "config").mkdir()
            (wt_main / "config" / "local.json").write_text('{"mode": "dev"}\n', encoding="utf-8")
            (wt_main / "sub").mkdir()
            (wt_main / "sub" / ".env").write_text("COMPOSE_PROJECT_NAME=sub_stack\nAPI_ENV=staging\n", encoding="utf-8")
            (wt_main / "keep.local").write_text("from-main\n", encoding="utf-8")
            (tmp_dir / "escape.txt").write_text("outside-secret\n", encoding="utf-8")
            (wt_main / ".worktreeinclude").write_text(
                "# 可选 worktree 同步清单\n"
                "AGENTS.local.md\n"
                "config/local.json\n"
                "sub/.env\n"
                "keep.local\n"
                "../escape.txt\n"
                "/etc/hosts\n"
                "C:\\Windows\\win.ini\n",
                encoding="utf-8",
            )

            wt_feat = tmp_dir / "t1_wt_feat"
            wt_add = _run(["git", "worktree", "add", str(wt_feat), "-b", "feat/t1-inc"], cwd=wt_main)
            self.assertEqual(wt_add.returncode, 0, msg=wt_add.stdout + wt_add.stderr)
            try:
                (wt_feat / "keep.local").write_text("from-wt\n", encoding="utf-8")
                new_res = _run(
                    [
                        sys.executable,
                        str(wt_feat / "ai_src" / "task_ctl.py"),
                        "new",
                        "t1-inc",
                        "--tool",
                        "Codex",
                        "--files",
                        "src/**",
                        "--goal",
                        "验证 worktreeinclude 与决策汇总",
                    ],
                    cwd=wt_feat,
                )
                self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
                self.assertIn("[INFO] 已按 .worktreeinclude 同步:", new_res.stdout)
                self.assertIn("[WARN]", new_res.stdout)
                self.assertIn("../escape.txt", new_res.stdout)
                self.assertIn("/etc/hosts", new_res.stdout)
                self.assertIn("C:\\Windows\\win.ini", new_res.stdout)

                wt_root_env = (wt_feat / ".env").read_text(encoding="utf-8")
                self.assertIn("HOST_UID=1000", wt_root_env)
                self.assertNotIn("COMPOSE_PROJECT_NAME=", wt_root_env)

                self.assertEqual((wt_feat / "AGENTS.local.md").read_text(encoding="utf-8"), "# 本机个人偏好\n")
                self.assertEqual((wt_feat / "config" / "local.json").read_text(encoding="utf-8"), '{"mode": "dev"}\n')
                wt_sub_env = (wt_feat / "sub" / ".env").read_text(encoding="utf-8")
                self.assertIn("API_ENV=staging", wt_sub_env)
                self.assertNotIn("COMPOSE_PROJECT_NAME=", wt_sub_env)
                self.assertEqual((wt_feat / "keep.local").read_text(encoding="utf-8"), "from-wt\n")
                self.assertFalse((wt_feat / "escape.txt").exists())

                # 仅含默认占位符时 close 不输出待升格决策提示区块
                self.assertEqual(
                    _run(
                        [
                            sys.executable,
                            str(wt_feat / "ai_src" / "task_ctl.py"),
                            "new",
                            "t1-no-dec",
                            "--tool",
                            "Codex",
                            "--files",
                            "docs/**",
                            "--goal",
                            "无实质决策",
                        ],
                        cwd=wt_feat,
                    ).returncode,
                    0,
                )
                cls_empty = _run([sys.executable, str(wt_feat / "ai_src" / "task_ctl.py"), "close", "t1-no-dec"], cwd=wt_feat)
                self.assertEqual(cls_empty.returncode, 0, msg=cls_empty.stdout + cls_empty.stderr)
                self.assertNotIn("待升格决策（请主会话写入", cls_empty.stdout)

                # 含实质条目时 close 浮出 ## 待升格决策（并忽略默认占位符）
                card_p = wt_feat / "ai_docs" / "tasks" / "t1-inc.md"
                card_txt = card_p.read_text(encoding="utf-8")
                card_p.write_text(
                    card_txt + "- 采用统一 UTF-8 校验基线\n- 禁止硬编码绝对路径\n",
                    encoding="utf-8",
                    newline="\n",
                )
                cls_dec = _run([sys.executable, str(wt_feat / "ai_src" / "task_ctl.py"), "close", "t1-inc"], cwd=wt_feat)
                self.assertEqual(cls_dec.returncode, 0, msg=cls_dec.stdout + cls_dec.stderr)
                banner = "=== ⚠️ 待升格决策（请主会话写入 ai_docs/decisions.md） ==="
                self.assertIn(banner, cls_dec.stdout)
                surfaced = cls_dec.stdout.split(banner, 1)[1].split("[OK]", 1)[0]
                self.assertIn("采用统一 UTF-8 校验基线", surfaced)
                self.assertIn("禁止硬编码绝对路径", surfaced)
                self.assertNotIn("若产生关键架构/口径决策", surfaced)
            finally:
                _run(["git", "worktree", "remove", "--force", str(wt_feat)], cwd=wt_main)

    def test_v050_tier2_skills_devcontainer_migrations_and_audit_fixes(self) -> None:
        import contextlib
        import io
        import shutil
        import xml.etree.ElementTree as ET
        from unittest import mock

        # 1) BuildKit --mount=type=cache (apt + pip) 存在，且禁用 # syntax= / --no-cache-dir / PIP_NO_CACHE_DIR=1 / rm apt lists
        dockerfiles = (
            TEMPLATE_DIR / ".docker" / "base" / "Dockerfile.base",
            TEMPLATE_DIR / ".docker" / "Dockerfile",
            PACKS_DIR / "report-cn" / "docker" / "Dockerfile.report",
        )
        for df_p in dockerfiles:
            df_txt = df_p.read_text(encoding="utf-8")
            self.assertIn("--mount=type=cache,target=/var/cache/apt,sharing=locked", df_txt, msg=str(df_p))
            self.assertIn("--mount=type=cache,target=/var/lib/apt/lists,sharing=locked", df_txt, msg=str(df_p))
            self.assertIn("--mount=type=cache,target=/root/.cache/pip", df_txt, msg=str(df_p))
            self.assertNotIn("# syntax=", df_txt, msg=str(df_p))
            self.assertNotIn("--no-cache-dir", df_txt, msg=str(df_p))
            self.assertNotIn("PIP_NO_CACHE_DIR=1", df_txt, msg=str(df_p))
            self.assertNotIn("rm -rf /var/lib/apt/lists/*", df_txt, msg=str(df_p))
        base_df_txt = dockerfiles[0].read_text(encoding="utf-8")
        self.assertIn("docker-clean", base_df_txt)
        self.assertIn("keep-cache", base_df_txt)
        self.assertLess(base_df_txt.index("keep-cache"), base_df_txt.index("apt-get update"))

        scripts_dir = REPO_ROOT / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import kit_common
        import upgrade_project

        # 确认 MIGRATIONS 有序表存在且版本号严格递增
        self.assertTrue(len(upgrade_project.MIGRATIONS) >= 1)
        mig_vers = [item[0] for item in upgrade_project.MIGRATIONS]
        self.assertEqual(mig_vers, sorted(mig_vers))
        self.assertEqual(len(mig_vers), len(set(mig_vers)))
        self.assertIn("0.5.0", [item[1] for item in upgrade_project.MIGRATIONS])

        def _snapshot_tree(root: Path) -> dict[str, bytes]:
            return {
                fp.relative_to(root).as_posix(): fp.read_bytes()
                for fp in sorted(root.rglob("*"))
                if fp.is_file() and ".git" not in fp.parts and "__pycache__" not in fp.parts
            }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 2) report-cn .agents/skills/report-cn/SKILL.md 装配、_lint_skills 全分支、以及 --remove-pack 清理空父目录
            rc_proj = tmp_dir / "t2_report_skill"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rc_proj), "--name", "t2_rc", "--packs", "report-cn"]).returncode,
                0,
            )
            rc_skill = rc_proj / ".agents" / "skills" / "report-cn" / "SKILL.md"
            self.assertTrue(rc_skill.is_file())
            rc_manifest = json.loads((rc_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertIn(".agents/skills/report-cn/SKILL.md", rc_manifest["managed"])

            rc_lint = rc_proj / "ai_src" / "lint.py"
            gov_ok = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(gov_ok.returncode, 0, msg=gov_ok.stdout + gov_ok.stderr)
            gov_ok_data = json.loads(gov_ok.stdout)
            self.assertTrue(gov_ok_data["ok"])
            self.assertEqual(gov_ok_data["warnings"], [])
            self.assertTrue(any("[SKILLS]" in ln for ln in gov_ok_data["logs"]))

            custom_skill = rc_proj / ".agents" / "skills" / "demo-skill" / "SKILL.md"
            custom_skill.parent.mkdir(parents=True, exist_ok=True)
            # 2a) 合法 skill 通过
            custom_skill.write_text(
                "---\nname: demo-skill\ndescription: \"用于校验合法 skill\"\n---\n\n参考 [AGENTS](../../../AGENTS.md)。\n",
                encoding="utf-8",
            )
            sk_valid = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(sk_valid.returncode, 0, msg=sk_valid.stdout + sk_valid.stderr)
            self.assertTrue(json.loads(sk_valid.stdout)["ok"])
            self.assertEqual(json.loads(sk_valid.stdout)["warnings"], [])

            # 2b) 缺少 frontmatter 阻断
            custom_skill.write_text("# 无 frontmatter 的技能\n", encoding="utf-8")
            sk_nofm = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(sk_nofm.returncode, 1, msg=sk_nofm.stdout + sk_nofm.stderr)
            sk_nofm_data = json.loads(sk_nofm.stdout)
            self.assertTrue(any("demo-skill/SKILL.md" in i and "frontmatter" in i for i in sk_nofm_data["issues"]))

            # 2c) 缺少 description 字段阻断
            custom_skill.write_text("---\nname: demo-skill\n---\n\n正文。\n", encoding="utf-8")
            sk_nodesc = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(sk_nodesc.returncode, 1, msg=sk_nodesc.stdout + sk_nodesc.stderr)
            self.assertTrue(any("description" in i for i in json.loads(sk_nodesc.stdout)["issues"]))

            # 2d) 断链阻断
            custom_skill.write_text(
                "---\nname: demo-skill\ndescription: 断链测试\n---\n\n见 [缺失](../../../missing_ref_file.md)。\n",
                encoding="utf-8",
            )
            sk_broken = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(sk_broken.returncode, 1, msg=sk_broken.stdout + sk_broken.stderr)
            self.assertTrue(any("demo-skill/SKILL.md" in i and "断链" in i for i in json.loads(sk_broken.stdout)["issues"]))

            # 2e) 超过 150 行产生软告警（不阻断）
            long_body = "\n".join(f"- 技能条目 {i}" for i in range(155))
            custom_skill.write_text(
                f"---\nname: demo-skill\ndescription: 长度软告警测试\n---\n\n{long_body}\n",
                encoding="utf-8",
            )
            sk_long = _run([sys.executable, str(rc_lint), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(sk_long.returncode, 0, msg=sk_long.stdout + sk_long.stderr)
            sk_long_data = json.loads(sk_long.stdout)
            self.assertTrue(sk_long_data["ok"])
            self.assertTrue(any("demo-skill/SKILL.md" in w and "超过建议上限" in w for w in sk_long_data["warnings"]))

            shutil.rmtree(custom_skill.parent)
            rm_rc = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(rc_proj), "--remove-pack", "report-cn"])
            self.assertEqual(rm_rc.returncode, 0, msg=rm_rc.stdout + rm_rc.stderr)
            self.assertFalse(rc_skill.exists())
            self.assertFalse((rc_proj / ".agents" / "skills" / "report-cn").exists())
            self.assertFalse((rc_proj / ".agents" / "skills").exists())
            self.assertFalse((rc_proj / ".agents").exists())

            # 3) --devcontainer 可选生成（create + upgrade，--bridges all 不自动生成）、JSON 结构校验及 reserved_archive_names 拦截
            br_proj = tmp_dir / "t2_bridges_only"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(br_proj), "--name", "t2_br", "--bridges", "all", "--packs", "none"]).returncode,
                0,
            )
            self.assertTrue((br_proj / "CLAUDE.md").is_file())
            self.assertFalse((br_proj / ".devcontainer" / "devcontainer.json").exists())
            br_m = json.loads((br_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(br_m["devcontainer"])

            dc_proj = tmp_dir / "t2_devcontainer_create"
            self.assertEqual(
                _run(
                    [
                        sys.executable,
                        str(CREATE_SCRIPT),
                        "--dest",
                        str(dc_proj),
                        "--name",
                        "t2_dc",
                        "--title",
                        "开发容器测试",
                        "--devcontainer",
                        "--packs",
                        "none",
                    ]
                ).returncode,
                0,
            )
            dc_file = dc_proj / ".devcontainer" / "devcontainer.json"
            self.assertTrue(dc_file.is_file())
            dc_json = json.loads(dc_file.read_text(encoding="utf-8"))
            self.assertEqual(dc_json["name"], "开发容器测试")
            self.assertEqual(dc_json["dockerComposeFile"], ["../compose.yml"])
            self.assertEqual(dc_json["service"], "box")
            self.assertEqual(dc_json["workspaceFolder"], "/workspace")
            self.assertFalse(dc_json["overrideCommand"])
            self.assertEqual(dc_json["shutdownAction"], "none")
            dc_m = json.loads((dc_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(dc_m["devcontainer"])
            self.assertEqual(_run([sys.executable, str(dc_proj / "ai_src" / "lint.py"), "--only", "governance"]).returncode, 0)

            # upgrade_project.py --check/--diff/--devcontainer
            br_snap = _snapshot_tree(br_proj)
            dc_chk = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(br_proj), "--devcontainer", "--check"])
            self.assertEqual(dc_chk.returncode, 1, msg=dc_chk.stdout + dc_chk.stderr)
            self.assertIn("[OUT-OF-SYNC]", dc_chk.stdout)
            self.assertIn(".devcontainer/devcontainer.json", dc_chk.stdout)
            self.assertEqual(_snapshot_tree(br_proj), br_snap)

            dc_diff = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(br_proj), "--devcontainer", "--diff"])
            self.assertEqual(dc_diff.returncode, 0, msg=dc_diff.stdout + dc_diff.stderr)
            self.assertIn("+++ b/.devcontainer/devcontainer.json", dc_diff.stdout)
            self.assertIn("../compose.yml", dc_diff.stdout)
            self.assertEqual(_snapshot_tree(br_proj), br_snap)

            dc_up = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(br_proj), "--devcontainer"])
            self.assertEqual(dc_up.returncode, 0, msg=dc_up.stdout + dc_up.stderr)
            br_dc = json.loads((br_proj / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
            self.assertEqual(br_dc["dockerComposeFile"], ["../compose.yml"])
            self.assertEqual(br_dc["service"], "box")
            self.assertTrue(json.loads((br_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))["devcontainer"])
            self.assertEqual(
                _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(br_proj), "--devcontainer", "--check"]).returncode,
                0,
            )

            # reserved_archive_names 拒绝 .devcontainer / .agents
            for bad_arch_name in (".devcontainer", ".agents"):
                bad_res = _run(
                    [
                        sys.executable,
                        str(CREATE_SCRIPT),
                        "--dest",
                        str(tmp_dir / f"arch_{bad_arch_name.lstrip('.')}"),
                        "--name",
                        "arch_chk",
                        "--archive-dir",
                        bad_arch_name,
                    ]
                )
                self.assertEqual(bad_res.returncode, 1, msg=bad_res.stdout + bad_res.stderr)
            create_src = CREATE_SCRIPT.read_text(encoding="utf-8")
            self.assertIn('".devcontainer"', create_src)
            self.assertIn('".agents"', create_src)

            # 4) upgrade_project.py 有序迁移与修复
            # 4a) v0.4 -> v0.5 自动启用 changelog (>1 events) 与 parallel (ai_docs/tasks/*.md)
            v04_auto = tmp_dir / "t2_v04_auto"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(v04_auto), "--name", "v04_auto", "--packs", "none"]).returncode,
                0,
            )
            m_auto = json.loads((v04_auto / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m_auto["kit_version"] = "0.4.0"
            m_auto.pop("applied_migrations", None)
            (v04_auto / "ai_docs" / ".kit-manifest.json").unlink()
            (v04_auto / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m_auto, ensure_ascii=False, indent=2), encoding="utf-8")
            shutil.copy2(PACKS_DIR / "changelog" / "seed" / "log_schema.json", v04_auto / "ai_docs" / "log_schema.json")
            (v04_auto / "ai_docs" / "events.jsonl").write_text(
                '{"ts":"2026-12-10 09:00","level":"M","action":"feat","tags":["arch"],"tool":"create_project","summary":"初始化项目"}\n'
                '{"ts":"2026-12-10 10:00","level":"C","action":"feat","tags":["code"],"tool":"Codex","summary":"实现核心模块"}\n',
                encoding="utf-8",
            )
            (v04_auto / "ai_docs" / "changelog.md").write_text("# 变更日志\n", encoding="utf-8")
            (v04_auto / "ai_docs" / "tasks").mkdir(parents=True, exist_ok=True)
            (v04_auto / "ai_docs" / "tasks" / "feat-a.md").write_text(
                "---\ntrack: feat-a\ntool: Codex\nstatus: active\nfiles: src/a.py\n---\n# 任务卡\n",
                encoding="utf-8",
            )
            up_auto = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_auto)])
            self.assertEqual(up_auto.returncode, 0, msg=up_auto.stdout + up_auto.stderr)
            m_auto_after = json.loads((v04_auto / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertIn("changelog", m_auto_after["packs"])
            self.assertIn("parallel", m_auto_after["packs"])
            self.assertIn("0.5.0", m_auto_after["applied_migrations"])
            self.assertTrue((v04_auto / "ai_src" / "log_tool.py").is_file())
            self.assertTrue((v04_auto / "ai_src" / "task_ctl.py").is_file())
            self.assertTrue((v04_auto / "ai_docs" / "tasks" / "feat-a.md").is_file())
            self.assertFalse((v04_auto / "ai_docs" / "kit_manifest.json").exists())

            # 4b) 0 行空 events.jsonl 在 v0.4 -> v0.5 时被彻底清理
            v04_empty = tmp_dir / "t2_v04_empty_events"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(v04_empty), "--name", "v04_empty", "--packs", "none"]).returncode,
                0,
            )
            m_emp = json.loads((v04_empty / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m_emp["kit_version"] = "0.4.0"
            m_emp.pop("applied_migrations", None)
            (v04_empty / "ai_docs" / ".kit-manifest.json").unlink()
            (v04_empty / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m_emp, ensure_ascii=False, indent=2), encoding="utf-8")
            (v04_empty / "ai_docs" / "events.jsonl").write_text("", encoding="utf-8")
            (v04_empty / "ai_docs" / "changelog.md").write_text("# empty\n", encoding="utf-8")
            (v04_empty / "ai_docs" / "log_schema.json").write_text('{"tags": {}}\n', encoding="utf-8")
            up_emp = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(v04_empty)])
            self.assertEqual(up_emp.returncode, 0, msg=up_emp.stdout + up_emp.stderr)
            m_emp_after = json.loads((v04_empty / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertNotIn("changelog", m_emp_after["packs"])
            self.assertFalse((v04_empty / "ai_docs" / "events.jsonl").exists())
            self.assertFalse((v04_empty / "ai_docs" / "changelog.md").exists())
            self.assertFalse((v04_empty / "ai_docs" / "log_schema.json").exists())
            self.assertEqual(_run([sys.executable, str(v04_empty / "ai_src" / "lint.py"), "--brief", "--json"]).returncode, 0)

            # 4c) --adopt 迁移 v0.4 Part B 链接与 .docker/.env
            adopt_v04 = tmp_dir / "t2_adopt_v04"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(adopt_v04), "--name", "adopt_v04", "--packs", "none"]).returncode,
                0,
            )
            (adopt_v04 / "ai_docs" / ".kit-manifest.json").unlink()
            (adopt_v04 / ".docker" / ".env").write_text("CUSTOM_LEGACY_KEY=from_v04\n", encoding="utf-8")
            ad_agents = (adopt_v04 / "AGENTS.md").read_text(encoding="utf-8")
            ad_agents = ad_agents.replace("[compose.yml](compose.yml)", "[stack.json](.docker/base/stack.json)")
            ad_agents += "\n- 历史清单 `ai_docs/kit_manifest.json` 与 `.docker/compose.local.yml`\n"
            (adopt_v04 / "AGENTS.md").write_text(ad_agents, encoding="utf-8")
            ad_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(adopt_v04), "--adopt"])
            self.assertEqual(ad_res.returncode, 0, msg=ad_res.stdout + ad_res.stderr)
            ad_agents_after = (adopt_v04 / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("[compose.yml](compose.yml)", ad_agents_after)
            self.assertIn("ai_docs/.kit-manifest.json", ad_agents_after)
            self.assertIn("compose.override.yml", ad_agents_after)
            self.assertNotIn("stack.json", ad_agents_after)
            self.assertNotIn(".docker/compose.local.yml", ad_agents_after)
            self.assertFalse((adopt_v04 / ".docker" / ".env").exists())
            self.assertIn("CUSTOM_LEGACY_KEY=from_v04", (adopt_v04 / ".env").read_text(encoding="utf-8"))
            self.assertIn("0.5.0", json.loads((adopt_v04 / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))["applied_migrations"])

            # 4d) 升级保留用户自定义 .env（HOST_FONTS_DIR / HOST_UID / HOST_GID / 自定义变量）
            env_keep = tmp_dir / "t2_env_keep"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(env_keep), "--name", "env_keep", "--packs", "report-cn"]).returncode,
                0,
            )
            (env_keep / ".env").write_text(
                "HOST_FONTS_DIR=/custom/user/fonts\nHOST_UID=2345\nHOST_GID=2345\nMY_CUSTOM_OPT=keep_me\n",
                encoding="utf-8",
            )
            env_up = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(env_keep)])
            self.assertEqual(env_up.returncode, 0, msg=env_up.stdout + env_up.stderr)
            env_map = kit_common.read_root_env(env_keep)
            self.assertEqual(env_map.get("HOST_FONTS_DIR"), "/custom/user/fonts")
            self.assertEqual(env_map.get("HOST_UID"), "2345")
            self.assertEqual(env_map.get("HOST_GID"), "2345")
            self.assertEqual(env_map.get("MY_CUSTOM_OPT"), "keep_me")

            # 4e) --check/--diff 检出待增桥接、Dockerfile FROM、part_a_mode==noop 时的 AGENTS.md 与旧清单路径
            chk_p = tmp_dir / "t2_chk_diff"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(chk_p), "--name", "chk_p", "--packs", "none"]).returncode,
                0,
            )
            chk_snap = _snapshot_tree(chk_p)
            br_chk = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(chk_p), "--bridges", "claude", "--check"])
            self.assertEqual(br_chk.returncode, 1, msg=br_chk.stdout + br_chk.stderr)
            self.assertIn("[OUT-OF-SYNC]", br_chk.stdout)
            self.assertIn("CLAUDE.md", br_chk.stdout)
            self.assertEqual(_snapshot_tree(chk_p), chk_snap)

            br_diff = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(chk_p), "--bridges", "claude", "--diff"])
            self.assertEqual(br_diff.returncode, 0, msg=br_diff.stdout + br_diff.stderr)
            self.assertIn("+++ b/CLAUDE.md", br_diff.stdout)
            self.assertEqual(_snapshot_tree(chk_p), chk_snap)

            add_rc_diff = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(chk_p), "--add-pack", "report-cn", "--diff"])
            self.assertEqual(add_rc_diff.returncode, 0, msg=add_rc_diff.stdout + add_rc_diff.stderr)
            self.assertIn("--- a/AGENTS.md", add_rc_diff.stdout)
            self.assertIn("+++ b/AGENTS.md", add_rc_diff.stdout)
            self.assertIn("--- a/.docker/Dockerfile", add_rc_diff.stdout)
            self.assertIn("+++ b/.docker/Dockerfile", add_rc_diff.stdout)
            self.assertIn("common-ai-report:", add_rc_diff.stdout)
            self.assertEqual(_snapshot_tree(chk_p), chk_snap)

            add_rc_chk = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(chk_p), "--add-pack", "report-cn", "--check"])
            self.assertEqual(add_rc_chk.returncode, 1, msg=add_rc_chk.stdout + add_rc_chk.stderr)
            self.assertEqual(_snapshot_tree(chk_p), chk_snap)

            (chk_p / "ai_docs" / ".kit-manifest.json").rename(chk_p / "ai_docs" / "kit_manifest.json")
            leg_snap = _snapshot_tree(chk_p)
            leg_chk = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(chk_p), "--check"])
            self.assertEqual(leg_chk.returncode, 1, msg=leg_chk.stdout + leg_chk.stderr)
            self.assertIn("kit_manifest.json", leg_chk.stdout)
            self.assertEqual(_snapshot_tree(chk_p), leg_snap)

            # 4f) _RollbackGuard 在升级写入中途异常时完整回滚所有文件与目录
            rb_proj = tmp_dir / "t2_rollback"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rb_proj), "--name", "rb_proj", "--packs", "none"]).returncode,
                0,
            )
            rb_snap_before = _snapshot_tree(rb_proj)
            buf_out = io.StringIO()
            buf_err = io.StringIO()
            with (
                mock.patch.object(upgrade_project, "write_manifest", side_effect=RuntimeError("injected-mid-upgrade-error")),
                mock.patch.object(sys, "argv", ["upgrade_project.py", "--dest", str(rb_proj), "--add-pack", "report-cn", "--devcontainer"]),
                contextlib.redirect_stdout(buf_out),
                contextlib.redirect_stderr(buf_err),
            ):
                rb_rc = upgrade_project.main()
            self.assertEqual(rb_rc, 1, msg=buf_out.getvalue() + buf_err.getvalue())
            self.assertIn("已自动回滚变更", buf_err.getvalue())
            self.assertEqual(_snapshot_tree(rb_proj), rb_snap_before)
            self.assertFalse((rb_proj / ".agents").exists())
            self.assertFalse((rb_proj / ".devcontainer").exists())
            self.assertFalse((rb_proj / ".docker" / "empty_fonts").exists())

            # 4g) Part A 冲突 -> --resolve 收口与 applied_migrations 幂等
            pa_res_proj = tmp_dir / "t2_part_a_resolve"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(pa_res_proj), "--name", "pa_res", "--packs", "none"]).returncode,
                0,
            )
            pa_agents_p = pa_res_proj / "AGENTS.md"
            pa_agents_txt = pa_agents_p.read_text(encoding="utf-8")
            self.assertIn("小步修改", pa_agents_txt)
            pa_agents_txt = pa_agents_txt.replace("小步修改", "本地定制PartA步骤", 1)
            pa_agents_txt = pa_agents_txt.replace("[compose.yml](compose.yml)", "[stack.json](.docker/base/stack.json)")
            pa_agents_p.write_text(pa_agents_txt, encoding="utf-8")
            m_pa = json.loads((pa_res_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            m_pa["kit_version"] = "0.4.0"
            m_pa.pop("applied_migrations", None)
            (pa_res_proj / "ai_docs" / ".kit-manifest.json").unlink()
            (pa_res_proj / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m_pa, ensure_ascii=False, indent=2), encoding="utf-8")

            pa_r1 = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(pa_res_proj)])
            self.assertEqual(pa_r1.returncode, 2, msg=pa_r1.stdout + pa_r1.stderr)
            self.assertTrue((pa_res_proj / "AGENTS.md.part-a.new").is_file())
            self.assertIn("本地定制PartA步骤", pa_agents_p.read_text(encoding="utf-8"))
            self.assertNotIn("stack.json", pa_agents_p.read_text(encoding="utf-8"))
            m_pa_pend = json.loads((pa_res_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_pa_pend["upgrade_status"], "pending_merge")
            self.assertIn("AGENTS.md", m_pa_pend["pending_conflicts"])
            self.assertIn("0.5.0", m_pa_pend["applied_migrations"])

            pa_r2 = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(pa_res_proj), "--resolve"])
            self.assertEqual(pa_r2.returncode, 0, msg=pa_r2.stdout + pa_r2.stderr)
            self.assertFalse((pa_res_proj / "AGENTS.md.part-a.new").exists())
            self.assertIn("本地定制PartA步骤", pa_agents_p.read_text(encoding="utf-8"))
            m_pa_done = json.loads((pa_res_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_pa_done["upgrade_status"], "complete")
            self.assertEqual(m_pa_done["pending_conflicts"], [])
            self.assertEqual(m_pa_done["part_a"]["override"], "manual-resolve")
            self.assertIn("AGENTS.md", m_pa_done["resolved_conflicts"])
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(pa_res_proj)]).returncode, 0)
            pa_gov = _run([sys.executable, str(pa_res_proj / "ai_src" / "lint.py"), "--only", "governance", "--json"])
            self.assertEqual(pa_gov.returncode, 0, msg=pa_gov.stdout + pa_gov.stderr)
            self.assertTrue(json.loads(pa_gov.stdout)["ok"])

            # 5) task_ctl.py --verify（展示不执行）、ports: 多轨道告警与跨 worktree pre-commit 条件及 BOM 卸载
            tc_proj = tmp_dir / "t2_task_ctl"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tc_proj), "--name", "t2_tc", "--packs", "parallel"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=tc_proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=tc_proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=tc_proj).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=tc_proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: init"], cwd=tc_proj).returncode, 0)

            tc_script = tc_proj / "ai_src" / "task_ctl.py"
            verify_cmd = "python -c \"from pathlib import Path; Path('verify_should_not_run.marker').write_text('ran')\""
            v_new = _run(
                [sys.executable, str(tc_script), "new", "trk_verify", "--tool", "Codex", "--files", "src/v.py", "--goal", "验收命令测试", "--verify", verify_cmd],
                cwd=tc_proj,
            )
            self.assertEqual(v_new.returncode, 0, msg=v_new.stdout + v_new.stderr)
            self.assertFalse((tc_proj / "verify_should_not_run.marker").exists())
            v_card_txt = (tc_proj / "ai_docs" / "tasks" / "trk_verify.md").read_text(encoding="utf-8")
            self.assertIn("verify:", v_card_txt)
            self.assertIn("验收命令", v_card_txt)

            v_list = _run([sys.executable, str(tc_script), "list"], cwd=tc_proj)
            self.assertEqual(v_list.returncode, 0, msg=v_list.stdout + v_list.stderr)
            self.assertIn("verify=", v_list.stdout)
            self.assertIn("verify_should_not_run.marker", v_list.stdout)
            self.assertFalse((tc_proj / "verify_should_not_run.marker").exists())

            v_close = _run([sys.executable, str(tc_script), "close", "trk_verify"], cwd=tc_proj)
            self.assertEqual(v_close.returncode, 0, msg=v_close.stdout + v_close.stderr)
            self.assertIn("[提示] 登记验收命令（请按需在容器或宿主机复核）:", v_close.stdout)
            self.assertIn("verify_should_not_run.marker", v_close.stdout)
            self.assertFalse((tc_proj / "verify_should_not_run.marker").exists())
            shutil.rmtree(tc_proj / "ai_docs" / "tasks")

            # ports: 仅活跃轨道 > 1 时告警；同时验证 pre-commit 钩子跨 worktree 条件与 BOM 卸载
            (tc_proj / "compose.override.yml").write_text("services:\n  box:\n    ports:\n      - \"8080:8080\"\n", encoding="utf-8")
            p1_new = _run([sys.executable, str(tc_script), "new", "trk_p1", "--tool", "Codex", "--files", "src/p1.py", "--goal", "轨道1"], cwd=tc_proj)
            self.assertEqual(p1_new.returncode, 0, msg=p1_new.stdout + p1_new.stderr)
            self.assertNotIn("端口冲突", p1_new.stdout)
            p1_chk = _run([sys.executable, str(tc_script), "check", "--track", "trk_p1"], cwd=tc_proj)
            self.assertEqual(p1_chk.returncode, 0, msg=p1_chk.stdout + p1_chk.stderr)
            self.assertNotIn("端口冲突", p1_chk.stdout)

            self.assertEqual(_run([sys.executable, str(tc_proj / "ai_src" / "lint.py"), "--install-hook"], cwd=tc_proj).returncode, 0)
            hook_p = tc_proj / ".git" / "hooks" / "pre-commit"
            hook_txt = hook_p.read_text(encoding="utf-8")
            self.assertIn('if [ -f "ai_src/task_ctl.py" ]; then', hook_txt)
            self.assertNotIn('[ -d "ai_docs/tasks" ]', hook_txt)

            tc_wt = tmp_dir / "t2_tc_wt"
            self.assertEqual(_run(["git", "worktree", "add", str(tc_wt), "-b", "feat/other-wt"], cwd=tc_proj).returncode, 0)
            try:
                self.assertFalse((tc_wt / "ai_docs" / "tasks").exists())
                (tc_wt / "src" / "p1.py").write_text("# colliding edit\n", encoding="utf-8")
                self.assertEqual(_run(["git", "add", "src/p1.py"], cwd=tc_wt).returncode, 0)
                wt_chk = _run([sys.executable, str(tc_wt / "ai_src" / "task_ctl.py"), "check", "--staged"], cwd=tc_wt)
                self.assertEqual(wt_chk.returncode, 1, msg=wt_chk.stdout + wt_chk.stderr)
                self.assertIn("trk_p1", wt_chk.stderr)
                self.assertIn("src/p1.py", wt_chk.stderr)
                self.assertEqual(_run(["git", "reset", "HEAD", "src/p1.py"], cwd=tc_wt).returncode, 0)
                (tc_wt / "src" / "p1.py").unlink()

                (tc_wt / "compose.override.yml").write_text("services:\n  box:\n    ports:\n      - \"8080:8080\"\n", encoding="utf-8")
                p2_new = _run(
                    [sys.executable, str(tc_wt / "ai_src" / "task_ctl.py"), "new", "trk_p2", "--tool", "Codex", "--files", "docs/p2.md", "--goal", "轨道2"],
                    cwd=tc_wt,
                )
                self.assertEqual(p2_new.returncode, 0, msg=p2_new.stdout + p2_new.stderr)
                self.assertIn("[WARN]", p2_new.stdout)
                self.assertIn("ports:", p2_new.stdout)
                self.assertIn("端口冲突", p2_new.stdout)

                p2_chk = _run([sys.executable, str(tc_script), "check", "--track", "trk_p1"], cwd=tc_proj)
                self.assertEqual(p2_chk.returncode, 0, msg=p2_chk.stdout + p2_chk.stderr)
                self.assertIn("[WARN]", p2_chk.stdout)
                self.assertIn("ports:", p2_chk.stdout)
                self.assertEqual(_run([sys.executable, str(tc_wt / "ai_src" / "task_ctl.py"), "close", "trk_p2"], cwd=tc_wt).returncode, 0)
            finally:
                _run(["git", "worktree", "remove", "--force", str(tc_wt)], cwd=tc_proj)

            hook_p.write_text("\ufeff" + hook_txt, encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(tc_proj / "ai_src" / "lint.py"), "--uninstall-hook"], cwd=tc_proj).returncode, 0)
            self.assertFalse(hook_p.exists())

            # 6) #72 能力包缺陷修复回归
            # 6a) latex_to_omml.py 清除 U+200B 并补齐 nary supHide
            omml_spec = importlib.util.spec_from_file_location("omml_t2", PACKS_DIR / "report-cn" / "scripts" / "latex_to_omml.py")
            assert omml_spec is not None and omml_spec.loader is not None
            omml_mod = importlib.util.module_from_spec(omml_spec)
            omml_spec.loader.exec_module(omml_mod)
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

            # 6b) tex_to_docx.py Lua 目录/Acknowledgments 及缺失 --tex/--bib/--csl fail-closed
            t2d_dir = str(PACKS_DIR / "report-cn" / "scripts")
            if t2d_dir not in sys.path:
                sys.path.insert(0, t2d_dir)
            t2d_spec = importlib.util.spec_from_file_location("tex_to_docx_t2", PACKS_DIR / "report-cn" / "scripts" / "tex_to_docx.py")
            assert t2d_spec is not None and t2d_spec.loader is not None
            t2d_mod = importlib.util.module_from_spec(t2d_spec)
            t2d_spec.loader.exec_module(t2d_mod)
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
            cli_no_tex = _run([sys.executable, str(PACKS_DIR / "report-cn" / "scripts" / "tex_to_docx.py"), "--tex", str(tmp_dir / "missing.tex")])
            self.assertNotEqual(cli_no_tex.returncode, 0)
            self.assertIn("不存在", cli_no_tex.stderr)
            cli_no_bib = _run(
                [sys.executable, str(PACKS_DIR / "report-cn" / "scripts" / "tex_to_docx.py"), "--tex", str(dummy_tex), "--bib", str(tmp_dir / "missing.bib")]
            )
            self.assertNotEqual(cli_no_bib.returncode, 0)
            self.assertIn("不存在", cli_no_bib.stderr)

            # 6c) check_tex.py UTF-8 BOM + 非 UTF-8 字节容忍与去注释后的图表计数
            tex_proj = tmp_dir / "t2_check_tex"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tex_proj), "--name", "tex_proj", "--packs", "report-cn"]).returncode,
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

            # 6d) log_tool.py 缺失尾随换行安全追加与同分钟倒序渲染
            log_proj = tmp_dir / "t2_log_tool"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(log_proj), "--name", "log_proj", "--packs", "changelog"]).returncode,
                0,
            )
            ev_p = log_proj / "ai_docs" / "events.jsonl"
            ev_p.write_bytes(ev_p.read_bytes().rstrip(b"\r\n"))
            self.assertFalse(ev_p.read_bytes().endswith(b"\n"))

            p_log_tool = log_proj / "ai_src" / "log_tool.py"
            add1 = _run(
                [sys.executable, str(p_log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "--ts", "2026-12-12 10:00", "-m", "第一条同分钟事件"],
                cwd=log_proj,
            )
            self.assertEqual(add1.returncode, 0, msg=add1.stdout + add1.stderr)
            add2 = _run(
                [sys.executable, str(p_log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "--ts", "2026-12-12 10:00", "-m", "第二条同分钟事件"],
                cwd=log_proj,
            )
            self.assertEqual(add2.returncode, 0, msg=add2.stdout + add2.stderr)
            val_res = _run([sys.executable, str(p_log_tool), "validate"], cwd=log_proj)
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            cl_txt = (log_proj / "ai_docs" / "changelog.md").read_text(encoding="utf-8")
            self.assertIn("第一条同分钟事件", cl_txt)
            self.assertIn("第二条同分钟事件", cl_txt)
            self.assertLess(cl_txt.index("第二条同分钟事件"), cl_txt.index("第一条同分钟事件"))


if __name__ == "__main__":
    unittest.main()
