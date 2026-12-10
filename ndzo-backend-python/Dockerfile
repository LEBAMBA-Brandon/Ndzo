FROM python:3.12-slim
WORKDIR /app
RUN useradd --create-home ndzo \
    && mkdir -p /models \
    && chown ndzo:ndzo /models
# EXTRAS=local embarque faster-whisper et CTranslate2 ; EXTRAS="" pour une
# image légère qui n'utilise que des API externes.
ARG EXTRAS=local
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir ".${EXTRAS:+[$EXTRAS]}"
USER ndzo
ENV HF_HOME=/models/hf
VOLUME ["/models"]
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
