#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin Contract v1 自定义插件脚手架生成器（纯标准库，Level 3 领域编排层）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import common, plugin_schema, plugin_sync
from .common import COMPOSE_REL, CONFIG_REL, PROJECT_PLUGINS_REL

PLUGIN_ID_RE = plugin_schema.PLUGIN_ID_RE


def scaffold_new_plugin(
    plugin_id: str,
    dest: Path,
    *,
    name: str = "",
    with_check: bool = False,
    with_tool: bool = False,
    with_docker: bool = False,
    install: bool = False,
) -> dict[str, Any]:
    """生成开箱即用的自定义插件骨架；支持 --install 直接落盘至项目 .awkit/plugins/<id>/。"""
    pid = plugin_id.strip()
    if not PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID {plugin_id!r}（须匹配 {PLUGIN_ID_RE.pattern}）")

    dest_res = dest.resolve()
    if not dest_res.is_dir():
        raise ValueError(f"目标目录不存在: {dest_res}")

    is_project = (dest_res / CONFIG_REL).is_file() or (dest_res / COMPOSE_REL).is_file()
    if install and not is_project:
        raise ValueError(
            f"--install 仅支持在派生项目根目录使用（未检测到 {CONFIG_REL} 或 {COMPOSE_REL}）: {dest_res}"
        )

    target_dir = (dest_res / PROJECT_PLUGINS_REL / pid) if install else (dest_res / pid)
    if target_dir.exists():
        raise ValueError(f"目标插件目录已存在: {target_dir}")

    safe_id = pid.replace("-", "_")
    check_name = f"{safe_id}_check" if safe_id == "governance" else safe_id
    display_name = name.strip() if name and name.strip() else pid
    when_text = f"执行与 {display_name}（{pid}）相关的任务时触发。"

    contributions: dict[str, Any] = {}
    if with_check:
        contributions["checks"] = {
            "dir": "checks",
            "enable": [check_name],
            "default_options": {},
        }
    if with_tool:
        contributions["tools"] = [
            {
                "scenario": f"运行 {display_name} 示例工具脚本",
                "script": f"scripts/{safe_id}.py",
                "summary": f"{display_name} 示例 CLI 工具（支持 -o/--out 与 --json）",
                "usage": f"awkit run {pid} {safe_id} -- --help",
            }
        ]
    if with_docker:
        contributions["docker"] = {
            "requirements_file": "requirements.txt",
            "needs_host_fonts": False,
        }

    manifest_obj: dict[str, Any] = {
        "schema_version": 1,
        "id": pid,
        "name": display_name,
        "version": "0.1.0",
        "requires_kit": f">={common.parse_kit_version()}",
        "description": f"{display_name} 自定义插件",
        "activation": {"when": when_text, "skill": "SKILL.md"},
    }
    if contributions:
        manifest_obj["contributions"] = contributions

    skill_lines = [
        "---",
        f"name: {pid}",
        f'description: "{when_text.replace(chr(34), chr(92) + chr(34))}"',
        "---",
        "",
        f"# {display_name}（{pid}）",
        "",
        f"- 触发时机：{when_text}",
    ]
    if with_check:
        skill_lines.append(f"- 质检模块：`{check_name}`（`awkit lint --only {check_name}`）")
    if with_tool:
        skill_lines.append(f"- 工具脚本：`awkit run {pid} {safe_id} -- --json`")
    if with_docker:
        skill_lines.append("- Docker 依赖：`requirements.txt`（`awkit plugin sync` 自动合并至 `.docker/requirements.txt`）")

    created_files: list[str] = []
    target_dir.mkdir(parents=True, exist_ok=True)
    pj_path = target_dir / "plugin.json"
    pj_path.write_text(json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    created_files.append("plugin.json")

    sk_path = target_dir / "SKILL.md"
    sk_path.write_text("\n".join(skill_lines) + "\n", encoding="utf-8", newline="\n")
    created_files.append("SKILL.md")

    if with_check:
        chk_fp = target_dir / "checks" / f"check_{safe_id}.py"
        chk_fp.parent.mkdir(parents=True, exist_ok=True)
        chk_fp.write_text(
            "#!/usr/bin/env python3\n"
            "# -*- coding: utf-8 -*-\n"
            f'"""{display_name} 自定义质检模块。"""\n'
            "from __future__ import annotations\n\n"
            "from awkit.lint_checks import LintContext\n\n"
            f'NAME = "{check_name}"\n'
            f'DESCRIPTION = "{display_name} 自定义检查"\n\n\n'
            "def run(ctx: LintContext) -> tuple[list[str], list[str]]:\n"
            "    return [], []\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append(f"checks/check_{safe_id}.py")

    if with_tool:
        tool_fp = target_dir / "scripts" / f"{safe_id}.py"
        tool_fp.parent.mkdir(parents=True, exist_ok=True)
        tool_fp.write_text(
            "#!/usr/bin/env python3\n"
            "# -*- coding: utf-8 -*-\n"
            f'"""{display_name} 示例插件工具（纯标准库，遵循 -o/--out 与 --json 公约）。"""\n'
            "from __future__ import annotations\n\n"
            "import argparse\n"
            "import json\n"
            "from pathlib import Path\n\n"
            "try:\n"
            "    from awkit.plugin_sdk import get_project_root, load_plugin_config\n"
            "except ImportError:\n"
            "    import os\n\n"
            "    def get_project_root(*, script_file=None):\n"
            '        env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()\n'
            "        return Path(env_root).resolve() if env_root and Path(env_root).is_dir() else Path.cwd()\n\n"
            "    def load_plugin_config() -> dict:\n"
            '        raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()\n'
            "        if not raw:\n"
            "            return {}\n"
            "        try:\n"
            "            data = json.loads(raw)\n"
            "            return data if isinstance(data, dict) else {}\n"
            "        except json.JSONDecodeError:\n"
            "            return {}\n\n\n"
            "def main() -> int:\n"
            f'    ap = argparse.ArgumentParser(description="{display_name} 工具")\n'
            '    ap.add_argument("-o", "--out", type=Path, default=None, help="可选：输出文件路径")\n'
            '    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")\n'
            "    args = ap.parse_args()\n"
            "    payload = {\n"
            '        "ok": True,\n'
            f'        "plugin": "{pid}",\n'
            '        "project_root": str(get_project_root(script_file=__file__)),\n'
            '        "config": load_plugin_config(),\n'
            "    }\n"
            "    text = json.dumps(payload, ensure_ascii=False, indent=2)\n"
            "    if args.out is not None:\n"
            "        args.out.parent.mkdir(parents=True, exist_ok=True)\n"
            '        args.out.write_text(text + "\\n", encoding="utf-8", newline="\\n")\n'
            "    if args.json:\n"
            "        print(text)\n"
            "    else:\n"
            f'        print(f"[OK] {pid} tool executed (root={{payload[\'project_root\']}})")\n'
            "    return 0\n\n\n"
            'if __name__ == "__main__":\n'
            "    raise SystemExit(main())\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append(f"scripts/{safe_id}.py")

    if with_docker:
        req_fp = target_dir / "requirements.txt"
        req_fp.write_text(f"# {pid} 增量 Python 依赖\n", encoding="utf-8", newline="\n")
        created_files.append("requirements.txt")

    sync_res: dict[str, Any] | None = None
    if install:
        try:
            eff_ver = common.parse_kit_version()
        except Exception:
            eff_ver = None
        sync_res = plugin_sync.sync_plugins(
            dest_res,
            builtin_plugins_dir=common.PLUGINS_DIR,
            kit_version=eff_ver,
            sync_skills=False,
        )
        sync_res["errors"] = plugin_sync.flatten_sync_errors(sync_res.get("errors"))
        if sync_res["errors"]:
            raise RuntimeError("插件安装后同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return {
        "plugin_id": pid,
        "plugin_dir": str(target_dir),
        "installed": install,
        "files": created_files,
        "sync": sync_res,
    }
