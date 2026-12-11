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
LOG_TOOL = TEMPLATE_DIR / "ai_src" / "log_tool.py"
TASK_TOOL = TEMPLATE_DIR / "ai_src" / "task_ctl.py"
LINT_TOOL = TEMPLATE_DIR / "ai_src" / "lint.py"
DOCKER_CTL = TEMPLATE_DIR / "ai_src" / "docker_ctl.py"


def _tpl_version_and_series() -> tuple[str, str]:
    txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"> \*\*模板基线\*\* 🔒：`v(\d+\.\d+\.\d+)`", txt)
    assert m is not None, "无法解析 template/AGENTS.md 版本号"
    ver = m.group(1)
    return ver, ".".join(ver.split(".")[:2])

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
PLACEHOLDER_RE = re.compile(
    r"\{\{(?:PROJECT_NAME|CONTAINER_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|BASE_IMAGE|PACKS)\}\}|<!--\s*PACK:[A-Z0-9_]+\s*-->"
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


def _load_docker_ctl():
    spec = importlib.util.spec_from_file_location("docker_ctl", DOCKER_CTL)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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

    def test_template_base_baseline(self) -> None:
        res = _run([sys.executable, str(LINT_TOOL)])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        list_res = _run([sys.executable, str(LINT_TOOL), "--list"])
        self.assertEqual(list_res.returncode, 0)
        self.assertIn("governance [enabled]", list_res.stdout)

        self.assertFalse((TEMPLATE_DIR / "ai_src" / "lint_report.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "render_preview.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_docs" / "template_version.json").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "empty_fonts").exists())
        self.assertFalse((TEMPLATE_DIR / "CLAUDE.md").exists())
        self.assertIn("AGENTS.md", (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8"))
        self.assertFalse((TEMPLATE_DIR / ".gitattributes").exists())
        self.assertTrue((TEMPLATE_DIR / "ai_docs" / ".gitattributes").is_file())
        self.assertIn("merge=union", (TEMPLATE_DIR / "ai_docs" / ".gitattributes").read_text(encoding="utf-8"))
        self.assertIn("KIT:TOOLS-MANAGED", (TEMPLATE_DIR / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"))
        tpl_agents_txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("KIT:PART-A BEGIN", tpl_agents_txt)
        self.assertIn("KIT:PART-A END", tpl_agents_txt)
        self.assertIn("人类定制规则入口", tpl_agents_txt)
        self.assertIn("### 常规开工、收工与文档自维护", tpl_agents_txt)
        self.assertIn("task_ctl.py", tpl_agents_txt)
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
            if fp.name != "docker_ctl.py":
                self.assertNotIn("HOST_FONTS_DIR", txt, f"通用底座不应含字体挂载变量: {fp}")

    def test_version_and_docker_stack_alignment(self) -> None:
        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        m_ver = re.search(r"> \*\*模板基线\*\* 🔒：`v(\d+\.\d+\.\d+)`", tpl_agents)
        assert m_ver is not None
        tpl_ver = m_ver.group(1)
        series = ".".join(tpl_ver.split(".")[:2])
        self.assertTrue(tpl_ver.startswith("0."))

        stack = json.loads((TEMPLATE_DIR / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
        self.assertEqual(len(stack["layers"]), 1)
        base_img = stack["layers"][0]["image"]
        self.assertEqual(base_img, f"common-ai-base:{series}")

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

        # 多包可组合入口：compose.report-cn.yml 不覆写 command，Dockerfile.base 定义 kit-entrypoint.sh
        self.assertIn("kit-entrypoint.sh", base_df)
        self.assertIn("ENTRYPOINT", base_df)
        self.assertIn("10-fonts.sh", doc_df)
        doc_compose = (PACKS_DIR / "report-cn" / "docker" / "compose.report-cn.yml").read_text(encoding="utf-8")
        self.assertNotIn("command:", doc_compose)

    def test_docker_ctl_helpers(self) -> None:
        mod = _load_docker_ctl()
        self.assertEqual(
            mod.detect_host_fonts_dir(system="Windows", env={"WINDIR": r"D:\Windows"}, exists_fn=lambda p: p == "D:/Windows/Fonts"),
            "D:/Windows/Fonts",
        )
        self.assertEqual(
            mod.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/mnt/c/Windows/Fonts"),
            "/mnt/c/Windows/Fonts",
        )
        self.assertEqual(
            mod.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/usr/share/fonts"),
            "/usr/share/fonts",
        )
        self.assertEqual(
            mod.detect_host_fonts_dir(system="Darwin", env={}, exists_fn=lambda p: p == "/System/Library/Fonts"),
            "/System/Library/Fonts",
        )
        self.assertEqual(
            mod.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda _p: False),
            "./empty_fonts",
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".docker").mkdir()
            (root / ".docker" / "docker-compose.yml").write_text("services:\n  toolbox:\n    image: x\n", encoding="utf-8")
            cmd_no_env = mod._compose_cmd(root, "up", "-d")
            self.assertNotIn("--env-file", cmd_no_env)

            mod.write_docker_env(root, "C:/Windows/Fonts")
            cmd_with_env = mod._compose_cmd(root, "up", "-d")
            self.assertIn("--env-file", cmd_with_env)

            # 合并写 .env 不丢用户已有镜像源配置
            env_path = root / ".docker" / ".env"
            env_path.write_text("APT_MIRROR=example.org\nHOST_FONTS_DIR=old\n", encoding="utf-8")
            mod.write_docker_env(root, fonts_dir="D:/Fonts", uid_gid=(1000, 1000))
            env_data = mod.read_docker_env(root)
            self.assertEqual(env_data["APT_MIRROR"], "example.org")
            self.assertEqual(env_data["HOST_FONTS_DIR"], "D:/Fonts")
            self.assertEqual(env_data["HOST_UID"], "1000")
            self.assertEqual(env_data["HOST_GID"], "1000")

            # 多 compose 片段按顺序拼接 -f
            (root / ".docker" / "compose.report-cn.yml").write_text("services:\n  toolbox:\n    volumes: []\n", encoding="utf-8")
            (root / ".docker" / "compose.local.yml").write_text("services:\n  toolbox:\n    ports: []\n", encoding="utf-8")
            frags = [p.name for p in mod.discover_compose_files(root)]
            self.assertEqual(frags, ["docker-compose.yml", "compose.report-cn.yml", "compose.local.yml"])

            # 内容哈希随文件及 lock 文件变更而变化
            _, series = _tpl_version_and_series()
            base_dir = root / ".docker" / "base"
            base_dir.mkdir(parents=True)
            (base_dir / "Dockerfile.base").write_text("FROM python:3.12-slim\n", encoding="utf-8")
            (base_dir / "requirements.base.txt").write_text("requests\n", encoding="utf-8")
            layer = {"image": f"common-ai-base:{series}", "dockerfile": "Dockerfile.base", "extra_files": ["requirements.base.txt"]}
            self.assertEqual(mod.lock_filename_for_layer(layer), "requirements.base.lock")
            h1 = mod.compute_layer_hash(base_dir, layer)
            (base_dir / "requirements.base.txt").write_text("requests\nhttpx\n", encoding="utf-8")
            h2 = mod.compute_layer_hash(base_dir, layer)
            self.assertNotEqual(h1, h2)
            (base_dir / "requirements.base.lock").write_text("requests==2.32.0\n", encoding="utf-8")
            h3 = mod.compute_layer_hash(base_dir, layer)
            self.assertNotEqual(h2, h3)

            # 父层哈希级联：父层哈希变更必然引起上层哈希联动变化
            child_layer = {"image": f"common-ai-report:{series}", "dockerfile": "Dockerfile.report", "extra_files": []}
            (base_dir / "Dockerfile.report").write_text(f"FROM common-ai-base:{series}\n", encoding="utf-8")
            ch1 = mod.compute_layer_hash(base_dir, child_layer, parent_hash=h2)
            ch2 = mod.compute_layer_hash(base_dir, child_layer, parent_hash=h3)
            self.assertNotEqual(ch1, ch2)

            # linked git worktree（.git 为文件）自动隔离 Compose 栈与 CONTAINER_NAME
            wt_root = root / "wt-feature"
            (wt_root / ".docker").mkdir(parents=True)
            (wt_root / ".git").write_text("gitdir: ../.git/worktrees/wt-feature\n", encoding="utf-8")
            (wt_root / ".docker" / "docker-compose.yml").write_text(
                "name: demo\nservices:\n  toolbox:\n    container_name: ${CONTAINER_NAME:-demo_box}\n",
                encoding="utf-8",
            )
            self.assertIsNotNone(mod.detect_worktree_suffix(wt_root))
            wt_cmd = mod._compose_cmd(wt_root, "up", "-d")
            self.assertIn("-p", wt_cmd)
            self.assertTrue(any(tok.startswith("demo-wt_") for tok in wt_cmd))
            self.assertTrue(str(mod.resolve_container_name(wt_root)).startswith("demo_box_wt_"))

            req_path, added1 = mod.add_packages(root, ["scikit-learn", "httpx", "scikit-learn"], is_apt=False)
            self.assertEqual(added1, ["scikit-learn", "httpx"])
            _, added2 = mod.add_packages(root, ["httpx", "pydantic"], is_apt=False)
            self.assertEqual(added2, ["pydantic"])
            self.assertEqual(req_path.read_text(encoding="utf-8").splitlines(), ["scikit-learn", "httpx", "pydantic"])

            apt_path, added_apt = mod.add_packages(root, ["graphviz"], is_apt=True)
            self.assertEqual(added_apt, ["graphviz"])
            self.assertEqual(apt_path.read_text(encoding="utf-8").splitlines(), ["graphviz"])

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
            for rel in ("src", "docs", "reference", "deliverables", "ai_docs/reports", "ai_docs/tasks", "ai_docs/topics", ".ai-tmp"):
                self.assertTrue((dest / rel).is_dir(), f"缺少标准目录: {rel}")
            self.assertTrue((dest / "reference" / ".gitkeep").is_file())

            for fp in dest.rglob("*"):
                if not fp.is_file() or "__pycache__" in fp.parts:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                self.assertFalse(PLACEHOLDER_RE.search(txt), f"存在未替换占位符或插槽: {fp}")

            self.assertFalse((dest / ".docker" / ".env").exists())
            self.assertFalse((dest / "CLAUDE.md").exists())
            self.assertFalse((dest / "GEMINI.md").exists())
            self.assertFalse((dest / "ai_src" / "render_preview.py").exists())
            self.assertFalse((dest / "ai_docs" / "template_version.json").exists())
            self.assertTrue((dest / "ai_docs" / "kit_manifest.json").is_file())
            self.assertFalse((dest / ".gitattributes").exists())
            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"`v{tpl_ver}`｜基础镜像：`common-ai-base:{series}`｜能力包：`无`", dest_agents)

            df_txt = (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn(f"FROM common-ai-base:{series}", df_txt)
            compose_txt = (dest / ".docker" / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertIn("image: ${PROJECT_IMAGE:-base_proj-box:local}", compose_txt)
            self.assertNotIn("HOST_FONTS_DIR", compose_txt)

            stack = json.loads((dest / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
            self.assertEqual(len(stack["layers"]), 1)

            base_tools = (dest / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
            self.assertIn("docker_ctl.py", base_tools)
            self.assertIn("task_ctl.py", base_tools)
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

            # 强制 --tool 校验
            dest_log_tool = dest / "ai_src" / "log_tool.py"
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

            dest_task_tool = dest / "ai_src" / "task_ctl.py"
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
            self.assertNotIn("[@solver-a]", (dest / "ai_docs" / "changelog.md").read_text(encoding="utf-8"))
            task_lint_ok = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance"])
            self.assertEqual(task_lint_ok.returncode, 0, msg=task_lint_ok.stdout + task_lint_ok.stderr)
            self.assertIn("[TASKS]", task_lint_ok.stdout)
            self.assertIn("solver-a", task_lint_ok.stdout)

            # close 归档任务卡并统一渲染 changelog.md
            close_res = _run([sys.executable, str(dest_task_tool), "close", "solver-a"])
            self.assertEqual(close_res.returncode, 0, msg=close_res.stdout + close_res.stderr)
            self.assertIn("[@solver-a]", (dest / "ai_docs" / "changelog.md").read_text(encoding="utf-8"))
            self.assertEqual(_run([sys.executable, str(dest_log_tool), "validate"]).returncode, 0)

            # task_ctl.py **/*.py 零层深匹配与中文路径边界校验
            t_spec = importlib.util.spec_from_file_location("task_ctl", dest_task_tool)
            assert t_spec is not None and t_spec.loader is not None
            t_mod = importlib.util.module_from_spec(t_spec)
            t_spec.loader.exec_module(t_mod)
            self.assertTrue(t_mod._path_matches_patterns("src/main.py", ["src/**/*.py"]))
            self.assertTrue(t_mod._patterns_overlap("src/**/*.py", "src/main.py"))

            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: baseline"], cwd=dest).returncode, 0)
            self.assertEqual(
                _run([sys.executable, str(dest_task_tool), "new", "cn-doc", "--tool", "Codex", "--files", "docs/**", "--goal", "中文路径"]).returncode,
                0,
            )
            (dest / "docs" / "技术报告.md").write_text("# 测试\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(dest_task_tool), "check", "--track", "cn-doc"]).returncode, 0)
            (dest / "src" / "越界.py").write_text("x = 1\n", encoding="utf-8")
            cn_bad = _run([sys.executable, str(dest_task_tool), "check", "--track", "cn-doc"])
            self.assertNotEqual(cn_bad.returncode, 0)
            self.assertIn("检测到边界外改动", cn_bad.stdout + cn_bad.stderr)
            (dest / "src" / "越界.py").unlink()
            (dest / "docs" / "技术报告.md").unlink()
            self.assertEqual(_run([sys.executable, str(dest_task_tool), "close", "cn-doc"]).returncode, 0)

            # 断链任务卡阻断
            task_card = dest / "ai_docs" / "tasks" / "broken-t.md"
            task_card.write_text("# broken-t\n\nfiles: src/**\n- 断链：[x](no_such_file.md)\n", encoding="utf-8")
            task_lint_bad = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance"])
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
            self.assertTrue((dest / ".docker" / "compose.report-cn.yml").is_file())
            stack = json.loads((dest / ".docker" / "base" / "stack.json").read_text(encoding="utf-8"))
            self.assertEqual([l["image"] for l in stack["layers"]], [f"common-ai-base:{series}", f"common-ai-report:{series}"])

            self.assertTrue((dest / ".docker" / ".env").is_file())
            self.assertIn("HOST_FONTS_DIR=", (dest / ".docker" / ".env").read_text(encoding="utf-8"))
            self.assertTrue((dest / ".docker" / "empty_fonts" / ".gitkeep").is_file())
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
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "gov_proj", "--container", "gov_box", "--packs", "none", "--bridges", "all"]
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
            self.assertIn("Part A 🔒 哈希与 kit_manifest.json 不一致", tamper_res.stdout)

            manifest_p = dest / "ai_docs" / "kit_manifest.json"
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
            log_p = dest / "ai_src" / "log_tool.py"
            log_p.write_text(log_p.read_text(encoding="utf-8") + "\n# local custom tweak\n", encoding="utf-8")

            dry_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--add-pack", "report-cn", "--dry-run"])
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertIn("装配新能力包: report-cn", dry_res.stdout)
            self.assertFalse((dest / ".docker" / "compose.report-cn.yml").exists())

            up_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--add-pack", "report-cn", "--bridges", "claude"])
            self.assertEqual(up_res.returncode, 2, msg=up_res.stdout + up_res.stderr)
            up_manifest = json.loads((dest / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(up_manifest.get("upgrade_status"), "pending_merge")
            self.assertEqual(up_manifest.get("pending_conflicts"), ["ai_src/log_tool.py"])
            self.assertIn("定制交付件 v9。", agents_p.read_text(encoding="utf-8"))
            self.assertTrue((dest / ".docker" / "compose.report-cn.yml").is_file())
            self.assertTrue((dest / "ai_src" / "render_preview.py").is_file())
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / "ai_src" / "log_tool.py.new").is_file())
            self.assertIn("# local custom tweak", log_p.read_text(encoding="utf-8"))
            self.assertFalse((dest / "ai_src" / "TOOLS.md.new").exists())
            tools_after = tools_p.read_text(encoding="utf-8")
            self.assertIn("my_helper.py", tools_after)
            self.assertIn("docx_polish.py", tools_after)

            # 验证 Part A 标记块未因行首变长而偏移错位、Dockerfile FROM 已同步、seed_files 占位符已渲染
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance"]).returncode, 0)
            _, series = _tpl_version_and_series()
            self.assertIn(f"FROM common-ai-report:{series}", (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8"))
            spec_txt = (dest / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").read_text(encoding="utf-8")
            self.assertIn("up_box", spec_txt)
            self.assertNotIn("{{CONTAINER_NAME}}", spec_txt)

            # 脏 Git 工作区默认阻断升级，--allow-dirty 放行；--remove-pack report-cn 卸载能力包
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            dirty_blocked = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--remove-pack", "report-cn"])
            self.assertNotEqual(dirty_blocked.returncode, 0)
            self.assertIn("--allow-dirty", dirty_blocked.stderr)

            rm_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--remove-pack", "report-cn", "--allow-dirty"])
            self.assertEqual(rm_res.returncode, 2, msg=rm_res.stdout + rm_res.stderr)
            self.assertFalse((dest / ".docker" / "compose.report-cn.yml").exists())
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
            (legacy / "ai_docs" / "kit_manifest.json").unlink()
            adopt_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(legacy), "--adopt"])
            self.assertEqual(adopt_res.returncode, 0, msg=adopt_res.stdout + adopt_res.stderr)
            self.assertTrue((legacy / "ai_docs" / "kit_manifest.json").is_file())
            adopted_manifest = json.loads((legacy / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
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
            (extra_dir / "docker").mkdir(parents=True)
            (extra_dir / "checks").mkdir(parents=True)
            (extra_dir / "docker" / "compose.extra-pack.yml").write_text(
                "services:\n  toolbox:\n    ports:\n      - \"8899:8899\"\n",
                encoding="utf-8",
            )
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
                        "docker": {"compose_fragment": "docker/compose.extra-pack.yml"},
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

                self.assertTrue((dest / ".docker" / "compose.report-cn.yml").is_file())
                self.assertTrue((dest / ".docker" / "compose.extra-pack.yml").is_file())
                dctl = _load_docker_ctl()
                frags = [p.name for p in dctl.discover_compose_files(dest)]
                self.assertEqual(frags, ["docker-compose.yml", "compose.report-cn.yml", "compose.extra-pack.yml"])
                self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--extra-val", "ok"]).returncode, 0)

                try:
                    sys.argv = ["upgrade_project.py", "--dest", str(dest), "--remove-pack", "extra-pack"]
                    self.assertEqual(upgrade_project.main(), 0)
                finally:
                    sys.argv = orig_argv
                self.assertFalse((dest / ".docker" / "compose.extra-pack.yml").exists())
                self.assertTrue((dest / ".docker" / "compose.report-cn.yml").is_file())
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
            self.assertFalse((def_dest / ".docker" / "compose.report-cn.yml").exists())

            # 2. --packs all 装配全部能力包（sci-compute + report-cn）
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
            self.assertTrue((dest / ".docker" / "compose.report-cn.yml").is_file())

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
            rep_manifest = json.loads((rep_dest / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(list(rep_manifest["packs"].keys()), ["sci-compute", "report-cn"])

            # 3. 排除语法 all,-report-cn 仅装配 sci-compute（轻量底座 + numpy）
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
            self.assertFalse((ex_dest / ".docker" / "compose.report-cn.yml").exists())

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
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "rel_proj", "--container", "rel_box", "--packs", "report-cn"]).returncode,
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

            # 4. check_governance 扫描 ai_src 自定义脚本硬编码路径，但不误报受管 docker_ctl.py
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

            # 6. docker_ctl.build_exec_cmd 在 linked worktree 中解析隔离容器并透传 AI_TRACK
            dctl_spec = importlib.util.spec_from_file_location("docker_ctl_v030", dest / "ai_src" / "docker_ctl.py")
            assert dctl_spec is not None and dctl_spec.loader is not None
            dmod = importlib.util.module_from_spec(dctl_spec)
            dctl_spec.loader.exec_module(dmod)
            self.assertEqual(dmod.resolve_project_image(dest), "rel_proj-box:local")
            wt_dir = tmp_dir / "rel_proj_wt"
            shutil.copytree(dest / ".docker", wt_dir / ".docker")
            (wt_dir / ".git").write_text("gitdir: ../rel_proj/.git/worktrees/rel_proj_wt\n", encoding="utf-8")
            exec_cmd = dmod.build_exec_cmd(wt_dir, ["python", "/workspace/ai_src/lint.py"], env={"AI_TRACK": "wt-a"})
            self.assertIn("-e", exec_cmd)
            self.assertIn("AI_TRACK=wt-a", exec_cmd)
            self.assertTrue(any(tok.startswith("rel_box_wt_") for tok in exec_cmd))

            # Dockerfile 清理未使用 APT_MIRROR 且支持 requirements.lock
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
            f_manifest = json.loads((dest / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(f_manifest["upgrade_status"], "complete")
            self.assertEqual(f_manifest["pending_conflicts"], [])

    def test_v030_deep_audit_hardening(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "audit_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "audit_proj", "--container", "audit_box", "--packs", "report-cn"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"

            # 0. 新建项目 kit_manifest.json 包含统一字段
            init_manifest = json.loads((dest / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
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
            heal_manifest = json.loads((dest / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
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
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "v040_gov", "--container", "v040_box", "--packs", "none"]).returncode,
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

            # 3. UTF-8 BOM 容忍与 .docker/.env 引号剥离
            for jp in (dest / "ai_docs" / "lint_config.json", dest / "ai_docs" / "kit_manifest.json"):
                jp.write_text("\ufeff" + jp.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            (dest / ".docker" / ".env").write_text('\ufeffPIP_INDEX_URL="https://pypi.example.com/simple"\n', encoding="utf-8")
            dctl_spec = importlib.util.spec_from_file_location("docker_ctl_v040", dest / "ai_src" / "docker_ctl.py")
            assert dctl_spec is not None and dctl_spec.loader is not None
            dmod = importlib.util.module_from_spec(dctl_spec)
            dctl_spec.loader.exec_module(dmod)
            self.assertEqual(dmod.read_docker_env(dest)["PIP_INDEX_URL"], "https://pypi.example.com/simple")

            # 4. 中文路径 + linked worktree 容器/镜像隔离 + task_ctl 边界/重命名/劫持防护
            cn_main = tmp_dir / "测试主仓"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(cn_main), "--name", "cn_proj", "--container", "cn_box", "--packs", "none"]).returncode,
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

            self.assertNotEqual(dmod.detect_worktree_suffix(wt1), dmod.detect_worktree_suffix(wt2))
            self.assertNotEqual(dmod.resolve_project_image(wt1), dmod.resolve_project_image(wt2))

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
            # 5a) 缺 kit_manifest.json 阻断
            manifest_p = dest / "ai_docs" / "kit_manifest.json"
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
            agents_p.write_text(orig_agents.replace("<!-- PACK:B5 -->", "| 索引 | [INDEX](ai_docs/topics/INDEX.md) |"), encoding="utf-8")
            idx_json = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"]).stdout)
            self.assertTrue(idx_json["ok"])
            self.assertFalse(any("横向互引" in w for w in idx_json["warnings"]))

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
            (leg / "ai_docs" / "kit_manifest.json").unlink()
            (leg / "ai_src" / "log_tool.py").write_text((leg / "ai_src" / "log_tool.py").read_text(encoding="utf-8") + "\n# legacy edit\n", encoding="utf-8")
            (leg / "AGENTS.md").write_text((leg / "AGENTS.md").read_text(encoding="utf-8").replace("小步修改", "存量定制步骤"), encoding="utf-8")
            (leg / "ai_src" / "TOOLS.md").write_text("# 工具索引\n\n| 自定义 | `my_custom.py` | 存量脚本 | `python ai_src/my_custom.py` |\n", encoding="utf-8")

            ad_res = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg), "--adopt"])
            self.assertEqual(ad_res.returncode, 2, msg=ad_res.stdout + ad_res.stderr)
            self.assertIn("# legacy edit", (leg / "ai_src" / "log_tool.py").read_text(encoding="utf-8"))
            self.assertIn("存量定制步骤", (leg / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn("my_custom.py", (leg / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"))
            self.assertTrue((leg / "ai_src" / "log_tool.py.new").is_file())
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
            m_after = json.loads((proj / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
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
            m_after = json.loads((proj / "ai_docs" / "kit_manifest.json").read_text(encoding="utf-8"))
            m_after["kit_version"] = "9.9.9"
            (proj / "ai_docs" / "kit_manifest.json").write_text(json.dumps(m_after, ensure_ascii=False, indent=2), encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main()
