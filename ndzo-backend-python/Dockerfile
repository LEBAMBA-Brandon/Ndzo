# --- Étape 1 : préparer les modèles ----------------------------------------
# torch et transformers (lourds) ne servent qu'à convertir Opus-MT : ils
# restent dans cette étape et n'alourdissent pas l'image finale.
FROM python:3.12-slim AS models
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir "ctranslate2>=4.0" transformers sentencepiece faster-whisper
COPY scripts/convert_mt_model.py /convert_mt_model.py
RUN python /convert_mt_model.py --output /out/opus-mt-en-fr
# small.en : modèle retenu au benchmark. base.en : secours si le VPS ralentit.
RUN python -c "from faster_whisper import download_model; \
[download_model(m, output_dir=f'/out/whisper-{m}') for m in ('small.en', 'base.en')]" \
    && rm -rf /out/*/.cache

# --- Étape 2 : le serveur ----------------------------------------------------
FROM python:3.12-slim
WORKDIR /app
RUN useradd --create-home ndzo
# Modèles inclus dans l'image : aucun téléchargement au démarrage, donc aucune
# dépendance à Hugging Face le jour de l'événement.
COPY --from=models /out /opt/ndzo-models
ENV MODELS_DIR=/opt/ndzo-models MT_MODEL_DIR=/opt/ndzo-models/opus-mt-en-fr
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir ".[local]"
USER ndzo
EXPOSE 8000
# /health ne répond qu'une fois les modèles chargés (voir lifespan dans main.py).
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
