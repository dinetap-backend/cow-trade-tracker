FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cow_tracker cow_tracker
USER nobody
ENTRYPOINT ["python", "-m", "cow_tracker"]
CMD ["ingest"]
