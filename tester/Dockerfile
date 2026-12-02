# Agent Studio Tester: runs test scenarios against Agent Studio through its API.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TESTER_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY tester/ tester/
EXPOSE 8100
VOLUME ["/data"]
CMD ["uvicorn", "tester.main:app", "--host", "0.0.0.0", "--port", "8100"]
