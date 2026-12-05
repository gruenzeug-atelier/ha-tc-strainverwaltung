FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi uvicorn qrcode pillow
WORKDIR /app
COPY main.py index.html run.sh /app/
RUN chmod +x /app/run.sh
CMD ["/app/run.sh"]
