FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home worker

WORKDIR /app/audio_worker

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py normalize.py .

USER worker
EXPOSE 8080
CMD ["python", "main.py"]
