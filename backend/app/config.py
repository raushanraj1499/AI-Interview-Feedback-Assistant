import base64
import binascii
import json
from pathlib import Path

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
AUDIO_BYTES = 10_000_000
AUDIO_SECONDS = 180
TRANSCRIPT_BYTES = 3200
TRANSCRIPTION_MODEL = "whisper-large-v3-turbo"
FEEDBACK_MODEL = "openai/gpt-oss-20b"
SCORING_VERSION = 1
COMPLETION_TOKENS = 1500


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True)

    supabase_url: HttpUrl
    supabase_public_key: str = Field(min_length=1)
    supabase_service_role_key: SecretStr = Field(min_length=1)
    database_url: SecretStr = Field(min_length=1)
    groq_api_key: SecretStr = Field(min_length=1)

    account_daily_recordings: int = Field(3, ge=1)
    account_daily_evaluations: int = Field(3, ge=1)
    whisper_requests_per_minute: int = Field(8, ge=1, le=9)
    whisper_requests_per_day: int = Field(80, ge=1, le=99)
    whisper_seconds_per_minute: int = Field(1440, ge=1, le=1799)
    whisper_seconds_per_day: int = Field(5760, ge=1, le=7199)
    feedback_requests_per_minute: int = Field(8, ge=1, le=9)
    feedback_requests_per_day: int = Field(80, ge=1, le=99)
    feedback_tokens_per_minute: int = Field(7600, ge=1, le=7999)
    feedback_tokens_per_day: int = Field(160000, ge=1, le=199999)
    queue_capacity: int = Field(12, ge=1, le=30)
    audio_retention_hours: int = Field(24, ge=1, le=48)

    @field_validator("supabase_public_key")
    @classmethod
    def validate_public_key(cls, key):
        if key.startswith("sb_publishable_"):
            return key
        try:
            payload = key.split(".")[1]
            role = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["role"]
        except (IndexError, KeyError, TypeError, ValueError, binascii.Error):
            role = None
        if role != "anon":
            raise ValueError("Use the Supabase publishable or legacy anon key")
        return key
