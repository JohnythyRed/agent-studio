# Agent Studio code sandbox: runs agents' code without network access, apart from the app.
FROM node:22-slim AS node

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt
COPY server.py /app/server.py
# The server starts as root only to give every workspace its own unprivileged user and switch each run to it.
CMD ["python", "/app/server.py"]
