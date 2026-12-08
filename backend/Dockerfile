FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY training ./training
COPY artifacts ./artifacts
COPY tests ./tests
COPY scripts ./scripts
COPY migrations ./migrations
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini

EXPOSE 8000

# Apply migrations before starting. Render's free instance type silently skips
# `preDeployCommand`, so the image must migrate itself; the command is
# idempotent and safe to run on every start.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]