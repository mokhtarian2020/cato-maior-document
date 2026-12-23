# Cato Maior Document — pipeline image (API/worker roles come in phase 1).
FROM python:3.11-slim

# tesseract + Italian data for OCR; poppler for the copied LexiCare OCR path; DejaVu for test fixtures.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-ita poppler-utils fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-dev.txt

COPY src/ ./src/
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1

RUN useradd -m -u 10001 app
USER app
ENTRYPOINT ["python", "-m", "cmdoc"]
