FROM python:3.11-slim
# Chromium renders the A4 PDF (headless --print-to-pdf); fonts keep the PDF identical to the dashboard
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-inter tzdata \
    && rm -rf /var/lib/apt/lists/*
ENV CHROME_PATH=/usr/bin/chromium TZ=Australia/Sydney PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY insight_engine ./insight_engine
COPY config ./config
COPY data ./data
COPY validation ./validation
RUN useradd -m insight && mkdir -p out && chown -R insight /app
USER insight
CMD ["python", "-m", "insight_engine", "serve", "--port", "8080"]
