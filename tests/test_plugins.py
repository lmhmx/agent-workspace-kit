#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VS Code 风格自包含插件契约、内置 5 插件、第三方 Drop-in 插件与钩子总线回归测试。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    CREATE_SCRIPT,
    PLUGINS_DIR,
    REPO_ROOT,
    TEMPLATE_DIR,
    _awkit,
    _ensure_scripts_on_path,
    _load_module,
    _run,
    _snapshot_tree,
    _tpl_version_and_series,
)


class PluginsTests(unittest.TestCase):
    def test_builtin_plugins_contract_and_no_parallel(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import common as kit_common
        from scripts.kit import plugins as kit_plugins

        # 单一真源验证：scripts/kit/plugins.py 与 common.py 必须直接加载并复用 template/ai_src/lint_checks/_plugin_runtime.py
        expected_rt_file = (TEMPLATE_DIR / "ai_src" / "lint_checks" / "_plugin_runtime.py").resolve()
        rt_mod = kit_common.get_plugin_runtime()
        self.assertEqual(Path(rt_mod.__file__).resolve(), expected_rt_file)
        self.assertIs(kit_plugins._plugin_runtime, rt_mod)
        self.assertIs(kit_plugins.sha256_dir, rt_mod.sha256_dir)
        self.assertIs(kit_plugins.check_plugin_conflicts, rt_mod.check_plugin_conflicts)
        self.assertIs(kit_plugins.sync_plugins, rt_mod.sync_plugins)
        self.assertIs(kit_plugins.check_plugins_sync_status, rt_mod.check_plugins_sync_status)

        self.assertFalse((REPO_ROOT / "packs").exists())
        self.assertFalse((PLUGINS_DIR / "parallel").exists())

        builtin = kit_plugins.discover_builtin_plugins()
        self.assertEqual(
            sorted(builtin.keys()),
            ["agent-hooks", "changelog", "remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"],
        )
        self.assertEqual(kit_plugins.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in builtin.items()]), [])

        # agent-hooks 作为一等插件通过 contributions.hooks 注册 4 类钩子，且种子配置调用底座 ai_src/hook_bus.py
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
            self.assertIn("ai_src/hook_bus.py", seed_txt)
            self.assertNotIn("ai_plugins/agent-hooks/scripts/hook_guard.py", seed_txt)

        for pid, (pdir, _pdata) in builtin.items():
            val_res = _awkit(["plugin", "validate", str(pdir), "--json"])
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            vdata = json.loads(val_res.stdout)
            self.assertTrue(vdata["ok"])
            self.assertEqual(vdata["id"], pid)
            self.assertEqual(vdata["errors"], [])

        # plugins/ 下不得残留 task_ctl / packs/ 等已退役引用
        for fp in PLUGINS_DIR.rglob("*"):
            if not fp.is_file() or "__pycache__" in fp.parts or fp.suffix in (".pyc", ".pyo"):
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for stale in ("task_ctl.py", "docker_ctl.py", "stack.json", "compose.report-cn.yml"):
                self.assertNotIn(stale, txt, f"{fp} 仍残留已退役引用: {stale}")

    def test_plugin_contract_negative_validation_and_conflicts(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) id != dirname 阻断
            d_mismatch = tmp_dir / "dir-a"
            d_mismatch.mkdir()
            (d_mismatch / "SKILL.md").write_text("---\nname: dir-b\ndescription: x\n---\n", encoding="utf-8")
            (d_mismatch / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "dir-b",
                        "name": "Mismatch",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "test",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            r_mis = _awkit(["plugin", "validate", str(d_mismatch), "--json"])
            self.assertEqual(r_mis.returncode, 1)
            self.assertFalse(json.loads(r_mis.stdout)["ok"])

            # 2) 路径穿越 ../escape.md 阻断
            (tmp_dir / "escape.md").write_text("# secret\n", encoding="utf-8")
            d_trav = tmp_dir / "trav-plug"
            d_trav.mkdir()
            (d_trav / "SKILL.md").write_text("---\nname: trav-plug\ndescription: x\n---\n", encoding="utf-8")
            (d_trav / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "trav-plug",
                        "name": "Traversal",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "test",
                        "activation": {"when": "test", "skill": "../escape.md"},
                    }
                ),
                encoding="utf-8",
            )
            _, trav_errs = kit_plugins.validate_plugin_dir(d_trav)
            self.assertTrue(any("穿越" in e or "越界" in e or "非法" in e for e in trav_errs), msg=trav_errs)

            # 3) requires_kit >=99.0.0 阻断
            d_future = tmp_dir / "future-plug"
            d_future.mkdir()
            (d_future / "SKILL.md").write_text("---\nname: future-plug\ndescription: x\n---\n", encoding="utf-8")
            (d_future / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "future-plug",
                        "name": "Future",
                        "version": "1.0.0",
                        "requires_kit": ">=99.0.0",
                        "description": "test",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            _, fut_errs = kit_plugins.validate_plugin_dir(d_future)
            self.assertTrue(any("99.0.0" in e for e in fut_errs), msg=fut_errs)

            # 3b) 严格 Docker 依赖文件名契约：requirements_file != "requirements.txt" / apt_packages_file != "apt-packages.txt" 必须阻断
            d_bad_req = tmp_dir / "bad-req-path"
            (d_bad_req / "docker").mkdir(parents=True)
            (d_bad_req / "SKILL.md").write_text("---\nname: bad-req-path\ndescription: x\n---\n", encoding="utf-8")
            (d_bad_req / "docker" / "reqs.txt").write_text("six\n", encoding="utf-8")
            (d_bad_req / "custom-apt.txt").write_text("jq\n", encoding="utf-8")
            (d_bad_req / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "bad-req-path",
                        "name": "Bad Docker Dep Filenames",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "non-standard docker dep filenames",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "requirements_file": "docker/reqs.txt",
                                "apt_packages_file": "custom-apt.txt",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            bad_pdata, bad_docker_errs = kit_plugins.validate_plugin_dir(d_bad_req)
            self.assertIsNone(bad_pdata)
            self.assertTrue(any("requirements.txt" in e for e in bad_docker_errs), msg=bad_docker_errs)
            self.assertTrue(any("apt-packages.txt" in e for e in bad_docker_errs), msg=bad_docker_errs)

            # 合法标准文件名 requirements.txt / apt-packages.txt 必须放行
            d_good_req = tmp_dir / "good-req-path"
            d_good_req.mkdir()
            (d_good_req / "SKILL.md").write_text("---\nname: good-req-path\ndescription: x\n---\n", encoding="utf-8")
            (d_good_req / "requirements.txt").write_text("six\n", encoding="utf-8")
            (d_good_req / "apt-packages.txt").write_text("jq\n", encoding="utf-8")
            (d_good_req / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "good-req-path",
                        "name": "Good Docker Dep Filenames",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "standard docker dep filenames",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "requirements_file": "requirements.txt",
                                "apt_packages_file": "apt-packages.txt",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            good_pdata, good_docker_errs = kit_plugins.validate_plugin_dir(d_good_req)
            self.assertIsNotNone(good_pdata)
            self.assertEqual(good_docker_errs, [])

            # 非法 contributions.docker.base_image 与不存在的 empty_fonts_dir 必须阻断
            d_bad_base = tmp_dir / "bad-base-img"
            d_bad_base.mkdir()
            (d_bad_base / "SKILL.md").write_text("---\nname: bad-base-img\ndescription: x\n---\n", encoding="utf-8")
            (d_bad_base / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "bad-base-img",
                        "name": "Bad Base Image",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "invalid base_image and missing empty_fonts_dir",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "base_image": "bad image name; rm -rf /",
                                "empty_fonts_dir": "docker/missing_fonts",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            bad_b_pdata, bad_b_errs = kit_plugins.validate_plugin_dir(d_bad_base)
            self.assertIsNone(bad_b_pdata)
            self.assertTrue(any("base_image" in e for e in bad_b_errs), msg=bad_b_errs)
            self.assertTrue(any("empty_fonts_dir" in e for e in bad_b_errs), msg=bad_b_errs)

            # 4) 多插件冲突检测：重复 check 名、重复 workspace_seeds 目标、重复 compose 服务名、不同 base_image 冲突、占用底座保留服务名
            p1 = tmp_dir / "plug-one"
            p2 = tmp_dir / "plug-two"
            for pd in (p1, p2):
                (pd / "checks").mkdir(parents=True)
                (pd / "checks" / "check_dup.py").write_text('NAME = "dup_chk"\ndef run(ctx):\n    return [], []\n', encoding="utf-8")
                (pd / "seed.txt").write_text("seed\n", encoding="utf-8")
                (pd / "compose.plugin.yml").write_text("services:\n  shared-svc:\n    image: alpine\n", encoding="utf-8")
            meta1 = {
                "id": "plug-one",
                "contributions": {
                    "checks": {"dir": "checks", "enable": ["dup_chk"]},
                    "workspace_seeds": {"seed.txt": "ai_docs/shared.txt"},
                    "docker": {"compose_file": "compose.plugin.yml", "base_image": "common-ai-report:1"},
                },
            }
            meta2 = {
                "id": "plug-two",
                "contributions": {
                    "checks": {"dir": "checks", "enable": ["dup_chk"]},
                    "workspace_seeds": {"seed.txt": "ai_docs/shared.txt"},
                    "docker": {"compose_file": "compose.plugin.yml", "base_image": "common-ai-cuda:1"},
                },
            }
            conflicts = kit_plugins.check_plugin_conflicts([("plug-one", p1, meta1), ("plug-two", p2, meta2)])
            self.assertGreaterEqual(len(conflicts), 4, msg=conflicts)
            self.assertTrue(any("base_image" in c for c in conflicts), msg=conflicts)

            p_resv = tmp_dir / "plug-resv"
            p_resv.mkdir()
            (p_resv / "compose.plugin.yml").write_text("services:\n  box:\n    image: alpine\n", encoding="utf-8")
            resv_conflicts = kit_plugins.check_plugin_conflicts(
                [("plug-resv", p_resv, {"id": "plug-resv", "contributions": {"docker": {"compose_file": "compose.plugin.yml"}}})]
            )
            self.assertTrue(any("box" in c for c in resv_conflicts), msg=resv_conflicts)

            # 5) on_demand 契约校验：与 enable 重叠、声明 governance、缺 dir 均阻断
            d_bad_od = tmp_dir / "bad-od"
            (d_bad_od / "checks").mkdir(parents=True)
            (d_bad_od / "SKILL.md").write_text("---\nname: bad-od\ndescription: x\n---\n", encoding="utf-8")
            (d_bad_od / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "bad-od",
                        "name": "Bad OnDemand",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "test",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "checks": {
                                "dir": "checks",
                                "enable": ["dup"],
                                "on_demand": ["dup", "governance"],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            _, od_errs = kit_plugins.validate_plugin_dir(d_bad_od)
            self.assertTrue(any("重复" in e for e in od_errs), msg=od_errs)
            self.assertTrue(any("governance" in e for e in od_errs), msg=od_errs)

    def test_sci_compute_and_changelog_plugin_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "sci_cl_proj"
            res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "sci_cl_proj", "--plugins", "sci-compute,changelog"]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # 1) sci-compute 自包含依赖清单 + log_tags 合并（.gitignore 由通用底座统一提供 *.npy 与 deliverables/*）
            sci_req = dest / "ai_plugins" / "sci-compute" / "requirements.txt"
            self.assertTrue(sci_req.is_file())
            self.assertIn("numpy", sci_req.read_text(encoding="utf-8"))
            self.assertIn("matplotlib", sci_req.read_text(encoding="utf-8"))
            gi_txt = (dest / ".gitignore").read_text(encoding="utf-8")
            self.assertIn("*.npy", gi_txt)
            self.assertIn("deliverables/*", gi_txt)

            schema = json.loads((dest / "ai_docs" / "log_schema.json").read_text(encoding="utf-8"))
            self.assertIn("calc", schema["tags"])
            self.assertIn("plot", schema["tags"])
            self.assertTrue((dest / "ai_docs" / ".gitattributes").is_file())

            # 2) AGENTS.md 与 TOOLS.md 零侵入（未写入插件段落）
            self.assertNotIn("300 DPI", (dest / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertNotIn("log_tool.py", (dest / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)

            # 3) changelog log_tool.py 强制 --tool、缺失尾随换行安全追加、同分钟倒序渲染、失步告警与 validate 拦截
            log_tool = dest / "ai_plugins" / "changelog" / "scripts" / "log_tool.py"
            clean_env = {k: v for k, v in os.environ.items() if k != "AI_TOOL_NAME"}
            no_tool = _run([sys.executable, str(log_tool), "add", "-l", "C", "-a", "feat", "-t", "calc", "-m", "缺工具名"], env=clean_env)
            self.assertNotEqual(no_tool.returncode, 0)

            ev_p = dest / "ai_docs" / "events.jsonl"
            ev_p.write_bytes(ev_p.read_bytes().rstrip(b"\r\n"))
            self.assertFalse(ev_p.read_bytes().endswith(b"\n"))

            add1 = _run([sys.executable, str(log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "calc", "--ts", "2026-12-12 10:00", "-m", "第一条同分钟事件"], cwd=dest)
            self.assertEqual(add1.returncode, 0, msg=add1.stdout + add1.stderr)
            add2 = _run([sys.executable, str(log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "plot", "--ts", "2026-12-12 10:00", "-m", "第二条同分钟事件"], cwd=dest)
            self.assertEqual(add2.returncode, 0, msg=add2.stdout + add2.stderr)
            self.assertEqual(_run([sys.executable, str(log_tool), "validate"], cwd=dest).returncode, 0)
            cl_txt = (dest / "ai_docs" / "changelog.md").read_text(encoding="utf-8")
            self.assertIn("ai_plugins/changelog/scripts/log_tool.py", cl_txt)
            self.assertLess(cl_txt.index("第二条同分钟事件"), cl_txt.index("第一条同分钟事件"))

            # 3b) log_tool 边界回归：validate_event 拒换行、_cmd_list 容忍畸形记录且同分钟排序与 render 一致、过期锁 os.replace 失败按 timeout 退出不死循环
            log_mod = _load_module("log_tool_reg_test", log_tool)
            nl_errs = log_mod.validate_event(
                {
                    "ts": "2026-12-12 10:00",
                    "level": "C",
                    "action": "feat",
                    "tags": ["calc"],
                    "tool": "Codex",
                    "summary": "第一行\n第二行",
                },
                schema,
            )
            self.assertTrue(any("换行" in e for e in nl_errs), msg=nl_errs)
            nl_cli = _run(
                [sys.executable, str(log_tool), "add", "--tool", "Codex", "-l", "C", "-a", "feat", "-t", "calc", "-m", "含换行\n摘要"],
                cwd=dest,
            )
            self.assertEqual(nl_cli.returncode, 1)

            list_ok = _run([sys.executable, str(log_tool), "list", "-l", "C"], cwd=dest)
            self.assertEqual(list_ok.returncode, 0, msg=list_ok.stdout + list_ok.stderr)
            self.assertLess(list_ok.stdout.index("第二条同分钟事件"), list_ok.stdout.index("第一条同分钟事件"))

            orig_ev_bytes = ev_p.read_bytes()
            try:
                # 混入畸形形状 JSON 对象/数组：_cmd_list 输出 [WARN] 跳过且不崩溃，同时保持同分钟倒序
                ev_p.write_text(
                    orig_ev_bytes.decode("utf-8")
                    + "[1, 2, 3]\n"
                    + json.dumps({"ts": "2026-12-12 10:00", "level": "C"}) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                list_shape = _run([sys.executable, str(log_tool), "list", "-l", "C"], cwd=dest)
                self.assertEqual(list_shape.returncode, 0, msg=list_shape.stdout + list_shape.stderr)
                self.assertIn("[WARN]", list_shape.stderr)
                self.assertLess(list_shape.stdout.index("第二条同分钟事件"), list_shape.stdout.index("第一条同分钟事件"))

                # 混入非法 JSON 语法行：优雅返回退出码 1 且无 Traceback
                ev_p.write_text(orig_ev_bytes.decode("utf-8") + "{not-valid-json\n", encoding="utf-8", newline="\n")
                list_bad_json = _run([sys.executable, str(log_tool), "list"], cwd=dest)
                self.assertEqual(list_bad_json.returncode, 1)
                self.assertNotIn("Traceback", list_bad_json.stderr)
            finally:
                ev_p.write_bytes(orig_ev_bytes)

            lock_path = dest / ".ai-tmp" / ".log.lock"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text("99999:0", encoding="utf-8")
            stale_ts = time.time() - 120.0
            os.utime(lock_path, (stale_ts, stale_ts))
            try:
                t0 = time.monotonic()
                with (
                    mock.patch.object(log_mod.os, "replace", side_effect=PermissionError("locked")),
                    self.assertRaises(TimeoutError),
                ):
                    with log_mod._file_lock(dest, timeout=0.15):
                        pass
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 3.0, f"过期锁 os.replace 失败后应按 timeout 快速超时，耗时 {elapsed:.2f}s")
            finally:
                lock_path.unlink(missing_ok=True)

            (dest / "ai_docs" / "changelog.md").write_text("# out of sync\n", encoding="utf-8")
            gov_warn = json.loads(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance", "--json"]).stdout)
            self.assertTrue(gov_warn["ok"])
            self.assertTrue(any("changelog.md" in w for w in gov_warn["warnings"]))
            self.assertEqual(_run([sys.executable, str(log_tool), "validate"]).returncode, 1)

            # 4) awkit plugin remove 清理插件目录与薄桩但保留种子历史
            rm_cl = _awkit(["plugin", "remove", "changelog", "--dest", str(dest)])
            self.assertEqual(rm_cl.returncode, 0, msg=rm_cl.stdout + rm_cl.stderr)
            self.assertFalse((dest / "ai_plugins" / "changelog").exists())
            self.assertFalse((dest / ".agents" / "skills" / "changelog").exists())
            self.assertTrue((dest / "ai_docs" / "events.jsonl").is_file())
            self.assertTrue((dest / "ai_docs" / "changelog.md").is_file())

    def test_agent_hooks_builtin_guards_and_plugin_hook_bus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "hooks_v060"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "hooks_v060", "--plugins", "agent-hooks"]).returncode,
                0,
            )

            bus_p = proj / "ai_src" / "hook_bus.py"
            guard_p = proj / "ai_plugins" / "agent-hooks" / "scripts" / "hook_guard.py"
            stub_p = proj / ".agents" / "skills" / "agent-hooks" / "SKILL.md"
            claude_cfg = proj / ".claude" / "settings.json"
            cursor_cfg = proj / ".cursor" / "hooks.json"
            for fp in (bus_p, guard_p, stub_p):
                self.assertTrue(fp.is_file(), f"缺少 hook 总线或 agent-hooks 文件: {fp}")
            # 默认安装 agent-hooks 不向根目录自动撒 .claude/ 或 .cursor/ 文件夹
            self.assertFalse((proj / ".claude").exists(), "安装 agent-hooks 默认不应自动创建 .claude/")
            self.assertFalse((proj / ".cursor").exists(), "安装 agent-hooks 默认不应自动创建 .cursor/")

            # 按需生成指定客户端接线配置（不覆写既有定制，--force 才覆盖；删除后 --sync-plugins 不复活）
            inst_c = _run([sys.executable, str(guard_p), "install-client", "claude"], cwd=proj)
            self.assertEqual(inst_c.returncode, 0, msg=inst_c.stdout + inst_c.stderr)
            self.assertTrue(claude_cfg.is_file())
            self.assertFalse((proj / ".cursor").exists())
            claude_cfg.write_text('{"custom": true}\n', encoding="utf-8")
            skip_c = _run([sys.executable, str(guard_p), "install-client", "claude"], cwd=proj)
            self.assertEqual(skip_c.returncode, 0)
            self.assertIn("[SKIP]", skip_c.stdout)
            self.assertIn('"custom": true', claude_cfg.read_text(encoding="utf-8"))
            force_c = _run([sys.executable, str(guard_p), "install-client", "claude", "--force"], cwd=proj)
            self.assertEqual(force_c.returncode, 0)
            inst_cur = _run([sys.executable, str(guard_p), "install-client", "cursor"], cwd=proj)
            self.assertEqual(inst_cur.returncode, 0, msg=inst_cur.stdout + inst_cur.stderr)
            self.assertTrue(cursor_cfg.is_file())
            self.assertIn("ai_src/hook_bus.py", claude_cfg.read_text(encoding="utf-8"))
            self.assertIn("ai_src/hook_bus.py", cursor_cfg.read_text(encoding="utf-8"))
            self.assertNotIn("ai_plugins/agent-hooks/scripts/hook_guard.py", claude_cfg.read_text(encoding="utf-8"))
            self.assertNotIn("ai_plugins/agent-hooks/scripts/hook_guard.py", cursor_cfg.read_text(encoding="utf-8"))
            shutil.rmtree(proj / ".claude")
            shutil.rmtree(proj / ".cursor")
            self.assertEqual(_run([sys.executable, str(proj / "ai_src" / "lint.py"), "--sync-plugins"], cwd=proj).returncode, 0)
            self.assertFalse((proj / ".claude").exists(), "删除 .claude/ 后 --sync-plugins 不应自动复活")
            self.assertFalse((proj / ".cursor").exists(), "删除 .cursor/ 后 --sync-plugins 不应自动复活")
            self.assertEqual(_run([sys.executable, str(proj / "ai_src" / "lint.py"), "--only", "governance"], cwd=proj).returncode, 0)

            # 1) 经由底座 ai_src/hook_bus.py 调度 agent-hooks: session-start (claude / cursor / text + 缺失 lint.py 仍返回 0)
            ss_c = _run([sys.executable, str(bus_p), "session-start", "--format", "claude"], cwd=proj)
            self.assertEqual(ss_c.returncode, 0, msg=ss_c.stdout + ss_c.stderr)
            ss_c_obj = json.loads(ss_c.stdout)
            self.assertEqual(ss_c_obj["hookSpecificOutput"]["hookEventName"], "SessionStart")
            self.assertIn("开工状态快照", ss_c_obj["hookSpecificOutput"]["additionalContext"])
            self.assertIn("agent-hooks", ss_c_obj["hookSpecificOutput"]["additionalContext"])

            ss_cur = _run([sys.executable, str(bus_p), "session-start", "--format", "cursor"], cwd=proj)
            self.assertEqual(ss_cur.returncode, 0, msg=ss_cur.stdout + ss_cur.stderr)
            self.assertIn("开工状态快照", json.loads(ss_cur.stdout)["additional_context"])

            empty_dir = tmp_dir / "no_lint"
            empty_dir.mkdir()
            self.assertEqual(_run([sys.executable, str(guard_p), "--root", str(empty_dir), "session-start", "--format", "text"]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(bus_p), "session-start", "--root", str(empty_dir), "--format", "text"]).returncode, 0)

            # 2) pre-edit 经由 hook_bus.py 调度 agent-hooks 阻断（.kit-manifest.json、.docker/.env、受管核心/内置插件、Part A、[U] 人类条目、非法 JSON）与放行（Part B、空 stdin）
            for protected_rel in (
                "ai_docs/.kit-manifest.json",
                ".docker/.env",
                ".env",
                "ai_src/hook_bus.py",
                "ai_src/hook_utils.py",
                "ai_src/lint.py",
                ".docker/compose.yml",
                "ai_plugins/agent-hooks/scripts/hook_guard.py",
            ):
                blk_p = _run([sys.executable, str(bus_p), "pre-edit", "--path", protected_rel], cwd=proj)
                self.assertEqual(blk_p.returncode, 2, msg=f"pre-edit 应阻断受保护路径 {protected_rel}: {blk_p.stdout}\n{blk_p.stderr}")
                self.assertIn("[BLOCK]", blk_p.stderr)

            ok_b = _run(
                [sys.executable, str(bus_p), "pre-edit"],
                cwd=proj,
                input_text=json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "内部迭代放 `deliverables/`", "new_string": "内部迭代统一放 `deliverables/`"}}),
            )
            self.assertEqual(ok_b.returncode, 0, msg=ok_b.stdout + ok_b.stderr)

            # [U] 人类定制条目防删改保护：修改或删除已有 - [U] 行必须阻断，新增普通条目放行
            agents_p = proj / "AGENTS.md"
            orig_agents_txt = agents_p.read_text(encoding="utf-8")
            agents_with_u = orig_agents_txt.replace(
                "## B1. 项目约定与人类规则\n",
                "## B1. 项目约定与人类规则\n- [U] 所有对外图表优先色盲友好配色\n",
                1,
            )
            agents_p.write_text(agents_with_u, encoding="utf-8")
            blk_u_del = _run(
                [sys.executable, str(bus_p), "pre-edit"],
                cwd=proj,
                input_text=json.dumps(
                    {"tool_input": {"file_path": "AGENTS.md", "old_string": "- [U] 所有对外图表优先色盲友好配色\n", "new_string": ""}}
                ),
            )
            self.assertEqual(blk_u_del.returncode, 2, msg=blk_u_del.stdout + blk_u_del.stderr)
            self.assertIn("[U]", blk_u_del.stderr)
            ok_u_keep = _run(
                [sys.executable, str(bus_p), "pre-edit"],
                cwd=proj,
                input_text=json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "尚无业务交付件。", "new_string": "已交付 v1。"}}),
            )
            self.assertEqual(ok_u_keep.returncode, 0, msg=ok_u_keep.stdout + ok_u_keep.stderr)
            agents_p.write_text(orig_agents_txt, encoding="utf-8")

            blk_a = _run(
                [sys.executable, str(bus_p), "pre-edit"],
                cwd=proj,
                input_text=json.dumps({"tool_input": {"file_path": "AGENTS.md", "old_string": "小步修改", "new_string": "篡改"}}),
            )
            self.assertEqual(blk_a.returncode, 2)
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-edit"], cwd=proj, input_text="{corrupt").returncode, 2)
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-edit"], cwd=proj, input_text="").returncode, 0)
            # hook_guard.py 独立 CLI 自测仍保持兼容
            self.assertEqual(_run([sys.executable, str(guard_p), "pre-edit", "--path", "ai_docs/.kit-manifest.json"], cwd=proj).returncode, 2)

            # 3) pre-bash 经由 hook_bus.py 阻断（A3 高危 Git/rm -rf、受保护写入重定向、ssh 透传高危命令、宿主机 python src/ 与 -c 导入 src、子 shell/命令替换/sed -i/mv/PowerShell）与放行
            for bad_cmd in (
                "git push --force",
                "git push -f origin main",
                "git reset --hard",
                "rm -rf src/",
                "rm -fr .",
                "python src/run.py",
                "python3 -m src.app",
                "python -msrc.app",
                "python -Bm src.app",
                'python -c "import src.app"',
                'python -c"import src.foo"',
                'python -uc "import src.foo"',
                'python -c "from src import util"',
                "echo DOCKER_TARGET=local > .docker/.env",
                "echo hi>AGENTS.md",
                "echo hi>|AGENTS.md",
                "echo hi >|& AGENTS.md",
                "cat foo>.docker/.env",
                r'echo "foo\\" > AGENTS.md',
                "echo {} | tee ai_docs/.kit-manifest.json",
                "echo x > AGENTS.md",
                "echo x >> AGENTS.md",
                "cat x | tee AGENTS.md",
                "cat x | tee -a AGENTS.md",
                "sed -i 's/a/b/' AGENTS.md",
                "mv tmp.txt .docker/.env",
                "Remove-Item -Recurse -Force src",
                'docker compose exec box sh -c "echo x > /workspace/AGENTS.md"',
                'docker compose -f .docker/compose.yml exec box sh -c "cat x | tee /workspace/AGENTS.md"',
                "docker run --rm --network host img rm -rf /",
                'bash -ec "rm -rf /"',
                "(rm -rf /)",
                "echo $(rm -rf /)",
                'ssh gpu-server "cd /data/p && git reset --hard"',
                'ssh gpu-server "rm -rf /data/p"',
                'ssh host bash -c "rm -rf /"',
            ):
                r = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", bad_cmd], cwd=proj)
                self.assertEqual(r.returncode, 2, msg=f"应阻断 {bad_cmd!r}: {r.stdout}\n{r.stderr}")
                if "AGENTS.md" in bad_cmd:
                    self.assertIn("AGENTS.md", r.stderr)
            for ok_cmd in (
                "cat AGENTS.md",
                'grep -n "Part B" AGENTS.md',
                'echo "> AGENTS.md"',
                'grep ">" AGENTS.md',
                'git commit -m "> AGENTS.md"',
                "sed 's/a/b/' AGENTS.md",
                "mv src/a.py src/b.py",
                "python ai_src/lint.py --brief",
                "python ai_src/hook_bus.py --help",
                "python ai_plugins/agent-hooks/scripts/hook_guard.py --help",
                "python tests/test_demo.py",
                'python -c "import sys; print(sys.version)"',
                'python -Wignore -Xutf8 ai_src/lint.py --brief',
                'echo "rm -rf /"',
                "docker compose -f .docker/compose.yml exec box python src/run.py",
                'docker compose -f .docker/compose.yml exec -T box sh -c "pip freeze > /workspace/.docker/requirements.lock"',
                "docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/docx_template.py",
                'ssh gpu-server "cd /data/p && docker compose -f .docker/compose.yml ps"',
            ):
                r = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", ok_cmd], cwd=proj)
                self.assertEqual(r.returncode, 0, msg=f"应放行 {ok_cmd!r}: {r.stdout}\n{r.stderr}")
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-bash"], cwd=proj, input_text="{bad-json").returncode, 2)

            # 4) stop 交接提醒
            self.assertEqual(_run(["git", "init"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "test@example.com"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=proj).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "chore: init"], cwd=proj).returncode, 0)
            self.assertEqual(_run([sys.executable, str(bus_p), "stop", "--format", "text"], cwd=proj).stdout.strip(), "")

            (proj / "src" / "work.py").write_text("x = 1\n", encoding="utf-8")
            st_txt = _run([sys.executable, str(bus_p), "stop", "--format", "text"], cwd=proj)
            self.assertEqual(st_txt.returncode, 0)
            self.assertIn("README.md", st_txt.stdout)
            st_loop = _run([sys.executable, str(bus_p), "stop", "--format", "claude"], cwd=proj, input_text='{"stop_hook_active": true}')
            self.assertEqual(st_loop.stdout.strip(), "")

            # 5) 底座 Hook Event Bus：放入带 contributions.hooks 的第三方插件，验证与 agent-hooks 全 4 事件串接
            ext_p = proj / "ai_plugins" / "custom-bus"
            (ext_p / "scripts").mkdir(parents=True)
            (ext_p / "SKILL.md").write_text("---\nname: custom-bus\ndescription: hook bus demo\n---\n# custom-bus\n", encoding="utf-8")
            (ext_p / "scripts" / "on_start.py").write_text('print("[custom-bus] extra session context")\n', encoding="utf-8")
            (ext_p / "scripts" / "on_edit.py").write_text(
                "import json, sys\n"
                "payload = json.loads(sys.stdin.read() or '{}')\n"
                "aw = payload.get('_awkit') or {}\n"
                "assert aw.get('version') == 1 and aw.get('event') == 'pre-edit', f'missing _awkit: {aw}'\n"
                "path = aw.get('rel_path') or ''\n"
                "if path.endswith('.secret'):\n"
                "    print('custom-bus blocked .secret file', file=sys.stderr)\n"
                "    raise SystemExit(2)\n"
                "if path == 'docs/机密_设计.md':\n"
                "    print(f'custom-bus blocked utf8: {path}', file=sys.stderr)\n"
                "    raise SystemExit(2)\n",
                encoding="utf-8",
            )
            (ext_p / "scripts" / "on_bash.py").write_text(
                "import json, sys\n"
                "payload = json.loads(sys.stdin.read() or '{}')\n"
                "aw = payload.get('_awkit') or {}\n"
                "assert aw.get('version') == 1 and aw.get('event') == 'pre-bash', f'missing _awkit: {aw}'\n"
                "cmd = aw.get('command') or ''\n"
                "if 'drop-table' in cmd:\n"
                "    print('custom-bus blocked drop-table', file=sys.stderr)\n"
                "    raise SystemExit(2)\n",
                encoding="utf-8",
            )
            (ext_p / "scripts" / "on_stop.py").write_text('print("[custom-bus] extra stop note")\n', encoding="utf-8")
            (ext_p / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "custom-bus",
                        "name": "Custom Hook Bus",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "synthetic hook bus plugin",
                        "activation": {"when": "测试自定义钩子总线时激活。", "skill": "SKILL.md"},
                        "contributions": {
                            "hooks": {
                                "session-start": "scripts/on_start.py",
                                "pre-edit": "scripts/on_edit.py",
                                "pre-bash": "scripts/on_bash.py",
                                "stop": "scripts/on_stop.py",
                            }
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            bus_ss = _run([sys.executable, str(bus_p), "session-start", "--format", "claude"], cwd=proj)
            self.assertEqual(bus_ss.returncode, 0, msg=bus_ss.stdout + bus_ss.stderr)
            ctx_txt = json.loads(bus_ss.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("开工状态快照", ctx_txt)
            self.assertIn("[custom-bus] extra session context", ctx_txt)

            bus_edit_blk = _run([sys.executable, str(bus_p), "pre-edit", "--path", "src/key.secret"], cwd=proj)
            self.assertEqual(bus_edit_blk.returncode, 2)
            self.assertIn("custom-bus blocked .secret file", bus_edit_blk.stderr)
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-edit", "--path", "src/normal.py"], cwd=proj).returncode, 0)

            # [H4] Windows 非 UTF-8 环境下经由 hook_bus.py 传递中文 UTF-8 负载至自定义插件钩子不乱码
            non_utf8_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
            non_utf8_env["PYTHONUTF8"] = "0"
            bus_utf8_blk = _run(
                [sys.executable, str(bus_p), "pre-edit"],
                cwd=proj,
                env=non_utf8_env,
                input_text=json.dumps({"tool_input": {"file_path": "docs/机密_设计.md"}}, ensure_ascii=False),
            )
            self.assertEqual(bus_utf8_blk.returncode, 2, msg=bus_utf8_blk.stdout + bus_utf8_blk.stderr)
            self.assertIn("custom-bus blocked utf8: docs/机密_设计.md", bus_utf8_blk.stderr)

            bus_bash_blk = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", "echo drop-table"], cwd=proj)
            self.assertEqual(bus_bash_blk.returncode, 2)
            self.assertIn("custom-bus blocked drop-table", bus_bash_blk.stderr)
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-bash", "--cmd", "echo safe"], cwd=proj).returncode, 0)

            bus_stop = _run([sys.executable, str(bus_p), "stop", "--format", "text"], cwd=proj)
            self.assertEqual(bus_stop.returncode, 0)
            self.assertIn("README.md", bus_stop.stdout)
            self.assertIn("[custom-bus] extra stop note", bus_stop.stdout)

            # 5b) 防自锁与防绕过：损坏本地第三方插件 plugin.json 时，其余路径仍 fail-closed，但放行编辑该损坏 plugin.json 本身；
            #     而损坏内置受保护插件 agent-hooks/plugin.json 时仍严格 fail-closed 拦截
            saved_ext_pj = (ext_p / "plugin.json").read_text(encoding="utf-8")
            (ext_p / "plugin.json").write_text("{broken json", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(bus_p), "pre-edit", "--path", "src/normal.py"], cwd=proj).returncode, 2)
            self.assertEqual(
                _run([sys.executable, str(bus_p), "pre-edit", "--path", "ai_plugins/custom-bus/plugin.json"], cwd=proj).returncode,
                0,
            )
            (ext_p / "plugin.json").write_text(saved_ext_pj, encoding="utf-8")

            ah_pj = proj / "ai_plugins" / "agent-hooks" / "plugin.json"
            saved_ah_pj = ah_pj.read_text(encoding="utf-8")
            ah_pj.write_text("{broken builtin", encoding="utf-8")
            self.assertEqual(
                _run([sys.executable, str(bus_p), "pre-edit", "--path", "ai_plugins/agent-hooks/plugin.json"], cwd=proj).returncode,
                2,
            )
            ah_pj.write_text(saved_ah_pj, encoding="utf-8")

            # 6) 卸载 agent-hooks 后仅留第三方钩子插件：底座 ai_src/hook_bus.py 仍独立调度第三方钩子并拦截
            rm_ah = _awkit(["plugin", "remove", "agent-hooks", "--dest", str(proj)])
            self.assertEqual(rm_ah.returncode, 0, msg=rm_ah.stdout + rm_ah.stderr)
            self.assertFalse((proj / "ai_plugins" / "agent-hooks").exists())

            only_3p_ss = _run([sys.executable, str(bus_p), "session-start", "--format", "claude"], cwd=proj)
            self.assertEqual(only_3p_ss.returncode, 0, msg=only_3p_ss.stdout + only_3p_ss.stderr)
            self.assertIn("[custom-bus] extra session context", json.loads(only_3p_ss.stdout)["hookSpecificOutput"]["additionalContext"])

            only_3p_edit = _run([sys.executable, str(bus_p), "pre-edit", "--path", "src/key.secret", "--format", "cursor"], cwd=proj)
            self.assertEqual(only_3p_edit.returncode, 2)
            self.assertIn("custom-bus blocked .secret file", only_3p_edit.stderr)

            only_3p_bash = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", "echo drop-table", "--format", "cursor"], cwd=proj)
            self.assertEqual(only_3p_bash.returncode, 2)
            self.assertIn("custom-bus blocked drop-table", only_3p_bash.stderr)

            # 7) 清空所有钩子插件后：底座 ai_src/hook_bus.py 全 4 事件均安全返回 0（永不锁死 Cursor failClosed: true）
            shutil.rmtree(ext_p)
            for ev_cmd in (
                ["session-start", "--format", "cursor"],
                ["pre-edit", "--path", "src/normal.py", "--format", "cursor"],
                ["pre-bash", "--cmd", "echo ok", "--format", "cursor"],
                ["stop", "--format", "cursor"],
            ):
                safe_res = _run([sys.executable, str(bus_p), *ev_cmd], cwd=proj)
                self.assertEqual(safe_res.returncode, 0, msg=f"0 钩子插件时 {ev_cmd} 不应非零退出: {safe_res.stdout}\n{safe_res.stderr}")

    def test_third_party_dropin_plugin_e2e_zero_intrusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "dropin_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "dropin_proj", "--plugins", "changelog"]).returncode,
                0,
            )

            orig_agents = (proj / "AGENTS.md").read_text(encoding="utf-8")
            orig_tools = (proj / "ai_src" / "TOOLS.md").read_text(encoding="utf-8")
            orig_lint_cfg = (proj / "ai_docs" / "lint_config.json").read_text(encoding="utf-8")
            orig_gitignore_bytes = (proj / ".gitignore").read_bytes()

            # 构造外部第三方插件目录 secret-guard
            ext_src = tmp_dir / "secret-guard"
            (ext_src / "checks").mkdir(parents=True)
            (ext_src / "scripts").mkdir(parents=True)
            (ext_src / "seed").mkdir(parents=True)
            (ext_src / "SKILL.md").write_text(
                "---\nname: secret-guard\ndescription: \"扫描敏感后缀文件\"\n---\n\n# secret-guard\n\n运行 `python ai_src/lint.py --only secret_guard`。\n",
                encoding="utf-8",
            )
            (ext_src / "scripts" / "scan_secrets.py").write_text('print("scan ok")\n', encoding="utf-8")
            (ext_src / "seed" / "secret_rules.json").write_text('{"strict": true}\n', encoding="utf-8")
            (ext_src / "checks" / "check_secret_guard.py").write_text(
                'from lint_checks import LintContext\n'
                'NAME = "secret_guard"\n'
                'DESCRIPTION = "检测禁止入库的敏感后缀文件"\n'
                'def run(ctx: LintContext):\n'
                '    opts = ctx.options(NAME)\n'
                '    suffixes = tuple(opts.get("blocked_suffixes", [".p12"]))\n'
                '    issues = []\n'
                '    for fp in sorted((ctx.root / "src").rglob("*")):\n'
                '        if fp.is_file() and fp.suffix.lower() in suffixes:\n'
                '            issues.append(f"敏感文件阻断: {fp.name}")\n'
                '    return issues, []\n',
                encoding="utf-8",
            )
            (ext_src / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "secret-guard",
                        "name": "敏感文件守卫",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "检测业务目录中的敏感凭证文件",
                        "activation": {"when": "排查敏感文件或运行安全守卫时激活。", "skill": "SKILL.md"},
                        "contributions": {
                            "checks": {
                                "dir": "checks",
                                "enable": ["secret_guard"],
                                "default_options": {"blocked_suffixes": [".p12", ".pfx"]},
                            },
                            "tools": [
                                {
                                    "scenario": "手动扫描敏感文件",
                                    "script": "scripts/scan_secrets.py",
                                    "summary": "执行敏感凭证后缀扫描",
                                    "usage": "python ai_plugins/secret-guard/scripts/scan_secrets.py",
                                }
                            ],
                            "workspace_seeds": {"seed/secret_rules.json": "ai_docs/secret_rules.json"},
                            "log_tags": {"sec": "安全与凭证检查"},
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 1) 方式 A：直接 Drop-in 放入 ai_plugins/ + 宿主机 lint.py --sync-plugins（零改 AGENTS.md / TOOLS.md / lint_config.json）
            shutil.copytree(ext_src, proj / "ai_plugins" / "secret-guard")
            lint_tool = proj / "ai_src" / "lint.py"
            sync_res = _run([sys.executable, str(lint_tool), "--sync-plugins", "--json"], cwd=proj)
            self.assertEqual(sync_res.returncode, 0, msg=sync_res.stdout + sync_res.stderr)
            self.assertEqual((proj / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
            self.assertEqual((proj / "ai_src" / "TOOLS.md").read_text(encoding="utf-8"), orig_tools)
            self.assertEqual((proj / "ai_docs" / "lint_config.json").read_text(encoding="utf-8"), orig_lint_cfg)
            self.assertTrue((proj / ".agents" / "skills" / "secret-guard" / "SKILL.md").is_file())
            self.assertTrue((proj / "ai_docs" / "secret_rules.json").is_file())
            self.assertIn("sec", json.loads((proj / "ai_docs" / "log_schema.json").read_text(encoding="utf-8"))["tags"])
            self.assertEqual((proj / ".gitignore").read_bytes(), orig_gitignore_bytes)

            brief_out = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj).stdout
            self.assertIn("secret-guard", brief_out)
            self.assertIn("ai_plugins/secret-guard/SKILL.md", brief_out)

            tools_out = _run([sys.executable, str(lint_tool), "--tools"], cwd=proj).stdout
            self.assertIn("ai_plugins/secret-guard/scripts/scan_secrets.py", tools_out)

            # 零改 lint_config.json 自动发现并执行 secret_guard
            (proj / "src" / "cert.p12").write_text("dummy\n", encoding="utf-8")
            bad_lint = _run([sys.executable, str(lint_tool), "--json"], cwd=proj)
            self.assertEqual(bad_lint.returncode, 1)
            self.assertIn("敏感文件阻断: cert.p12", bad_lint.stdout)

            # 通过 lint_config.json plugins.secret-guard 覆写参数放行 .p12、拦截 .jks
            cfg = json.loads((proj / "ai_docs" / "lint_config.json").read_text(encoding="utf-8"))
            cfg["plugins"] = {"secret-guard": {"blocked_suffixes": [".jks"]}}
            (proj / "ai_docs" / "lint_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(lint_tool)], cwd=proj).returncode, 0)
            (proj / "src" / "cert.p12").unlink()

            # 2) 方式 B：通过 awkit plugin remove / add / list / sync 管理本地第三方插件（全程零侵入 .gitignore）
            self.assertEqual(_awkit(["plugin", "remove", "secret-guard", "--dest", str(proj)]).returncode, 0)
            self.assertFalse((proj / "ai_plugins" / "secret-guard").exists())
            self.assertFalse((proj / ".agents" / "skills" / "secret-guard").exists())
            self.assertEqual((proj / ".gitignore").read_bytes(), orig_gitignore_bytes)
            self.assertIn(".docker/.env", (proj / ".gitignore").read_text(encoding="utf-8"))

            add_res = _awkit(["plugin", "add", str(ext_src), "--dest", str(proj)])
            self.assertEqual(add_res.returncode, 0, msg=add_res.stdout + add_res.stderr)
            self.assertEqual((proj / ".gitignore").read_bytes(), orig_gitignore_bytes)
            plist = json.loads(_awkit(["plugin", "list", "--dest", str(proj), "--json"]).stdout)
            installed_by_id = {p["id"]: p for p in plist["installed"]}
            self.assertIn("secret-guard", installed_by_id)
            self.assertEqual(installed_by_id["secret-guard"]["source"], "local")
            manifest = json.loads((proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["plugins"]["secret-guard"]["source"], "local")

    def test_awkit_plugin_new_scaffolding_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 独立脚手架目录：awkit plugin new my-demo --with-check --with-hook --with-docker
            standalone_root = tmp_dir / "standalone"
            standalone_root.mkdir()
            new_res = _awkit(
                [
                    "plugin",
                    "new",
                    "my-demo",
                    "--dest",
                    str(standalone_root),
                    "--name",
                    "示例插件",
                    "--with-check",
                    "--with-hook",
                    "--with-docker",
                ]
            )
            self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
            self.assertIn("my-demo", new_res.stdout)
            plug_dir = standalone_root / "my-demo"
            for rel in ("plugin.json", "SKILL.md", "checks/check_my_demo.py", "scripts/hook_my_demo.py", "requirements.txt"):
                self.assertTrue((plug_dir / rel).is_file(), f"脚手架缺少文件: {rel}")

            val_res = _awkit(["plugin", "validate", str(plug_dir), "--json"])
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            self.assertTrue(json.loads(val_res.stdout)["ok"])

            # [M6] 脚手架生成的钩子脚本在打开且静默的 stdin=PIPE 下带 --path 执行不会阻塞卡死
            standalone_hook = plug_dir / "scripts" / "hook_my_demo.py"
            proc_idle = subprocess.Popen(
                [sys.executable, str(standalone_hook), "pre-edit", "--path", "src/example.py"],
                cwd=str(standalone_root),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                rc_idle = proc_idle.wait(timeout=5.0)
                self.assertEqual(rc_idle, 0)
            finally:
                if proc_idle.poll() is None:
                    proc_idle.kill()
                    proc_idle.wait(timeout=3.0)
                for s in (proc_idle.stdin, proc_idle.stdout, proc_idle.stderr):
                    if s is not None:
                        s.close()

            # 重复创建同名目录、非法 ID 及非项目目录使用 --install 均应快速阻断且零污染
            self.assertNotEqual(_awkit(["plugin", "new", "my-demo", "--dest", str(standalone_root)]).returncode, 0)
            self.assertNotEqual(_awkit(["plugin", "new", "Bad_ID", "--dest", str(standalone_root)]).returncode, 0)

            _ensure_scripts_on_path()
            from scripts.kit import plugins as kit_plugins

            non_proj_dir = tmp_dir / "not_a_project"
            non_proj_dir.mkdir()
            with self.assertRaises(ValueError) as non_proj_cm:
                kit_plugins.scaffold_new_plugin("fail-fast-plug", non_proj_dir, with_check=True, install=True)
            self.assertIn("--install", str(non_proj_cm.exception))
            self.assertFalse((non_proj_dir / "ai_plugins").exists())
            self.assertEqual(list(non_proj_dir.iterdir()), [])

            cli_non_proj = _awkit(["plugin", "new", "fail-fast-plug", "--dest", str(non_proj_dir), "--install"])
            self.assertEqual(cli_non_proj.returncode, 1)
            self.assertIn("--install", cli_non_proj.stderr)
            self.assertFalse((non_proj_dir / "ai_plugins").exists())
            self.assertEqual(list(non_proj_dir.iterdir()), [])

            # 2) --install 直接脚手架并同步至派生项目：通过 validate / lint.py / hook_bus.py / awkit doctor
            proj = tmp_dir / "scaffold_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj), "--name", "scaffold_proj", "--plugins", "none"]).returncode, 0)
            inst_res = _awkit(
                [
                    "plugin",
                    "new",
                    "my-demo",
                    "--dest",
                    str(proj),
                    "--name",
                    "示例插件",
                    "--with-check",
                    "--with-hook",
                    "--with-docker",
                    "--install",
                ]
            )
            self.assertEqual(inst_res.returncode, 0, msg=inst_res.stdout + inst_res.stderr)
            self.assertIn("my-demo", inst_res.stdout)
            self.assertTrue((proj / "ai_plugins" / "my-demo" / "plugin.json").is_file())
            self.assertTrue((proj / ".agents" / "skills" / "my-demo" / "SKILL.md").is_file())
            manifest = json.loads((proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["plugins"]["my-demo"]["source"], "local")

            self.assertEqual(_awkit(["plugin", "validate", str(proj / "ai_plugins" / "my-demo")]).returncode, 0)
            lint_all = json.loads(_run([sys.executable, str(proj / "ai_src" / "lint.py"), "--json"], cwd=proj).stdout)
            self.assertTrue(lint_all["ok"], msg=lint_all)
            self.assertIn("my_demo", lint_all["executed"])
            self.assertEqual(_run([sys.executable, str(proj / "ai_src" / "lint.py"), "--only", "my_demo"], cwd=proj).returncode, 0)
            self.assertEqual(_run([sys.executable, str(proj / "ai_src" / "hook_bus.py"), "pre-edit", "--path", "src/demo.py"], cwd=proj).returncode, 0)
            # 已安装形态下同样验证 open idle stdin=PIPE（含无 --path 分支）不挂起
            inst_hook = proj / "ai_plugins" / "my-demo" / "scripts" / "hook_my_demo.py"
            for extra_args in (["pre-edit", "--path", "src/example.py"], ["pre-edit"]):
                proc_inst = subprocess.Popen(
                    [sys.executable, str(inst_hook), *extra_args],
                    cwd=str(proj),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                try:
                    self.assertEqual(proc_inst.wait(timeout=5.0), 0)
                finally:
                    if proc_inst.poll() is None:
                        proc_inst.kill()
                        proc_inst.wait(timeout=3.0)
                    for s in (proc_inst.stdin, proc_inst.stdout, proc_inst.stderr):
                        if s is not None:
                            s.close()
            doc_res = _awkit(["doctor", "--dest", str(proj), "--json"])
            self.assertEqual(doc_res.returncode, 0, msg=doc_res.stdout + doc_res.stderr)
            self.assertTrue(json.loads(doc_res.stdout)["ok"])

    def test_remote_docker_plugin_brief_dryrun_and_hook_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 插件契约校验与初始化/按需添加、干净 3 文件根目录、无冗余 remote.env.example（由自说明 .docker/.env 替代）
            self.assertFalse((PLUGINS_DIR / "remote-docker" / "seed").exists(), "plugins/remote-docker/seed 目录应已移除")
            val_res = _awkit(["plugin", "validate", str(PLUGINS_DIR / "remote-docker"), "--json"])
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            self.assertTrue(json.loads(val_res.stdout)["ok"])

            proj = tmp_dir / "remote_proj"
            init_res = _awkit(["init", "--dest", str(proj), "--name", "remote_proj", "--plugins", "remote-docker"])
            self.assertEqual(init_res.returncode, 0, msg=init_res.stdout + init_res.stderr)
            self.assertEqual({p.name for p in proj.iterdir() if p.is_file()}, {".gitignore", "AGENTS.md", "README.md"})
            self.assertFalse((proj / ".docker" / "remote.env.example").exists())
            self.assertTrue((proj / ".docker" / ".env").is_file())
            self.assertTrue((proj / ".agents" / "skills" / "remote-docker" / "SKILL.md").is_file())

            # 也验证空底座项目通过 awkit plugin add remote-docker 动态装配
            proj_add = tmp_dir / "remote_add_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj_add), "--name", "remote_add_proj", "--plugins", "none"]).returncode, 0)
            self.assertEqual(_awkit(["plugin", "add", "remote-docker", "--dest", str(proj_add)]).returncode, 0)
            self.assertFalse((proj_add / ".docker" / "remote.env.example").exists())
            self.assertTrue((proj_add / ".docker" / ".env").is_file())
            self.assertEqual({p.name for p in proj_add.iterdir() if p.is_file()}, {".gitignore", "AGENTS.md", "README.md"})

            lint_tool = proj / "ai_src" / "lint.py"
            bus_p = proj / "ai_src" / "hook_bus.py"
            rtool = proj / "ai_plugins" / "remote-docker" / "scripts" / "remote_docker.py"
            docker_env = proj / ".docker" / ".env"

            gov_res = json.loads(_run([sys.executable, str(lint_tool), "--only", "governance", "--json"], cwd=proj).stdout)
            self.assertTrue(gov_res["ok"], msg=gov_res)
            self.assertEqual(gov_res["warnings"], [], msg=gov_res)
            self.assertIn("ai_plugins/remote-docker/scripts/remote_docker.py", _run([sys.executable, str(lint_tool), "--tools"], cwd=proj).stdout)

            # 2) lint.py --brief 在 local / 完整 remote-ssh / 不完整 remote-ssh 三态下的文本与 JSON 行为
            brief_local_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertEqual(brief_local_json["container"]["mode"], "local")
            brief_local_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj).stdout
            self.assertIn("(模式=local)", brief_local_txt)

            # 不完整 remote-ssh 配置
            docker_env.write_text("DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\n", encoding="utf-8")
            brief_inc_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertEqual(brief_inc_json["container"]["mode"], "remote-ssh")
            self.assertEqual(brief_inc_json["container"]["status"], "remote_incomplete")
            self.assertEqual(brief_inc_json["container"]["remote_host"], "gpu-box")
            self.assertEqual(brief_inc_json["container"]["remote_dir"], "")
            brief_inc_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj).stdout
            self.assertIn("模式=remote-ssh", brief_inc_txt)
            self.assertIn("配置不完整", brief_inc_txt)
            self.assertIn("REMOTE_SSH_HOST", brief_inc_txt)
            self.assertIn("REMOTE_PROJECT_DIR", brief_inc_txt)
            self.assertNotIn(".example", brief_inc_txt)

            # 完整 remote-ssh 配置（含 UTF-8 BOM、引号与含空格远程路径）
            docker_env.write_text(
                '\ufeffDOCKER_TARGET="remote-ssh"\n'
                'REMOTE_SSH_HOST="gpu-server"\n'
                "REMOTE_PROJECT_DIR='/data/my projects/exp 01'\n"
                "REMOTE_COMPOSE_FILE=.docker/compose.yml\n"
                "REMOTE_SSH_OPTS=-o ConnectTimeout=10\n",
                encoding="utf-8",
            )
            brief_rem_json = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=proj).stdout)
            self.assertEqual(brief_rem_json["container"]["mode"], "remote-ssh")
            self.assertEqual(brief_rem_json["container"]["status"], "remote_configured")
            self.assertEqual(brief_rem_json["container"]["remote_host"], "gpu-server")
            self.assertEqual(brief_rem_json["container"]["remote_dir"], "/data/my projects/exp 01")
            brief_rem_txt = _run([sys.executable, str(lint_tool), "--brief"], cwd=proj).stdout
            self.assertIn("模式=remote-ssh", brief_rem_txt)
            self.assertIn("gpu-server", brief_rem_txt)
            self.assertIn("/data/my projects/exp 01", brief_rem_txt)

            # 3) remote_docker.py --dry-run（5 个原位子命令、POSIX shlex.quote 转义、无文件同步子命令）与 fail-closed 配置校验
            for forbidden_sub in ("sync-up", "sync-down"):
                self.assertNotEqual(_run([sys.executable, str(rtool), forbidden_sub], cwd=proj).returncode, 0)

            st_dry = _run([sys.executable, str(rtool), "status", "--dry-run"], cwd=proj)
            self.assertEqual(st_dry.returncode, 0, msg=st_dry.stdout + st_dry.stderr)
            self.assertIn("ssh -o ConnectTimeout=10 -- gpu-server", st_dry.stdout)
            self.assertIn("'/data/my projects/exp 01'", st_dry.stdout)
            self.assertIn("docker compose -f .docker/compose.yml ps", st_dry.stdout)

            comp_dry = _run([sys.executable, str(rtool), "compose", "--dry-run", "--", "up", "-d"], cwd=proj)
            self.assertEqual(comp_dry.returncode, 0, msg=comp_dry.stdout + comp_dry.stderr)
            self.assertIn("docker compose -f .docker/compose.yml up -d", comp_dry.stdout)

            exec_dry = _run(
                [sys.executable, str(rtool), "exec", "--dry-run", "--", "python", "src/run.py", "--msg", "hello world; rm -rf /"],
                cwd=proj,
            )
            self.assertEqual(exec_dry.returncode, 0, msg=exec_dry.stdout + exec_dry.stderr)
            self.assertIn("exec -T box python src/run.py --msg 'hello world; rm -rf /'", exec_dry.stdout)

            bg_dry = _run(
                [sys.executable, str(rtool), "run-bg", "--name", "train_01", "--dry-run", "--", "python", "src/train.py"],
                cwd=proj,
            )
            self.assertEqual(bg_dry.returncode, 0, msg=bg_dry.stdout + bg_dry.stderr)
            self.assertIn("setsid", bg_dry.stdout)
            self.assertIn("train_01.log", bg_dry.stdout)
            self.assertIn("train_01.pid", bg_dry.stdout)
            self.assertIn("train_01.exit", bg_dry.stdout)
            self.assertIn("logs --job train_01", bg_dry.stdout)

            ps_dry = _run([sys.executable, str(rtool), "ps", "--dry-run"], cwd=proj)
            self.assertEqual(ps_dry.returncode, 0, msg=ps_dry.stdout + ps_dry.stderr)
            self.assertIn("remote-jobs", ps_dry.stdout)
            self.assertIn("kill -0", ps_dry.stdout)

            kill_dry = _run([sys.executable, str(rtool), "kill", "--name", "train_01", "--signal", "TERM", "--dry-run"], cwd=proj)
            self.assertEqual(kill_dry.returncode, 0, msg=kill_dry.stdout + kill_dry.stderr)
            self.assertIn("train_01.pid", kill_dry.stdout)
            self.assertIn("kill -s TERM", kill_dry.stdout)
            self.assertIn('-"$pid"', kill_dry.stdout)

            fetch_dry = _run([sys.executable, str(rtool), "fetch", "deliverables/fig1.png", "--dry-run"], cwd=proj)
            self.assertEqual(fetch_dry.returncode, 0, msg=fetch_dry.stdout + fetch_dry.stderr)
            self.assertIn("scp -o ConnectTimeout=10 --", fetch_dry.stdout)
            self.assertNotIn(" -r ", fetch_dry.stdout)
            self.assertIn("remote-fetch", fetch_dry.stdout)
            self.assertIn("fig1.png", fetch_dry.stdout)

            # fetch 非法路径（绝对路径、穿越、目录、通配符、--out 越界）均 fail-closed 阻断
            for bad_fetch_args in (
                ["fetch", "/etc/passwd", "--dry-run"],
                ["fetch", "../escape.txt", "--dry-run"],
                ["fetch", "deliverables/", "--dry-run"],
                ["fetch", "deliverables/*.png", "--dry-run"],
                ["fetch", "deliverables/a.png", "--out", "../outside.png", "--dry-run"],
            ):
                self.assertNotEqual(_run([sys.executable, str(rtool), *bad_fetch_args], cwd=proj).returncode, 0, msg=bad_fetch_args)

            logs_job_dry = _run([sys.executable, str(rtool), "logs", "--job", "train_01", "--tail", "40", "--dry-run"], cwd=proj)
            self.assertEqual(logs_job_dry.returncode, 0, msg=logs_job_dry.stdout + logs_job_dry.stderr)
            self.assertIn("tail -n 40 .ai-tmp/remote-jobs/train_01.log", logs_job_dry.stdout)

            logs_svc_dry = _run([sys.executable, str(rtool), "logs", "--service", "box", "--tail", "25", "--dry-run"], cwd=proj)
            self.assertEqual(logs_svc_dry.returncode, 0, msg=logs_svc_dry.stdout + logs_svc_dry.stderr)
            self.assertIn("docker compose -f .docker/compose.yml logs --tail 25 box", logs_svc_dry.stdout)

            # 非法任务名 / 缺失配置 / 内联密码 / 危险 SSH 选项均 fail-closed 阻断
            self.assertNotEqual(
                _run([sys.executable, str(rtool), "run-bg", "--name", "../evil", "--dry-run", "--", "echo", "hi"], cwd=proj).returncode,
                0,
            )
            for bad_env in (
                "DOCKER_TARGET=remote-ssh\n",
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=root:secret@10.0.0.1\nREMOTE_PROJECT_DIR=/data/p\n",
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-server\nREMOTE_PROJECT_DIR=/data/p\nREMOTE_SSH_OPTS=-o ProxyCommand=sh\n",
            ):
                docker_env.write_text(bad_env, encoding="utf-8")
                self.assertNotEqual(_run([sys.executable, str(rtool), "status", "--dry-run"], cwd=proj).returncode, 0)

            # 4) hook_remote_guard.py 经由底座 ai_src/hook_bus.py pre-bash 调度：remote-ssh 精准阻断、local 静默放行
            docker_env.write_text(
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-server\nREMOTE_PROJECT_DIR=/data/p\n",
                encoding="utf-8",
            )
            for blocked_cmd in (
                "docker context use my-remote",
                "docker compose -f .docker/compose.yml exec box python src/run.py",
                "docker compose -f .docker/compose.yml up -d",
                "docker compose -f .docker/compose.yml build",
                "docker compose -f .docker/compose.yml run --rm box echo hi",
                "docker compose -f .docker/compose.yml stop",
                "docker compose -f .docker/compose.yml start",
                "docker compose -f .docker/compose.yml restart box",
                "docker compose -f .docker/compose.yml rm -f box",
                "docker compose -f .docker/compose.yml pull",
                "docker compose -f .docker/compose.yml create",
                "docker-compose down",
                "docker-compose stop",
                'bash -ec "docker compose up"',
                "(docker compose up)",
            ):
                res_blk = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", blocked_cmd], cwd=proj)
                self.assertEqual(res_blk.returncode, 2, msg=f"remote-ssh 下应阻断 {blocked_cmd!r}: {res_blk.stdout}\n{res_blk.stderr}")
                self.assertIn("[BLOCK]", res_blk.stderr)

            for allowed_cmd in (
                "python ai_plugins/remote-docker/scripts/remote_docker.py exec -- python src/run.py",
                "ssh gpu-server \"cd /data/p && docker compose -f .docker/compose.yml ps\"",
                "docker context ls",
                "docker compose -f .docker/compose.yml ps",
                "docker compose -f .docker/compose.yml config",
                "docker compose -f .docker/compose.yml logs --tail 20 box",
                "python ai_src/lint.py --brief",
            ):
                res_ok = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", allowed_cmd], cwd=proj)
                self.assertEqual(res_ok.returncode, 0, msg=f"remote-ssh 下应放行 {allowed_cmd!r}: {res_ok.stdout}\n{res_ok.stderr}")

            # 切回 local（或删除 .docker/.env）：护栏静默放行本地 docker compose 命令
            for local_env in ("DOCKER_TARGET=local\n", None):
                if local_env is None:
                    docker_env.unlink(missing_ok=True)
                else:
                    docker_env.write_text(local_env, encoding="utf-8")
                self.assertEqual(
                    _run([sys.executable, str(bus_p), "pre-bash", "--cmd", "docker compose -f .docker/compose.yml exec box python src/run.py"], cwd=proj).returncode,
                    0,
                )
                self.assertEqual(
                    _run([sys.executable, str(bus_p), "pre-bash", "--cmd", "docker context use my-remote"], cwd=proj).returncode,
                    0,
                )

    def test_plugin_tx_rollback_and_cli_docker_guidance(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import cli as kit_cli
        from scripts.kit import plugins as kit_plugins

        _, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "tx_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "tx_proj", "--plugins", "none"]).returncode,
                0,
            )

            # 1) install_plugin 在 sync 失败（缺失 # KIT:BOX-BASE-IMAGE 标记）时完整回滚全部宿主机状态
            compose_p = proj / ".docker" / "compose.yml"
            orig_compose = compose_p.read_text(encoding="utf-8")
            compose_p.write_text(
                orig_compose.replace("# KIT:BOX-BASE-IMAGE BEGIN\n", "").replace("# KIT:BOX-BASE-IMAGE END\n", ""),
                encoding="utf-8",
                newline="\n",
            )
            snap_broken_compose = _snapshot_tree(proj)
            with self.assertRaises(ValueError) as sync_fail_cm:
                kit_plugins.install_plugin(proj, "report-cn")
            self.assertIn("KIT:BOX-BASE-IMAGE", str(sync_fail_cm.exception))
            self.assertEqual(_snapshot_tree(proj), snap_broken_compose)
            self.assertFalse((proj / "ai_plugins" / "report-cn").exists())
            self.assertFalse((proj / ".agents" / "skills" / "report-cn").exists())
            self.assertFalse((proj / "ai_docs" / "topics" / "specification-技术报告写作与自检规范.md").exists())
            compose_p.write_text(orig_compose, encoding="utf-8", newline="\n")

            # 2) install_plugin 在清单落盘阶段异常时同样完整回滚
            snap_before_inst = _snapshot_tree(proj)
            with (
                mock.patch.object(kit_plugins, "write_manifest", side_effect=RuntimeError("injected-install-err")),
                self.assertRaises(RuntimeError),
            ):
                kit_plugins.install_plugin(proj, "report-cn")
            self.assertEqual(_snapshot_tree(proj), snap_before_inst)
            self.assertFalse((proj / "ai_plugins" / "report-cn").exists())

            # 3) awkit plugin add 输出 box_base_image 与按序 Docker 构建/重建指引
            add_out = io.StringIO()
            add_err = io.StringIO()
            with (
                mock.patch.object(kit_cli.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(kit_cli, "_docker_image_present", return_value=False),
                contextlib.redirect_stdout(add_out),
                contextlib.redirect_stderr(add_err),
            ):
                add_rc = kit_cli.main(["plugin", "add", "report-cn", "--dest", str(proj)])
            self.assertEqual(add_rc, 0, msg=add_out.getvalue() + add_err.getvalue())
            add_txt = add_out.getvalue()
            self.assertIn(f"box_base_image=common-ai-report:{series}", add_txt)
            self.assertIn("[INFO] 容器生效下一步:", add_txt)
            self.assertIn(
                "docker compose -f .docker/compose.yml --profile base build base-image && "
                "docker compose -f .docker/compose.yml --profile base build report-base",
                add_txt,
            )
            self.assertIn("docker compose -f .docker/compose.yml up -d --build", add_txt)

            # 4) remove_plugin 在同步后写清单异常时完整回滚（含 ai_plugins/<id> 与 <id>.new）
            pending_new = proj / "ai_plugins" / "report-cn.new"
            pending_new.mkdir(parents=True)
            (pending_new / "pending.txt").write_text("keep-on-rollback\n", encoding="utf-8")
            snap_before_rm = _snapshot_tree(proj)
            with (
                mock.patch.object(kit_plugins, "write_manifest", side_effect=RuntimeError("injected-remove-err")),
                self.assertRaises(RuntimeError),
            ):
                kit_plugins.remove_plugin(proj, "report-cn")
            self.assertEqual(_snapshot_tree(proj), snap_before_rm)
            self.assertTrue((proj / "ai_plugins" / "report-cn" / "plugin.json").is_file())
            self.assertTrue((pending_new / "pending.txt").is_file())

            # 5) awkit plugin remove 输出回退后的 box_base_image 与重建容器/锁文件提示
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(proj)])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertIn(f"box_base_image=common-ai-base:{series}", rm_res.stdout)
            self.assertIn("docker compose -f .docker/compose.yml up -d --build", rm_res.stdout)
            self.assertIn("requirements.lock", rm_res.stdout)
            self.assertFalse((proj / "ai_plugins" / "report-cn").exists())
            self.assertFalse(pending_new.exists())

    def test_host_mode_hook_guard_and_plugin_cli_adaptation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) hook_guard.py 经由 hook_bus.py 自适应：--no-docker 放行本机业务 Python，仍拦截 A3 高危命令；upgrade --docker 后自动拦截
            hook_proj = tmp_dir / "host_hooks_proj"
            init_h = _awkit(
                ["init", "--dest", str(hook_proj), "--name", "host_hooks_proj", "--no-docker", "--plugins", "agent-hooks"]
            )
            self.assertEqual(init_h.returncode, 0, msg=init_h.stdout + init_h.stderr)
            self.assertFalse((hook_proj / ".docker").exists())

            bus_p = hook_proj / "ai_src" / "hook_bus.py"
            for allowed_py in (
                "python src/run.py",
                "python -m src.app",
                'python -c "import src.app"',
            ):
                ok_r = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", allowed_py], cwd=hook_proj)
                self.assertEqual(
                    ok_r.returncode,
                    0,
                    msg=f"--no-docker 本机模式应放行 {allowed_py!r}: {ok_r.stdout}\n{ok_r.stderr}",
                )

            for blocked_a3 in (
                "git push --force",
                "rm -rf src/",
                "echo x > AGENTS.md",
            ):
                blk_r = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", blocked_a3], cwd=hook_proj)
                self.assertEqual(
                    blk_r.returncode,
                    2,
                    msg=f"--no-docker 本机模式仍应阻断高危命令 {blocked_a3!r}: {blk_r.stdout}\n{blk_r.stderr}",
                )
                self.assertIn("[BLOCK]", blk_r.stderr)

            # 升级启用 Docker 后，hook_guard.py 立即自动恢复拦截宿主机 python src/run.py
            up_h = _awkit(["upgrade", "--dest", str(hook_proj), "--docker"])
            self.assertEqual(up_h.returncode, 0, msg=up_h.stdout + up_h.stderr)
            self.assertTrue((hook_proj / ".docker" / "compose.yml").is_file())
            for now_blocked_py in (
                "python src/run.py",
                "python -m src.app",
                'python -c "import src.app"',
            ):
                blk_py = _run([sys.executable, str(bus_p), "pre-bash", "--cmd", now_blocked_py], cwd=hook_proj)
                self.assertEqual(
                    blk_py.returncode,
                    2,
                    msg=f"upgrade --docker 后应自动阻断 {now_blocked_py!r}: {blk_py.stdout}\n{blk_py.stderr}",
                )
                self.assertIn("[BLOCK]", blk_py.stderr)

            # 2) --no-docker 项目执行 awkit plugin add / remove (sci-compute, report-cn, remote-docker)：
            #    不创建 .docker/，输出本机模式指引且卸载无 Docker 重建提示
            pcli_proj = tmp_dir / "host_plugin_cli_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(pcli_proj), "--name", "host_plugin_cli_proj", "--no-docker", "--plugins", "none"]).returncode,
                0,
            )
            self.assertFalse((pcli_proj / ".docker").exists())

            add_sci = _awkit(["plugin", "add", "sci-compute", "--dest", str(pcli_proj)])
            self.assertEqual(add_sci.returncode, 0, msg=add_sci.stdout + add_sci.stderr)
            self.assertFalse((pcli_proj / ".docker").exists())
            self.assertIn("pip install -r ai_plugins/sci-compute/requirements.txt", add_sci.stdout)
            self.assertNotIn("docker compose", add_sci.stdout)

            add_rep = _awkit(["plugin", "add", "report-cn", "--dest", str(pcli_proj)])
            self.assertEqual(add_rep.returncode, 0, msg=add_rep.stdout + add_rep.stderr)
            self.assertFalse((pcli_proj / ".docker").exists())
            self.assertIn("awkit upgrade --dest . --docker", add_rep.stdout)
            self.assertNotIn("docker compose", add_rep.stdout)

            add_rem = _awkit(["plugin", "add", "remote-docker", "--dest", str(pcli_proj)])
            self.assertEqual(add_rem.returncode, 0, msg=add_rem.stdout + add_rem.stderr)
            self.assertFalse((pcli_proj / ".docker").exists())
            self.assertIn("awkit upgrade --dest . --docker", add_rem.stdout)
            self.assertNotIn("docker compose", add_rem.stdout)

            lint_installed = _run([sys.executable, str(pcli_proj / "ai_src" / "lint.py"), "--json"], cwd=pcli_proj)
            self.assertEqual(lint_installed.returncode, 0, msg=lint_installed.stdout + lint_installed.stderr)
            installed_lint_data = json.loads(lint_installed.stdout)
            self.assertTrue(installed_lint_data["ok"], msg=installed_lint_data)
            self.assertEqual(installed_lint_data["issues"], [], msg=installed_lint_data)
            self.assertEqual(installed_lint_data["warnings"], [], msg=installed_lint_data)

            for pid in ("sci-compute", "report-cn", "remote-docker"):
                rm_res = _awkit(["plugin", "remove", pid, "--dest", str(pcli_proj)])
                self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
                self.assertFalse((pcli_proj / ".docker").exists())
                self.assertNotIn("docker compose", rm_res.stdout)
                self.assertNotIn("up -d --build", rm_res.stdout)

            lint_pcli = _run([sys.executable, str(pcli_proj / "ai_src" / "lint.py"), "--json"], cwd=pcli_proj)
            self.assertEqual(lint_pcli.returncode, 0, msg=lint_pcli.stdout + lint_pcli.stderr)
            pcli_lint_data = json.loads(lint_pcli.stdout)
            self.assertTrue(pcli_lint_data["ok"], msg=pcli_lint_data)
            self.assertEqual(pcli_lint_data["issues"], [], msg=pcli_lint_data)
            self.assertEqual(_awkit(["check", "--dest", str(pcli_proj)]).returncode, 0)

    def test_vscode_devcontainer_plugin_setup_merge_and_check(self) -> None:
        """vscode-devcontainer 插件：方案 B 默认卷名、安全合并/fail-closed 回滚、Linux 卷 chown 与缺失覆写告警。"""
        rem_skill = (PLUGINS_DIR / "remote-docker" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Remote-SSH", rem_skill)
        self.assertIn("Reopen in Container", rem_skill)

        val_res = _awkit(["plugin", "validate", str(PLUGINS_DIR / "vscode-devcontainer"), "--json"])
        self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
        self.assertTrue(json.loads(val_res.stdout)["ok"])

        setup_mod = _load_module(
            "test_setup_devcontainer",
            PLUGINS_DIR / "vscode-devcontainer" / "scripts" / "setup_devcontainer.py",
        )

        # 1) 方案 B 默认卷名：root/Windows -> awkit_vscode_server；非 root -> awkit_vscode_server_<uid>
        self.assertEqual(setup_mod.resolve_default_volume_name(0), "awkit_vscode_server")
        self.assertEqual(setup_mod.resolve_default_volume_name(1000), "awkit_vscode_server_1000")
        self.assertEqual(setup_mod.resolve_default_volume_name(1000, "custom_vol"), "custom_vol")
        with self.assertRaises(setup_mod.SetupError):
            setup_mod.resolve_default_volume_name(0, "bad vol name!")

        # 2) compose.override.yml 纯标准库安全合并、幂等与 fail-closed 拦截
        created_yml, st_c = setup_mod.merge_compose_override_text(None, "awkit_vscode_server_1000")
        self.assertEqual(st_c, "created")
        self.assertIn("awkit_vscode_server_1000:/tmp/.vscode-server", created_yml)
        self.assertIn("external: true", created_yml)

        idem_yml, st_i = setup_mod.merge_compose_override_text(created_yml, "awkit_vscode_server_1000")
        self.assertEqual(st_i, "unchanged")
        self.assertEqual(idem_yml, created_yml)

        custom_gpu_yml = (
            "services:\n"
            "  box:\n"
            "    networks: [sandbox_net]\n"
            "    deploy:\n"
            "      resources:\n"
            "        reservations:\n"
            "          devices:\n"
            "            - capabilities: [gpu]\n"
            "    volumes:\n"
            "      - /etc/passwd:/etc/passwd:ro\n"
            "\n"
            "networks:\n"
            "  sandbox_net:\n"
            "    internal: true\n"
        )
        merged_yml, st_m = setup_mod.merge_compose_override_text(custom_gpu_yml, "awkit_vscode_server_1000")
        self.assertEqual(st_m, "merged")
        self.assertIn("- /etc/passwd:/etc/passwd:ro", merged_yml)
        self.assertIn("- awkit_vscode_server_1000:/tmp/.vscode-server", merged_yml)
        self.assertIn("networks:\n  sandbox_net:", merged_yml)
        self.assertIn("volumes:\n  awkit_vscode_server_1000:\n    external: true", merged_yml)

        # 冲突目标挂载 / 流式 volumes / YAML 锚点 / Tab 缩进必须 fail-closed
        with self.assertRaises(setup_mod.SetupError):
            setup_mod.merge_compose_override_text(created_yml, "other_vol")
        with self.assertRaises(setup_mod.SetupError):
            setup_mod.merge_compose_override_text("services:\n  box:\n    volumes: [a:/b]\n", "awkit_vscode_server")
        with self.assertRaises(setup_mod.SetupError):
            setup_mod.merge_compose_override_text("x-common: &base\nservices:\n  box:\n    <<: *base\n", "awkit_vscode_server")
        with self.assertRaises(setup_mod.SetupError):
            setup_mod.merge_compose_override_text("services:\n\tbox:\n\t\tvolumes:\n", "awkit_vscode_server")

        # 3) devcontainer.json 生成与安全保留已有扩展
        new_dc, dc_st = setup_mod.merge_devcontainer_json(None, "Demo Project")
        self.assertEqual(dc_st, "created")
        dc_obj = json.loads(new_dc)
        self.assertEqual(dc_obj["dockerComposeFile"], ["../.docker/compose.yml", "../.docker/compose.override.yml"])
        self.assertEqual(dc_obj["customizations"]["vscode"]["settings"]["python.defaultInterpreterPath"], "/usr/local/bin/python")

        existing_dc = json.dumps(
            {
                "name": "Custom",
                "dockerComposeFile": ["../.docker/compose.yml"],
                "service": "box",
                "customizations": {"vscode": {"extensions": ["ms-python.python"]}},
            }
        )
        upd_dc, upd_st = setup_mod.merge_devcontainer_json(existing_dc, "Ignored")
        self.assertEqual(upd_st, "updated")
        upd_obj = json.loads(upd_dc)
        self.assertEqual(upd_obj["name"], "Custom")
        self.assertEqual(upd_obj["customizations"]["vscode"]["extensions"], ["ms-python.python"])
        self.assertIn("../.docker/compose.override.yml", upd_obj["dockerComposeFile"])
        _, idem_dc_st = setup_mod.merge_devcontainer_json(upd_dc, "Ignored")
        self.assertEqual(idem_dc_st, "unchanged")

        # 4) 项目集成：安装插件不污染根目录；缺 compose.override.yml 时 lint 告警；mock docker 验证 Linux chown 与校验回滚
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "devc_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "devc_proj", "--plugins", "vscode-devcontainer", "--devcontainer"]).returncode,
                0,
            )
            self.assertFalse((proj / ".docker" / "compose.override.yml").exists())
            lint_tool = proj / "ai_src" / "lint.py"

            # --devcontainer 默认仅引用 compose.yml，此时零告警
            clean_lint = json.loads(_run([sys.executable, str(lint_tool), "--json"], cwd=proj).stdout)
            self.assertTrue(clean_lint["ok"], msg=clean_lint)
            self.assertEqual(clean_lint["warnings"], [], msg=clean_lint)

            # 模拟从 Git 克隆带 compose.override.yml 引用的 devcontainer.json 但本机未初始化 -> check_devcontainer 发出告警
            dc_p = proj / ".devcontainer" / "devcontainer.json"
            dc_p.write_text(upd_dc, encoding="utf-8", newline="\n")
            warn_lint = json.loads(_run([sys.executable, str(lint_tool), "--json"], cwd=proj).stdout)
            self.assertTrue(warn_lint["ok"], msg=warn_lint)
            self.assertTrue(
                any("compose.override.yml" in w and "setup_devcontainer.py" in w for w in warn_lint["warnings"]),
                msg=warn_lint["warnings"],
            )

            # 模拟 Linux HOST_UID=1000 + HOST_GID=1000，测试 setup_devcontainer.py 完整链路（含本机镜像 chown）
            env_p = proj / ".docker" / ".env"
            env_p.write_text(env_p.read_text(encoding="utf-8") + "\nHOST_UID=1000\nHOST_GID=1000\n", encoding="utf-8")

            recorded_cmds: list[list[str]] = []
            created_vols: set[str] = set()

            def _mock_docker_run(cmd, **kwargs):
                recorded_cmds.append(list(cmd))
                if cmd[1:3] == ["compose", "-f"] and "config" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[1:3] == ["volume", "inspect"]:
                    vname = cmd[3]
                    return subprocess.CompletedProcess(cmd, 0 if vname in created_vols else 1, stdout="", stderr="")
                if cmd[1:3] == ["volume", "create"]:
                    created_vols.add(cmd[3])
                    return subprocess.CompletedProcess(cmd, 0, stdout=cmd[3], stderr="")
                if cmd[1:3] == ["image", "inspect"]:
                    return subprocess.CompletedProcess(cmd, 0 if cmd[3] == "common-ai-base:1" else 1, stdout="[]", stderr="")
                if cmd[1] == "run":
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unexpected")

            buf = io.StringIO()
            with mock.patch.object(setup_mod.shutil, "which", return_value="docker"), mock.patch.object(
                setup_mod.subprocess, "run", side_effect=_mock_docker_run
            ), contextlib.redirect_stdout(buf):
                rc = setup_mod.main(["--root", str(proj), "--json"])
            self.assertEqual(rc, 0, msg=buf.getvalue())
            res_obj = json.loads(buf.getvalue())
            self.assertTrue(res_obj["ok"])
            self.assertEqual(res_obj["volume_name"], "awkit_vscode_server_1000")
            self.assertIn("chowned(1000:1000 via common-ai-base:1)", res_obj["chown_status"])
            self.assertTrue(
                any(
                    c[1] == "run" and "awkit_vscode_server_1000:/target" in c and "common-ai-base:1" in c and "1000:1000" in c
                    for c in recorded_cmds
                ),
                msg=recorded_cmds,
            )
            self.assertFalse(any("alpine" in " ".join(c) for c in recorded_cmds), msg=recorded_cmds)
            self.assertTrue((proj / ".docker" / "compose.override.yml").is_file())

            # 初始化后 --check 返回 0，且 lint.py 零告警
            chk_buf = io.StringIO()
            with mock.patch.object(setup_mod.shutil, "which", return_value="docker"), mock.patch.object(
                setup_mod.subprocess, "run", side_effect=_mock_docker_run
            ), contextlib.redirect_stdout(chk_buf):
                self.assertEqual(setup_mod.main(["--root", str(proj), "--check", "--json"]), 0, msg=chk_buf.getvalue())
            after_lint = json.loads(_run([sys.executable, str(lint_tool), "--json"], cwd=proj).stdout)
            self.assertEqual(after_lint["warnings"], [], msg=after_lint["warnings"])

            # 校验失败回滚：docker compose config -q 返回非零时，不修改原 compose.override.yml
            ov_p = proj / ".docker" / "compose.override.yml"
            ov_p.write_text("services:\n  box:\n    ports:\n      - '8080:8080'\n", encoding="utf-8")
            orig_ov = ov_p.read_text(encoding="utf-8")

            def _mock_fail_config(cmd, **kwargs):
                if cmd[1:3] == ["compose", "-f"] and "config" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="invalid compose syntax")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            err_buf = io.StringIO()
            with mock.patch.object(setup_mod.shutil, "which", return_value="docker"), mock.patch.object(
                setup_mod.subprocess, "run", side_effect=_mock_fail_config
            ), contextlib.redirect_stderr(err_buf):
                self.assertEqual(setup_mod.main(["--root", str(proj)]), 1)
            self.assertEqual(ov_p.read_text(encoding="utf-8"), orig_ov)
            self.assertFalse((proj / ".docker" / ".compose.override.validate.tmp.yml").exists())

            # --no-docker 项目直接报错拒绝
            nd_proj = tmp_dir / "nd_devc"
            self.assertEqual(
                _awkit(["init", "--dest", str(nd_proj), "--name", "nd_devc", "--no-docker", "--plugins", "vscode-devcontainer"]).returncode,
                0,
            )
            nd_res = _run(
                [sys.executable, str(nd_proj / "ai_plugins" / "vscode-devcontainer" / "scripts" / "setup_devcontainer.py"), "--root", str(nd_proj)],
                cwd=nd_proj,
            )
            self.assertEqual(nd_res.returncode, 1)


if __name__ == "__main__":
    unittest.main()
