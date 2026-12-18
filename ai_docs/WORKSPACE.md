# 工作区运维与协作速查

> **模板受管手册 🔒**：本文件由模板基线维护（`awkit upgrade` 自动同步）。项目本身的概况、当前进展与未来规划请看 [README.md](../README.md)，AI 通用规则与本项目操作规范请看 [AGENTS.md](../AGENTS.md)。

## 常用工作流命令（宿主机 & 容器）

在项目根目录运行：

```powershell
# 1. 开工状态快照、动态工具总清单、插件同步与治理门禁（宿主机直跑，纯标准库）
#    注：在新电脑上 git clone 后，先跑一次 --sync-plugins 可自动探测并生成本机 .docker/.env
python ai_src/lint.py --brief
python ai_src/lint.py --tools
python ai_src/lint.py --sync-plugins
python ai_src/lint.py --only governance
python ai_src/lint.py --install-hook

# 2. 首次构建共享基础镜像并启动本项目容器（自动汇总 .docker/ 与 ai_plugins/*/ 增量依赖）
docker compose -f .docker/compose.yml --profile base build base-image
docker compose -f .docker/compose.yml up -d --build

# 3. 在容器内执行业务脚本与全量质检
docker compose -f .docker/compose.yml exec box python src/<script>.py
docker compose -f .docker/compose.yml exec box python ai_src/lint.py
docker compose -f .docker/compose.yml exec box python ai_src/lint.py --json

# 4. 增补依赖（写入 .docker/requirements.txt 或 .docker/apt-packages.txt 后重建）并在容器内安全锁版本
#    提示：容器内重定向可避免 PowerShell UTF-16 编码坑；升级依赖或卸载插件前先刷新/移除旧 .docker/requirements.lock
docker compose -f .docker/compose.yml up -d --build
docker compose -f .docker/compose.yml exec -T box sh -c "pip freeze > /workspace/.docker/requirements.lock"

# 5. 关闭容器（项目文件完整保留）
docker compose -f .docker/compose.yml down

# 6. 定期清理重建后残留的悬空旧镜像（安全，不影响任何在用项目）
docker image prune -f
```

## 自包含插件体系与容器边界

### 自包含扩展插件（`ai_plugins/<id>/`）

项目支持即插即用的自包含插件，对 `AGENTS.md` 与 `ai_src/TOOLS.md` 零侵入。可通过统一 CLI 管理或新建插件，也可直接将符合契约的本地第三方插件目录放入 `ai_plugins/<id>/` 后同步：

```powershell
awkit plugin list                    # 查看可用与已安装插件
awkit plugin new <id>                # 生成自定义插件脚手架
awkit plugin add <name-or-path>      # 安装内置或本地路径插件
awkit plugin remove <id>             # 原子卸载插件并清理同步存根
awkit plugin validate <dir>          # 校验插件契约（plugin.json schema v1）
awkit plugin sync                    # 或宿主机直接运行 python ai_src/lint.py --sync-plugins
```

### 按需延迟加载与底座钩子总线

- **宿主同步与懒加载**：`python ai_src/lint.py --sync-plugins` 自动完成以下维护，AI 仅在命中触发条件时按需阅读对应 `ai_plugins/<id>/SKILL.md`：
  - 在 `.agents/skills/<id>/SKILL.md` 生成薄路由存根；
  - 更新 `.docker/compose.yml` 插件编排区块（`include:`、`box` 基础镜像与只读卷挂载）；
  - 补齐缺失的工作区种子、合并日志标签并维护 `.docker/.env`。
- **底座钩子总线**：内置 `ai_src/hook_bus.py`（共享 `ai_src/hook_utils.py`）统一分发 `session-start` / `pre-edit` / `pre-bash` / `stop` 事件并注入归一化 `_awkit` 负载至已安装插件；无钩子插件时安全放行（退出码 0），确保卸载插件不会锁死 IDE。

### 统一单容器 `box` 与只读边界

- **单一工作容器**：所有项目始终仅运行一个工作容器 `box`，由 `.docker/compose.yml` 与 `.docker/Dockerfile.dockerignore` 驱动，自动汇总 `.docker/` 与 `ai_plugins/*/{requirements.txt,apt-packages.txt}`，并由顶层 `name:` 按项目名隔离命名。
- **插件自动切底座**：安装需专用底座或宿主机字体的插件时，自动切换 `box` 基础镜像并补充只读卷挂载，无需记忆多套容器命令。
- **只读与局部覆写**：`reference/` 以 `:ro` 只读挂载至 `/workspace/reference`；临时编排覆写可放 `.docker/compose.override.yml`（通过 `-f .docker/compose.yml -f .docker/compose.override.yml` 加载，已 `.gitignore`）。

### 执行模式（Docker 本地 / 远程 / 本机无容器）

- **Docker 模式（默认）**：
  - 本机私有配置位于 `.docker/.env`（已 `.gitignore`，顶部自带完整格式说明；新克隆后运行 `python ai_src/lint.py --sync-plugins` 可自动生成），通过 `DOCKER_TARGET=local|remote-ssh` 区分执行目标；默认使用清华 TUNA APT/PyPI 镜像源，海外网络或需直连官方源时可在 `.docker/.env` 中将 `APT_MIRROR=` 与 `PIP_INDEX_URL=` 置空回退。
  - 默认 `local`（亦为远程服务器首选，直接连接服务器工作区即可零副本原位工作）。
  - 无法直连远程工作区时再启用 `DOCKER_TARGET=remote-ssh` 作为本地控制桩跨机桥接，由人类补全 `REMOTE_SSH_HOST` 与 `REMOTE_PROJECT_DIR`（以服务器文件为唯一真源，禁整仓复制同步，禁全局 `docker context use`，可按需通过 `awkit plugin list` 选用远程协作插件）。
- **本机无容器模式（`--no-docker`）**：
  - 未启用 Docker 时不生成 `.docker/` 目录，直接在项目独立虚拟环境（`.venv` / `conda`）内安装依赖（插件依赖可按需 `pip install -r ai_plugins/<id>/requirements.txt`）并运行 `python src/<script>.py` 与 `python ai_src/lint.py`。
  - 日后随时可通过 `awkit upgrade --dest . --docker` 补装容器编排并切换至 Docker 模式。

### 人类维护的统一 `.gitignore`

- 项目根目录 `.gitignore` 由人类自主维护（模板升级与插件同步脚本永不改写）。
- 默认忽略 `.ai-tmp/`、`deliverables/*`、本机私有配置及常见构建/测试/科研/LaTeX 缓存，并保持 `reference/`、`handover/` 与 `ai_docs/reports/` 入库跟踪；自定义忽略规则直接追加至文件末尾即可。

如需进一步加固容器（零外网出站或按需降权），可在 `.docker/` 新建 `.docker/compose.override.yml`：

```yaml
services:
  box:
    networks: [sandbox_net]
    # cap_drop: ["ALL"]   # Linux 下 HOST_UID 与宿主机一致时可按需开启
networks:
  sandbox_net: { internal: true }
```

## 人类如何参与与定制规则

### 五类文件所有权与维护分工

| 所有权类别 | 典型文件 | 谁来维护 | 升级行为 |
|---|---|---|---|
| **模板受管 🔒** | `AGENTS.md` Part A、`ai_docs/WORKSPACE.md`、`lint.py`、`hook_bus.py`、`hook_utils.py`、`check_governance.py`、`.docker/compose.yml`、内置 `ai_plugins/` | 模板上游（通过 `lint_config.json` 调参） | 升级自动更新；本地修改冲突生成 `.new` |
| **项目自有 ✏️** | `README.md`、`src/`、`docs/`、`.gitignore`、`AGENTS.md` Part B（含 `[U]`）、`decisions.md`、自建 `check_*.py`、`TOOLS.md` 自定义区、本地第三方 `ai_plugins/` | 人类与项目 AI | 模板升级永久保留 |
| **种子文件** | `README.md`、`lint_config.json`、插件工作区种子（如 `topics/specification-*.md`） | 初始化后移交项目 | 升级不覆盖，按项目需要自由演进 |
| **机器生成区** | `ai_docs/.kit-manifest.json`、自动同步的 `.agents/skills/<id>/SKILL.md` 存根 | 脚本自动生成 | 禁止手工编辑；由 `lint.py --sync-plugins` / `awkit` 维护 |
| **本机私有配置** | `.docker/.env`、`.docker/compose.override.yml`、`AGENTS.local.md` | 人类维护模式与连接变量（脚本仅就地合并宿主机探测项，完整保留注释与自定义键）；AI 禁直接读写 `.docker/.env` | 已 `.gitignore` 不入库；升级与插件同步保留本机内容 |

### 定制提示

1. **加长期规矩**：直接在 [AGENTS.md](../AGENTS.md) Part B **`B1`** 追加 `- [U] 你的规则`（优先级高于 Part A，A3 安全红线除外）。
2. **写规划与下指令**：直接在 [README.md](../README.md) 的「未来规划与当前任务」排期或修改「当前聚焦」，AI 仅按指令推进，不得擅改项目目标与优先级。
3. **个人本地覆写**：仅本机生效的偏好可写 `AGENTS.local.md`（已 `.gitignore`）；若使用 `CLAUDE.local.md`，请配合 `--bridges claude` 生成 `CLAUDE.md`，确保 Claude Code 仍加载 `AGENTS.md`。
4. **调质检开关、插件选项或禁用列表**：编辑 `ai_docs/lint_config.json`（支持 `enabled`、`disabled`、`targets`、`options` 与 `plugins.<id>` 覆写）。
5. **开工提示词**：`请先阅读 README.md 与 AGENTS.md 并运行 python ai_src/lint.py --brief，确认状态后按 README.md 当前聚焦开展 <任务描述>。`
