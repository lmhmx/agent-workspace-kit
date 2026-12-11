FROM {{BASE_IMAGE}}

ARG APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# 1. 本项目增量系统软件（编辑 .docker/apt-packages.txt，空清单自动跳过；兼容 CRLF）
COPY apt-packages.txt /tmp/apt-packages.txt
RUN pkgs=$(tr -d '\r' < /tmp/apt-packages.txt | grep -vE '^\s*(#|$)' || true); \
    if [ -n "$pkgs" ]; then \
      apt-get update && apt-get install -y --no-install-recommends $pkgs && rm -rf /var/lib/apt/lists/*; \
    fi; \
    rm -f /tmp/apt-packages.txt

# 2. 本项目增量 Python 包（编辑 .docker/requirements.txt，空清单自动跳过；兼容 CRLF）
COPY requirements.txt /tmp/requirements.txt
RUN tr -d '\r' < /tmp/requirements.txt > /tmp/requirements.clean.txt && \
    pkgs=$(grep -vE '^\s*(#|$)' /tmp/requirements.clean.txt || true); \
    if [ -n "$pkgs" ]; then \
      PIP_EXTRA_ARGS=""; \
      if [ -n "${PIP_INDEX_URL}" ]; then PIP_EXTRA_ARGS="-i ${PIP_INDEX_URL}"; fi; \
      pip install --no-cache-dir -r /tmp/requirements.clean.txt ${PIP_EXTRA_ARGS}; \
    fi; \
    rm -f /tmp/requirements.txt /tmp/requirements.clean.txt

# === 项目自定义安装区（特殊软件可在此追加 RUN 指令，仅影响本项目镜像） ===

WORKDIR /workspace
