FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

# rasterio needs expat, which the slim image leaves out.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

# Dependencies first, so that code changes do not reinstall them. Test tools are left out.
COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY backend/ backend/
COPY digital_twin/ digital_twin/
COPY experiments/ experiments/
COPY scripts/ scripts/
COPY data/ data/
COPY results/ results/

# .run holds the control file shared with the node simulator.
RUN useradd --uid 1000 --create-home civictwin \
    && mkdir -p .run && chown -R civictwin data results .run && chmod 1777 .run
USER civictwin

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
