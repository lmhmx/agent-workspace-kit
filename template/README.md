# {{PROJECT_NAME}}

基于原生 Docker Compose 沙箱与 `AGENTS.md` 规范搭建的多 AI 协作项目。

> **AI 操作规范入口**：参与本项目的任何 AI 工具开始任务前，必须先完整阅读 [AGENTS.md](AGENTS.md) 并严格遵守其中的全部操作规范、容器约定与交接流程。

## 快速上手（常用命令）

在项目根目录运行：

```powershell
# 1. 开工状态快照与治理门禁（宿主机直跑，纯标准库）
python ai_src/lint.py --brief
python ai_src/lint.py --only governance
python ai_src/lint.py --install-hook

# 2. 首次构建共享基础镜像并启动本项目容器（若启用 report-cn 则追加构建 report-base）
docker compose --profile base build base-image
docker compose up -d

# 3. 在容器内执行业务脚本与全量质检
docker compose exec box python src/<script>.py
docker compose exec box python ai_src/lint.py
docker compose exec box python ai_src/lint.py --json

# 4. 增补依赖（写入 .docker/requirements.txt 或 apt-packages.txt 后重建）并锁版本
docker compose up -d --build
docker compose exec -T box pip freeze > .docker/requirements.lock

# 5. 关闭容器（项目文件完整保留）
docker compose down
```

## 质检、容器边界与可选能力包

- **质检与升级清单**：`ai_src/lint_checks/` 与 `ai_docs/lint_config.json` 可自由定制；`ai_docs/.kit-manifest.json` 记录模板基线与受管文件哈希。
- **容器与只读边界**：`reference/` 以 `:ro` 只读挂载至 `/workspace/reference`；本机临时编排覆写可放 `compose.override.yml`（Docker Compose 原生自动加载，已 `.gitignore`）。
- **可选能力包**：`parallel`（多会话任务卡）与 `changelog`（结构化分级日志）为可选能力包，需要时可通过 `upgrade_project.py --add-pack parallel,changelog` 按需启用。

如需进一步加固容器（零外网出站或按需降权），可在根目录新建 `compose.override.yml`：

```yaml
services:
  box:
    networks: [sandbox_net]
    # cap_drop: ["ALL"]   # Linux 下 HOST_UID 与宿主机一致时可按需开启
networks:
  sandbox_net: { internal: true }
```

## 人类如何参与与定制规则

### 四类文件所有权与维护分工

| 所有权类别 | 典型文件 | 谁来维护 | 升级行为 |
|---|---|---|---|
| **模板受管 🔒** | `AGENTS.md` Part A、`lint.py`、`check_governance.py`、能力包受管脚本 | 模板上游（通过 `lint_config.json` 调参） | 升级自动更新；本地修改冲突生成 `.new` |
| **项目自有 ✏️** | `src/`、`docs/`、`AGENTS.md` Part B（含 `[U]`）、`decisions.md`、自建 `check_*.py`、`TOOLS.md` 自定义区 | 人类与项目 AI | 模板升级永久保留 |
| **种子文件** | `lint_config.json`、能力包规范文档（`topics/specification-*.md`） | 初始化后移交项目 | 升级不覆盖，按项目需要自由演进 |
| **机器生成区** | `ai_docs/.kit-manifest.json`（及可选 `changelog.md`） | 脚本自动生成 | 禁止手工编辑；由升级脚本/工具维护 |

### 定制提示

1. **加长期规矩**：直接在 `AGENTS.md` **B2** 追加 `- [U] 你的规则`（优先级高于 Part A，A3 安全红线除外）。
2. **个人本地覆写**：仅本机生效的偏好可写 `AGENTS.local.md`（已 `.gitignore`）；若使用 `CLAUDE.local.md`，请配合 `--bridges claude` 生成 `CLAUDE.md`，确保 Claude Code 仍加载 `AGENTS.md`。
3. **调质检开关或词表**：编辑 `ai_docs/lint_config.json`。
4. **开工提示词**：`请先阅读 AGENTS.md 并运行 python ai_src/lint.py --brief，确认状态后按 B1 下一步开展 <任务描述>。`
