FROM {{BASE_IMAGE}}

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# 1. 本项目增量系统软件（编辑 .docker/apt-packages.txt，空清单自动跳过；兼容 CRLF）
COPY apt-packages.txt /tmp/apt-packages.txt
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    pkgs=$(tr -d '\r' < /tmp/apt-packages.txt | grep -vE '^\s*(#|$)' || true); \
    if [ -n "$pkgs" ]; then \
      apt-get update && apt-get install -y --no-install-recommends $pkgs; \
    fi; \
    rm -f /tmp/apt-packages.txt

# 2. 本项目增量 Python 包（存在 requirements.lock 时以其为版本约束并补装 requirements.txt 新增包，空清单自动跳过）
COPY requirements.* /tmp/
RUN --mount=type=cache,target=/root/.cache/pip \
    PIP_EXTRA_ARGS=""; \
    if [ -n "${PIP_INDEX_URL}" ]; then PIP_EXTRA_ARGS="-i ${PIP_INDEX_URL}"; fi; \
    if [ -f /tmp/requirements.lock ]; then \
      tr -d '\r' < /tmp/requirements.lock > /tmp/requirements.lock.clean && \
      lock_pkgs=$(grep -vE '^\s*(#|$)' /tmp/requirements.lock.clean || true); \
      if [ -n "$lock_pkgs" ]; then \
        pip install -r /tmp/requirements.lock.clean ${PIP_EXTRA_ARGS}; \
      fi; \
      if [ -f /tmp/requirements.txt ]; then \
        tr -d '\r' < /tmp/requirements.txt > /tmp/requirements.clean.txt && \
        txt_pkgs=$(grep -vE '^\s*(#|$)' /tmp/requirements.clean.txt || true); \
        if [ -n "$txt_pkgs" ]; then \
          pip install -r /tmp/requirements.clean.txt -c /tmp/requirements.lock.clean ${PIP_EXTRA_ARGS}; \
        fi; \
      fi; \
    elif [ -f /tmp/requirements.txt ]; then \
      tr -d '\r' < /tmp/requirements.txt > /tmp/requirements.clean.txt && \
      pkgs=$(grep -vE '^\s*(#|$)' /tmp/requirements.clean.txt || true); \
      if [ -n "$pkgs" ]; then \
        pip install -r /tmp/requirements.clean.txt ${PIP_EXTRA_ARGS}; \
      fi; \
    fi; \
    rm -f /tmp/requirements.*

# === 项目自定义安装区（特殊软件可在此追加 RUN 指令，仅影响本项目镜像） ===

WORKDIR /workspace
