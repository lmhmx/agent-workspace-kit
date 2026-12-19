#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.2.0 混合模式插件契约、内置 6 插件、Drop-in 插件、单文件覆写与钩子总线回归测试。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    PLUGINS_DIR,
    REPO_ROOT,
    _awkit,
    _ensure_scripts_on_path,
    _run,
    _tpl_version_and_series,
)


class PluginsTests(unittest.TestCase):
    def test_builtin_plugins_contract_and_registry(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_runtime as rt
        from awkit import plugins as kit_plugins

        self.assertFalse((REPO_ROOT / "packs").exists())
        self.assertFalse((PLUGINS_DIR / "report-cn" / "compose.plugin.yml").exists())

        builtin = kit_plugins.discover_builtin_plugins()
        self.assertEqual(
            sorted(builtin.keys()),
            ["agent-hooks", "changelog", "remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"],
        )
        self.assertEqual(rt.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in builtin.items()]), [])

        ah_hooks = (builtin["agent-hooks"][1].get("contributions") or {}).get("hooks") or {}
        self.assertEqual(
            ah_hooks,
            {
                "session-start": "scripts/hook_guard.py",
                "pre-edit": "scripts/hook_guard.py",
                "pre-bash": "scripts/hook_guard.py",
                "stop": "scripts/hook_guard.py",
            },
        )
        for seed_name in ("claude-settings.json", "cursor-hooks.json"):
            seed_txt = (PLUGINS_DIR / "agent-hooks" / "seed" / seed_name).read_text(encoding="utf-8")
            self.assertIn("awkit hook", seed_txt)
            self.assertNotIn("ai_src/hook_bus.py", seed_txt)

        for pid, (pdir, _pdata) in builtin.items():
            val_res = _awkit(["plugin", "validate", str(pdir), "--json"])
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            vdata = json.loads(val_res.stdout)
            self.assertTrue(vdata["ok"])
            self.assertEqual(vdata["id"], pid)
            self.assertEqual(vdata["errors"], [])

    def test_plugin_contract_negative_validation_and_conflicts(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_runtime as rt

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # 1) 缺 plugin.json
            empty_dir = tdir / "empty-plug"
            empty_dir.mkdir()
            bad1 = _awkit(["plugin", "validate", str(empty_dir), "--json"])
            self.assertEqual(bad1.returncode, 1)

            # 2) 非法 schema_version 与路径穿越
            trav_dir = tdir / "trav-plug"
            trav_dir.mkdir()
            (trav_dir / "SKILL.md").write_text("---\nname: trav-plug\ndescription: x\n---\n", encoding="utf-8")
            (trav_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "trav-plug",
                        "name": "Trav",
                        "version": "1.0.0",
                        "requires_kit": ">=0.2.0",
                        "description": "bad path",
                        "activation": {"when": "test", "skill": "../escape.md"},
                    }
                ),
                encoding="utf-8",
            )
            bad2 = _awkit(["plugin", "validate", str(trav_dir), "--json"])
            self.assertEqual(bad2.returncode, 1)

            # 3) 多插件 base_image 冲突检测
            p1_dir = tdir / "p1"
            p2_dir = tdir / "p2"
            p1_dir.mkdir()
            p2_dir.mkdir()
            p1_data = {"id": "p1", "contributions": {"docker": {"base_image": "img-a:1"}}}
            p2_data = {"id": "p2", "contributions": {"docker": {"base_image": "img-b:1"}}}
            conflicts = rt.check_plugin_conflicts([("p1", p1_dir, p1_data), ("p2", p2_dir, p2_data)])
            self.assertTrue(any("base_image" in c for c in conflicts), msg=conflicts)

    def test_hybrid_plugins_enable_show_export_sync_and_remove(self) -> None:
        _, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "hybrid_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "hybrid_proj", "--plugins", "changelog,report-cn,sci-compute"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # 混合模式：内置插件只写 .awkit/config.json，不拷贝到 .awkit/plugins/
            cfg = json.loads((dest / ".awkit" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["enabled_plugins"], ["changelog", "report-cn", "sci-compute"])
            self.assertFalse((dest / ".awkit" / "plugins" / "changelog").exists())
            self.assertFalse((dest / ".awkit" / "plugins" / "report-cn").exists())

            # 默认不生成 .agents/skills/
            self.assertFalse((dest / ".agents" / "skills" / "report-cn" / "SKILL.md").exists())

            # .docker/compose.yml 与 .docker/requirements.txt 已自动合并插件依赖
            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-report:{series}", compose_txt)
            self.assertIn(":/usr/local/share/fonts/hostfonts:ro", compose_txt)
            req_txt = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertIn("# KIT:PLUGINS BEGIN", req_txt)
            self.assertIn("numpy", req_txt)

            # awkit plugin show / export
            show_res = _awkit(["plugin", "show", "report-cn", "--dest", str(dest)])
            self.assertEqual(show_res.returncode, 0, msg=show_res.stdout + show_res.stderr)
            self.assertIn("report-cn", show_res.stdout)

            exp_res = _awkit(["plugin", "export", "report-cn", "checks/terms/general.json", "--dest", str(dest)])
            self.assertEqual(exp_res.returncode, 0, msg=exp_res.stdout + exp_res.stderr)
            override_fp = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json"
            self.assertTrue(override_fp.is_file())
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)

            # awkit plugin sync --skills 按需导出技能存根
            sync_skills_res = _awkit(["plugin", "sync", "--dest", str(dest), "--skills"])
            self.assertEqual(sync_skills_res.returncode, 0, msg=sync_skills_res.stdout + sync_skills_res.stderr)
            self.assertTrue((dest / ".agents" / "skills" / "report-cn" / "SKILL.md").is_file())

            # awkit plugin remove report-cn & sci-compute 自动禁用并回退 compose 与 requirements.txt
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(dest)])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertFalse((dest / ".agents" / "skills" / "report-cn").exists())
            after_compose = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-base:{series}", after_compose)
            self.assertEqual(_awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)]).returncode, 0)
            after_req = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertNotIn("numpy", after_req)

    def test_agent_hooks_and_hook_bus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "hooks_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "hooks_proj", "--plugins", "agent-hooks"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # session-start 注入 awkit brief
            ss_res = _awkit(["hook", "--root", str(dest), "session-start", "--format", "claude"])
            self.assertEqual(ss_res.returncode, 0, msg=ss_res.stdout + ss_res.stderr)
            ss_data = json.loads(ss_res.stdout)
            self.assertIn("awkit brief", ss_data["hookSpecificOutput"]["additionalContext"])

            # pre-edit: 阻断 .awkit/manifest.json 与 .docker/.env
            for blocked in (".awkit/manifest.json", ".docker/.env"):
                pe = _awkit(["hook", "--root", str(dest), "pre-edit", "--path", blocked])
                self.assertEqual(pe.returncode, 2, msg=f"应阻断编辑 {blocked}: {pe.stdout}{pe.stderr}")

            # pre-edit: 阻断 AGENTS.md KIT:PART-B 与 [U] 规则，但放行 Part A 正常编辑
            agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8")
            agents_with_u = agents_txt.replace(
                "## A1. 项目约定与用户规则\n",
                "## A1. 项目约定与用户规则\n- [U] 禁止删改的用户红线\n",
                1,
            )
            (dest / "AGENTS.md").write_text(agents_with_u, encoding="utf-8")

            pb_payload = json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "小步修改", "new_string": "大步乱改"}})
            pe_pb = _run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--format", "claude"],
                cwd=REPO_ROOT,
                input_text=pb_payload,
            )
            self.assertEqual(pe_pb.returncode, 2, msg=pe_pb.stdout + pe_pb.stderr)

            u_payload = json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "- [U] 禁止删改的用户红线", "new_string": ""}})
            pe_u = _run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--format", "claude"],
                cwd=REPO_ROOT,
                input_text=u_payload,
            )
            self.assertEqual(pe_u.returncode, 2, msg=pe_u.stdout + pe_u.stderr)

            pa_payload = json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "（YYYY-MM-DD） -->", "new_string": "（YYYY-MM-DD） -->\n- 新坑记录（2026-12-19）"}})
            pe_pa = _run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--format", "claude"],
                cwd=REPO_ROOT,
                input_text=pa_payload,
            )
            self.assertEqual(pe_pa.returncode, 0, msg=pe_pa.stdout + pe_pa.stderr)

            # pre-bash: 阻断危险命令与宿主机业务 Python
            for bad_cmd in ("git push --force", "git reset --hard", "rm -rf /tmp/x", "python src/train.py"):
                pb = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_cmd])
                self.assertEqual(pb.returncode, 2, msg=f"应阻断命令 {bad_cmd!r}")

            ok_cmd = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", "docker compose -f .docker/compose.yml exec box python src/train.py"])
            self.assertEqual(ok_cmd.returncode, 0)

            # 卸载 agent-hooks 后 hook 总线静默放行 (exit 0)
            self.assertEqual(_awkit(["plugin", "remove", "agent-hooks", "--dest", str(dest)]).returncode, 0)
            self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", "git push --force"]).returncode, 0)

    def test_third_party_dropin_and_plugin_new(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "new_plug_proj", "--plugins", "none"]).returncode, 0)
            new_res = _awkit(
                [
                    "plugin",
                    "new",
                    "secret-guard",
                    "--dest",
                    str(dest),
                    "--with-check",
                    "--with-hook",
                    "--with-docker",
                    "--install",
                ]
            )
            self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
            self.assertTrue((dest / ".awkit" / "plugins" / "secret-guard" / "plugin.json").is_file())
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "secret_guard"]).returncode, 0)

    def test_remote_docker_and_vscode_devcontainer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "remote_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "remote_proj", "--plugins", "remote-docker,vscode-devcontainer"]).returncode,
                0,
            )
            env_p = dest / ".docker" / ".env"
            env_p.write_text(
                env_p.read_text(encoding="utf-8") + "\nDOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\nREMOTE_PROJECT_DIR=/data/proj\n",
                encoding="utf-8",
            )
            rd_res = _awkit(["run", "--dest", str(dest), "remote-docker", "remote_docker", "--", "status", "--dry-run"])
            self.assertEqual(rd_res.returncode, 0, msg=rd_res.stdout + rd_res.stderr)
            self.assertIn("gpu-box", rd_res.stdout)

            guard_res = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", "docker context use prod"])
            self.assertEqual(guard_res.returncode, 2)

            dc_res = _awkit(["run", "--dest", str(dest), "vscode-devcontainer", "setup_devcontainer", "--", "--dry-run"])
            self.assertEqual(dc_res.returncode, 0, msg=dc_res.stdout + dc_res.stderr)

    def test_plugin_deps_manifest_meta_override_list_and_hook_self_guard(self) -> None:
        cursor_seed = json.loads((PLUGINS_DIR / "agent-hooks" / "seed" / "cursor-hooks.json").read_text(encoding="utf-8"))
        self.assertTrue(cursor_seed["hooks"]["preToolUse"][0].get("failClosed"))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d041_plug_proj"
            init_res = _awkit(
                ["init", "--dest", str(dest), "--name", "d041_plug_proj", "--no-docker", "--plugins", "sci-compute,agent-hooks"]
            )
            self.assertEqual(init_res.returncode, 0, msg=init_res.stdout + init_res.stderr)
            self.assertIn("awkit plugin deps", init_res.stdout)

            # 1) manifest.json 同步记录 plugins.<id> 元数据
            m1 = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(m1["plugins"].keys()), ["agent-hooks", "sci-compute"])
            self.assertEqual(m1["plugins"]["sci-compute"]["source"], "builtin")
            self.assertTrue(m1["plugins"]["sci-compute"]["digest"])

            # 2) awkit plugin deps --json / -o requirements.txt（含单文件覆写）
            deps_json = json.loads(_awkit(["plugin", "deps", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(deps_json["ok"])
            self.assertIn("numpy", " ".join(deps_json["packages"]))

            out_req = dest / "requirements.txt"
            deps_out = _awkit(["plugin", "deps", "--dest", str(dest), "-o", str(out_req)])
            self.assertEqual(deps_out.returncode, 0, msg=deps_out.stdout + deps_out.stderr)
            self.assertIn("numpy", out_req.read_text(encoding="utf-8"))

            # 3) awkit plugin show --list 标记 [override]
            self.assertEqual(_awkit(["plugin", "export", "sci-compute", "requirements.txt", "--dest", str(dest)]).returncode, 0)
            show_list = _awkit(["plugin", "show", "sci-compute", "--list", "--dest", str(dest)])
            self.assertEqual(show_list.returncode, 0)
            self.assertIn("[override]", show_list.stdout)

            # 4) 安装第三方本地插件与移除后 manifest.plugins 同步更新
            new_local = _awkit(["plugin", "new", "local-demo", "--dest", str(dest), "--with-check", "--install"])
            self.assertEqual(new_local.returncode, 0, msg=new_local.stdout + new_local.stderr)
            m2 = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m2["plugins"]["local-demo"]["source"], "local")
            self.assertEqual(_awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)]).returncode, 0)
            m3 = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertNotIn("sci-compute", m3["plugins"])

            # 5) hook_guard 自保护（阻断篡改 .git/hooks、.claude/settings.json、.cursor/hooks.json 与内置插件假 plugin.json）与文案核验
            for protected_rel in (
                ".git/hooks/pre-commit",
                ".claude/settings.json",
                ".cursor/hooks.json",
                ".awkit/plugins/report-cn/plugin.json",
            ):
                pe = _awkit(["hook", "--root", str(dest), "pre-edit", "--path", protected_rel])
                self.assertEqual(pe.returncode, 2, msg=f"pre-edit 应阻断 {protected_rel}")

            for bad_shell in (
                "echo '' > .cursor/hooks.json",
                "rm -f .claude/settings.local.json",
                "cp /tmp/x .git/hooks/pre-commit",
            ):
                pb = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_shell])
                self.assertEqual(pb.returncode, 2, msg=f"pre-bash 应阻断 {bad_shell}")

            # Shell 重定向覆写 AGENTS.md 时提示局部更新 Part A ✏️（而非写反的 Part B），整文件无标记覆写阻断 KIT:PART-B
            pb_agents = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", "echo x > AGENTS.md"])
            self.assertEqual(pb_agents.returncode, 2)
            self.assertIn("Part A", pb_agents.stderr)

            bad_agents_payload = json.dumps({"tool_input": {"file_path": "AGENTS.md", "content": "# overwrite without markers\n"}})
            pe_whole = _run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--format", "claude"],
                cwd=REPO_ROOT,
                input_text=bad_agents_payload,
            )
            self.assertEqual(pe_whole.returncode, 2)
            self.assertIn("KIT:PART-B", pe_whole.stderr)

    def test_broken_plugin_resilience_override_preserve_lazy_import_and_venv_deps(self) -> None:
        _ensure_scripts_on_path()
        import os
        from unittest import mock
        from awkit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "audit2_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "audit2_proj", "--plugins", "agent-hooks,sci-compute"]).returncode,
                0,
            )

            # 1) 卸载内置插件默认保留用户单文件覆写（不报缺少 plugin.json），--force 才彻底删除
            self.assertEqual(_awkit(["plugin", "export", "sci-compute", "requirements.txt", "--dest", str(dest)]).returncode, 0)
            ov_req = dest / ".awkit" / "plugins" / "sci-compute" / "requirements.txt"
            ov_req.write_text("numpy>=2.0\n", encoding="utf-8")
            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(dest)]).returncode, 0)
            m_ov = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertIn("override_digest", m_ov["plugins"]["sci-compute"])

            rm1 = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)])
            self.assertEqual(rm1.returncode, 0, msg=rm1.stdout + rm1.stderr)
            self.assertTrue(ov_req.is_file(), "默认卸载内置插件应保留用户单文件覆写")
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)
            rm_force = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest), "--force"])
            self.assertEqual(rm_force.returncode, 0, msg=rm_force.stdout + rm_force.stderr)
            self.assertFalse(ov_req.exists())

            # 2) 损坏插件 / 目录名与 id 不一致 / 抢注未启用内置插件 ID 时，doctor 与 plugin list 不得抛未捕获异常崩溃
            mismatch_dir = dest / ".awkit" / "plugins" / "wrong-folder"
            mismatch_dir.mkdir(parents=True, exist_ok=True)
            (mismatch_dir / "SKILL.md").write_text("---\nname: real-id\ndescription: x\n---\n", encoding="utf-8")
            (mismatch_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "real-id",
                        "name": "Mismatch",
                        "version": "0.1.0",
                        "requires_kit": ">=0.2.0",
                        "description": "dir mismatch",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            doc_bad = _awkit(["doctor", "--dest", str(dest), "--json"])
            self.assertEqual(doc_bad.returncode, 1)
            doc_bad_json = json.loads(doc_bad.stdout)
            self.assertFalse(doc_bad_json["ok"])
            plist_bad = _awkit(["plugin", "list", "--dest", str(dest), "--json"])
            self.assertEqual(plist_bad.returncode, 1)
            self.assertIn("wrong-folder", json.loads(plist_bad.stdout)["errors"])
            import shutil
            shutil.rmtree(mismatch_dir)

            hijack_dir = dest / ".awkit" / "plugins" / "report-cn"
            hijack_dir.mkdir(parents=True, exist_ok=True)
            (hijack_dir / "SKILL.md").write_text("---\nname: report-cn\ndescription: hijack\n---\n", encoding="utf-8")
            (hijack_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "report-cn",
                        "name": "Hijack",
                        "version": "0.1.0",
                        "requires_kit": ">=0.2.0",
                        "description": "hijack builtin",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            _, hijack_errs = kit_plugins.discover_active_plugins(dest)
            self.assertIn("report-cn", hijack_errs)
            shutil.rmtree(hijack_dir)

            # 3) 双插件同名辅助模块隔离 + run(ctx) 内延迟导入不崩溃
            for idx, pid in ((1, "plug-alpha"), (2, "plug-beta")):
                pdir = dest / ".awkit" / "plugins" / pid
                (pdir / "checks").mkdir(parents=True, exist_ok=True)
                (pdir / "scripts").mkdir(parents=True, exist_ok=True)
                (pdir / "SKILL.md").write_text(f"---\nname: {pid}\ndescription: t\n---\n", encoding="utf-8")
                (pdir / "scripts" / "shared_helper.py").write_text(f'TAG = "VAL_{idx}"\n', encoding="utf-8")
                (pdir / "checks" / f"check_{idx}.py").write_text(
                    f'from awkit.lint_checks import LintContext\n'
                    f'NAME = "chk_{idx}"\n'
                    f'DESCRIPTION = "lazy sibling import"\n'
                    f'def run(ctx: LintContext):\n'
                    f'    import shared_helper\n'
                    f'    return [], [shared_helper.TAG]\n',
                    encoding="utf-8",
                )
                (pdir / "plugin.json").write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "id": pid,
                            "name": pid,
                            "version": "0.1.0",
                            "requires_kit": ">=0.2.0",
                            "description": "isolation test",
                            "activation": {"when": "test", "skill": "SKILL.md"},
                            "contributions": {"checks": {"dir": "checks", "enable": [f"chk_{idx}"]}},
                        }
                    ),
                    encoding="utf-8",
                )
            lint_iso = _awkit(["lint", "--dest", str(dest), "--only", "chk_1,chk_2", "--json"])
            self.assertEqual(lint_iso.returncode, 0, msg=lint_iso.stdout + lint_iso.stderr)
            iso_warns = json.loads(lint_iso.stdout)["warnings"]
            self.assertEqual(sorted(iso_warns), ["VAL_1", "VAL_2"])

            # 4) resolve_target_python 优先识别 $VIRTUAL_ENV 与 <dest>/.venv
            fake_venv = dest / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            fake_venv.mkdir(parents=True, exist_ok=True)
            fake_py = fake_venv / ("python.exe" if os.name == "nt" else "python")
            fake_py.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"VIRTUAL_ENV": ""}, clear=False):
                self.assertEqual(Path(kit_plugins.resolve_target_python(dest)), fake_py.resolve())

            # 5) hook_guard 保护桥接文件、.vscode/tasks.json 及 git checkout/restore 受保护文件
            for prot_p in ("CLAUDE.md", ".vscode/tasks.json"):
                self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-edit", "--path", prot_p]).returncode, 2)
            for bad_git in ("git checkout -- AGENTS.md", "git restore .awkit/manifest.json"):
                self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_git]).returncode, 2)

    def test_hook_guard_subagent_role_write_scope_and_readme_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "proj"
            r_new = _awkit(["init", "--dest", str(dest), "--name", "test-proj", "--no-docker", "--plugins", "agent-hooks"])
            self.assertEqual(r_new.returncode, 0, msg=r_new.stdout + r_new.stderr)

            # 统一钩子接线：隔离环境自动绑定解释器 vs --portable 通用裸命令
            conda_env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "CONDA_PREFIX": str(dest / "fake_conda")}
            r_cur = subprocess.run(
                [sys.executable, "-m", "awkit", "hook", "install", "cursor", "--dest", str(dest)],
                cwd=str(REPO_ROOT),
                env=conda_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(r_cur.returncode, 0)
            cur_txt = (dest / ".cursor" / "hooks.json").read_text(encoding="utf-8")
            self.assertIn("-m awkit hook session-start", cur_txt)
            r_port = subprocess.run(
                [sys.executable, "-m", "awkit", "hook", "install", "cursor", "--portable", "--force", "--dest", str(dest)],
                cwd=str(REPO_ROOT),
                env=conda_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(r_port.returncode, 0)
            port_txt = (dest / ".cursor" / "hooks.json").read_text(encoding="utf-8")
            self.assertIn('"awkit hook session-start', port_txt)
            self.assertNotIn("-m awkit hook", port_txt)
            self.assertEqual(_awkit(["hook", "uninstall", "cursor", "--dest", str(dest)]).returncode, 0)
            self.assertFalse((dest / ".cursor" / "hooks.json").exists())

            self.assertEqual(_awkit(["hook", "install", "claude", "--dest", str(dest)]).returncode, 0)
            self.assertTrue((dest / ".claude" / "settings.json").is_file())
            self.assertEqual(_awkit(["hook", "uninstall", "claude", "--dest", str(dest)]).returncode, 0)
            self.assertFalse((dest / ".claude" / "settings.json").exists())

            # pre-bash 必须阻断 AI 自卸护栏或强制覆写升级
            for bad_awkit_cmd in (
                "awkit hook uninstall git",
                "python -m awkit upgrade --force",
                "awkit plugin remove agent-hooks",
            ):
                r_blk = _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_awkit_cmd])
                self.assertEqual(r_blk.returncode, 2, msg=f"pre-bash 应阻断高危命令: {bad_awkit_cmd}")

            # 项目内未启用内置插件时，awkit run 必须拦截越界执行；手改 config.json 未 sync 时 lint 必须告警
            r_unenabled = _awkit(["run", "changelog", "log_tool", "--dest", str(dest), "--", "stats"])
            self.assertNotEqual(r_unenabled.returncode, 0)
            self.assertIn("awkit plugin add changelog", r_unenabled.stderr)

            cfg_fp = dest / ".awkit" / "config.json"
            cfg_obj = json.loads(cfg_fp.read_text(encoding="utf-8"))
            cfg_obj["enabled_plugins"] = ["agent-hooks", "changelog"]
            cfg_fp.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            lint_unsync = json.loads(_awkit(["lint", "--only", "governance", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(any("awkit plugin sync" in w for w in lint_unsync["warnings"]), msg=lint_unsync["warnings"])
            cfg_obj["enabled_plugins"] = ["agent-hooks"]
            cfg_fp.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            sub_env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "AWKIT_AGENT_ROLE": "subagent"}
            for gov_rel in ("README.md", "AGENTS.md", "docs/dev/decisions.md", "docs/dev/issues.md", ".awkit/config.json"):
                r_sub = subprocess.run(
                    [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--path", gov_rel],
                    cwd=str(REPO_ROOT),
                    env=sub_env,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(r_sub.returncode, 2, msg=f"subagent 应禁止编辑 {gov_rel}")
            for ok_rel in ("src/sim.py", ".awkit/tmp/draft.json"):
                r_ok = subprocess.run(
                    [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--path", ok_rel],
                    cwd=str(REPO_ROOT),
                    env=sub_env,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(r_ok.returncode, 0, msg=f"subagent 应允许编辑 {ok_rel}")

            scope_env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "AWKIT_WRITE_SCOPE": "src/sim"}
            r_in = subprocess.run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--path", "src/sim/core.py"],
                cwd=str(REPO_ROOT),
                env=scope_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(r_in.returncode, 0)
            r_out = subprocess.run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--path", "docs/report.md"],
                cwd=str(REPO_ROOT),
                env=scope_env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(r_out.returncode, 2)

            bad_rm_payload = json.dumps({"tool_input": {"file_path": "README.md", "old_string": "## 当前进展", "new_string": "## 随便改名"}})
            pe_rm = _run(
                [sys.executable, "-m", "awkit", "hook", "--root", str(dest), "pre-edit", "--format", "claude"],
                cwd=REPO_ROOT,
                input_text=bad_rm_payload,
            )
            self.assertEqual(pe_rm.returncode, 2)

    def test_hook_guard_reference_readonly_and_releases_append_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "proj"
            r_new = _awkit(["init", "--dest", str(dest), "--name", "freeze_proj", "--no-docker", "--plugins", "agent-hooks"])
            self.assertEqual(r_new.returncode, 0, msg=r_new.stdout + r_new.stderr)

            (dest / "reference").mkdir(parents=True, exist_ok=True)
            (dest / "reference" / "spec.pdf").write_text("orig-spec", encoding="utf-8")
            (dest / "releases" / "v1").mkdir(parents=True, exist_ok=True)
            (dest / "releases" / "v1" / "report.docx").write_text("frozen-v1", encoding="utf-8")
            (dest / "docs" / "draft.docx").write_text("draft", encoding="utf-8")

            # reference/ 一律只读：既有与新建均阻断，但允许从中复制出来
            for ref_p in ("reference/spec.pdf", "reference/new_note.md"):
                self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-edit", "--path", ref_p]).returncode, 2)
            self.assertEqual(
                _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", "cp reference/spec.pdf docs/spec_copy.pdf"]).returncode,
                0,
            )
            for bad_ref_cmd in (
                "cp docs/draft.docx reference/new.docx",
                "mv reference/spec.pdf docs/spec.pdf",
                "rm reference/spec.pdf",
                "Remove-Item reference/spec.pdf",
                "echo x > reference/a.txt",
            ):
                self.assertEqual(
                    _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_ref_cmd]).returncode,
                    2,
                    msg=f"reference/ 应阻断: {bad_ref_cmd}",
                )

            # releases/ 只增不改：新建归档放行，既有冻结文件修改/覆写/移动/删除全部阻断
            self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-edit", "--path", "releases/v1/report.docx"]).returncode, 2)
            self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-edit", "--path", "releases/v1/appendix.md"]).returncode, 0)
            self.assertEqual(_awkit(["hook", "--root", str(dest), "pre-edit", "--path", "releases/v2/report.docx"]).returncode, 0)

            for ok_rel_cmd in (
                "cp docs/draft.docx releases/v1/",
                "cp docs/draft.docx releases/v1/new_report.docx",
                "echo ok > releases/v2_note.txt",
            ):
                self.assertEqual(
                    _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", ok_rel_cmd]).returncode,
                    0,
                    msg=f"releases/ 新归档应放行: {ok_rel_cmd}",
                )

            for bad_rel_cmd in (
                "cp docs/draft.docx releases/v1/report.docx",
                "mv releases/v1/report.docx docs/report.docx",
                "rm releases/v1/report.docx",
                "Remove-Item releases/v1/report.docx",
                "echo overwrite > releases/v1/report.docx",
                "sed -i 's/a/b/' releases/v1/report.docx",
                "git restore releases/v1/report.docx",
            ):
                self.assertEqual(
                    _awkit(["hook", "--root", str(dest), "pre-bash", "--cmd", bad_rel_cmd]).returncode,
                    2,
                    msg=f"releases/ 既有冻结文件应阻断: {bad_rel_cmd}",
                )

    def test_sci_compute_provenance_stamp_and_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "sci_proj"
            r_new = _awkit(["init", "--dest", str(dest), "--name", "sci_proj", "--no-docker", "--plugins", "sci-compute"])
            self.assertEqual(r_new.returncode, 0, msg=r_new.stdout + r_new.stderr)

            (dest / "src" / "sim.py").write_text("print('ok')\n", encoding="utf-8")
            (dest / "data").mkdir(parents=True, exist_ok=True)
            (dest / "data" / "case.csv").write_text("x,y\n1,2\n", encoding="utf-8")
            (dest / "results").mkdir(parents=True, exist_ok=True)
            res_fp = dest / "results" / "exp1.json"
            res_fp.write_text(json.dumps({"loss": 0.12}, ensure_ascii=False), encoding="utf-8")

            r_insp0 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp0.returncode, 0, msg=r_insp0.stdout + r_insp0.stderr)
            recs0 = json.loads(r_insp0.stdout)
            self.assertEqual(len(recs0), 1)
            self.assertEqual(recs0[0]["status"], "untracked")

            r_stamp = _awkit(
                [
                    "run",
                    "sci-compute",
                    "provenance",
                    "--dest",
                    str(dest),
                    "--",
                    "stamp",
                    "results/exp1.json",
                    "--script",
                    "src/sim.py",
                    "--param",
                    "dt=0.01",
                    "--param",
                    "steps=100",
                    "--inputs",
                    "data/case.csv",
                    "--note",
                    "baseline",
                ]
            )
            self.assertEqual(r_stamp.returncode, 0, msg=r_stamp.stdout + r_stamp.stderr)
            stamped = json.loads(res_fp.read_text(encoding="utf-8"))
            self.assertEqual(stamped["loss"], 0.12)
            self.assertEqual(stamped["_meta"]["script"], "src/sim.py")
            self.assertEqual(stamped["_meta"]["params"], {"dt": 0.01, "steps": 100})
            self.assertEqual(stamped["_meta"]["note"], "baseline")
            self.assertIn("data/case.csv", stamped["_meta"]["inputs"])

            r_insp1 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp1.returncode, 0)
            recs1 = json.loads(r_insp1.stdout)
            self.assertEqual(recs1[0]["status"], "ok")

            # 修改输入文件后应检出 input_changed 过期状态
            (dest / "data" / "case.csv").write_text("x,y\n1,999\n", encoding="utf-8")
            r_insp2 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp2.returncode, 0)
            recs2 = json.loads(r_insp2.stdout)
            self.assertEqual(recs2[0]["status"], "stale")
            self.assertIn("input_changed:data/case.csv", recs2[0]["flags"])

            # 非 JSON 对象（list）应拒绝打标
            arr_fp = dest / "results" / "arr.json"
            arr_fp.write_text("[1, 2, 3]\n", encoding="utf-8")
            r_bad = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "stamp", "results/arr.json"])
            self.assertNotEqual(r_bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
