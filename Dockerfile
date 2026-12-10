# CodeLens backend - for running the search API without VS Code, or on a
# server next to your code. The VS Code extension does NOT need this: it
# provisions its own Python environment.
#
#   docker build -t codelens .
#   docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD:/repos/me:ro" codelens
#   curl -X POST 127.0.0.1:8000/index -H 'Content-Type: application/json' \
#        -d '{"repo_path": "/repos/me"}'
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    CODELENS_INDEX_PATH=/data/index \
    OLLAMA_HOST=http://host.docker.internal:11434

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY backend/ backend/

# Unprivileged user; the index lives in a volume it owns.
RUN useradd --create-home --uid 10001 codelens && mkdir -p /data/index && chown -R codelens /data
USER codelens
VOLUME ["/data"]

# Inside the container the server must listen on all interfaces to be
# reachable through the port mapping. Publish it on the host's loopback only
# (-p 127.0.0.1:8000:8000): the API has no authentication and can read any
# repository mounted into the container. Requests must carry a loopback Host
# header (127.0.0.1 / localhost), which a published-to-loopback port does.
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
