# 可选容器环境（`.docker`）

本目录提供可选的统一单容器 `box` 编排（仅在启用 Docker 模式时存在）；进入容器后直接运行 [README.md](../README.md) 中的逻辑命令即可。

## 常用命令（宿主机项目根目录执行）

```bash
# 1. 新克隆后探测宿主机环境并生成/更新 .docker/.env，同时同步插件依赖与 compose 区块
awkit plugin sync

# 2. 按当前项目需要构建缺失的预置共享基础镜像（如 base / report；查看详情用 awkit docker list）
awkit docker build

# 3. 构建并启动容器（自动安装 .docker/requirements.txt 与 .docker/apt-packages.txt，含插件受管区块）
docker compose -f .docker/compose.yml up -d --build

# 4. 如需从宿主机直接向容器内执行命令
docker compose -f .docker/compose.yml exec box python src/<script>.py

# 5. 增补依赖（修改 .docker/requirements.txt 或 .docker/apt-packages.txt 后重建）并在容器内锁版本
docker compose -f .docker/compose.yml exec -T box sh -c "pip freeze > /workspace/.docker/requirements.lock"

# 6. 关闭容器 / 清理悬空旧镜像
docker compose -f .docker/compose.yml down
docker image prune -f
```

## 说明
- **预置共享基础镜像与差量依赖**：共享基础镜像由 `awkit/docker_base/catalog.json`（`base` / `report`）统一预置；`awkit plugin sync` 会根据已启用插件的 `apt` 依赖自动匹配覆盖度最高的基础镜像，仅将未被底座覆盖的差量 `apt` 包写入 `.docker/apt-packages.txt`，并将插件 Python 依赖写入 `.docker/requirements.txt`（构建镜像时若项目根目录存在 `requirements.txt` 也会自动去重合并安装）。
- **本机私有配置**：`.docker/.env`（已 `.gitignore`）顶部自带格式说明；需直连官方源时将 `APT_MIRROR=` 与 `PIP_INDEX_URL=` 置空。
- **挂载与覆写**：项目根目录映射至 `/workspace`（并静态只读挂载宿主机字体目录）；局部覆写可放 `.docker/compose.override.yml`（不入库）。如需只读挂载 `reference/`，可在 `.docker/compose.yml` 中取消对应注释。
