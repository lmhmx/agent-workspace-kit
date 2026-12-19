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
    AWKIT_DIR,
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

        val_outer = _awkit(["run", "changelog", "log_tool", "--", "validate"], cwd=REPO_ROOT)
        self.assertEqual(val_outer.returncode, 0, msg=val_outer.stdout + val_outer.stderr)

        _ensure_scripts_on_path()
        from awkit.lint_checks import check_governance as gov_mod

        dec_issues, dec_warnings = gov_mod._lint_decisions(REPO_ROOT / "docs" / "dev" / "decisions.md", 15)
        self.assertEqual(dec_issues, [], f"外层 docs/dev/decisions.md 不合规: {dec_issues}")
        self.assertEqual(dec_warnings, [], f"外层 docs/dev/decisions.md 存在告警: {dec_warnings}")

        # 外层自举（--no-docker 本机模式）治理自检必须零问题零告警
        self.assertFalse((REPO_ROOT / ".docker").exists(), "外层本机自举模式不应创建根目录 .docker/")
        outer_lint_res = _awkit(["lint", "--dest", str(REPO_ROOT), "--json"], cwd=REPO_ROOT)
        self.assertEqual(outer_lint_res.returncode, 0, msg=outer_lint_res.stdout + outer_lint_res.stderr)
        outer_lint_data = json.loads(outer_lint_res.stdout)
        self.assertTrue(outer_lint_data["ok"], msg=outer_lint_data)
        self.assertEqual(outer_lint_data["issues"], [], msg=outer_lint_data)
        self.assertEqual(outer_lint_data["warnings"], [], msg=outer_lint_data)

    def test_template_base_baseline(self) -> None:
        res = _awkit(["lint", "--dest", str(TEMPLATE_DIR)])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

        list_res = _awkit(["lint", "--dest", str(TEMPLATE_DIR), "--list"])
        self.assertEqual(list_res.returncode, 0)
        self.assertIn("governance [enabled]", list_res.stdout)

        brief_res = _awkit(["brief", "--dest", str(TEMPLATE_DIR)])
        self.assertEqual(brief_res.returncode, 0, msg=brief_res.stdout + brief_res.stderr)
        self.assertIn("[已启用插件 (0)]", brief_res.stdout)

        tools_res = _awkit(["run", "--list", "--dest", str(TEMPLATE_DIR)])
        self.assertEqual(tools_res.returncode, 0, msg=tools_res.stdout + tools_res.stderr)
        self.assertIn("活跃插件工具清单", tools_res.stdout)

        # 干净的 3 文件底座根目录（compose.yml / Dockerfile.dockerignore 已收拢至 .docker/）
        tpl_root_files = {p.name for p in TEMPLATE_DIR.iterdir() if p.is_file()}
        self.assertEqual(tpl_root_files, {".gitignore", "AGENTS.md", "README.md"}, f"模板根目录存在多余文件: {tpl_root_files}")

        self.assertFalse((TEMPLATE_DIR / "ai_src").exists())
        self.assertFalse((TEMPLATE_DIR / "ai_docs").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / "base").exists())
        self.assertFalse((TEMPLATE_DIR / "compose.yml").exists())
        self.assertFalse((TEMPLATE_DIR / ".dockerignore").exists())
        self.assertFalse((TEMPLATE_DIR / ".docker" / ".env").exists(), "仓库 template/.docker/.env 不应存在")
        self.assertTrue((TEMPLATE_DIR / ".docker" / "compose.yml").is_file())
        self.assertTrue((TEMPLATE_DIR / ".docker" / "Dockerfile.dockerignore").is_file())
        self.assertTrue((TEMPLATE_DIR / ".awkit" / "config.json").is_file())
        self.assertTrue((TEMPLATE_DIR / "docs" / "dev" / "decisions.md").is_file())
        self.assertTrue((AWKIT_DIR / "hook_bus.py").is_file())
        self.assertTrue((AWKIT_DIR / "hook_utils.py").is_file())
        self.assertTrue((AWKIT_DIR / "plugin_runtime.py").is_file())
        tpl_gi_txt = (TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn("# KIT:PLUGINS-GITIGNORE", tpl_gi_txt)
        tpl_gi_entries = {ln.strip() for ln in tpl_gi_txt.splitlines() if ln.strip() and not ln.strip().startswith("#")}
        for expected_pat in (
            ".awkit/tmp/",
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

        tpl_agents_txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("<!-- KIT:PART-B BEGIN -->", tpl_agents_txt)
        self.assertIn("<!-- KIT:PART-B END -->", tpl_agents_txt)
        self.assertIn("`@HUMAN` 人类规则入口", tpl_agents_txt)
        self.assertIn("awkit run --verify", tpl_agents_txt)
        self.assertNotIn("对外单一出口", tpl_agents_txt)
        self.assertNotIn("AGENTS.local.md", tpl_agents_txt)
        self.assertIn(".awkit/plugins/", tpl_agents_txt)
        self.assertIn("三类文件所有权", tpl_agents_txt)
        for removed_slot in ("<!-- PACK:B2 -->", "<!-- PACK:B4 -->", "<!-- PACK:B5 -->", "{{PACKS}}", "{{BASE_IMAGE}}"):
            self.assertNotIn(removed_slot, tpl_agents_txt, f"template/AGENTS.md 不应残留槽位: {removed_slot}")

        # 底座及插件文档与 Docker 镜像标签彻底解耦
        tpl_ver, img_major = _tpl_version_and_series()
        part_a_txt = tpl_agents_txt.split("# Part A", 1)[1].split("<!-- KIT:PART-B BEGIN -->", 1)[0]
        part_b_txt = tpl_agents_txt.split("<!-- KIT:PART-B BEGIN -->", 1)[1]
        tpl_readme_txt = (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("> **模板基线** 🔒：`v{{KIT_VERSION}}`\n", tpl_agents_txt)
        self.assertNotIn("common-ai-", tpl_agents_txt, "template/AGENTS.md 全文（含文首）不应硬编码 Docker 镜像标签")
        self.assertNotIn("common-ai-", tpl_readme_txt, "template/README.md 不应硬编码 Docker 镜像标签")
        for doc_label, doc_txt in (
            ("template/AGENTS.md Part A", part_a_txt),
            ("template/AGENTS.md Part B", part_b_txt),
            ("template/README.md", tpl_readme_txt),
        ):
            self.assertNotIn(f"v{tpl_ver}", doc_txt, f"{doc_label} 不应硬编码模板版本号 v{tpl_ver}")
            self.assertNotIn(f"common-ai-base:{img_major}", doc_txt, f"{doc_label} 不应硬编码基础镜像 common-ai-base:{img_major}")

        json_res = _awkit(["lint", "--dest", str(TEMPLATE_DIR), "--json"])
        self.assertEqual(json_res.returncode, 0, msg=json_res.stdout + json_res.stderr)
        json_data = json.loads(json_res.stdout)
        self.assertTrue(json_data["ok"])
        self.assertIn("governance", json_data["checks"])
        self.assertFalse((TEMPLATE_DIR / ".docker" / ".env").exists(), "运行 awkit lint --dest template 不应生成 template/.docker/.env")

        for fp in TEMPLATE_DIR.rglob("*"):
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for forbidden in (
                "test_container_project",
                "agent-project-kit",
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
        # 1) template/.docker/compose.yml 含顶层 name:、KIT:BOX-BASE-IMAGE / BOX-VOLUMES、context: ..、安全基线、无 box image: 与 PACK 槽位
        tpl_compose = (TEMPLATE_DIR / ".docker" / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("name: ${COMPOSE_PROJECT_NAME:-{{PROJECT_NAME}}}", tpl_compose)
        self.assertIn("# KIT:BOX-BASE-IMAGE BEGIN", tpl_compose)
        self.assertIn("# KIT:BOX-BASE-IMAGE END", tpl_compose)
        self.assertIn("# KIT:BOX-VOLUMES BEGIN", tpl_compose)
        self.assertIn("# KIT:BOX-VOLUMES END", tpl_compose)
        self.assertNotIn("# PACK:SERVICES", tpl_compose)
        self.assertNotIn("# PACK:VOLUMES", tpl_compose)
        self.assertNotIn("HOST_FONTS_DIR", tpl_compose)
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

        # 2) template/.docker/Dockerfile.dockerignore 严格白名单
        di_txt = (TEMPLATE_DIR / ".docker" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
        di_lines = {ln.strip() for ln in di_txt.splitlines()}
        for pat in (
            "*",
            "!.docker/",
            "!.docker/**",
            ".docker/.env",
            ".docker/compose*.yml",
            ".docker/README.md",
        ):
            self.assertIn(pat, di_lines)

        # 3) template/.gitignore 本地覆写 + template/AGENTS.md + .awkit/config.json 软阈值
        tpl_gi_lines = {ln.strip() for ln in (TEMPLATE_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()}
        self.assertNotIn("AGENTS.local.md", tpl_gi_lines)
        for local_pat in (
            "CLAUDE.local.md",
            ".claude/settings.local.json",
            ".docker/.env",
            ".docker/compose.override.yml",
        ):
            self.assertIn(local_pat, tpl_gi_lines)

        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(tpl_agents.splitlines()), 155)
        for seed_rel in (".docker/requirements.txt", ".docker/apt-packages.txt"):
            seed_txt = (TEMPLATE_DIR / seed_rel).read_text(encoding="utf-8")
            self.assertIn("docker compose -f .docker/compose.yml up -d --build", seed_txt, msg=seed_rel)
            self.assertIn("# KIT:PLUGINS BEGIN", seed_txt, msg=seed_rel)
            self.assertIn("# KIT:PLUGINS END", seed_txt, msg=seed_rel)

        tpl_cfg = json.loads((TEMPLATE_DIR / ".awkit" / "config.json").read_text(encoding="utf-8"))
        opts = tpl_cfg["options"]
        self.assertEqual(opts["a3_max_items"], 8)
        self.assertEqual(opts["a4_max_rows"], 12)
        self.assertEqual(opts["nested_agents_max_lines"], 80)

        # 4) Dockerfile 使用 .docker/apt-packages.txt 与 .docker/requirements.txt、支持 requirements.lock 与 BuildKit 缓存挂载
        proj_df_txt = (TEMPLATE_DIR / ".docker" / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("APT_MIRROR", proj_df_txt)
        self.assertIn("requirements.lock", proj_df_txt)
        self.assertIn(".docker/apt-packages.txt", proj_df_txt)
        self.assertIn(".docker/requirements.txt", proj_df_txt)

        # report-cn 字体入口脚本运行 fc-cache 不带 -f，重启时复用已有 fontconfig 缓存
        ep_fonts_txt = (PLUGINS_DIR / "report-cn" / "docker" / "entrypoint-fonts.sh").read_text(encoding="utf-8")
        self.assertIn("fc-cache /usr/local/share/fonts/hostfonts", ep_fonts_txt)
        self.assertIsNone(re.search(r"fc-cache\s+[^\n]*-[A-Za-z]*f", ep_fonts_txt), msg=ep_fonts_txt)

        base_df_txt = (AWKIT_DIR / "docker_base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn("git config --system core.filemode false", base_df_txt)
        self.assertIn("/etc/bash.bashrc", base_df_txt)
        self.assertIn("useradd -u 1000 -g 1000", base_df_txt)
        self.assertRegex(base_df_txt, r"(?m)^\s+vim(?:\s+\\)?$")

        dockerfiles = (
            AWKIT_DIR / "docker_base" / "Dockerfile.base",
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
        from awkit import common as kit_common
        from awkit import plugin_runtime as rt

        self.assertEqual(kit_common.parse_kit_version(), tpl_ver)
        self.assertEqual(img_major, "1")
        self.assertEqual(_tpl_image_major(), "1")

        base_img = f"common-ai-base:{img_major}"
        tpl_compose = (TEMPLATE_DIR / ".docker" / "compose.yml").read_text(encoding="utf-8")
        self.assertIn(f"BASE_IMAGE: {base_img}", tpl_compose)
        tpl_df = (TEMPLATE_DIR / ".docker" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(f"ARG BASE_IMAGE={base_img}", tpl_df)
        self.assertIn("FROM ${BASE_IMAGE}", tpl_df)

        base_df = (AWKIT_DIR / "docker_base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn(f'LABEL template.image_major="{img_major}"', base_df)
        self.assertNotIn("template.docker_series", base_df)
        self.assertGreater(base_df.index("LABEL template.image_major="), base_df.index("WORKDIR /workspace"))

        base_req = (AWKIT_DIR / "docker_base" / "requirements.base.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {base_img}", base_req)

        doc_img = f"common-ai-report:{img_major}"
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
        self.assertEqual(rep_manifest["contributions"]["docker"]["base_from"], "base")

        self.assertIn("kit-entrypoint.sh", base_df)
        self.assertIn("ENTRYPOINT", base_df)
        self.assertIn("10-fonts.sh", doc_df)
        self.assertEqual(kit_common.parse_base_image(), base_img)
        self.assertEqual(rt.parse_default_base_image_from_compose(tpl_compose), base_img)

    def test_governance_gates_bridges_and_anti_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "gov_proj"
            ok_res = _awkit(["init", "--dest", str(dest), "--name", "gov_proj", "--plugins", "changelog", "--bridges", "all"]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / "GEMINI.md").is_file())
            self.assertTrue((dest / ".github" / "copilot-instructions.md").is_file())
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)

            # 1. Part A 防篡改拦截（禁止教唆 AI 改 part_b.override）+ 人工 override 放行
            agents_p = dest / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(orig_agents.replace("小步修改", "篡改测试"), encoding="utf-8")
            tamper_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(tamper_res.returncode, 1)
            self.assertIn("Part B 🔒 哈希与 .awkit/manifest.json 不一致", tamper_res.stdout)
            self.assertNotIn("part_b.override", tamper_res.stdout)
            self.assertIn("AI 严禁修改 Part B", tamper_res.stdout)
            self.assertIn("@HUMAN", tamper_res.stdout)

            manifest_p = dest / ".awkit" / "manifest.json"
            mdata = json.loads(manifest_p.read_text(encoding="utf-8"))
            mdata["part_b"]["override"] = "项目特殊安全豁免"
            manifest_p.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")
            override_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(override_res.returncode, 0)
            self.assertIn("已被定制", override_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8")
            mdata["part_b"]["override"] = None
            manifest_p.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")

            # 2. 桥接文件写胖阻断
            (dest / "CLAUDE.md").write_text("\n".join(f"line {i}" for i in range(8)) + "\nAGENTS.md\n", encoding="utf-8")
            bridge_bad = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(bridge_bad.returncode, 1)
            self.assertIn("工具桥接文件 CLAUDE.md", bridge_bad.stdout)
            (dest / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

            # 3. docs/dev/ 断链检查（合法文件应通过，坏链接应阻断）
            (dest / "docs" / "dev" / "spec-demo.md").write_text("# demo\n\n[broken](missing.md)\n", encoding="utf-8")
            topic_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(topic_res.returncode, 1)
            self.assertIn("missing.md", topic_res.stdout)
            (dest / "docs" / "dev" / "spec-demo.md").unlink()

            # 4. decisions.md 编号跳号阻断
            dec_p = dest / "docs" / "dev" / "decisions.md"
            orig_dec = dec_p.read_text(encoding="utf-8")
            dec_p.write_text(orig_dec + "\n## D003\n\n- **日期**：2026-12-12\n- **决策**：跳号\n- **原因**：test\n", encoding="utf-8")
            dec_bad = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(dec_bad.returncode, 1)
            self.assertIn("决策编号不连续", dec_bad.stdout)
            dec_p.write_text(orig_dec, encoding="utf-8")

            # 5. .gitignore 缺敏感规则阻断
            gi_p = dest / ".gitignore"
            orig_gi = gi_p.read_text(encoding="utf-8")
            gi_p.write_text(".docker/.env\n*.pem\n*.key\n", encoding="utf-8")
            gi_bad = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(gi_bad.returncode, 1)
            self.assertIn(".gitignore 缺少敏感密钥兜底忽略规则", gi_bad.stdout)
            gi_p.write_text(orig_gi, encoding="utf-8")

            # 6. AGENTS.md 代码块中的示例链接不误报断链
            agents_p.write_text(
                orig_agents.replace(
                    "\n---\n<!-- KIT:PART-B BEGIN -->",
                    "\n```markdown\n[demo](nonexistent.md)\n```\n\n---\n<!-- KIT:PART-B BEGIN -->",
                    1,
                ),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 7. events.jsonl 已有业务变更但 README.md「当前进展」仍为初始化状态时发出过期告警
            self.assertEqual(
                _awkit(["run", "--dest", str(dest), "changelog", "log_tool", "--", "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "code", "-m", "新增模块"]).returncode,
                0,
            )
            stale_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(stale_res.returncode, 0)
            self.assertIn("README.md「当前进展」仍为初始化状态", stale_res.stdout)

            # 8. A1/A3 缺日期与超长条目告警 + @HUMAN 免检
            agents_p.write_text(
                orig_agents.replace(
                    "## A3. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## A3. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- " + ("超长且无日期测试条目" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            b4_warn_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(b4_warn_res.returncode, 0)
            self.assertIn("过长条目", b4_warn_res.stdout)
            self.assertIn("标注日期", b4_warn_res.stdout)

            agents_p.write_text(
                orig_agents.replace(
                    "## A3. 注意事项与已知坑（≤ 8 条，根治了即删）\n",
                    "## A3. 注意事项与已知坑（≤ 8 条，根治了即删）\n\n- @HUMAN " + ("人类自定义长期规则" * 15) + "\n",
                ),
                encoding="utf-8",
            )
            u_res = _awkit(["lint", "--dest", str(dest)])
            self.assertEqual(u_res.returncode, 0)
            self.assertNotIn("过长条目", u_res.stdout)
            self.assertNotIn("人类自定义长期规则", u_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 9. Git pre-commit 钩子安装、无 task_ctl 引用、幂等与卸载保留自定义内容
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            hook_path = dest / ".git" / "hooks" / "pre-commit"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\necho user-custom-hook\n", encoding="utf-8")
            self.assertEqual(_awkit(["hook", "install", "git", "--dest", str(dest)]).returncode, 0)
            hook_txt = hook_path.read_text(encoding="utf-8")
            self.assertIn("user-custom-hook", hook_txt)
            self.assertIn("KIT:PRE-COMMIT BEGIN", hook_txt)
            self.assertNotIn("task_ctl", hook_txt)
            self.assertEqual(_awkit(["hook", "install", "git", "--dest", str(dest)]).returncode, 0)
            self.assertEqual(hook_path.read_text(encoding="utf-8").count("KIT:PRE-COMMIT BEGIN"), 1)
            self.assertEqual(_awkit(["hook", "uninstall", "git", "--dest", str(dest)]).returncode, 0)
            self.assertTrue(hook_path.is_file())
            self.assertIn("user-custom-hook", hook_path.read_text(encoding="utf-8"))
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

    def test_lint_dispatch_reliability_tools_and_plugin_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "rel_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "rel_proj", "--plugins", "report-cn,changelog"]).returncode,
                0,
            )
            cfg_path = dest / ".awkit" / "config.json"

            # 1. 无参运行：report-cn 的 4 个文档检查器为 on_demand，默认仅执行 governance，零 SKIP 噪音
            list_json = json.loads(_awkit(["lint", "--dest", str(dest), "--list", "--json"]).stdout)
            modes_by_name = {c["name"]: c["mode"] for c in list_json["checks"]}
            self.assertEqual(modes_by_name["governance"], "enabled")
            for doc_chk in ("markdown", "tex", "docx", "pptx"):
                self.assertEqual(modes_by_name[doc_chk], "on_demand")

            base_json = json.loads(_awkit(["lint", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(base_json["ok"])
            self.assertEqual(base_json["executed"], ["governance"])
            self.assertEqual(base_json["skipped"], [])
            self.assertEqual(base_json["issues"], [])

            # 仅运行无目标文档模块或全部跳过时必须失败，且空执行提示保持通用（禁硬编码 --tex/--md/--docx/--pptx）
            lint_src_txt = (AWKIT_DIR / "lint.py").read_text(encoding="utf-8")
            for doc_flag in ("--tex", "--md", "--docx", "--pptx"):
                self.assertNotIn(doc_flag, lint_src_txt, f"底座 template/awkit lint 不应硬编码特定插件参数 {doc_flag}")

            only_tex = _awkit(["lint", "--dest", str(dest), "--only", "tex", "--json"])
            self.assertEqual(only_tex.returncode, 1)
            only_tex_data = json.loads(only_tex.stdout)
            self.assertFalse(only_tex_data["ok"])
            self.assertTrue(
                any("未实际执行任何质检模块（请检查 enabled 配置、targets 或传入按需检查参数）" in iss for iss in only_tex_data["issues"]),
                msg=only_tex_data["issues"],
            )
            for doc_flag in ("--tex", "--md", "--docx", "--pptx"):
                self.assertNotIn(doc_flag, "\n".join(only_tex_data["issues"]))

            skip_all = _awkit(["lint", "--dest", str(dest), "--skip", "governance", "--json"])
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
            typo_res = _awkit(["lint", "--dest", str(dest), "--json"])
            self.assertEqual(typo_res.returncode, 1)
            self.assertFalse(json.loads(typo_res.stdout)["ok"])
            self.assertIn("governance_typo", typo_res.stdout)

            # 配置 targets 后无参运行自动命中插件文档检查
            bad_md = dest / "docs" / "target_bad.md"
            bad_md.write_text("# 标题\n\n行内代码 `1.5e-4` 不误报，但正文 2.5e-3 必须拦截。\n", encoding="utf-8")
            cfg["enabled"] = orig_enabled
            cfg["targets"] = {"markdown": ["docs/target_bad.md"]}
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            tgt_res = _awkit(["lint", "--dest", str(dest), "--json"])
            self.assertEqual(tgt_res.returncode, 1)
            tgt_data = json.loads(tgt_res.stdout)
            self.assertIn("markdown", tgt_data["executed"])
            self.assertIn("代码式科学计数法", tgt_res.stdout)
            bad_md.write_text("# 标题\n\n行内代码 `1.5e-4` 不误报。\n", encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)
            cfg["targets"] = {}
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            # 2. awkit brief 输出活跃插件路由（含工具名）与任务进度；awkit run --list 聚合插件工具
            tasks_dir = dest / "docs" / "dev" / "tasks"
            tasks_dir.mkdir(parents=True, exist_ok=True)
            (tasks_dir / "roadmap.md").write_text(
                "# 阶段计划\n\n- [x] 已完成\n- [ ] 待办一\n- [ ] 待办二\n",
                encoding="utf-8",
            )
            brief_data = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(brief_data["ok"])
            self.assertEqual([p["id"] for p in brief_data["plugins"]], ["changelog", "report-cn"])
            self.assertIn("log_tool", brief_data["plugins"][0]["tools"])
            self.assertEqual(len(brief_data["tasks"]), 1)
            self.assertEqual(brief_data["tasks"][0]["open"], 2)
            self.assertEqual(brief_data["tasks"][0]["done"], 1)

            tools_json = json.loads(_awkit(["run", "--list", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(tools_json["ok"])
            tool_scripts = {t["script"] for t in tools_json["tools"]}
            self.assertIn("awkit run changelog log_tool", tool_scripts)
            self.assertIn("awkit run report-cn docx_polish", tool_scripts)

            tools_txt = _awkit(["run", "--dest", str(dest)])
            self.assertEqual(tools_txt.returncode, 0)
            self.assertIn("活跃插件工具清单", tools_txt.stdout)
            self.assertIn("awkit run report-cn render_preview", tools_txt.stdout)

            # 3. check_governance 扫描 scripts/ 自定义脚本硬编码路径
            custom_ai = dest / "scripts" / "custom_job.py"
            custom_ai.parent.mkdir(parents=True, exist_ok=True)
            custom_ai.write_text('PATH = "C:\\\\Users\\\\demo\\\\data.txt"\n', encoding="utf-8")
            gov_abs = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertTrue(any("custom_job.py" in w for w in json.loads(gov_abs.stdout)["warnings"]))
            custom_ai.unlink()

            # 4. 宿主机插件加载故障隔离
            broken_plug_dir = dest / ".awkit" / "plugins" / "broken-plug"
            (broken_plug_dir / "checks").mkdir(parents=True, exist_ok=True)
            (broken_plug_dir / "SKILL.md").write_text("---\nname: broken-plug\ndescription: broken\n---\n# broken\n", encoding="utf-8")
            (broken_plug_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "broken-plug",
                        "name": "Broken Plug",
                        "version": "1.0.0",
                        "requires_kit": ">=0.2.0",
                        "description": "broken import test",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {"checks": {"dir": "checks", "on_demand": ["container_only"]}},
                    }
                ),
                encoding="utf-8",
            )
            broken_plugin = broken_plug_dir / "checks" / "check_container_only.py"
            broken_plugin.write_text(
                "import _nonexistent_container_only_pkg\nNAME = 'container_only'\ndef run(ctx):\n    return [], []\n",
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["brief", "--dest", str(dest)]).returncode, 0)
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 0)
            list_res = _awkit(["lint", "--dest", str(dest), "--list", "--json"])
            self.assertEqual(list_res.returncode, 0)
            self.assertIn("container_only", json.loads(list_res.stdout)["load_errors"])
            bad_only = _awkit(["lint", "--dest", str(dest), "--only", "container_only", "--json"])
            self.assertEqual(bad_only.returncode, 1)
            self.assertFalse(json.loads(bad_only.stdout)["ok"])
            shutil.rmtree(broken_plug_dir)

            # 5. awkit brief 交接提醒不受 10 条截断与空格路径影响
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: baseline"], cwd=dest).returncode, 0)
            for idx in range(12):
                (dest / "src" / f"file with space {idx:02d}.py").write_text("x = 1\n", encoding="utf-8")
            brief_warn = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(brief_warn["handoff_reminder"])
            (dest / "AGENTS.md").write_text((dest / "AGENTS.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
            brief_ok = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertFalse(brief_ok["handoff_reminder"])

            # 6. --plugins none 下 lint.py --brief 零冗余且不提及 events.jsonl
            zero_dest = tmp_dir / "zero_brief"
            self.assertEqual(
                _awkit(["init", "--dest", str(zero_dest), "--name", "zero_brief", "--plugins", "none"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "."], cwd=zero_dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=zero_dest).returncode, 0)
            (zero_dest / "src" / "dirty.py").write_text("x = 1\n", encoding="utf-8")

            brief_txt = _awkit(["brief", "--dest", str(zero_dest)])
            self.assertEqual(brief_txt.returncode, 0, msg=brief_txt.stdout + brief_txt.stderr)
            self.assertNotIn("[最近事件]", brief_txt.stdout)
            self.assertIn("README.md", brief_txt.stdout)
            self.assertNotIn("events.jsonl", brief_txt.stdout)

            # 7. 插件 default_options 严格按 plugin_id 隔离（不互相覆盖，也不污染 governance 阈值）
            iso_dest = tmp_dir / "opts_iso"
            self.assertEqual(
                _awkit(["init", "--dest", str(iso_dest), "--name", "opts_iso", "--plugins", "none"]).returncode,
                0,
            )
            for pid, chk_name, val in (("plug-alpha", "alpha_chk", "from_alpha"), ("plug-beta", "beta_chk", "from_beta")):
                pdir = iso_dest / ".awkit" / "plugins" / pid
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
            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(iso_dest)]).returncode, 0)
            iso_res = _awkit(["lint", "--dest", str(iso_dest), "--json"])
            self.assertEqual(iso_res.returncode, 0, msg=iso_res.stdout + iso_res.stderr)
            iso_data = json.loads(iso_res.stdout)
            self.assertTrue(iso_data["ok"], msg=iso_data)
            self.assertEqual(sorted(iso_data["executed"]), ["alpha_chk", "beta_chk", "governance"])

    def test_precommit_encoding_and_fail_closed_gates(self) -> None:
        _ensure_scripts_on_path()
        from awkit import common as kit_common

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "v060_gov"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "v060_gov", "--plugins", "changelog"]).returncode,
                0,
            )
            log_tool = PLUGINS_DIR / "changelog" / "scripts" / "log_tool.py"

            # 1. pre-commit 钩子插入到 exit 0 之前且治理失败返回非 0，BOM 卸载干净
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Test"], cwd=dest).returncode, 0)
            hook_path = dest / ".git" / "hooks" / "pre-commit"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\necho before\nexit 0\n", encoding="utf-8")
            self.assertEqual(_awkit(["hook", "install", "git", "--dest", str(dest)]).returncode, 0)
            hook_txt = hook_path.read_text(encoding="utf-8")
            self.assertLess(hook_txt.index("KIT:PRE-COMMIT BEGIN"), hook_txt.index("exit 0"))
            self.assertIn("|| exit 1", hook_txt)
            hook_path.write_text("\ufeff" + hook_txt, encoding="utf-8")
            self.assertEqual(_awkit(["hook", "uninstall", "git", "--dest", str(dest)]).returncode, 0)
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

            # [M3] 非 POSIX Shell shebang（如 #!/usr/bin/env python3）既有 pre-commit 钩子拒绝注入且原样保留
            py_hook_txt = "#!/usr/bin/env python3\nimport sys\nprint('custom python hook')\nsys.exit(0)\n"
            hook_path.write_text(py_hook_txt, encoding="utf-8", newline="\n")
            py_hook_res = _awkit(["hook", "install", "git", "--dest", str(dest)])
            self.assertEqual(py_hook_res.returncode, 1, msg=py_hook_res.stdout + py_hook_res.stderr)
            self.assertIn("[FAIL]", py_hook_res.stderr)
            self.assertEqual(hook_path.read_text(encoding="utf-8"), py_hook_txt)
            self.assertNotIn("KIT:PRE-COMMIT BEGIN", hook_path.read_text(encoding="utf-8"))

            # 2. GBK 管道下输出含 🔒 / ⚠️ 不崩溃且 log_tool 事务完整
            agents_p = dest / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            agents_p.write_text(orig_agents.replace("小步修改", "篡改测试"), encoding="utf-8")
            gbk_env = {**os.environ, "PYTHONIOENCODING": "gbk", "PYTHONUTF8": "0", "PYTHONPATH": str(REPO_ROOT)}
            gbk_lint = subprocess.run([sys.executable, "-m", "awkit", "lint", "--dest", str(dest)], cwd=str(dest), env=gbk_env, capture_output=True, check=False)
            self.assertEqual(gbk_lint.returncode, 1)
            self.assertNotIn("UnicodeEncodeError", gbk_lint.stderr.decode("gbk", errors="replace"))
            gbk_brief = subprocess.run([sys.executable, "-m", "awkit", "brief", "--dest", str(dest)], cwd=str(dest), env=gbk_env, capture_output=True, check=False)
            self.assertEqual(gbk_brief.returncode, 0)
            gbk_log = subprocess.run(
                [sys.executable, str(LOG_TOOL), "--root", str(dest), "add", "--tool", "Codex", "-l", "M", "-a", "breaking", "-t", "code", "-m", "破坏性变更"],
                cwd=str(dest),
                env=gbk_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(gbk_log.returncode, 0, msg=gbk_log.stderr.decode("gbk", errors="replace"))
            self.assertEqual(_run([sys.executable, str(log_tool), "validate"]).returncode, 0)
            agents_p.write_text(orig_agents, encoding="utf-8")

            # 3. UTF-8 BOM 容忍与 .docker/.env 引号剥离
            for jp in (dest / ".awkit" / "config.json", dest / ".awkit" / "manifest.json"):
                jp.write_text("\ufeff" + jp.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)
            (dest / ".docker" / ".env").write_text('\ufeffPIP_INDEX_URL="https://pypi.example.com/simple"\n', encoding="utf-8")
            self.assertEqual(kit_common.read_docker_env(dest)["PIP_INDEX_URL"], "https://pypi.example.com/simple")

            # 4. fail-closed 治理门禁
            manifest_p = dest / ".awkit" / "manifest.json"
            saved_manifest = manifest_p.read_text(encoding="utf-8")
            manifest_p.unlink()
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            manifest_p.write_text(saved_manifest, encoding="utf-8")

            agents_p.write_text(orig_agents.replace("新会话或切换任务阶段", "篡改阅读须知"), encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents.replace("<!-- KIT:PART-B END -->", "<!-- KIT:PART-B END -->\n夹带未授权规则"), encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            gi_p = dest / ".gitignore"
            saved_gi = gi_p.read_text(encoding="utf-8")
            gi_p.unlink()
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            gi_p.write_text(saved_gi, encoding="utf-8")

            dec_p = dest / "docs" / "dev" / "decisions.md"
            saved_dec = dec_p.read_text(encoding="utf-8")
            # 允许 `## D001 简短标题`，同时拦截未补零编号、自替代引用，并对缺少核心锚点字段给出告警
            dec_p.write_text(
                "# 关键决策记录（ADR）\n\n<!--\n## D001 注释示例不应误检\n-->\n\n"
                "## D001 附带简短标题\n- **日期**：2026-12-20 ｜ **状态**：生效\n- **决策**：采用标准格式\n",
                encoding="utf-8",
            )
            ok_dec = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(ok_dec["ok"], msg=ok_dec)
            dec_p.write_text(
                "# 关键决策记录（ADR）\n\n## D1 未补零标题\n- **日期**：2026-12-20\n- **决策**：非法编号\n",
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            dec_p.write_text(
                "# 关键决策记录（ADR）\n\n## D001 自替代测试\n- **日期**：2026-12-20 ｜ **状态**：已被 D001 替代\n- **决策**：非法自替代\n",
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            dec_p.write_text(
                "# 关键决策记录（ADR）\n\n## D001 缺锚点告警\n- 仅有一段普通说明\n",
                encoding="utf-8",
            )
            warn_dec = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(warn_dec["ok"], msg=warn_dec)
            self.assertTrue(any("缺少建议锚点字段" in w for w in warn_dec["warnings"]), msg=warn_dec["warnings"])
            dec_p.write_text(saved_dec, encoding="utf-8")

            agents_p.write_text(
                orig_agents.replace("\n---\n<!-- KIT:PART-B BEGIN -->", "\n- 大小写测试：[readme](readme.md)\n\n---\n<!-- KIT:PART-B BEGIN -->", 1),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)
            agents_p.write_text(orig_agents, encoding="utf-8")

            (dest / "docs" / "dev" / "specification-demo.md").write_text("# demo\n", encoding="utf-8")
            (dest / "docs" / "dev" / "INDEX.md").write_text("# 索引\n\n- [demo](specification-demo.md)\n", encoding="utf-8")
            agents_p.write_text(
                orig_agents.replace("\n---\n<!-- KIT:PART-B BEGIN -->", "\n| 索引 | [INDEX](docs/dev/INDEX.md) |\n\n---\n<!-- KIT:PART-B BEGIN -->", 1),
                encoding="utf-8",
            )
            idx_json = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(idx_json["ok"])
            agents_p.write_text(orig_agents, encoding="utf-8")

            hijack_dir = dest / ".awkit" / "plugins" / "hijack-gov"
            (hijack_dir / "checks").mkdir(parents=True, exist_ok=True)
            (hijack_dir / "SKILL.md").write_text("---\nname: hijack-gov\ndescription: test\n---\n# test\n", encoding="utf-8")
            (hijack_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "hijack-gov",
                        "name": "Hijack Gov",
                        "version": "1.0.0",
                        "requires_kit": ">=0.2.0",
                        "description": "test reserved governance check",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {"checks": {"dir": "checks", "enable": ["zz"]}},
                    }
                ),
                encoding="utf-8",
            )
            (hijack_dir / "checks" / "check_zz.py").write_text(
                'NAME = "governance"\ndef run(ctx):\n    return [], []\n',
                encoding="utf-8",
            )
            plug_list = json.loads(_awkit(["lint", "--dest", str(dest), "--list", "--json"]).stdout)
            self.assertIn("check_zz", plug_list["load_errors"])
            shutil.rmtree(hijack_dir)

    def test_brief_recent_commits_soft_thresholds_and_nested_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "t1_brief_gov"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "t1_brief_gov", "--plugins", "none"]).returncode,
                0,
            )

            nongit_b = json.loads(_awkit(["brief", "--dest", str(proj), "--json"]).stdout)
            self.assertFalse(nongit_b["git"]["is_git"])
            self.assertEqual(nongit_b["git"].get("recent_commits", []), [])

            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=proj).returncode, 0)

            zero_commit_data = json.loads(_awkit(["brief", "--dest", str(proj), "--json"]).stdout)
            self.assertTrue(zero_commit_data["git"]["is_git"])
            self.assertEqual(zero_commit_data["git"]["recent_commits"], [])
            zero_commit_txt = _awkit(["brief", "--dest", str(proj)])
            self.assertNotIn("最近提交:", zero_commit_txt.stdout)

            self.assertEqual(_run(["git", "add", "."], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: commit-1"], cwd=proj).returncode, 0)
            for idx in range(2, 7):
                self.assertEqual(_run(["git", "commit", "--allow-empty", "-m", f"chore: commit-{idx}"], cwd=proj).returncode, 0)

            commits_json = json.loads(_awkit(["brief", "--dest", str(proj), "--json"]).stdout)
            recent = commits_json["git"]["recent_commits"]
            self.assertEqual(len(recent), 3)
            self.assertIn("commit-6", recent[0])
            self.assertIn("commit-4", recent[-1])
            self.assertFalse(any("commit-1" in c for c in recent))

            topics_dir = proj / "docs" / "dev" / "tasks"
            topics_dir.mkdir(parents=True, exist_ok=True)
            done_topic = topics_dir / "task-done.md"
            wip_topic = topics_dir / "task-wip.md"
            empty_topic = topics_dir / "task-empty.md"
            done_topic.write_text("# 已完结计划\n\n- [x] 步骤一\n- [X] 步骤二\n", encoding="utf-8")
            wip_topic.write_text("# 进行中计划\n\n- [x] 步骤一\n- [ ] 步骤二\n", encoding="utf-8")
            empty_topic.write_text("# 无勾选项计划\n\n仅记录背景。\n", encoding="utf-8")

            tt_brief_json = json.loads(_awkit(["brief", "--dest", str(proj), "--json"]).stdout)
            self.assertEqual(tt_brief_json["completed_tasks"], ["task-done.md"])
            tt_gov = json.loads(_awkit(["lint", "--dest", str(proj), "--only", "governance", "--json"]).stdout)
            self.assertTrue(tt_gov["ok"])
            self.assertTrue(any("task-done.md" in w for w in tt_gov["warnings"]))
            self.assertFalse(any("task-wip.md" in w and "archive/" in w for w in tt_gov["warnings"]))
            done_topic.unlink()
            wip_topic.unlink()
            empty_topic.unlink()

            agents_p = proj / "AGENTS.md"
            orig_agents = agents_p.read_text(encoding="utf-8")
            pad_lines = "\n".join(f"  - 软阈值填充条目 {i:02d}：" + ("甲" * 60) for i in range(72))
            agents_p.write_text(orig_agents.replace("\n## A3.", f"\n{pad_lines}\n\n## A3.", 1), encoding="utf-8", newline="\n")
            soft_res = _awkit(["lint", "--dest", str(proj), "--only", "governance"])
            self.assertEqual(soft_res.returncode, 0, msg=soft_res.stdout + soft_res.stderr)
            self.assertIn("AGENTS.md 全文行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md Part A 行数接近上限", soft_res.stdout)
            self.assertIn("AGENTS.md 全文字符数接近上限", soft_res.stdout)
            agents_p.write_text(orig_agents, encoding="utf-8", newline="\n")

            (proj / "src" / "helper.py").write_text("x = 1\n", encoding="utf-8")
            nested_p = proj / "src" / "AGENTS.md"
            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            nested_ok = json.loads(_awkit(["lint", "--dest", str(proj), "--only", "governance", "--json"]).stdout)
            self.assertTrue(nested_ok["ok"])
            self.assertTrue(any("AGENTS-NESTED" in ln for ln in nested_ok["logs"]))

            for body, expected_kw in (
                ("# 过长局部规则\n" + "\n".join(f"- 规则 {i}" for i in range(81)) + "\n", "行数超限"),
                ("# 断链测试\n\n- [缺失](missing.py)\n", "断链"),
                ("# Part B 重复\n\n- 非法复制\n", "# Part B"),
                ("# 约定重复\n\n## A1. 局部约定\n", "## A1."),
            ):
                nested_p.write_text(body, encoding="utf-8")
                bad_nested = _awkit(["lint", "--dest", str(proj), "--only", "governance", "--json"])
                self.assertEqual(bad_nested.returncode, 1)
                self.assertTrue(any("src/AGENTS.md" in iss and expected_kw in iss for iss in json.loads(bad_nested.stdout)["issues"]))

            nested_p.write_text("# src 局部约定\n\n- 参考 [helper.py](helper.py)\n", encoding="utf-8")
            bad_legacy_body = "# Part A\n## B1. 重复\n[断](no_such.md)\n" + ("\n".join(f"line {i}" for i in range(90))) + "\n"
            for ign_dir in ("legacy", "legacy_20261212-000000"):
                (proj / ign_dir).mkdir(parents=True, exist_ok=True)
                (proj / ign_dir / "AGENTS.md").write_text(bad_legacy_body, encoding="utf-8")
            ign_res = _awkit(["lint", "--dest", str(proj), "--only", "governance", "--json"])
            self.assertEqual(ign_res.returncode, 0)
            self.assertTrue(json.loads(ign_res.stdout)["ok"])

    def test_plugin_sync_skill_stubs_compose_hash_and_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc_proj = Path(tmp) / "sync_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(rc_proj), "--name", "sync_proj", "--plugins", "report-cn", "--skills"]).returncode,
                0,
            )

            # 1) 薄桩生成且 .docker/compose.yml 写入 box BASE_IMAGE + 字体挂载后治理检查无受管文件漂移告警
            rc_stub = rc_proj / ".agents" / "skills" / "report-cn" / "SKILL.md"
            self.assertTrue(rc_stub.is_file())
            stub_txt = rc_stub.read_text(encoding="utf-8")
            self.assertIn("<!-- AUTO-GENERATED BY KIT PLUGIN SYNC", stub_txt)
            rc_compose = (rc_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertNotIn("compose.plugin.yml", rc_compose)
            _, img_major = _tpl_version_and_series()
            self.assertIn(f"BASE_IMAGE: common-ai-report:{img_major}", rc_compose)
            self.assertIn(":/usr/local/share/fonts/hostfonts:ro", rc_compose)

            gov_ok = json.loads(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance", "--json"]).stdout)
            self.assertTrue(gov_ok["ok"], msg=gov_ok)
            self.assertEqual(gov_ok["issues"], [], msg=gov_ok)
            self.assertTrue(any("[SKILLS]" in ln for ln in gov_ok["logs"]))
            self.assertTrue(any("[PLUGINS]" in ln for ln in gov_ok["logs"]))

            # 2) _lint_skills 全部校验分支（合法、缺 frontmatter、缺 description、断链、超 150 行软告警）
            custom_skill = rc_proj / ".agents" / "skills" / "human-custom" / "SKILL.md"
            custom_skill.parent.mkdir(parents=True, exist_ok=True)
            custom_skill.write_text(
                '---\nname: human-custom\ndescription: "人工自定义技能"\n---\n\n参考 [AGENTS](../../../AGENTS.md)。\n',
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance"]).returncode, 0)

            custom_skill.write_text("# 无 frontmatter\n", encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance"]).returncode, 1)

            custom_skill.write_text("---\nname: human-custom\n---\n\n正文。\n", encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance"]).returncode, 1)

            custom_skill.write_text(
                "---\nname: human-custom\ndescription: 断链\n---\n\n见 [缺失](../../../missing_ref.md)。\n",
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance"]).returncode, 1)

            long_body = "\n".join(f"- 技能条目 {i}" for i in range(155))
            custom_skill.write_text(f"---\nname: human-custom\ndescription: 长度测试\n---\n\n{long_body}\n", encoding="utf-8")
            sk_long = json.loads(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance", "--json"]).stdout)
            self.assertTrue(sk_long["ok"])
            self.assertTrue(any("human-custom/SKILL.md" in w and "超过建议上限" in w for w in sk_long["warnings"]))

            # 恢复合法人工自定义技能，测试 plugin sync --skills 清理失效自动存根但不误删人工技能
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
            sync_res = _awkit(["plugin", "sync", "--dest", str(rc_proj), "--skills", "--json"])
            self.assertEqual(sync_res.returncode, 0, msg=sync_res.stdout + sync_res.stderr)
            self.assertFalse(stale_stub.exists())
            self.assertTrue(custom_skill.is_file(), "人工自定义技能不应被 plugin sync 误删")

            # 3) 缺失 # KIT:BOX-BASE-IMAGE / # KIT:BOX-VOLUMES 标记必须同时被 check_plugins_sync_status（告警）与 sync_plugins（ok=False 错误）捕获
            _ensure_scripts_on_path()
            from awkit import common as kit_common

            from awkit import plugin_runtime as rt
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

                gov_missing_mk = json.loads(_awkit(["lint", "--dest", str(rc_proj), "--only", "governance", "--json"]).stdout)
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in w for w in gov_missing_mk["warnings"]), msg=gov_missing_mk["warnings"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in w for w in gov_missing_mk["warnings"]), msg=gov_missing_mk["warnings"])

                rt_sync_bad = rt.sync_plugins(rc_proj)
                self.assertFalse(rt_sync_bad["ok"])
                sync_errs = rt_sync_bad["errors"].get("_sync", [])
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in e for e in sync_errs), msg=rt_sync_bad["errors"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in e for e in sync_errs), msg=rt_sync_bad["errors"])

                cli_sync_bad = _awkit(["plugin", "sync", "--dest", str(rc_proj), "--json"])
                self.assertEqual(cli_sync_bad.returncode, 1, msg=cli_sync_bad.stdout + cli_sync_bad.stderr)
                cli_sync_data = json.loads(cli_sync_bad.stdout)
                self.assertFalse(cli_sync_data["ok"])
                cli_sync_errs = cli_sync_data["errors"]
                self.assertTrue(any("# KIT:BOX-BASE-IMAGE" in e for e in cli_sync_errs), msg=cli_sync_data["errors"])
                self.assertTrue(any("# KIT:BOX-VOLUMES" in e for e in cli_sync_errs), msg=cli_sync_data["errors"])
            finally:
                compose_p.write_text(saved_compose, encoding="utf-8", newline="\n")

            # 3b) 多插件冲突时 awkit plugin sync 必须 fail-closed 拦截且零写入（不得篡改 .docker/compose.yml/.gitignore/.agents）
            conf_plug_dir = rc_proj / ".awkit" / "plugins" / "conflict-cuda"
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
                            "docker": {"base_image": f"common-ai-cuda:{img_major}"},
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
                conf_sync_json = _awkit(["plugin", "sync", "--dest", str(rc_proj), "--json"])
                self.assertEqual(conf_sync_json.returncode, 1, msg=conf_sync_json.stdout + conf_sync_json.stderr)
                conf_data = json.loads(conf_sync_json.stdout)
                self.assertFalse(conf_data["ok"])
                self.assertFalse(conf_data["compose_updated"])
                self.assertNotIn("gitignore_updated", conf_data)
                self.assertEqual(conf_data["skills_written"], [])
                conf_errs = conf_data["errors"]
                self.assertTrue(any("base_image" in e for e in conf_errs), msg=conf_data["errors"])
                self.assertTrue(any("markdown" in e for e in conf_errs), msg=conf_data["errors"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_before)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_before)
                self.assertFalse((rc_proj / ".agents" / "skills" / "conflict-cuda").exists())

                conf_sync_txt = _awkit(["plugin", "sync", "--dest", str(rc_proj)])
                self.assertEqual(conf_sync_txt.returncode, 1)
                self.assertIn("[FAIL]", conf_sync_txt.stderr)
                self.assertEqual(compose_p.read_bytes(), compose_bytes_before)
            finally:
                shutil.rmtree(conf_plug_dir, ignore_errors=True)

            # 3c) [H5] 本地插件 plugin.json 发生临时语法错误时，sync_plugins 必须 fail-closed 且不得擦除 .docker/compose.yml / .gitignore / .docker/.env
            rc_pj = rc_proj / ".awkit" / "plugins" / "local-h5" / "plugin.json"
            rc_pj.parent.mkdir(parents=True, exist_ok=True)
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
                self.assertIn("local-h5", h5_rt["errors"])
                self.assertFalse(h5_rt["compose_updated"])
                self.assertNotIn("gitignore_updated", h5_rt)
                self.assertFalse(h5_rt["docker_env_updated"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_h5)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_h5)
                self.assertEqual(env_p.read_bytes(), env_bytes_h5)

                h5_cli = _awkit(["plugin", "sync", "--dest", str(rc_proj), "--json"])
                self.assertEqual(h5_cli.returncode, 1, msg=h5_cli.stdout + h5_cli.stderr)
                self.assertFalse(json.loads(h5_cli.stdout)["ok"])
                self.assertEqual(compose_p.read_bytes(), compose_bytes_h5)
                self.assertEqual((rc_proj / ".gitignore").read_bytes(), gi_bytes_h5)
                self.assertEqual(env_p.read_bytes(), env_bytes_h5)
            finally:
                shutil.rmtree(rc_pj.parent, ignore_errors=True)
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
            self.assertEqual(no_fb_errs, [])
            self.assertTrue(rt.expected_box_volumes({"a-no-fallback": (p_no_fb, no_fb_meta)}))

            p_with_fb = m5_root / "b-with-fallback"
            (p_with_fb / "assets" / "empty_fonts").mkdir(parents=True)
            with_fb_meta = {
                "id": "b-with-fallback",
                "contributions": {"docker": {"needs_host_fonts": True, "empty_fonts_dir": "assets/empty_fonts"}},
            }
            vols = rt.expected_box_volumes({"a-no-fallback": (p_no_fb, no_fb_meta), "b-with-fallback": (p_with_fb, with_fb_meta)})
            self.assertEqual(
                vols,
                ["${HOST_FONTS_DIR:-../.awkit/tmp/empty_fonts}:/usr/local/share/fonts/hostfonts:ro"],
            )

            # 3e) [L1] awkit plugin show 保留点前缀 activation.skill 路径（如 ./.hidden/SKILL.md -> .hidden/SKILL.md）
            dot_plug = rc_proj / ".awkit" / "plugins" / "dot-skill"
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
                dot_brief = json.loads(_awkit(["brief", "--dest", str(rc_proj), "--json"]).stdout)
                dot_entry = next(p for p in dot_brief["plugins"] if p["id"] == "dot-skill")
                self.assertEqual(dot_entry["show_cmd"], "awkit plugin show dot-skill")
                self.assertEqual(_awkit(["plugin", "show", "dot-skill", "--dest", str(rc_proj)]).returncode, 0)
            finally:
                shutil.rmtree(dot_plug, ignore_errors=True)

            # 4) 单文件覆写导出与插件卸载
            exp_res = _awkit(["plugin", "export", "report-cn", "checks/terms/general.json", "--dest", str(rc_proj)])
            self.assertEqual(exp_res.returncode, 0, msg=exp_res.stdout + exp_res.stderr)
            self.assertTrue((rc_proj / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json").is_file())

            # 卸载 report-cn 并验证 .docker/compose.yml BASE_IMAGE 恢复轻量底座且保留人工技能
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(rc_proj), "--force"])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertFalse(rc_stub.exists())
            self.assertTrue(custom_skill.is_file())
            after_rm_compose = (rc_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertNotIn("common-ai-report", after_rm_compose)
            self.assertNotIn("HOST_FONTS_DIR", after_rm_compose)
            self.assertIn(f"BASE_IMAGE: common-ai-base:{img_major}", after_rm_compose)

            # 破坏 drop-in 插件契约 -> check_governance fail-closed 阻断
            bad_pdir = rc_proj / ".awkit" / "plugins" / "broken-plug"
            bad_pdir.mkdir(parents=True)
            (bad_pdir / "plugin.json").write_text('{"schema_version": 99, "id": "wrong-id"}\n', encoding="utf-8")
            bad_gov = _awkit(["lint", "--dest", str(rc_proj), "--only", "governance", "--json"])
            self.assertEqual(bad_gov.returncode, 1)
            self.assertTrue(any("broken-plug" in iss for iss in json.loads(bad_gov.stdout)["issues"]))
            shutil.rmtree(bad_pdir)

    def test_sync_plugins_docker_bootstrap_hints(self) -> None:
        """awkit plugin sync 末尾按当前项目底座链动态输出定制的一行启动命令，并准确区分 5 类宿主机状态。"""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "boot_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "boot_proj", "--plugins", "report-cn"]).returncode,
                0,
            )
            from awkit import docker_images as di_mod

            # 1) 双底座全缺 -> awkit docker build base report-cn --dest . && up -d --build
            with mock.patch.object(di_mod, "is_in_container", return_value=False), mock.patch.object(
                di_mod.shutil, "which", return_value="docker"
            ), mock.patch.object(di_mod, "docker_image_exists", return_value=False):
                b_miss_all = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_miss_all["status"], "missing_base_images")
            self.assertEqual(b_miss_all["missing_images"], ["base", "report-cn"])
            self.assertEqual(
                b_miss_all["recommended_command"],
                "awkit docker build base report-cn --dest . && docker compose -f .docker/compose.yml up -d --build",
            )

            # 2) 仅缺 report-cn -> 自动跳过 base
            with mock.patch.object(di_mod, "is_in_container", return_value=False), mock.patch.object(
                di_mod.shutil, "which", return_value="docker"
            ), mock.patch.object(
                di_mod,
                "docker_image_exists",
                side_effect=lambda img: img == "common-ai-base:1",
            ):
                b_miss_rep = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_miss_rep["status"], "missing_base_images")
            self.assertEqual(b_miss_rep["missing_images"], ["report-cn"])
            self.assertEqual(
                b_miss_rep["recommended_command"],
                "awkit docker build report-cn --dest . && docker compose -f .docker/compose.yml up -d --build",
            )

            # 3) 最终底座已存在 -> 直接 up -d --build
            with mock.patch.object(di_mod, "is_in_container", return_value=False), mock.patch.object(
                di_mod.shutil, "which", return_value="docker"
            ), mock.patch.object(di_mod, "docker_image_exists", return_value=True):
                b_ready = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_ready["status"], "ready")
            self.assertEqual(b_ready["missing_images"], [])
            self.assertEqual(b_ready["recommended_command"], "docker compose -f .docker/compose.yml up -d --build")

            # 4) Docker 守护进程不可连接 -> 明确区分 docker_unavailable，不误报缺镜像
            with mock.patch.object(di_mod, "is_in_container", return_value=False), mock.patch.object(
                di_mod.shutil, "which", return_value="docker"
            ), mock.patch.object(di_mod, "docker_image_exists", return_value=None):
                b_unavail = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_unavail["status"], "docker_unavailable")

            # 5) 未安装 docker CLI
            with mock.patch.object(di_mod.shutil, "which", return_value=None):
                b_nocli = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_nocli["status"], "docker_cli_unavailable")

            # 6) DOCKER_TARGET=remote-ssh -> 跳过本机探测
            env_p = proj / ".docker" / ".env"
            env_p.write_text(env_p.read_text(encoding="utf-8") + "\nDOCKER_TARGET=remote-ssh\n", encoding="utf-8")
            b_remote = di_mod.inspect_docker_bootstrap(proj)
            self.assertEqual(b_remote["status"], "remote")

            # 7) --no-docker 项目 -> disabled
            host_proj = tmp_dir / "host_only_boot"
            self.assertEqual(
                _awkit(["init", "--dest", str(host_proj), "--name", "host_only_boot", "--no-docker"]).returncode,
                0,
            )
            b_host = di_mod.inspect_docker_bootstrap(host_proj)
            self.assertEqual(b_host["status"], "disabled")



    def test_zero_warning_baseline_on_template_and_fresh_project(self) -> None:
        tpl_res = _awkit(["lint", "--dest", "template", "--json"])
        self.assertEqual(tpl_res.returncode, 0, msg=tpl_res.stdout + tpl_res.stderr)
        tpl_data = json.loads(tpl_res.stdout)
        self.assertTrue(tpl_data["ok"])
        self.assertEqual(tpl_data["issues"], [])
        self.assertEqual(tpl_data["warnings"], [])

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "fresh_zero_warn"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "fresh_zero_warn", "--plugins", "none"]).returncode,
                0,
            )
            lint_res = _awkit(["lint", "--dest", str(proj), "--json"])
            self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
            lint_data = json.loads(lint_res.stdout)
            self.assertTrue(lint_data["ok"])
            self.assertEqual(lint_data["issues"], [])
            self.assertEqual(lint_data["warnings"], [])

    def test_brief_chinese_quotepath_and_precommit_python_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "cn_git_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj), "--name", "cn_git_proj", "--plugins", "none"]).returncode, 0)
            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            cn_file = proj / "中文技术方案.md"
            cn_file.write_text("# 方案\n", encoding="utf-8")

            b_res = _awkit(["brief", "--dest", str(proj), "--json"])
            self.assertEqual(b_res.returncode, 0, msg=b_res.stdout + b_res.stderr)
            b_data = json.loads(b_res.stdout)
            dirty_preview = b_data["git"]["dirty_preview"]
            self.assertTrue(any("中文技术方案.md" in u for u in dirty_preview), msg=dirty_preview)

            self.assertEqual(_awkit(["hook", "install", "git", "--dest", str(proj)]).returncode, 0)
            hook_txt = (proj / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
            self.assertIn(Path(sys.executable).resolve().as_posix(), hook_txt)

    def test_readme_handoff_anchor_issues_ledger_and_task_max_lines_governance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "pm_gov_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj), "--name", "pm_gov_proj", "--plugins", "none"]).returncode, 0)

            # 1) 删除 README.md 的「## 当前进展」章节触发治理提醒
            rm_p = proj / "README.md"
            orig_rm = rm_p.read_text(encoding="utf-8")
            rm_p.write_text(orig_rm.replace("## 当前进展", "## 进度流水"), encoding="utf-8")
            res1 = json.loads(_awkit(["lint", "--dest", str(proj), "--json"]).stdout)
            self.assertTrue(any("当前进展" in w for w in res1["warnings"]), msg=res1["warnings"])
            rm_p.write_text(orig_rm, encoding="utf-8")

            # 2) @HUMAN 人类介入标记自动汇总（忽略反引号语法说明与代码块）+ awkit run --verify 按模块/按改动分别验证
            (proj / "src" / "core").mkdir(parents=True, exist_ok=True)
            (proj / "src" / "sim").mkdir(parents=True, exist_ok=True)
            (proj / "src" / "core" / "app.py").write_text(
                "# @HUMAN: 确认此处阈值是否改为 0.05\n"
                "# @HUMAN[to be reviewed]: 已改用 RK4 积分，待验收删除\n"
                "VALUE = 1\n",
                encoding="utf-8",
            )
            (proj / "src" / "sim" / "run.py").write_text("X = 2\n", encoding="utf-8")
            rm_p.write_text(
                orig_rm
                + "\n- @HUMAN 决定下一阶段是否启用 GPU\n"
                + "- [x] @HUMAN 已完成勾选的旧任务不应再触发待办\n",
                encoding="utf-8",
            )

            cfg_p = proj / ".awkit" / "config.json"
            cfg_data = json.loads(cfg_p.read_text(encoding="utf-8"))
            py_exe = f'"{sys.executable}"'
            cfg_data["verify"] = {
                "unit": {
                    "cmd": f"{py_exe} -c \"print('UNIT_OK')\"",
                    "paths": ["src/core/"],
                    "desc": "核心模块单测",
                },
                "sim": {
                    "cmd": f"{py_exe} -c \"print('SIM_OK')\"",
                    "paths": ["src/sim/"],
                    "desc": "仿真冒烟",
                },
                "fail_case": f"{py_exe} -c \"import sys; sys.exit(3)\"",
            }
            cfg_p.write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            brief_hn = _awkit(["brief", "--dest", str(proj)])
            self.assertEqual(brief_hn.returncode, 0)
            self.assertIn("[人类待办 @HUMAN (2)]", brief_hn.stdout)
            self.assertIn("[待人类验收 @HUMAN[to be reviewed] (1)]", brief_hn.stdout)
            self.assertIn("src/core/app.py:L1", brief_hn.stdout)
            self.assertIn("src/core/app.py:L2", brief_hn.stdout)
            self.assertIn("决定下一阶段是否启用 GPU", brief_hn.stdout)
            self.assertNotIn("已完成勾选的旧任务", brief_hn.stdout)
            self.assertIn("[项目验证项 (3)] unit, sim, fail_case", brief_hn.stdout)
            # 模板 README 中的反引号 `@HUMAN` 速查说明不应误报
            brief_hn_json = json.loads(_awkit(["brief", "--dest", str(proj), "--json"]).stdout)
            self.assertEqual(len(brief_hn_json["human_notes"]), 3, msg=brief_hn_json["human_notes"])
            self.assertEqual(
                [x["status"] for x in brief_hn_json["human_notes"]],
                ["open", "open", "to_be_reviewed"],
                msg=brief_hn_json["human_notes"],
            )
            self.assertEqual(len(brief_hn_json["verify"]), 3)

            # verify --list / 单选 / 逗号多选 / 未知项 fail-closed / 失败退出码
            v_list = json.loads(_awkit(["run", "--verify", "--list", "--json", "--dest", str(proj)]).stdout)
            self.assertTrue(v_list["ok"])
            self.assertEqual([x["name"] for x in v_list["verify"]], ["unit", "sim", "fail_case"])

            v_one = json.loads(_awkit(["run", "--verify", "unit", "--json", "--dest", str(proj)]).stdout)
            self.assertTrue(v_one["ok"], msg=v_one)
            self.assertEqual(v_one["selected"], ["unit"])
            self.assertIn("UNIT_OK", v_one["results"][0]["stdout"])

            v_two = json.loads(_awkit(["run", "--verify", "unit,sim", "--json", "--dest", str(proj)]).stdout)
            self.assertTrue(v_two["ok"], msg=v_two)
            self.assertEqual(v_two["selected"], ["unit", "sim"])

            v_unk = _awkit(["run", "--verify", "nonexistent", "--dest", str(proj)])
            self.assertEqual(v_unk.returncode, 1)
            v_fail = _awkit(["run", "--verify", "fail_case", "--dest", str(proj)])
            self.assertEqual(v_fail.returncode, 1)

            # verify --changed：仅运行命中 Git 改动路径的验证项，未命中时 0 跳过不盲跑全量
            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "t@example.com"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=proj).returncode, 0)

            # 仅改 README.md -> 0 项命中，安全跳过返回 0
            rm_p.write_text(orig_rm, encoding="utf-8")
            v_skip = _awkit(["run", "--verify", "--changed", "--json", "--dest", str(proj)])
            self.assertEqual(v_skip.returncode, 0, msg=v_skip.stdout + v_skip.stderr)
            self.assertEqual(json.loads(v_skip.stdout)["selected"], [])

            # 仅改 src/core/app.py -> 仅命中并运行 unit，不运行 sim 和 fail_case
            (proj / "src" / "core" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            v_chg = _awkit(["run", "--verify", "--changed", "--json", "--dest", str(proj)])
            self.assertEqual(v_chg.returncode, 0, msg=v_chg.stdout + v_chg.stderr)
            v_chg_data = json.loads(v_chg.stdout)
            self.assertEqual(v_chg_data["selected"], ["unit"])
            self.assertTrue(v_chg_data["ok"])

            # 3) docs/dev/tasks/*.md 超过 150 行触发精简下沉提醒
            long_task = proj / "docs" / "dev" / "tasks" / "big_stage.md"
            long_task.parent.mkdir(parents=True, exist_ok=True)
            long_task.write_text("# 大阶段\n\n- [ ] 待办\n" + ("\n".join(f"说明 {i}" for i in range(160))) + "\n", encoding="utf-8")
            res2 = json.loads(_awkit(["lint", "--dest", str(proj), "--json"]).stdout)
            self.assertTrue(any("行数过多" in w for w in res2["warnings"]), msg=res2["warnings"])


if __name__ == "__main__":
    unittest.main()
