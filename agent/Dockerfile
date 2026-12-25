FROM python:3.13-slim
WORKDIR /srv
COPY routing/requirements.txt ./routing-requirements.txt
RUN pip install --no-cache-dir -r routing-requirements.txt 'fastapi>=0.110,<1' 'uvicorn>=0.29,<1' 'httpx>=0.27,<1'
COPY app/pipeline/contract.py ./app/pipeline/contract.py
COPY app/pipeline/public_terms.py ./app/pipeline/public_terms.py
COPY agent/*.py ./agent/
COPY routing/*.py ./routing/
CMD ["uvicorn", "agent.app:app", "--host", "0.0.0.0", "--port", "8002"]
