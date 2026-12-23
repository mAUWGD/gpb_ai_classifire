FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt 'fastapi>=0.110,<1' 'uvicorn>=0.29,<1'
COPY *.py ./routing/
EXPOSE 8003
CMD ["uvicorn", "routing.service:app", "--host", "0.0.0.0", "--port", "8003", "--no-access-log"]
