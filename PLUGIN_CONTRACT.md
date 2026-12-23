# Plugin Contract v1（插件开发与接入规范）

> 本规范定义 `agent-workspace-kit` 采用的 **VS Code 风格自包含插件契约（Plugin Contract v1，`schema_version: 1`）**，同时适用于仓库内置插件（`plugins/<id>/`）与任意第三方即插即用插件（Drop-in Plugins）。

---

## 1. 设计理念与核心约束

1. **混合模式与洁净项目根**：
   - 内置插件随 `awkit` 包分发，项目只需在 `.awkit/config.json` 的 `enabled_plugins` 声明启用；本地自定义插件与单文件覆写按需位于 `.awkit/plugins/<id>/`，不污染业务目录。容器编排与依赖统一放至 `.docker/compose.yml`、`.docker/requirements.txt` 与 `.docker/apt-packages.txt`。
2. **对 `AGENTS.md` 与 `.gitignore` 零侵入**：
   - 插件不得向 `AGENTS.md` 注入段落，也不自动改写 `.gitignore`。
3. **懒加载按需激活（Lazy Activation）**：
   - `awkit brief` 动态输出 `[已启用插件 (N)]` 单行触发索引（`- <id>: <when> -> awkit plugin show <id>`）。
   - `awkit plugin sync` 自动同步 `.docker/` 依赖与编排、缺失种子及 `.docker/.env`（可选 `--skills` 导出 `.agents/skills/<id>/SKILL.md`）。
4. **单文件定制覆写与项目级默认参数**：
   - 通过 `awkit plugin export <id> <rel_file>` 可将内置插件单文件导出至 `.awkit/plugins/<id>/<rel_file>` 进行定制覆写（禁止导出 `plugin.json`，以防与内置插件 ID 冲突）。
   - 配置职责严格分离：`.awkit/config.json` 的 `options` / `options.<check_name>` 专用于 `awkit lint` 质检参数；`plugins.<id>` 专用于 `awkit run` 注入 `AWKIT_PLUGIN_ID` 与 `AWKIT_PLUGIN_CONFIG_JSON` 环境变量（遵循 **CLI 显式参数 > `plugins.<id>` 默认值 > 脚本内置默认值**）；跨脚本统一使用 `-o / --out` 与 `--json`。
5. **宿主机纯标准库与跨平台**：所有在宿主机执行的插件脚本（`checks`、`tools`）必须仅依赖 Python 3.11+ 标准库，显式声明 UTF-8 / `utf-8-sig` 读写。

---

## 2. `plugin.json` 完整契约（`schema_version: 1`）

```json
{
  "schema_version": 1,
  "id": "my-plugin",
  "name": "示例插件展示名",
  "version": "0.1.0",
  "requires_kit": ">=0.2.0",
  "description": "一句话说明本插件的职责与能力边界",
  "activation": {
    "when": "一句话触发条件，说明 AI 何时应激活并阅读本插件 SKILL.md。",
    "skill": "SKILL.md"
  },
  "contributions": {
    "checks": {
      "dir": "checks",
      "enable": ["my_check"],
      "on_demand": [],
      "default_options": {}
    },
    "tools": [
      {
        "scenario": "使用场景（一句话）",
        "script": "scripts/my_tool.py",
        "summary": "脚本职责一句话说明",
        "usage": "awkit run my-plugin my_tool -- --help"
      }
    ],
    "docker": {
      "base_image": "common-ai-custom:1",
      "base_from": "base",
      "base_dockerfile": "docker/Dockerfile.custom",
      "base_context": "docker",
      "requirements_file": "requirements.txt",
      "apt_packages_file": "apt-packages.txt",
      "needs_host_fonts": false,
      "requires_docker": false
    },
    "workspace_seeds": {
      "seed/config.json": "docs/dev/my_config.json"
    }
  }
}
```

### 四项可选扩展点（`contributions`）

1. **`checks`**：`dir`、`enable`、`on_demand`、`default_options`。检查模块使用 `from awkit.lint_checks import LintContext`，不得重名为保留模块 `governance`。
2. **`tools`**：对象数组，每项包含 `scenario`、`script`、`summary`、`usage`。由 `awkit run --list` 汇总并由 `awkit run <plugin> <tool> -- [args...]` 调度（同一插件内各脚本文件名 stem 不得重复）。
3. **`docker`**：`requirements_file` 固定为 `"requirements.txt"`、`apt_packages_file` 固定为 `"apt-packages.txt"`；可选声明 `base_image`、`base_from`（支持多插件沿同一无环 `base_from` 链线性派生，互非祖先的分叉多 `base_image` 将触发冲突校验）、`base_dockerfile`、`base_context`、`needs_host_fonts`、`requires_docker`（默认 `false`，为 `true` 时表示插件依赖 `.docker/` 容器编排）。
4. **`workspace_seeds`**：`{"<插件内相对源路径>": "<项目根相对目标路径>"}`，仅在目标文件不存在时复制。

---

## 3. 快速创建第三方插件

```bash
# 生成脚手架或直接安装至项目 .awkit/plugins/<id>/
awkit plugin new secret-guard --dest . --with-check --with-tool --with-docker
awkit plugin new secret-guard --dest /path/to/my_proj --with-check --with-tool --install

# 校验与接入
awkit plugin validate ./secret-guard
awkit plugin add ./secret-guard --dest /path/to/my_proj
awkit lint --dest /path/to/my_proj --only secret_guard
```
