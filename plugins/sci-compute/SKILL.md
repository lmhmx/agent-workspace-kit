---
name: sci-compute
description: "科学计算、数值仿真、数据分析与 300 DPI 科研绘图工作流（自动装配 NumPy/SciPy/Pandas/Matplotlib 容器依赖）。Use when running scientific computing, numerical simulations, data analysis, or generating publication-grade figures."
---

# 科学计算与科研绘图工作流（sci-compute）

开展数值计算、基准实验或绘制科研插图时遵循以下规范；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

## 1. 依赖装配与执行环境

本插件通过 `requirements.txt` 声明 NumPy / SciPy / Pandas / Matplotlib / Seaborn / Plotly / SymPy / OpenPyXL / Jupyter 基础包，`awkit plugin sync` 会自动将其合并到 `.docker/requirements.txt` 插件区块。

- **Docker 模式（默认，存在 `.docker/compose.yml`）**：
  - `.docker/Dockerfile` 自动收集并装入 `box` 服务镜像；首次添加本插件后重建并启动容器，所有数值计算与绘图脚本一律在容器内执行（遵循 B5，严禁在宿主机直跑 `src/` 业务 Python）：
    ```bash
    docker compose -f .docker/compose.yml up -d --build
    docker compose -f .docker/compose.yml exec box python src/simulate.py
    ```
- **本机无容器模式（`--no-docker`）**：
  - 在项目独立虚拟环境（`.venv` / `conda`）中运行 `awkit plugin deps --install` 一键安装插件依赖（或运行 `awkit plugin deps -o requirements.txt` 导出受管依赖清单），然后直接执行 `python src/simulate.py`（禁止污染全局 Python 环境）。

## 2. 基线数据同源与轻量溯源

- 所有关键数值计算结果、消融指标与实验基线必须固化至结构化数据文件（如 `results/*.json` 或 `results/*.csv`），记录参数配置与随机种子。
- 科研插图脚本与下游报告/表格必须读取同一份结构化数据源，禁止在绘图脚本或文档中硬编码手工抄录数字。
- **按需轻量溯源（`_meta`）**：重要基准 `results/*.json` 可按需运行 `provenance` 工具在顶层写入生成时间、来源脚本、Git 提交与输入文件 SHA-256，便于日后撰写报告或复核数据时溯源核账：
  ```bash
  # 为已有 JSON 结果写入/刷新 _meta
  awkit run sci-compute provenance -- stamp results/exp1.json --script src/sim.py --param dt=0.01 --inputs data/case.csv
  # 核查 results/ 下各结果文件的溯源与代码/输入新鲜度
  awkit run sci-compute provenance -- inspect
  ```
- 过程缓存（`*.npy`、`*.npz`、`*.h5`、`*.mat`、`*.parquet`、`*.pkl`）已由项目根目录 `.gitignore` 统一忽略，中间草稿统一输出至 `.awkit/tmp/`。

## 3. 300 DPI 科研绘图与无头后端规范

- **无头后端**：容器内无 GUI 环境，所有 Matplotlib 脚本在 `import matplotlib.pyplot` 之前必须显式声明：
  ```python
  import matplotlib
  matplotlib.use("Agg")
  ```
- **分辨率与版面字号**：正式出版/报告插图统一输出 `dpi=300`；采用紧凑画布并适当放大字号，保证缩至正文版心宽度后坐标轴、刻度与图例等效字号 ≥ 8–9 pt。
- **视觉洁净**：坐标轴标签、标题与图例必须使用规范中文或领域标准物理量/符号（含单位），彻底清除代码变量名、裸下划线（如 `loss_val`）与内部实验代号。
- **视觉抽检**：生成关键插图后须打开图像核查文字重叠、图例遮挡、坐标截断与色盲友好配色，不得仅凭脚本退出码 0 判通过。
