FROM python:3.12-alpine

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORTAL_HOST=0.0.0.0 \
    PORTAL_PORT=8888 \
    PORTAL_DATA_DIR=/data \
    TZ=Asia/Shanghai

COPY app.py services.example.json ./
COPY static ./static

VOLUME ["/data"]
EXPOSE 8888

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8888/api/health',timeout=2).status==200 else 1)"

CMD ["python3", "app.py"]
