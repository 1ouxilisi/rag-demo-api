FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8010

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# 免费档内存紧：语料索引在启动时构建，约 150MB 常驻
EXPOSE 8010

CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]