import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from uuid import UUID

import httpx

from .config import TRANSCRIPTION_MODEL, Settings
from .errors import PracticeError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Transcription:
    transcript: str
    model: str
    segments: list | None


def retry_after(header: str | None) -> datetime:
    now = datetime.now(UTC)
    if header:
        try:
            return now + timedelta(seconds=max(1, int(header)))
        except (ValueError, OverflowError):
            try:
                when = parsedate_to_datetime(header)
                return max(now + timedelta(seconds=1), when.replace(tzinfo=when.tzinfo or UTC))
            except (TypeError, ValueError, OverflowError):
                pass
    return now + timedelta(minutes=1)


class Supabase:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.client = client
        self.url = str(settings.supabase_url).rstrip("/")
        self.public_key = settings.supabase_public_key
        key = settings.supabase_service_role_key.get_secret_value()
        self.storage_headers = {"apikey": key}
        if key.startswith("eyJ"):
            self.storage_headers["Authorization"] = f"Bearer {key}"
        self.storage_url = f"{self.url}/storage/v1/object"
        self.bucket_path = "practice-audio"

    async def account(self, token: str) -> UUID:
        try:
            async with asyncio.timeout(8):
                response = await self.client.get(f"{self.url}/auth/v1/user", headers={
                    "apikey": self.public_key, "Authorization": f"Bearer {token}",
                })
            if response.status_code in (400, 401, 403):
                raise PracticeError("sign_in", 401)
            response.raise_for_status()
            return UUID(response.json()["id"])
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise PracticeError("auth_unavailable", 503) from exc

    async def upload(self, key: str, data: bytes, mime: str):
        try:
            async with asyncio.timeout(18):
                response = await self.client.post(
                    f"{self.storage_url}/{self.bucket_path}/{key}", content=data,
                    headers={**self.storage_headers, "Content-Type": mime, "x-upsert": "true"},
                )
                response.raise_for_status()
        except (httpx.HTTPError, TimeoutError) as exc:
            raise PracticeError("upload_failed", 503) from exc

    async def download(self, key: str) -> bytes:
        try:
            async with asyncio.timeout(15):
                response = await self.client.get(
                    f"{self.storage_url}/authenticated/{self.bucket_path}/{key}",
                    headers=self.storage_headers,
                )
            if response.status_code in (400, 404):
                missing = response.status_code == 404
                if not missing:
                    try:
                        missing = str(response.json().get("statusCode")) == "404"
                    except (ValueError, AttributeError):
                        pass
                if missing:
                    raise PracticeError("audio_expired", 410)
            response.raise_for_status()
            return response.content
        except (httpx.HTTPError, TimeoutError) as exc:
            raise PracticeError("provider_error", 503) from exc

    async def remove(self, key: str):
        async with asyncio.timeout(10):
            response = await self.client.request(
                "DELETE", f"{self.storage_url}/{self.bucket_path}",
                json={"prefixes": [key]}, headers=self.storage_headers,
            )
            if response.status_code != 404:
                response.raise_for_status()


class Groq:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.client = client
        self.headers = {"Authorization": f"Bearer {settings.groq_api_key.get_secret_value()}"}
        self.url = "https://api.groq.com/openai/v1"

    async def request(self, endpoint: str, **payload) -> dict:
        try:
            async with asyncio.timeout(45):
                response = await self.client.post(
                    f"{self.url}/{endpoint}", headers=self.headers, **payload,
                )
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise PracticeError("provider_timeout", 503) from exc
        except httpx.HTTPError as exc:
            raise PracticeError("provider_error", 503) from exc

        if response.status_code == 429:
            raise PracticeError("provider_limit", 429, retry_after(response.headers.get("retry-after")))
        if response.is_error:
            logger.info("Groq status=%s endpoint=%s", response.status_code, endpoint)
            try:
                code = response.json().get("error", {}).get("code")
            except (ValueError, AttributeError):
                code = None
            if response.status_code in (401, 403, 404) or code in {
                "model_not_found", "model_decommissioned", "model_permission_denied",
            }:
                raise PracticeError("model_unavailable", 503, datetime.now(UTC) + timedelta(minutes=5))
            raise PracticeError("provider_error", 503)
        try:
            return response.json()
        except ValueError as exc:
            raise PracticeError("provider_error", 503) from exc

    async def transcribe(self, audio: bytes, filename: str, mime: str) -> Transcription:
        result = await self.request(
            "audio/transcriptions",
            data={"model": TRANSCRIPTION_MODEL, "language": "en", "response_format": "verbose_json",
                  "temperature": "0"},
            files={"file": (filename, audio, mime)},
        )
        try:
            return Transcription(result["text"].strip(), TRANSCRIPTION_MODEL, result.get("segments"))
        except (KeyError, TypeError, AttributeError) as exc:
            raise PracticeError("provider_error", 503) from exc

    async def evaluate(self, payload: dict) -> str:
        result = await self.request("chat/completions", json=payload)
        try:
            choice = result["choices"][0]
            if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
                raise ValueError("Incomplete response")
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("Missing content")
            return content
        except (IndexError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise PracticeError("invalid_feedback", 502) from exc
