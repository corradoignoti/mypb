FROM python:3.14.7-slim

WORKDIR /app

# print output as it happens (also under `docker compose run -T` and cron),
# instead of buffering it until the process exits
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY logos/ logos/
COPY jobs/ jobs/
COPY migrations/ migrations/
COPY scripts/ scripts/

# mypb.db is not baked into the image — mount it at runtime (see docker-compose.yml).
# The same image runs the batch jobs: docker compose run --rm api python -m jobs.daily
EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "app:app"]
