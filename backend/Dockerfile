FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY worker.py ./worker.py
ENV PYTHONPATH=/app
ENV REDIS_URL=redis://redis:6379/0
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
