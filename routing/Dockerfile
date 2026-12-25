FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt semantic-requirements.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.9.1 \
    && pip install --no-cache-dir -r requirements.txt -r semantic-requirements.txt 'fastapi>=0.110,<1' 'uvicorn>=0.29,<1'
ENV HF_HOME=/opt/huggingface
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', revision='e8f8c211226b894fcb81acc59f3b34ba3efd5f42', device='cpu')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY *.py ./routing/
EXPOSE 8003
CMD ["uvicorn", "routing.service:app", "--host", "0.0.0.0", "--port", "8003", "--no-access-log"]
