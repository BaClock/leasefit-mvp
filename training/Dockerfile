FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 TOKENIZERS_PARALLELISM=false
WORKDIR /workspace
COPY training/requirements.txt /tmp/training-requirements.txt
RUN pip install --no-cache-dir torch==2.6.0 --index-url https://download.pytorch.org/whl/cu124 \
    && pip install --no-cache-dir -r /tmp/training-requirements.txt
COPY training/requirements.lock /tmp/training-requirements.lock
RUN pip install --no-cache-dir -r /tmp/training-requirements.lock && pip check
ENTRYPOINT ["python", "scripts/semantic_train.py"]
