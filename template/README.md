# {{PROJECT_TITLE}}

> {{PROJECT_DESC}}

## 项目概况
- **项目名称**：`{{PROJECT_NAME}}`
- **目标**：待补充
- **非目标 / 边界**：本目录不存放生产级机密数据。
- **技术栈**：待补充

## 当前进展
<!-- 人 / AI 协作区：AI 在阶段收工时覆盖更新最近完成、验证结论与阻塞；无需改动「项目概况」与「未来规划与当前任务」。 -->
- **当前阶段**：初始化完成，待开展首批任务
- **最近完成与验证结论**：通过模板完成项目初始化（容器服务 `box`），基线治理自检待运行。
- **当前有效交付件**：尚无业务交付件。
- **阻塞 / 待决**：无阻塞；按需启动容器并补充项目约定。

## 未来规划与当前任务
<!-- 人类主导区：在此排期与下达推进方向；AI 按此顺序执行，可提建议但不得擅自改写优先级或删除未完成项。内容变长后可下沉至 docs/roadmap.md 并在此留链接。 -->
### 当前聚焦
- [ ] 明确首批任务目标与验收标准

### 后续规划
- [ ] 待补充

## 快速开始
- **环境准备**：默认使用 `.docker/` 容器沙箱（`--no-docker` 模式使用项目独立 `.venv` / `conda`）；详见 [ai_docs/WORKSPACE.md](ai_docs/WORKSPACE.md)。
- **运行方式**：`docker compose -f .docker/compose.yml exec box python src/<script>.py`（本机模式：`python src/<script>.py`）
- **状态快照与体检**：`python ai_src/lint.py --brief` | `python ai_src/lint.py`

## 目录结构
- `src/`：正式源码
- `docs/`：正式文档（长规划/设计可放此处）
- `reference/`：外部原始只读参考资料（Docker 下 `:ro`）
- `deliverables/`：当前阶段交付产物（正式冻结交付按需建 `handover/`）
- `AGENTS.md`：AI 通用规则与本项目操作规范
- `ai_docs/`、`ai_src/`、`ai_plugins/`：AI 协作文档/配置、治理脚本与自包含插件
- `.docker/`：Docker 容器编排与本机私有 `.env`（`--no-docker` 模式不生成）

---
> **AI 协作与工作区工具**：AI 执行规范见 [AGENTS.md](AGENTS.md)；Docker 容器、插件与 `awkit` 运维速查见 [ai_docs/WORKSPACE.md](ai_docs/WORKSPACE.md)。
