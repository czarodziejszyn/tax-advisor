# syntax=docker/dockerfile:1
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" \
    HF_HOME=/opt/hf

# Non-root runtime user, created first so model files can be written with the right owner directly
# (a later chown would duplicate the whole model cache into a new layer).
RUN useradd --system --uid 10001 app && mkdir -p /app/data /opt/hf && chown app /app/data /opt/hf

# EXTRAS=local installs sentence-transformers + CPU torch for local embeddings / reranking.
ARG EXTRAS=""
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project ${EXTRAS:+--extra $EXTRAS}

# Bake model weights into the image so a scale-from-zero cold start doesn't download them.
# Comma-separated Hugging Face ids, e.g. "intfloat/multilingual-e5-small,cross-encoder/mmarco-mMiniLMv2-L12-H384-v1".
ARG PRELOAD_MODELS=""
# safetensors only (repos also ship pytorch_model.bin, ONNX, OpenVINO, TF copies of the same weights).
USER app
RUN if [ -n "$PRELOAD_MODELS" ]; then \
      python -c "import sys; from huggingface_hub import snapshot_download; \
[snapshot_download(m, ignore_patterns=['*.bin', '*.onnx', 'onnx/*', 'openvino/*', '*.msgpack', '*.h5', '*.ot']) \
 for m in sys.argv[1].split(',')]" "$PRELOAD_MODELS"; \
    fi
USER root

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev ${EXTRAS:+--extra $EXTRAS}

USER app

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
