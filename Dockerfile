FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# Add database drivers at build time, e.g.  --build-arg EXTRAS=postgres
ARG EXTRAS=""
COPY pyproject.toml requirements.txt ./
COPY askql ./askql
RUN pip install --no-cache-dir ".[prod${EXTRAS:+,$EXTRAS}]"

# Run as an unprivileged user; /data holds SQLite files, keys, audit log
RUN useradd --system --uid 10001 app && mkdir /data && chown app /data
USER app
VOLUME /data
ENV ASKQL_DATABASE_URL=sqlite:////data/demo.db \
    ASKQL_KEYS_FILE=/data/keys.json \
    ASKQL_AUDIT_DB=/data/audit.db \
    ASKQL_POLICY_FILE=/data/policy.json \
    HOST=0.0.0.0 PORT=8000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2).status==200 else 1)"

# gthread workers: SQLite adapter and in-process cache/limiter are thread-safe.
CMD ["gunicorn", "-w", "2", "--threads", "4", "-b", "0.0.0.0:8000", "--access-logfile", "-", "askql.api:create_app()"]
