FROM python:3.12-slim

ENV PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends curl

RUN pip install --no-cache-dir -r requirements.txt && \
    rm -rf /root/.pip

COPY backup_operator/ backup_operator/

USER 65534:65534

ENTRYPOINT ["kopf", "run", "backup_operator/handlers.py", "--verbose"]
