from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_secret: str
    token_ttl_seconds: int = 300
    session_rate_per_minute: int = 10
    max_sessions_per_ip: int = 2
    max_total_sessions: int = 50
    max_session_seconds: int = 1800
    idle_timeout_seconds: int = 30
    max_chunk_bytes: int = 16000

    # --- Moteurs du pipeline -------------------------------------------------
    # "fake" : composants de test, sans modèle (dev et CI).
    asr_engine: Literal["fake", "local", "api"] = "fake"
    mt_engine: Literal["fake", "local", "deepl"] = "fake"
    tts_engine: Literal["none", "fake"] = "none"

    # Dossier où sont rangés les modèles (volume Docker en production).
    models_dir: str = "/models"

    # Transcription locale (faster-whisper sur CPU).
    asr_model: str = "small.en"
    asr_compute_type: str = "int8"
    asr_cpu_threads: int = 0  # 0 = tous les cœurs de la machine
    asr_preview_model: str = "base.en"  # aperçu en direct ; vide = asr_model
    asr_beam_size: int = 1
    # Confiance minimale (0 = certain). Mesuré : anglais avec accent ou bruit
    # au-dessus de -0,5 ; français pris pour de l'anglais, de -0,6 à -1,4.
    asr_min_confidence: float = -0.8

    # Transcription par API compatible OpenAI (OpenAI, Groq, etc.).
    asr_api_url: str = "https://api.openai.com/v1/audio/transcriptions"
    asr_api_key: SecretStr | None = None
    asr_api_model: str = "whisper-1"

    # Traduction locale (Opus-MT converti pour CTranslate2).
    mt_model_dir: str = "/models/opus-mt-en-fr"
    mt_src_lang: str = "en"
    mt_dst_lang: str = "fr"
    mt_beam_size: int = 2
    mt_cpu_threads: int = 2

    # Traduction par l'API DeepL (clé gratuite : api-free.deepl.com).
    deepl_api_url: str = "https://api-free.deepl.com/v2/translate"
    deepl_api_key: SecretStr | None = None

    http_timeout_seconds: float = 15.0

    # --- Découpage de l'audio en phrases (détection de silence) --------------
    vad_frame_ms: int = 30
    vad_energy_threshold: int = 300  # RMS sur 16 bits, environ -40 dBFS
    vad_silence_ms: int = 600  # silence qui termine une phrase
    vad_min_speech_ms: int = 300  # en dessous, on ignore (bruit, toux)
    vad_max_segment_seconds: float = 8.0  # coupe forcée si l'orateur enchaîne

    # --- Diffusion (événement : une source, des centaines d'auditeurs) --------
    # Clé du programme de capture. Vide = envoi d'audio en diffusion désactivé.
    source_key: SecretStr | None = None
    # Salles autorisées, séparées par des virgules (ex. "ndzo,salle-b").
    broadcast_rooms: str = "ndzo"
    broadcast_src_lang: str = "en"
    broadcast_dst_lang: str = "fr"
    max_listeners: int = 1500  # tout le public peut sortir par la même IP
    listener_queue_size: int = 200  # au-delà, l'auditeur trop lent est déconnecté
    caption_history: int = 30  # sous-titres renvoyés à qui arrive en retard
    partial_captions: bool = True  # affiche le texte pendant que l'orateur parle
    max_pending_segments: int = 6  # phrases en attente de calcul avant d'en jeter
    # Adresse publique de la page, utilisée pour le QR code.
    public_base_url: str = "http://localhost:8000"

    model_config = SettingsConfigDict(env_file=".env")

    @property
    def room_names(self) -> set[str]:
        return {r.strip() for r in self.broadcast_rooms.split(",") if r.strip()}


settings = Settings()
