#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.2.0 混合模式插件契约、内置 6 插件、Drop-in 插件、单文件覆写与钩子总线回归测试。"""
from __future__ import annotations

import json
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


if __name__ == "__main__":
    unittest.main()
