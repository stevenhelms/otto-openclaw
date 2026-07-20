# syntax=docker/dockerfile:1.7
#
# Runtime image for ZeroClaw tools. Installs each tool's pinned dependencies
# and provides a generic entrypoint that runs a tool by directory name:
#
#     docker build -f docker/Dockerfile -t zeroclaw-tools .
#     docker run --rm zeroclaw-tools morning_report

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install per-tool requirements first for better layer caching.
COPY tools/ ./tools/
COPY tool_registry.yaml ./

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir PyYAML \
    && find tools -name requirements.txt -exec pip install --no-cache-dir -r {} \;

# Entrypoint: first arg is the tool directory name under tools/.
# e.g. `docker run --rm zeroclaw-tools morning_report`
ENTRYPOINT ["python", "-c", "import sys, runpy; runpy.run_path(f'tools/{sys.argv[1]}/executor.py', run_name='__main__')"]
CMD ["morning_report"]
