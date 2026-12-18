#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""外层治理、通用底座基线、lint.py 与 check_governance.py 回归测试。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    CREATE_SCRIPT,
    LINT_TOOL,
    LOG_TOOL,
    PLUGINS_DIR,
    REPO_ROOT,
    TEMPLATE_DIR,
    _awkit,
    _check_md_links,
    _ensure_scripts_on_path,
    _load_module,
    _run,
    _tpl_image_major,
    _tpl_version_and_series,
)


class GovernanceTests(unittest.TestCase):
    def test_outer_governance(self) -> None:
        agents = REPO_ROOT / "AGENTS.md"
        readme = REPO_ROOT / "README.md"
        contract = REPO_ROOT / "PLUGIN_CONTRACT.md"
        self.assertTrue(agents.is_file())
        self.assertTrue(readme.is_file())
        self.assertTrue(contract.is_file())
        self.assertFalse((REPO_ROOT / "packs").exists(), "旧版 packs/ 目录应已完全移除")
        self.assertLessEqual(len(agents.read_text(encoding="utf-8").splitlines()), 150)
        self.assertEqual(_check_md_links(agents), [], "外层 AGENTS.md 存在断链")
        self.assertEqual(_check_md_links(readme), [], "外层 README.md 存在断链")
        self.assertEqual(_check_md_links(contract), [], "外层 PLUGIN_CONTRACT.md 存在断链")

        res = _run([sys.executable, str(LOG_TOOL), "--root", str(REPO_ROOT), "validate"])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        # 外层 log_tool.py validate 在仓库根目录无需 --root . 即可执行
        val_outer = _run([sys.executable, str(LOG_TOOL), "validate"], cwd=REPO_ROOT)
        self.assertEqual(val_outer.returncode, 0, msg=val_outer.stdout + val_outer.stderr)

        ai_src_dir = str(TEMPLATE_DIR / "ai_src")
        if ai_src_dir not in sys.path:
            sys.path.insert(0, ai_src_dir)
        gov_mod = _load_module("check_governance_outer", TEMPLATE_DIR / "ai_src" / "lint_checks" / "check_governance.py")
        dec_issues = gov_mod._lint_decisions(REPO_ROOT / "ai_docs" / "decisions.md", 5)
        self.assertEqual(dec_issues, [], f"外层 ai_docs/decisions.md 不合规: {dec_issues}")

        # 外层自举（--no-docker 本机模式）治理自检必须零问题零告警
        outer_lint = REPO_ROOT / "ai_src" / "lint.py"
        self.assertTrue(outer_lint.is_file(), "外层自举缺少 ai_src/lint.py")
        self.assertFalse((REPO_ROOT / ".docker").exists(), "外层本机自举模式不应创建根目录 .docker/")
        outer_lint_res = _run([sys.executable, str(outer_lint), "--json"], cwd=REPO_ROOT)
        self.assertEqual(outer_lint_res.returncode, 0, msg=outer_lint_res.stdout + outer_lint_res.stderr)
        outer_lint_data = json.loads(outer_lint_res.stdout)
        self.assertTrue(outer_lint_data["ok"], msg=outer_lint_data)
        self.assertEqual(outer_lint_data["issues"], [], msg=outer_lint_data)
        self.assertEqual(outer_lint_data["warnings"], [], msg=outer_lint_data)

    def test_template_base_baseline(self) -> None:
        res = _run([sys.executable, str(LINT_TOOL)])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        list_res = _run([sys.executable, str(LINT_TOOL), "--list"])
        self.assertEqual(list_res.returncode, 0)
        self.assertIn("governance [enabled]", list_res.stdout)

        brief_res = _run([sys.executable, str(LINT_TOOL), "--brief"])
        self.assertEqual(brief_res.returncode, 0, msg=brief_res.stdout + brief_res.stderr)
        self.assertIn("[已安装插件 (0)]", brief_res.stdout)

        tools_res = _run([sys.executable, str(LINT_TOOL), "--tools"])
        self.assertEqual(tools_res.returncode, 0, msg=tools_res.stdout + tools_res.stderr)
        self.assertIn("lint.py", tools_res.stdout)
        self.assertIn("hook_bus.py", tools_res.stdout)

        # 干净的 3 文件底座根目录（compose.yml / Dockerfile.dockerignore 已收拢至 .docker/）
        tpl_root_files = {p.name for p in TEMPLATE_DIR.iterdir() if p.is_file()}
        self.assertEqual(tpl_root_files, {".gitignore", "AGENTS.md", "README.md"}, f"模板根目录存在多余文件: {tpl_root_files}")

        self.assertFalse((TEMPLATE_DIR / "ai_src" / "lint_report.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "render_preview.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "docker_ctl.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "task_ctl.py").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_src" / "log_tool.py").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "base" / "stack.json").exists())
        self.assertFalse((TEMPLATE_DIR / "compose.yml").exists())
        self.assertFalse((TEMPLATE_DIR / ".dockerignore").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / ".env").exists(), "仓库 template/.docker/.env 不应存在")
        self.assertTrue((TEMPLATE_DIR / ".docker" / "compose.yml").is_file())
        self.assertTrue((TEMPLATE_DIR / ".docker" / "Dockerfile.dockerignore").is_file())
        self.assertTrue((TEMPLATE_DIR / "ai_src" / "hook_bus.py").is_file())
        self.assertTrue((TEMPLATE_DIR / "ai_src" / "hook_utils.py").is_file())
        self.assertTrue((TEMPLATE_DIR / "ai_src" / "lint_checks" / "_plugin_runtime.py").is_file())
        tpl_gi_txt = (TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn("# KIT:PLUGINS-GITIGNORE", tpl_gi_txt)
        tpl_gi_entries = {ln.strip() for ln in tpl_gi_txt.splitlines() if ln.strip() and not ln.strip().startswith("#")}
        for expected_pat in (
            "deliverables/*",
            "!deliverables/.gitkeep",
            "!reference/",
            "!reference/**",
            ".pytest_cache/",
            "*.log",
            "*.npy",
            "*.aux",
        ):
            self.assertIn(expected_pat, tpl_gi_entries, f"template/.gitignore 缺少预期忽略规则: {expected_pat}")
        self.assertIn("# === 项目自定义忽略规则（人类维护，脚本永不改写） ===", tpl_gi_txt)
        self.assertFalse((TEMPLATE_DIR / "ai_docs" / "template_version.json").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "empty_fonts").exists())
        self.assertFalse((TEMPLATE_DIR / "CLAUDE.md").exists())
        self.assertIn("AGENTS.md", (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8"))
        self.assertFalse((TEMPLATE_DIR / ".gitattributes").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_docs" / ".gitattributes").exists())
        self.assertTrue((PLUGINS_DIR / "changelog" / "gitattributes").is_file())
        self.assertIn("merge=union", (PLUGINS_DIR / "changelog" / "gitattributes").read_text(encoding="utf-8"))

        tools_txt = (TEMPLATE_DIR / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
        self.assertIn("KIT:TOOLS-MANAGED", tools_txt)
        self.assertIn("hook_bus.py", tools_txt)
        self.assertNotIn("<!-- PACK:TOOLS -->", tools_txt)

        tpl_agents_txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("<!-- KIT:PART-A BEGIN -->", tpl_agents_txt)
        self.assertIn("<!-- KIT:PART-A END -->", tpl_agents_txt)
        self.assertIn("人类定制规则入口", tpl_agents_txt)
        self.assertIn("### 常规开工、收工与文档自维护", tpl_agents_txt)
        self.assertIn("子 Agent", tpl_agents_txt)
        self.assertIn("对外单一出口", tpl_agents_txt)
        self.assertIn("ai_plugins/", tpl_agents_txt)
        self.assertIn("五类文件所有权", tpl_agents_txt)
        self.assertNotIn("四类文件所有权", tpl_agents_txt)
        self.assertIn('sh -c "pip freeze > /workspace/.docker/requirements.lock"', tpl_agents_txt)
        tpl_workspace_txt = (TEMPLATE_DIR / "ai_docs" / "WORKSPACE.md").read_text(encoding="utf-8")
        self.assertIn('sh -c "pip freeze > /workspace/.docker/requirements.lock"', tpl_workspace_txt)
        self.assertNotIn("pip freeze > .docker/requirements.lock", tpl_workspace_txt)
        for removed_slot in ("<!-- PACK:B2 -->", "<!-- PACK:B4 -->", "<!-- PACK:B5 -->", "{{PACKS}}", "{{BASE_IMAGE}}"):
            self.assertNotIn(removed_slot, tpl_agents_txt, f"template/AGENTS.md 不应残留槽位: {removed_slot}")

        # 底座及插件文档与 Docker 镜像标签彻底解耦：template/AGENTS.md 全文、template/README.md、template/ai_docs/WORKSPACE.md 与 report-cn/SKILL.md 均禁硬编码 common-ai-*；Part B、README 与 WORKSPACE 禁硬编码模板版本号
        tpl_ver, img_major = _tpl_version_and_series()
        part_b_txt = tpl_agents_txt.split("# Part B", 1)[1].split("<!-- KIT:PART-A BEGIN -->", 1)[0]
        tpl_readme_txt = (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8")
        report_skill_txt = (PLUGINS_DIR / "report-cn" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("本机私有配置", tpl_workspace_txt)
        self.assertIn("docker image prune -f", tpl_workspace_txt)
        self.assertIn("> **模板基线** 🔒：`v{{KIT_VERSION}}`\n", tpl_agents_txt)
        self.assertNotIn("common-ai-", tpl_agents_txt, "template/AGENTS.md 全文（含文首）不应硬编码 Docker 镜像标签")
        self.assertNotIn("common-ai-", tpl_readme_txt, "template/README.md 不应硬编码 Docker 镜像标签")
        self.assertNotIn("common-ai-", tpl_workspace_txt, "template/ai_docs/WORKSPACE.md 不应硬编码 Docker 镜像标签")
        self.assertNotIn("common-ai-", report_skill_txt, "plugins/report-cn/SKILL.md 不应硬编码 Docker 镜像标签")
        self.assertNotIn("0.6", report_skill_txt, "plugins/report-cn/SKILL.md 不应硬编码旧模板/镜像系列号 0.6")
        for doc_label, doc_txt in (
            ("template/AGENTS.md Part B", part_b_txt),
            ("template/README.md", tpl_readme_txt),
            ("template/ai_docs/WORKSPACE.md", tpl_workspace_txt),
        ):
            self.assertNotIn(f"v{tpl_ver}", doc_txt, f"{doc_label} 不应硬编码模板版本号 v{tpl_ver}")
            self.assertNotIn(f"common-ai-base:{img_major}", doc_txt, f"{doc_label} 不应硬编码基础镜像 common-ai-base:{img_major}")

        json_res = _run([sys.executable, str(LINT_TOOL), "--json"])
        self.assertEqual(json_res.returncode, 0, msg=json_res.stdout + json_res.stderr)
        json_data = json.loads(json_res.stdout)
        self.assertTrue(json_data["ok"])
        self.assertIn("governance", json_data["checks"])
        self.assertFalse((TEMPLATE_DIR / ".docker" / ".env").exists(), "运行 template/ai_src/lint.py 不应生成 template/.docker/.env")

        for fp in TEMPLATE_DIR.rglob("*"):
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for forbidden in (
                "test_container_project",
                "agent-project-kit",
                "agent-workspace-kit",
                "test_project_box",
                "task_ctl.py",
                "ai_docs/tasks",
                "docker_ctl.py",
                "stack.json",
                "compose.report-cn.yml",
                "kit_manifest.json",
                "remote-docker",
                "remote_docker.py",
                "remote.env.example",
                "Remote-SSH",
            ):
                self.assertNotIn(forbidden, txt, f"通用底座残留禁用引用 {forbidden}: {fp}")

    def test_template_compose_dockerfile_and_baseline_specs(self) -> None:
        # 1) template/.docker/compose.yml 含顶层 name:、KIT:PLUGINS-INCLUDE / BOX-BASE-IMAGE / BOX-VOLUMES、context: ..、单横杠 ${VAR-default}、安全基线、无 box image: 与 PACK 槽位
        tpl_compose = (TEMPLATE_DIR / ".docker" / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("name: ${COMPOSE_PROJECT_NAME:-{{PROJECT_NAME}}}", tpl_compose)
        self.assertIn("# KIT:PLUGINS-INCLUDE BEGIN", tpl_compose)
        self.assertIn("# KIT:PLUGINS-INCLUDE END", tpl_compose)
        self.assertIn("# KIT:BOX-BASE-IMAGE BEGIN", tpl_compose)
        self.assertIn("# KIT:BOX-BASE-IMAGE END", tpl_compose)
        self.assertIn("# KIT:BOX-VOLUMES BEGIN", tpl_compose)
        self.assertIn("# KIT:BOX-VOLUMES END", tpl_compose)
        self.assertNotIn("# PACK:SERVICES", tpl_compose)
        self.assertNotIn("# PACK:VOLUMES", tpl_compose)
        self.assertNotIn("HOST_FONTS_DIR", tpl_compose)
        self.assertIn("APT_MIRROR: ${APT_MIRROR-", tpl_compose)
        self.assertNotIn("APT_MIRROR: ${APT_MIRROR:-", tpl_compose)
        self.assertIn("PIP_INDEX_URL: ${PIP_INDEX_URL-", tpl_compose)
        self.assertNotIn("PIP_INDEX_URL: ${PIP_INDEX_URL:-", tpl_compose)
        self.assertIn("context: ./base", tpl_compose)
        self.assertIn("\n  box:\n", tpl_compose)
        box_sec = tpl_compose.split("\n  box:\n", 1)[1]
        self.assertIn("hostname: ${COMPOSE_PROJECT_NAME:-{{PROJECT_NAME}}}", box_sec)
        self.assertIn("context: ..", box_sec)
        self.assertIn("dockerfile: .docker/Dockerfile", box_sec)
        self.assertIn("..:/workspace", box_sec)
        self.assertIn("../reference:/workspace/reference:ro", box_sec)
        self.assertIn("init: true", box_sec)
        self.assertIn("no-new-privileges:true", box_sec)
        self.assertIn("pids_limit: 2048", box_sec)
        self.assertNotIn("cap_drop", tpl_compose)
        self.assertIsNone(
            re.search(r"^\s*image\s*:", box_sec, re.MULTILINE),
            "box 服务不应硬编码 image:，应由 Docker Compose 按 name: 原生隔离命名",
        )
        self.assertIsNone(
            re.search(r"^\s*container_name\s*:", tpl_compose, re.MULTILINE),
            ".docker/compose.yml 不应硬编码 container_name:",
        )

        # 2) template/.docker/Dockerfile.dockerignore 严格白名单（同时排除 .docker/compose*.yml 与 .docker/base/ 避免构建缓存失效）
        di_txt = (TEMPLATE_DIR / ".docker" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
        di_lines = {ln.strip() for ln in di_txt.splitlines()}
        for pat in (
            "*",
            "!.docker/",
            "!.docker/**",
            ".docker/.env",
            ".docker/compose*.yml",
            ".docker/base/",
            "!ai_plugins/*/requirements.txt",
            "!ai_plugins/*/apt-packages.txt",
        ):
            self.assertIn(pat, di_lines)

        # 3) template/.gitignore 本地覆写 + template/AGENTS.md 精简与 B3 单容器 box / A2 task- + lint_config 软阈值
        tpl_gi_lines = {ln.strip() for ln in (TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()}
        for local_pat in (
            "AGENTS.local.md",
            "CLAUDE.local.md",
            ".claude/settings.local.json",
            ".docker/.env",
            ".docker/compose.override.yml",
        ):
            self.assertIn(local_pat, tpl_gi_lines)

        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(tpl_agents.splitlines()), 155)
        self.assertIn("docker compose -f .docker/compose.yml", tpl_agents)
        self.assertIn("统一单容器 `box`", tpl_agents)
        for seed_rel in (".docker/requirements.txt", ".docker/apt-packages.txt"):
            seed_txt = (TEMPLATE_DIR / seed_rel).read_text(encoding="utf-8")
            self.assertIn("docker compose -f .docker/compose.yml up -d --build", seed_txt, msg=seed_rel)
        self.assertNotIn("sidecar", tpl_agents)
        self.assertNotIn("--profile report", tpl_agents)
        self.assertIn("DOCKER_TARGET", tpl_agents)
        self.assertIn("remote-ssh", tpl_agents)
        a2_m = re.search(r"## A2\..*?(?=\n## A3\.)", tpl_agents, re.DOTALL)
        self.assertIsNotNone(a2_m)
        assert a2_m is not None
        self.assertIn("task-", a2_m.group(0))
        self.assertIn("ai_plugins/", a2_m.group(0))

        tpl_lint_cfg = json.loads((TEMPLATE_DIR / "ai_docs" / "lint_config.json").read_text(encoding="utf-8"))
        opts = tpl_lint_cfg["options"]
        self.assertEqual(opts["agents_warn_lines"], 160)
        self.assertEqual(opts["part_b_warn_lines"], 90)
        self.assertEqual(opts["agents_warn_chars"], 10000)
        self.assertEqual(opts["nested_agents_max_lines"], 80)

        # 4) Dockerfile 自动汇总 ai_plugins/* 依赖、剥离 apt 行内注释、支持 requirements.lock 与 BuildKit 缓存挂载
        proj_df_txt = (TEMPLATE_DIR / ".docker" / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("APT_MIRROR", proj_df_txt)
        self.assertIn("requirements.lock", proj_df_txt)
        self.assertIn("ai_plugins/*/apt-packages.txt", proj_df_txt)
        self.assertIn("ai_plugins/*/requirements.txt", proj_df_txt)
        self.assertIn("sed 's/#.*//' /tmp/all-apt.txt", proj_df_txt)

        # report-cn 字体入口脚本运行 fc-cache 不带 -f，重启时复用已有 fontconfig 缓存
        ep_fonts_txt = (PLUGINS_DIR / "report-cn" / "docker" / "entrypoint-fonts.sh").read_text(encoding="utf-8")
        self.assertIn("fc-cache /usr/local/share/fonts/hostfonts", ep_fonts_txt)
        self.assertIsNone(re.search(r"fc-cache\s+[^\n]*-[A-Za-z]*f", ep_fonts_txt), msg=ep_fonts_txt)

        base_df_txt = (TEMPLATE_DIR / ".docker" / "base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn("git config --system core.filemode false", base_df_txt)
        self.assertIn("/etc/bash.bashrc", base_df_txt)
        self.assertIn("useradd -u 1000 -g 1000", base_df_txt)
        self.assertRegex(base_df_txt, r"(?m)^\s+vim(?:\s+\\)?$")

        dockerfiles = (
            TEMPLATE_DIR / ".docker" / "base" / "Dockerfile.base",
            TEMPLATE_DIR / ".docker" / "Dockerfile",
            PLUGINS_DIR / "report-cn" / "docker" / "Dockerfile.report",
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

    def test_version_and_docker_stack_alignment(self) -> None:
        tpl_ver, img_major = _tpl_version_and_series()
        self.assertRegex(tpl_ver, r"^\d+\.\d+\.\d+$")
        _ensure_scripts_on_path()
        from scripts.kit import common as kit_common

        self.assertEqual(kit_common.parse_kit_version(), tpl_ver)
        self.assertEqual(img_major, "1")
        self.assertEqual(_tpl_image_major(), "1")

        base_img = f"common-ai-base:{img_major}"
        tpl_compose = (TEMPLATE_DIR / ".docker" / "compose.yml").read_text(encoding="utf-8")
        self.assertIn(f"image: {base_img}", tpl_compose)
        self.assertIn(f"BASE_IMAGE: {base_img}", tpl_compose)
        tpl_df = (TEMPLATE_DIR / ".docker" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(f"ARG BASE_IMAGE={base_img}", tpl_df)
        self.assertIn("FROM ${BASE_IMAGE}", tpl_df)

        base_df = (TEMPLATE_DIR / ".docker" / "base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn(f'LABEL template.image_major="{img_major}"', base_df)
        self.assertNotIn("template.docker_series", base_df)
        self.assertGreater(base_df.index("LABEL template.image_major="), base_df.index("WORKDIR /workspace"))

        base_req = (TEMPLATE_DIR / ".docker" / "base" / "requirements.base.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {base_img}", base_req)

        doc_img = f"common-ai-report:{img_major}"
        rep_compose = (PLUGINS_DIR / "report-cn" / "compose.plugin.yml").read_text(encoding="utf-8")
        self.assertIn(f"BASE_IMAGE: {base_img}", rep_compose)
        self.assertIn(f"image: {doc_img}", rep_compose)
        self.assertIn("report-base:", rep_compose)
        self.assertNotIn("\n  report:", rep_compose)
        self.assertNotIn("HOST_FONTS_DIR", rep_compose)

        doc_df = (PLUGINS_DIR / "report-cn" / "docker" / "Dockerfile.report").read_text(encoding="utf-8")
        self.assertIn(f"ARG BASE_IMAGE={base_img}", doc_df)
        self.assertIn("FROM ${BASE_IMAGE}", doc_df)
        self.assertIn(f'LABEL template.image_major="{img_major}"', doc_df)
        self.assertNotIn("template.docker_series", doc_df)
        self.assertGreater(doc_df.index("LABEL template.image_major="), doc_df.index("WORKDIR /workspace"))

        doc_req = (PLUGINS_DIR / "report-cn" / "docker" / "requirements.report.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {doc_img}", doc_req)

        rep_manifest = json.loads((PLUGINS_DIR / "report-cn" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(rep_manifest["contributions"]["docker"]["base_image"], doc_img)

        self.assertIn("kit-entrypoint.sh", base_df)
        self.assertIn("ENTRYPOINT", base_df)
        self.assertIn("10-fonts.sh", doc_df)

        # common.parse_base_image 必须与单源 _plugin_runtime.parse_default_base_image_from_compose 保持一致
        _ensure_scripts_on_path()
        from scripts.kit import common as kit_common

        rt = kit_common.get_plugin_runtime()
        self.assertEqual(kit_common.parse_base_image(), base_img)
        self.assertEqual(rt.parse_default_base_image_from_compose(tpl_compose), base_img)
        with tempfile.TemporaryDirectory() as tmp:
            custom_compose = Path(tmp) / "compose.yml"
            custom_txt = (
                "\ufeffservices:\n"
                "  base-image:\n"
                '    image: "custom-ai-base:2.5"\n'
                "  box:\n"
                "    build:\n"
                "      args:\n"
                "        BASE_IMAGE: ignored-box:0.1\n"
            )
            custom_compose.write_text(custom_txt, encoding="utf-8")
            self.assertEqual(kit_common.parse_base_image(custom_compose), "custom-ai-base:2.5")
            self.assertEqual(
                rt.parse_default_base_image_from_compose(custom_txt),
                kit_common.parse_base_image(custom_compose),
            )
            no_base_compose = Path(tmp) / "no_base.yml"
            no_base_txt = "services:\n  box:\n    build: .\n"
            no_base_compose.write_text(no_base_txt, encoding="utf-8")
            self.assertEqual(kit_common.parse_base_image(no_base_compose), "common-ai-base:1")
            self.assertEqual(
                rt.parse_default_base_image_from_compose(no_base_txt),
                kit_common.parse_base_image(no_base_compose),
            )
            self.assertEqual(kit_common.parse_base_image(Path(tmp) / "missing.yml"), "common-ai-base:1")

    def test_governance_gates_bridges_and_anti_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "gov_proj"
            ok_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "gov_proj", "--plugins", "changelog", "--bridges", "all"]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / "GEMINI.md").is_file())
            self.assertTrue((dest / ".github" / "copilot-instructions.md").is_file())
            lint_tool = dest / "ai_src" / "lint.py"
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)

            # 1. Part A 防篡改拦截（禁止教唆 AI 改 part_a.override）+ 人工 override 放行
            agents_p = dest / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(orig_agents.replace("小步修改", "篡改测试"), encoding="utf-8")
            tamper_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(tamper_res.returncode, 1)
            self.assertIn("Part A 🔒 哈希与 .kit-manifest.json 不一致", tamper_res.stdout)
            self.assertNotIn("part_a.override", tamper_res.stdout)
            self.assertIn("AI 严禁修改 Part A", tamper_res.stdout)
            self.assertIn("[U]", tamper_res.stdout)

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

            # 4. decisions.md 编号跳号阻断
            dec_p = dest / "ai_docs" / "decisions.md"
            orig_dec = dec_p.read_text(encoding="utf-8")
            dec_p.write_text(orig_dec + "\n## D003\n\n- **日期**：2026-12-12\n- **决策**：跳号\n- **原因**：test\n", encoding="utf-8")
            dec_bad = _run([sys.executable, str(lint_tool)])
            self.assertEqual(dec_bad.returncode, 1)
            self.assertIn("决策编号不连续", dec_bad.stdout)
            dec_p.write_text(orig_dec, encoding="utf-8")

            # 5. .gitignore 缺敏感规则阻断
            gi_p = dest / ".gitignore"
            orig_gi = gi_p.read_text(encoding="utf-8")
            gi_p.write_text(".docker/.env\n*.pem\n*.key\n", encoding="utf-8")
            gi_bad = _run([sys.executable, str(lint_tool)])
            self.assertEqual(gi_bad.returncode, 1)
            self.assertIn(".gitignore 缺少敏感密钥兜底忽略规则", gi_bad.stdout)
            gi_p.write_text(orig_gi, encoding="utf-8")

            # 6. AGENTS.md 代码块中的示例链接不误报断链
            agents_p.write_text(
                orig_agents.replace(
                    "\n---\n<!-- KIT:PART-A BEGIN -->",
                    "\n```markdown\n[demo](nonexistent.md)\n```\n\n---\n<!-- KIT:PART-A BEGIN -->",
                    1,
                ),
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 7. events.jsonl 已有业务变更但 B1 仍为初始化状态时发出过期告警
            log_tool = dest / "ai_plugins" / "changelog" / "scripts" / "log_tool.py"
            self.assertEqual(
                _run([sys.executable, str(log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "-m", "新增模块"]).returncode,
                0,
            )
            stale_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(stale_res.returncode, 0)
            self.assertIn("README.md「当前进展」仍为初始化状态", stale_res.stdout)

            # 8. B1/B3 缺日期与超长条目告警 + [U] 免检
            agents_p.write_text(
                orig_agents.replace(
                    "## B3. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## B3. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- " + ("超长且无日期测试条目" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            b4_warn_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(b4_warn_res.returncode, 0)
            self.assertIn("过长条目", b4_warn_res.stdout)
            self.assertIn("标注日期", b4_warn_res.stdout)

            agents_p.write_text(
                orig_agents.replace(
                    "## B3. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## B3. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- [U] " + ("人类自定义长期规则" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            u_res = _run([sys.executable, str(lint_tool)])
            self.assertEqual(u_res.returncode, 0)
            self.assertNotIn("过长条目", u_res.stdout)
            self.assertNotIn("标注日期", u_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 9. Git pre-commit 钩子安装、无 task_ctl 引用、幂等与卸载保留自定义内容
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            hook_path = dest / ".git" / "hooks" / "pre-commit"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\necho user-custom-hook\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--install-hook"]).returncode, 0)
            hook_txt = hook_path.read_text(encoding="utf-8")
            self.assertIn("user-custom-hook", hook_txt)
            self.assertIn("KIT:PRE-COMMIT BEGIN", hook_txt)
            self.assertNotIn("task_ctl", hook_txt)
            self.assertEqual(_run([sys.executable, str(lint_tool), "--install-hook"]).returncode, 0)
            self.assertEqual(hook_path.read_text(encoding="utf-8").count("KIT:PRE-COMMIT BEGIN"), 1)
            self.assertEqual(_run([sys.executable, str(lint_tool), "--uninstall-hook"]).returncode, 0)
            self.assertTrue(hook_path.is_file())
            self.assertIn("user-custom-hook", hook_path.read_text(encoding="utf-8"))
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

    def test_lint_dispatch_reliability_tools_and_plugin_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "rel_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "rel_proj", "--plugins", "report-cn,changelog"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"
            cfg_path = dest / "ai_docs" / "lint_config.json"

            # 1. 无参运行：report-cn 的 4 个文档检查器为 on_demand，默认仅执行 governance，零 SKIP 噪音
            list_json = json.loads(_run([sys.executable, str(lint_tool), "--list", "--json"]).stdout)
            modes_by_name = {c["name"]: c["mode"] for c in list_json["checks"]}
            self.assertEqual(modes_by_name["governance"], "enabled")
            for doc_chk in ("markdown", "tex", "docx", "pptx"):
                self.assertEqual(modes_by_name[doc_chk], "on_demand")

            base_json = json.loads(_run([sys.executable, str(lint_tool), "--json"]).stdout)
            self.assertTrue(base_json["ok"])
            self.assertEqual(base_json["executed"], ["governance"])
            self.assertEqual(base_json["skipped"], [])
            self.assertEqual(base_json["warnings"], [])

            # 仅运行无目标文档模块或全部跳过时必须失败，且空执行提示保持通用（禁硬编码 --tex/--md/--docx/--pptx）
            lint_src_txt = (TEMPLATE_DIR / "ai_src" / "lint.py").read_text(encoding="utf-8")
            for doc_flag in ("--tex", "--md", "--docx", "--pptx"):
                self.assertNotIn(doc_flag, lint_src_txt, f"底座 template/ai_src/lint.py 不应硬编码特定插件参数 {doc_flag}")

            only_tex = _run([sys.executable, str(lint_tool), "--only", "tex", "--json"])
            self.assertEqual(only_tex.returncode, 1)
            only_tex_data = json.loads(only_tex.stdout)
            self.assertFalse(only_tex_data["ok"])
            self.assertTrue(
                any("未实际执行任何质检模块（请检查 enabled 配置、targets 或传入按需检查参数）" in iss for iss in only_tex_data["issues"]),
                msg=only_tex_data["issues"],
            )
            for doc_flag in ("--tex", "--md", "--docx", "--pptx"):
                self.assertNotIn(doc_flag, "\n".join(only_tex_data["issues"]))

            skip_all = _run([sys.executable, str(lint_tool), "--skip", "governance", "--json"])
            self.assertEqual(skip_all.returncode, 1)
            skip_all_data = json.loads(skip_all.stdout)
            self.assertFalse(skip_all_data["ok"])
            self.assertTrue(
                any("传入按需检查参数" in iss for iss in skip_all_data["issues"]),
                msg=skip_all_data["issues"],
            )

            # 配置中存在拼写错误/未安装模块直接报错
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            orig_enabled = list(cfg["enabled"])
            cfg["enabled"] = ["governance", "governance_typo"]
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            typo_res = _run([sys.executable, str(lint_tool), "--json"])
            self.assertEqual(typo_res.returncode, 1)
            self.assertFalse(json.loads(typo_res.stdout)["ok"])
            self.assertIn("governance_typo", typo_res.stdout)

            # 配置 targets 后无参运行自动命中插件文档检查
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

            # 2. lint --brief 输出已安装插件激活路由与专题进度；lint --tools 聚合底座与插件工具
            (dest / "ai_docs" / "topics" / "task-roadmap.md").write_text(
                "# 阶段计划\n\n- [x] 已完成\n- [ ] 待办一\n- [ ] 待办二\n",
                encoding="utf-8",
            )
            brief_data = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"]).stdout)
            self.assertTrue(brief_data["ok"])
            self.assertEqual([p["id"] for p in brief_data["plugins"]], ["changelog", "report-cn"])
            self.assertEqual(len(brief_data["topic_tasks"]), 1)
            self.assertEqual(brief_data["topic_tasks"][0]["open"], 2)
            self.assertEqual(brief_data["topic_tasks"][0]["done"], 1)

            tools_json = json.loads(_run([sys.executable, str(lint_tool), "--tools", "--json"]).stdout)
            self.assertTrue(tools_json["ok"])
            tool_scripts = {t["script"] for t in tools_json["tools"]}
            self.assertIn("ai_src/lint.py", tool_scripts)
            self.assertIn("ai_src/hook_bus.py", tool_scripts)
            self.assertIn("ai_plugins/changelog/scripts/log_tool.py", tool_scripts)
            self.assertIn("ai_plugins/report-cn/scripts/docx_polish.py", tool_scripts)

            tools_txt = _run([sys.executable, str(lint_tool), "--tools"])
            self.assertEqual(tools_txt.returncode, 0)
            self.assertIn("[底座工具]", tools_txt.stdout)
            self.assertIn("[已安装插件工具", tools_txt.stdout)
            self.assertIn("ai_plugins/report-cn/scripts/render_preview.py", tools_txt.stdout)

            # 3. check_governance 扫描 ai_src 自定义脚本硬编码路径
            custom_ai = dest / "ai_src" / "custom_job.py"
            custom_ai.write_text('PATH = "C:\\\\Users\\\\demo\\\\data.txt"\n', encoding="utf-8")
            gov_abs = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"])
            self.assertTrue(any("custom_job.py" in w for w in json.loads(gov_abs.stdout)["warnings"]))
            custom_ai.unlink()

            # 4. 宿主机插件加载故障隔离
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

            # 5. --brief 交接提醒不受 10 条截断与空格路径影响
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

            # 6. --plugins none 下 lint.py --brief 零冗余且不提及 events.jsonl
            zero_dest = tmp_dir / "zero_brief"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(zero_dest), "--name", "zero_brief", "--plugins", "none"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=zero_dest).returncode, 0)
            (zero_dest / "src" / "dirty.py").write_text("x = 1\n", encoding="utf-8")

            brief_txt = _run([sys.executable, str(zero_dest / "ai_src" / "lint.py"), "--brief"], cwd=zero_dest)
            self.assertEqual(brief_txt.returncode, 0, msg=brief_txt.stdout + brief_txt.stderr)
            self.assertNotIn("[最近事件]", brief_txt.stdout)
            self.assertIn("README.md", brief_txt.stdout)
            self.assertNotIn("events.jsonl", brief_txt.stdout)

            # 7. 插件 default_options 严格按 plugin_id 隔离（不互相覆盖，也不污染 governance 阈值）
            iso_dest = tmp_dir / "opts_iso"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(iso_dest), "--name", "opts_iso", "--plugins", "none"]).returncode,
                0,
            )
            for pid, chk_name, val in (("plug-alpha", "alpha_chk", "from_alpha"), ("plug-beta", "beta_chk", "from_beta")):
                pdir = iso_dest / "ai_plugins" / pid
                (pdir / "checks").mkdir(parents=True)
                (pdir / "SKILL.md").write_text(f"---\nname: {pid}\ndescription: iso test\n---\n# {pid}\n", encoding="utf-8")
                (pdir / "checks" / f"check_{chk_name}.py").write_text(
                    f'from lint_checks import LintContext\n'
                    f'NAME = "{chk_name}"\n'
                    f'def run(ctx: LintContext):\n'
                    f'    opts = ctx.options(NAME)\n'
                    f'    if opts.get("shared_opt") != "{val}":\n'
                    f'        return [f"选项串味: {{opts.get(\'shared_opt\')}} != {val}"], []\n'
                    f'    return [], []\n',
                    encoding="utf-8",
                )
                d_opts = {"shared_opt": val}
                if pid == "plug-alpha":
                    d_opts["agents_max_lines"] = 5  # 不应污染 governance 的 agents_max_lines
                (pdir / "plugin.json").write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "id": pid,
                            "name": pid,
                            "version": "1.0.0",
                            "requires_kit": ">=0.1.0",
                            "description": "isolation test",
                            "activation": {"when": "test", "skill": "SKILL.md"},
                            "contributions": {
                                "checks": {
                                    "dir": "checks",
                                    "enable": [chk_name],
                                    "default_options": d_opts,
                                }
                            },
                        }
                    ),
                    encoding="utf-8",
                )
            self.assertEqual(_run([sys.executable, str(iso_dest / "ai_src" / "lint.py"), "--sync-plugins"], cwd=iso_dest).returncode, 0)
            iso_res = _run([sys.executable, str(iso_dest / "ai_src" / "lint.py"), "--json"], cwd=iso_dest)
            self.assertEqual(iso_res.returncode, 0, msg=iso_res.stdout + iso_res.stderr)
            iso_data = json.loads(iso_res.stdout)
            self.assertTrue(iso_data["ok"], msg=iso_data)
            self.assertEqual(sorted(iso_data["executed"]), ["alpha_chk", "beta_chk", "governance"])

    def test_precommit_encoding_and_fail_closed_gates(self) -> None:
        _ensure_scripts_on_path()
        import kit_common

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "v060_gov"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "v060_gov", "--plugins", "changelog"]).returncode,
                0,
            )
            lint_tool = dest / "ai_src" / "lint.py"
            log_tool = dest / "ai_plugins" / "changelog" / "scripts" / "log_tool.py"

            # 1. pre-commit 钩子插入到 exit 0 之前且治理失败返回非 0，BOM 卸载干净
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
            hook_path.write_text("\ufeff" + hook_txt, encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--uninstall-hook"]).returncode, 0)
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

            # [M3] 非 POSIX Shell shebang（如 #!/usr/bin/env python3）既有 pre-commit 钩子拒绝注入且原样保留
            py_hook_txt = "#!/usr/bin/env python3\nimport sys\nprint('custom python hook')\nsys.exit(0)\n"
            hook_path.write_text(py_hook_txt, encoding="utf-8", newline="\n")
            py_hook_res = _run([sys.executable, str(lint_tool), "--install-hook"])
            self.assertEqual(py_hook_res.returncode, 1, msg=py_hook_res.stdout + py_hook_res.stderr)
            self.assertIn("[FAIL]", py_hook_res.stderr)
            self.assertEqual(hook_path.read_text(encoding="utf-8"), py_hook_txt)
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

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
            for jp in (dest / "ai_docs" / "lint_config.json", dest / "ai_docs" / ".kit-manifest.json"):
                jp.write_text("\ufeff" + jp.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)]).returncode, 0)
            (dest / ".docker" / ".env").write_text('\ufeffPIP_INDEX_URL="https://pypi.example.com/simple"\n', encoding="utf-8")
            self.assertEqual(kit_common.read_docker_env(dest)["PIP_INDEX_URL"], "https://pypi.example.com/simple")
            self.assertEqual(kit_common.read_root_env(dest)["PIP_INDEX_URL"], "https://pypi.example.com/simple")

            # 4. fail-closed 治理门禁
            manifest_p = dest / "ai_docs" / ".kit-manifest.json"
            saved_manifest = manifest_p.read_text(encoding="utf-8")
            manifest_p.unlink()
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            manifest_p.write_text(saved_manifest, encoding="utf-8")

            agents_p.write_text(orig_agents.replace("新会话或切换任务阶段", "篡改阅读须知"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents.replace("<!-- KIT:PART-A END -->", "<!-- KIT:PART-A END -->\n夹带未授权规则"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            gi_p = dest / ".gitignore"
            saved_gi = gi_p.read_text(encoding="utf-8")
            gi_p.unlink()
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            gi_p.write_text(saved_gi, encoding="utf-8")

            dec_p = dest / "ai_docs" / "decisions.md"
            saved_dec = dec_p.read_text(encoding="utf-8")
            dec_p.write_text(saved_dec.replace("## D001", "## D001 附带标题"), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            dec_p.write_text(saved_dec, encoding="utf-8")

            agents_p.write_text(
                orig_agents.replace("\n---\n<!-- KIT:PART-A BEGIN -->", "\n- 大小写测试：[readme](readme.md)\n\n---\n<!-- KIT:PART-A BEGIN -->", 1),
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            (dest / "ai_docs" / "topics" / "specification-demo.md").write_text("# demo\n", encoding="utf-8")
            (dest / "ai_docs" / "topics" / "INDEX.md").write_text("# 索引\n\n- [demo](specification-demo.md)\n", encoding="utf-8")
            agents_p.write_text(
                orig_agents.replace("\n---\n<!-- KIT:PART-A BEGIN -->", "\n| 索引 | [INDEX](ai_docs/topics/INDEX.md) |\n\n---\n<!-- KIT:PART-A BEGIN -->", 1),
                encoding="utf-8",
            )
            idx_json = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"]).stdout)
            self.assertTrue(idx_json["ok"])
            self.assertFalse(any("横向互引" in w for w in idx_json["warnings"]))
            self.assertFalse(any("孤儿专题" in w for w in idx_json["warnings"]))
            agents_p.write_text(orig_agents, encoding="utf-8")

            hijack_plug = dest / "ai_src" / "lint_checks" / "check_zz.py"
            hijack_plug.write_text('NAME = "governance"\ndef run(ctx):\n    return [], []\n', encoding="utf-8")
            plug_list = json.loads(_run([sys.executable, str(lint_tool), "--list", "--json"]).stdout)
            self.assertIn("check_zz", plug_list["load_errors"])
            hijack_plug.unlink()

    def test_brief_recent_commits_soft_thresholds_and_nested_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "t1_brief_gov"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "t1_brief_gov", "--plugins", "none"]).returncode,
                0,
            )
            lint_tool = proj / "ai_src" / "lint.py"

            nongit_b = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertFalse(nongit_b["git"]["is_git"])
            self.assertEqual(nongit_b["git"]["recent_commits"], [])

            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=proj).returncode, 0)

            zero_commit_data = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertTrue(zero_commit_data["git"]["is_git"])
            self.assertEqual(zero_commit_data["git"]["recent_commits"], [])
            zero_commit_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj)
            self.assertNotIn("最近提交:", zero_commit_txt.stdout)

            self.assertEqual(_run(["git", "add", "."], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: commit-1"], cwd=proj).returncode, 0)
            for idx in range(2, 7):
                self.assertEqual(_run(["git", "commit", "--allow-empty", "-m", f"chore: commit-{idx}"], cwd=proj).returncode, 0)

            commits_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            recent = commits_json["git"]["recent_commits"]
            self.assertEqual(len(recent), 5)
            self.assertIn("commit-6", recent[0])
            self.assertIn("commit-2", recent[-1])
            self.assertFalse(any("commit-1" in c for c in recent))

            topics_dir = proj / "ai_docs" / "topics"
            done_topic = topics_dir / "task-done.md"
            wip_topic = topics_dir / "task-wip.md"
            empty_topic = topics_dir / "task-empty.md"
            done_topic.write_text("# 已完结计划\n\n- [x] 步骤一\n- [X] 步骤二\n", encoding="utf-8")
            wip_topic.write_text("# 进行中计划\n\n- [x] 步骤一\n- [ ] 步骤二\n", encoding="utf-8")
            empty_topic.write_text("# 无勾选项计划\n\n仅记录背景。\n", encoding="utf-8")

            tt_brief_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertEqual(tt_brief_json["completed_topic_tasks"], ["task-done.md"])
            tt_gov = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj).stdout)
            self.assertTrue(tt_gov["ok"])
            self.assertTrue(any("task-done.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            self.assertFalse(any("task-wip.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            done_topic.unlink()
            wip_topic.unlink()
            empty_topic.unlink()

            agents_p = proj / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            pad_lines = "\n".join(f"  - 软阈值填充条目 {i:02d}：" + ("甲" * 60) for i in range(68))
            agents_p.write_text(orig_agents.replace("\n## B3.", f"\n{pad_lines}\n\n## B3.", 1), encoding="utf-8", newline="\n")
            soft_res = _run([sys.executable, str(lint_tool), "--only", "governance"], cwd=proj)
            self.assertEqual(soft_res.returncode, 0, msg=soft_res.stdout + soft_res.stderr)
            self.assertIn("AGENTS.md 全文行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md Part B 行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md 全文字符数接近上限", soft_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8", newline="\n")

            (proj / "src" / "helper.py").write_text("x = 1\n", encoding="utf-8")
            nested_p = proj / "src" / "AGENTS.md"
            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            nested_ok = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj).stdout)
            self.assertTrue(nested_ok["ok"])
            self.assertTrue(any("AGENTS-NESTED" in ln for ln in nested_ok["logs"]))

            for body, expected_kw in (
                ("# 过长局部规则\n" + "\n".join(f"- 规则 {i}" for i in range(81)) + "\n", "行数超限"),
                ("# 断链测试\n\n- [缺失](missing.py)\n", "断链"),
                ("# Part A 重复\n\n- 非法复制\n", "# Part A"),
                ("# 交接重复\n\n## B1. 局部交接\n", "## B1."),
            ):
                nested_p.write_text(body, encoding="utf-8")
                bad_nested = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
                self.assertEqual(bad_nested.returncode, 1)
                self.assertTrue(any("src/AGENTS.md" in iss and expected_kw in iss for iss in json.loads(bad_nested.stdout)["issues"]))

            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            bad_legacy_body = "# Part A\n## B1. 重复\n[断](no_such.md)\n" + ("\n".join(f"line {i}" for i in range(90))) + "\n"
            for ign_dir in ("legacy", "legacy_20261212-000000"):
                (proj / ign_dir).mkdir(parents=True, exist_ok=True)
                (proj / ign_dir / "AGENTS.md").write_text(bad_legacy_body, encoding="utf-8")
            ign_res = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj)
            self.assertEqual(ign_res.returncode, 0)
            self.assertTrue(json.loads(ign_res.stdout)["ok"])

    def test_plugin_sync_skill_stubs_compose_hash_and_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc_proj = Path(tmp) / "sync_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rc_proj), "--name", "sync_proj", "--plugins", "report-cn"]).returncode,
                0,
            )
            lint_tool = rc_proj / "ai_src" / "lint.py"

            # 1) 薄桩生成且 .docker/compose.yml 写入 include + box BASE_IMAGE + 字体挂载后治理检查无受管文件漂移告警
            rc_stub = rc_proj / ".agents" / "skills" / "report-cn" / "SKILL.md"
            self.assertTrue(rc_stub.is_file())
            stub_txt = rc_stub.read_text(encoding="utf-8")
            self.assertIn("<!-- AUTO-GENERATED BY KIT PLUGIN SYNC", stub_txt)
            self.assertIn("../../../ai_plugins/report-cn/SKILL.md", stub_txt)
            rc_compose = (rc_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("../ai_plugins/report-cn/compose.plugin.yml", rc_compose)
            _, img_major = _tpl_version_and_series()
            self.assertIn(f"BASE_IMAGE: common-ai-report:{img_major}", rc_compose)
            self.assertIn(
                "${HOST_FONTS_DIR:-../ai_plugins/report-cn/docker/empty_fonts}:/usr/local/share/fonts/hostfonts:ro",
                rc_compose,
            )

            gov_ok = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj).stdout)
            self.assertTrue(gov_ok["ok"], msg=gov_ok)
            self.assertEqual(gov_ok["warnings"], [], msg=gov_ok)
            self.assertTrue(any("[SKILLS]" in ln for ln in gov_ok["logs"]))
            self.assertTrue(any("[PLUGINS]" in ln for ln in gov_ok["logs"]))

            # 2) _lint_skills 全部校验分支（合法、缺 frontmatter、缺 description、断链、超 150 行软告警）
            custom_skill = rc_proj / ".agents" / "skills" / "human-custom" / "SKILL.md"
            custom_skill.parent.mkdir(parents=True, exist_ok=True)
            custom_skill.write_text(
                '---\nname: human-custom\ndescription: "人工自定义技能"\n---\n\n参考 [AGENTS](../../../AGENTS.md)。\n',
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"], cwd=rc_proj).returncode, 0)

            custom_skill.write_text("# 无 frontmatter\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"], cwd=rc_proj).returncode, 1)

            custom_skill.write_text("---\nname: human-custom\n---\n\n正文。\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"], cwd=rc_proj).returncode, 1)

            custom_skill.write_text(
                "---\nname: human-custom\ndescription: 断链\n---\n\n见 [缺失](../../../missing_ref.md)。\n",
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(lint_tool), "--only", "governance"], cwd=rc_proj).returncode, 1)

            long_body = "\n".join(f"- 技能条目 {i}" for i in range(155))
            custom_skill.write_text(f"---\nname: human-custom\ndescription: 长度测试\n---\n\n{long_body}\n", encoding="utf-8")
            sk_long = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj).stdout)
            self.assertTrue(sk_long["ok"])
            self.assertTrue(any("human-custom/SKILL.md" in w and "超过建议上限" in w for w in sk_long["warnings"]))

            # 恢复合法人工自定义技能，测试 --sync-plugins 清理失效自动存根但不误删人工技能
            custom_skill.write_text(
                '---\nname: human-custom\ndescription: "人工自定义技能"\n---\n\n参考 [AGENTS](../../../AGENTS.md)。\n',
                encoding="utf-8",
            )
            stale_stub = rc_proj / ".agents" / "skills" / "ghost-plugin" / "SKILL.md"
            stale_stub.parent.mkdir(parents=True, exist_ok=True)
            stale_stub.write_text(
                "---\nname: ghost-plugin\ndescription: \"stale\"\n---\n<!-- AUTO-GENERATED BY KIT PLUGIN SYNC; DO NOT EDIT MANUALLY -->\n",
                encoding="utf-8",
            )
            warn_stale = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj).stdout)
            self.assertTrue(any("插件技能存根未同步" in w for w in warn_stale["warnings"]))

            sync_res = _run([sys.executable, str(lint_tool), "--sync-plugins", "--json"], cwd=rc_proj)
            self.assertEqual(sync_res.returncode, 0, msg=sync_res.stdout + sync_res.stderr)
            self.assertFalse(stale_stub.exists())
            self.assertTrue(custom_skill.is_file(), "人工自定义技能不应被 --sync-plugins 误删")

            # 3) 缺失 # KIT:BOX-BASE-IMAGE / # KIT:BOX-VOLUMES 标记必须同时被 check_plugins_sync_status（告警）与 sync_plugins（ok=False 错误）捕获
            _ensure_scripts_on_path()
            from scripts.kit import common as kit_common

            rt = kit_common.get_plugin_runtime()
            compose_p = rc_proj / ".docker" / "compose.yml"
            saved_compose = compose_p.read_text(encoding="utf-8")
            stripped_compose = re.sub(
                r"^[ \t]*# KIT:BOX-(?:BASE-IMAGE|VOLUMES) (?:BEGIN|END)\r?\n?",
                "",
                saved_compose,
                flags=re.MULTILINE,
            )
            compose_p.write_text(stripped_compose, encoding="utf-8", newline="\n")
            try:
                sync_warns = rt.check_plugins_sync_status(rc_proj)
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in w for w in sync_warns), msg=sync_warns)
                self.assertTrue(any("# KIT:BOX-VOLUMES" in w for w in sync_warns), msg=sync_warns)

                gov_missing_mk = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj).stdout)
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in w for w in gov_missing_mk["warnings"]), msg=gov_missing_mk["warnings"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in w for w in gov_missing_mk["warnings"]), msg=gov_missing_mk["warnings"])

                rt_sync_bad = rt.sync_plugins(rc_proj)
                self.assertFalse(rt_sync_bad["ok"])
                sync_errs = rt_sync_bad["errors"].get("_sync", [])
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in e for e in sync_errs), msg=rt_sync_bad["errors"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in e for e in sync_errs), msg=rt_sync_bad["errors"])

                cli_sync_bad = _run([sys.executable, str(lint_tool), "--sync-plugins", "--json"], cwd=rc_proj)
                self.assertEqual(cli_sync_bad.returncode, 1, msg=cli_sync_bad.stdout + cli_sync_bad.stderr)
                cli_sync_data = json.loads(cli_sync_bad.stdout)
                self.assertFalse(cli_sync_data["ok"])
                cli_sync_errs = cli_sync_data["errors"].get("_sync", [])
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in e for e in cli_sync_errs), msg=cli_sync_data["errors"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in e for e in cli_sync_errs), msg=cli_sync_data["errors"])
            finally:
                compose_p.write_text(saved_compose, encoding="utf-8", newline="\n")

            # 3b) 多插件冲突时 lint.py --sync-plugins 必须 fail-closed 拦截且零写入（不得篡改 .docker/compose.yml/.gitignore/.agents）
            conf_plug_dir = rc_proj / "ai_plugins" / "conflict-cuda"
            (conf_plug_dir / "checks").mkdir(parents=True)
            (conf_plug_dir / "SKILL.md").write_text("---\nname: conflict-cuda\ndescription: conflict test\n---\n# conflict\n", encoding="utf-8")
            (conf_plug_dir / "compose.plugin.yml").write_text(
                f"services:\n  cuda-base:\n    image: common-ai-cuda:{img_major}\n    profiles: ['base']\n",
                encoding="utf-8",
            )
            (conf_plug_dir / "checks" / "check_markdown.py").write_text(
                'NAME = "markdown"\ndef run(ctx):\n    return [], []\n',
                encoding="utf-8",
            )
            (conf_plug_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "conflict-cuda",
                        "name": "Conflict CUDA",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "conflicting base_image and check name",
                        "activation": {"when": "test conflict", "skill": "SKILL.md"},
                        "contributions": {
                            "checks": {"dir": "checks", "enable": ["markdown"]},
                            "docker": {"base_image": f"common-ai-cuda:{img_major}", "compose_file": "compose.plugin.yml"},
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            try:
                compose_bytes_before = compose_p.read_bytes()
                gi_bytes_before = (rc_proj / ".gitignore").read_bytes()
                conf_sync_json = _run([sys.executable, str(lint_tool), "--sync-plugins", "--json"], cwd=rc_proj)
                self.assertEqual(conf_sync_json.returncode, 1, msg=conf_sync_json.stdout + conf_sync_json.stderr)
                conf_data = json.loads(conf_sync_json.stdout)
                self.assertFalse(conf_data["ok"])
                self.assertFalse(conf_data["compose_updated"])
                self.assertNotIn("gitignore_updated", conf_data)
                self.assertEqual(conf_data["skills_written"], [])
                conf_errs = conf_data["errors"].get("_conflicts", [])
                self.assertTrue(any("base_image" in e for e in conf_errs), msg=conf_data["errors"])
                self.assertTrue(any("markdown" in e for e in conf_errs), msg=conf_data["errors"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_before)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_before)
                self.assertFalse((rc_proj / ".agents" / "skills" / "conflict-cuda").exists())

                conf_sync_txt = _run([sys.executable, str(lint_tool), "--sync-plugins"], cwd=rc_proj)
                self.assertEqual(conf_sync_txt.returncode, 1)
                self.assertIn("[FAIL]", conf_sync_txt.stderr)
                self.assertEqual(compose_p.read_bytes(), compose_bytes_before)
            finally:
                shutil.rmtree(conf_plug_dir, ignore_errors=True)

            # 3c) [H5] 已安装插件 plugin.json 发生临时语法错误时，sync_plugins 必须 fail-closed 且不得擦除 .docker/compose.yml / .gitignore / .docker/.env
            rc_pj = rc_proj / "ai_plugins" / "report-cn" / "plugin.json"
            saved_rc_pj = rc_pj.read_text(encoding="utf-8")
            env_p = rc_proj / ".docker" / ".env"
            orig_env_txt = env_p.read_text(encoding="utf-8")
            if "HOST_FONTS_DIR=" not in orig_env_txt:
                env_p.write_text(orig_env_txt.rstrip("\n") + "\nHOST_FONTS_DIR=/mock/fonts\n", encoding="utf-8", newline="\n")
            compose_bytes_h5 = compose_p.read_bytes()
            gi_bytes_h5 = (rc_proj / ".gitignore").read_bytes()
            env_bytes_h5 = env_p.read_bytes()
            self.assertIn(f"BASE_IMAGE: common-ai-report:{img_major}", compose_bytes_h5.decode("utf-8"))
            self.assertNotIn("# [plugin:", gi_bytes_h5.decode("utf-8"))
            self.assertIn("HOST_FONTS_DIR=", env_bytes_h5.decode("utf-8"))
            try:
                rc_pj.write_text("{transient syntax error", encoding="utf-8")
                h5_rt = rt.sync_plugins(rc_proj)
                self.assertFalse(h5_rt["ok"])
                self.assertIn("report-cn", h5_rt["errors"])
                self.assertFalse(h5_rt["compose_updated"])
                self.assertNotIn("gitignore_updated", h5_rt)
                self.assertFalse(h5_rt["docker_env_updated"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_h5)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_h5)
                self.assertEqual(env_p.read_bytes(), env_bytes_h5)

                h5_cli = _run([sys.executable, str(lint_tool), "--sync-plugins", "--json"], cwd=rc_proj)
                self.assertEqual(h5_cli.returncode, 1, msg=h5_cli.stdout + h5_cli.stderr)
                self.assertFalse(json.loads(h5_cli.stdout)["ok"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_h5)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_h5)
                self.assertEqual(env_p.read_bytes(), env_bytes_h5)
            finally:
                rc_pj.write_text(saved_rc_pj, encoding="utf-8")
                env_p.write_text(orig_env_txt, encoding="utf-8", newline="\n")

            # 3d) [M5] needs_host_fonts: true 缺少 empty_fonts_dir / docker/empty_fonts 须阻断；expected_box_volumes 跨插件优先选择有效回退目录
            m5_root = Path(tmp) / "m5_fonts"
            p_no_fb = m5_root / "a-no-fallback"
            p_no_fb.mkdir(parents=True)
            (p_no_fb / "SKILL.md").write_text("---\nname: a-no-fallback\ndescription: x\n---\n", encoding="utf-8")
            no_fb_meta = {
                "schema_version": 1,
                "id": "a-no-fallback",
                "name": "No Fallback Fonts",
                "version": "1.0.0",
                "requires_kit": ">=0.1.0",
                "description": "missing empty_fonts_dir",
                "activation": {"when": "test", "skill": "SKILL.md"},
                "contributions": {"docker": {"needs_host_fonts": True}},
            }
            (p_no_fb / "plugin.json").write_text(json.dumps(no_fb_meta), encoding="utf-8")
            _, no_fb_errs = rt.validate_plugin_dir(p_no_fb)
            self.assertTrue(any("empty_fonts_dir" in e for e in no_fb_errs), msg=no_fb_errs)
            self.assertEqual(rt.expected_box_volumes({"a-no-fallback": (p_no_fb, no_fb_meta)}), [])

            p_with_fb = m5_root / "b-with-fallback"
            (p_with_fb / "assets" / "empty_fonts").mkdir(parents=True)
            with_fb_meta = {
                "id": "b-with-fallback",
                "contributions": {"docker": {"needs_host_fonts": True, "empty_fonts_dir": "assets/empty_fonts"}},
            }
            vols = rt.expected_box_volumes({"a-no-fallback": (p_no_fb, no_fb_meta), "b-with-fallback": (p_with_fb, with_fb_meta)})
            self.assertEqual(
                vols,
                ["${HOST_FONTS_DIR:-../ai_plugins/b-with-fallback/assets/empty_fonts}:/usr/local/share/fonts/hostfonts:ro"],
            )

            # 3e) [L1] lint.py --brief 保留点前缀 activation.skill 路径（如 ./.hidden/SKILL.md -> .hidden/SKILL.md，不得误剥离前导点）
            dot_plug = rc_proj / "ai_plugins" / "dot-skill"
            (dot_plug / ".hidden").mkdir(parents=True)
            (dot_plug / ".hidden" / "SKILL.md").write_text("---\nname: dot-skill\ndescription: dot path\n---\n# dot\n", encoding="utf-8")
            (dot_plug / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "dot-skill",
                        "name": "Dot Skill",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "dot-prefixed skill path",
                        "activation": {"when": "测试点前缀技能路径", "skill": "./.hidden/SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            try:
                dot_brief = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=rc_proj).stdout)
                dot_entry = next(p for p in dot_brief["plugins"] if p["id"] == "dot-skill")
                self.assertEqual(dot_entry["skill"], "ai_plugins/dot-skill/.hidden/SKILL.md")
            finally:
                shutil.rmtree(dot_plug, ignore_errors=True)

            # 4) 修改已安装插件文件触发 digest 漂移告警；破坏 plugin.json 触发契约 fail-closed 阻断
            (rc_proj / "ai_plugins" / "report-cn" / "SKILL.md").write_text(
                (rc_proj / "ai_plugins" / "report-cn" / "SKILL.md").read_text(encoding="utf-8") + "\n<!-- local edit -->\n",
                encoding="utf-8",
            )
            drift_gov = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj).stdout)
            self.assertTrue(drift_gov["ok"])
            self.assertTrue(any("digest 与 .kit-manifest.json 不一致" in w for w in drift_gov["warnings"]), msg=drift_gov["warnings"])

            # 卸载 report-cn（强制，因有本地改动）并验证 .docker/compose.yml include/字体卷清空、BASE_IMAGE 恢复轻量底座且保留人工技能
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(rc_proj), "--force"])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertFalse((rc_proj / "ai_plugins" / "report-cn").exists())
            self.assertFalse(rc_stub.exists())
            self.assertTrue(custom_skill.is_file())
            after_rm_compose = (rc_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertNotIn("compose.plugin.yml", after_rm_compose)
            self.assertNotIn("common-ai-report", after_rm_compose)
            self.assertNotIn("HOST_FONTS_DIR", after_rm_compose)
            self.assertIn(f"BASE_IMAGE: common-ai-base:{img_major}", after_rm_compose)

            # 破坏 drop-in 插件契约 -> check_governance fail-closed 阻断
            bad_pdir = rc_proj / "ai_plugins" / "broken-plug"
            bad_pdir.mkdir(parents=True)
            (bad_pdir / "plugin.json").write_text('{"schema_version": 99, "id": "wrong-id"}\n', encoding="utf-8")
            bad_gov = _run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=rc_proj)
            self.assertEqual(bad_gov.returncode, 1)
            self.assertTrue(any("broken-plug" in iss for iss in json.loads(bad_gov.stdout)["issues"]))
            shutil.rmtree(bad_pdir)

    def test_sync_plugins_docker_bootstrap_hints(self) -> None:
        """lint.py --sync-plugins 末尾按当前项目底座链动态输出定制的一行启动命令，并准确区分 5 类宿主机状态。"""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "boot_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "boot_proj", "--plugins", "report-cn"]).returncode,
                0,
            )
            ai_src_p = str(proj / "ai_src")
            if ai_src_p not in sys.path:
                sys.path.insert(0, ai_src_p)
            try:
                lint_mod = _load_module("boot_proj_lint", proj / "ai_src" / "lint.py")

                def _fake_inspect(present: set[str], err_msg: str = ""):
                    def _side_effect(cmd, **kwargs):
                        img = cmd[-1]
                        if err_msg:
                            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=err_msg)
                        if img in present:
                            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
                        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"Error: No such image: {img}")

                    return _side_effect

                # 1) 双底座全缺 -> 一行依次构建 base-image && report-base && up -d --build
                with mock.patch.object(lint_mod.shutil, "which", return_value="docker"), mock.patch.object(
                    lint_mod.subprocess, "run", side_effect=_fake_inspect(set())
                ):
                    b_miss_all = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_miss_all["status"], "missing_base_images")
                self.assertEqual(b_miss_all["missing_images"], ["common-ai-base:1", "common-ai-report:1"])
                self.assertEqual(
                    b_miss_all["recommended_command"],
                    "docker compose -f .docker/compose.yml --profile base build base-image"
                    " && docker compose -f .docker/compose.yml --profile base build report-base"
                    " && docker compose -f .docker/compose.yml up -d --build",
                )

                # 2) 仅缺 report-base -> 自动跳过 base-image
                with mock.patch.object(lint_mod.shutil, "which", return_value="docker"), mock.patch.object(
                    lint_mod.subprocess, "run", side_effect=_fake_inspect({"common-ai-base:1"})
                ):
                    b_miss_rep = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_miss_rep["status"], "missing_base_images")
                self.assertEqual(b_miss_rep["missing_images"], ["common-ai-report:1"])
                self.assertEqual(
                    b_miss_rep["recommended_command"],
                    "docker compose -f .docker/compose.yml --profile base build report-base"
                    " && docker compose -f .docker/compose.yml up -d --build",
                )

                # 3) 最终底座已存在 -> 直接 up -d --build
                with mock.patch.object(lint_mod.shutil, "which", return_value="docker"), mock.patch.object(
                    lint_mod.subprocess, "run", side_effect=_fake_inspect({"common-ai-report:1"})
                ):
                    b_ready = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_ready["status"], "ready")
                self.assertEqual(b_ready["missing_images"], [])
                self.assertEqual(b_ready["recommended_command"], "docker compose -f .docker/compose.yml up -d --build")

                # 4) Docker 守护进程无权限 -> 明确区分 docker_unavailable，不误报缺镜像
                with mock.patch.object(lint_mod.shutil, "which", return_value="docker"), mock.patch.object(
                    lint_mod.subprocess,
                    "run",
                    side_effect=_fake_inspect(set(), err_msg="permission denied while trying to connect to the Docker daemon"),
                ):
                    b_unavail = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_unavail["status"], "docker_unavailable")
                self.assertIn("permission denied", b_unavail["detail"].lower())

                # 5) 未安装 docker CLI
                with mock.patch.object(lint_mod.shutil, "which", return_value=None):
                    b_nocli = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_nocli["status"], "docker_cli_unavailable")

                # 6) DOCKER_TARGET=remote-ssh -> 跳过本机探测
                env_p = proj / ".docker" / ".env"
                env_p.write_text(env_p.read_text(encoding="utf-8") + "\nDOCKER_TARGET=remote-ssh\n", encoding="utf-8")
                b_remote = lint_mod._inspect_docker_bootstrap(proj)
                self.assertEqual(b_remote["status"], "remote")

                # 7) --no-docker 项目 -> disabled
                host_proj = tmp_dir / "host_only_boot"
                self.assertEqual(
                    _awkit(["init", "--dest", str(host_proj), "--name", "host_only_boot", "--no-docker"]).returncode,
                    0,
                )
                b_host = lint_mod._inspect_docker_bootstrap(host_proj)
                self.assertEqual(b_host["status"], "disabled")
            finally:
                if ai_src_p in sys.path:
                    sys.path.remove(ai_src_p)



if __name__ == "__main__":
    unittest.main()
