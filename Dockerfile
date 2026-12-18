FROM registry.access.redhat.com/ubi9/python-312
WORKDIR /opt/app-root/src
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cgs cgs
COPY tools tools
COPY web web
COPY config config
ENV PYTHONUNBUFFERED=1
CMD ["uvicorn", "cgs.api:app", "--host", "127.0.0.1", "--port", "8080"]
