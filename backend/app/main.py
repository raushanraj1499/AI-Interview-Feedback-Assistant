import asyncio
import hashlib
import logging
import math
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
import httpx
from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, model_validator
from starlette.datastructures import Headers, MutableHeaders, UploadFile
from starlette.exceptions import HTTPException

from . import limits
from .config import AUDIO_BYTES, AUDIO_SECONDS, ROOT, TRANSCRIPT_BYTES, Settings
from .errors import PracticeError, error_details
from .media import inspect_audio
from .repository import Repository, init_connection
from .services import Groq, Supabase
from .worker import Worker

logger = logging.getLogger(__name__)
Topic = Literal["Python", "SQL", "APIs", "Systems"]
Difficulty = Literal["Foundational", "Intermediate", "Advanced"]
Revision = Annotated[int, Field(ge=1, le=2147483647)]


class Submission(BaseModel):
    submission_key: UUID
    question_id: str | None = Field(None, max_length=64)
    parent_id: UUID | None = None
    follow_up_revision: Revision | None = None
    follow_up_index: int | None = Field(None, ge=0, le=1)
    repeat_attempt_id: UUID | None = None

    @model_validator(mode="after")
    def one_prompt(self):
        fields = (self.parent_id, self.follow_up_revision, self.follow_up_index)
        if self.repeat_attempt_id and self.question_id is None and all(value is None for value in fields):
            return self
        if self.repeat_attempt_id is not None:
            raise ValueError("Provide one question or a saved attempt")
        if self.question_id and all(value is None for value in fields):
            return self
        if self.question_id is None and all(value is not None for value in fields):
            return self
        raise ValueError("Provide one question or an evaluation follow-up")


class TranscriptEdit(BaseModel):
    transcript: str = Field(max_length=TRANSCRIPT_BYTES)
    base_revision: Revision


class EvaluationRequest(BaseModel):
    revision: Revision


class APIGuards:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        upload = scope["path"] == "/api/attempts" and scope["method"] == "POST"
        max_body = AUDIO_BYTES + 32_768 if upload else 32_768
        code = "audio_size" if upload else "invalid_request"
        size = 0

        async def bounded_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > max_body:
                raise PracticeError(code, 413)
            return message

        async def protected_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdecimal() and int(declared) > max_body:
            await problem(PracticeError(code, 413))(scope, receive, protected_send)
            return
        await self.app(scope, bounded_receive, protected_send)


def problem(error: PracticeError):
    headers = {}
    if error.retry_at:
        headers["Retry-After"] = str(max(0, math.ceil((error.retry_at - datetime.now(UTC)).total_seconds())))
    return JSONResponse(jsonable_encoder(error_details(error.code, error.retry_at)), error.status, headers=headers)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=8)) as client:
        async with asyncpg.create_pool(
            settings.database_url.get_secret_value(), min_size=2, max_size=8,
            init=init_connection, server_settings={"search_path": "interview,public"},
            command_timeout=12,
        ) as pool:
            if not await pool.fetchval("select to_regclass('interview.questions') is not null"):
                raise RuntimeError("Apply the database migration and seed before starting the app")
            app.state.settings = settings
            app.state.repo = Repository(pool, settings)
            app.state.storage = Supabase(settings, client)
            app.state.upload_slots = asyncio.Semaphore(3)
            app.state.worker = Worker(app.state.repo, app.state.storage, Groq(settings, client))
            async with asyncio.TaskGroup() as tasks:
                worker = tasks.create_task(app.state.worker.run())
                try:
                    yield
                finally:
                    worker.cancel()


app = FastAPI(title="Interview Room", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(APIGuards)


@app.exception_handler(PracticeError)
async def practice_error_handler(_request, error):
    return problem(error)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request, _error):
    return problem(PracticeError("invalid_request", 422))


@app.exception_handler(asyncpg.PostgresError)
async def database_error_handler(_request, error):
    logger.warning("Database operation failed type=%s", type(error).__name__)
    return problem(PracticeError("provider_error", 503))


async def signed_in(request: Request):
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "bearer" or not token or len(token) > 8192:
        raise PracticeError("sign_in", 401)
    return await request.app.state.storage.account(token)


Account = Annotated[UUID, Depends(signed_in)]


@app.get("/api/config")
async def public_config(request: Request):
    settings = request.app.state.settings
    return {
        "supabase_url": str(settings.supabase_url).rstrip("/"),
        "supabase_public_key": settings.supabase_public_key,
        "audio_bytes": AUDIO_BYTES,
        "audio_seconds": AUDIO_SECONDS,
        "transcript_bytes": TRANSCRIPT_BYTES,
    }


@app.get("/api/health")
async def health(request: Request):
    await request.app.state.repo.pool.fetchval("select 1")
    return {"status": "ok"}


@app.get("/api/questions")
async def list_questions(request: Request, _owner: Account, topic: Topic | None = None,
                         difficulty: Difficulty | None = None):
    return await request.app.state.repo.questions(topic, difficulty)


@app.post("/api/attempts", status_code=202)
async def submit(request: Request, owner: Account):
    state = request.app.state
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise PracticeError("invalid_request", 415)
    if state.upload_slots.locked():
        raise PracticeError("too_many_requests", 429, datetime.now(UTC) + timedelta(seconds=5))
    async with state.upload_slots:
        try:
            async with request.form(max_files=1, max_fields=5, max_part_size=8192) as form:
                fields = {key: value for key, value in form.items() if key in Submission.model_fields}
                ref = Submission.model_validate(fields)
                upload = form.get("audio")
                if not isinstance(upload, UploadFile):
                    raise PracticeError("invalid_audio", 415)
                content = await upload.read(AUDIO_BYTES + 1)
        except (ValidationError, HTTPException) as exc:
            raise PracticeError("invalid_request", 422) from exc
        if len(content) > AUDIO_BYTES:
            raise PracticeError("audio_size", 413)
        digest = hashlib.sha256(ref.model_dump_json().encode())
        digest.update(content)
        fingerprint = digest.digest()
        existing = await state.repo.submission(owner, ref.submission_key)
        if existing:
            if existing["submission_fingerprint"] != fingerprint:
                raise PracticeError("submission_conflict")
            attempt_id = existing["id"]
            if existing["state"] == "uploading":
                await limits.throttle(state.repo.pool, "http_upload", owner, 8, 36)
        else:
            await limits.throttle(state.repo.pool, "http_upload", owner, 8, 36)
            audio = await asyncio.to_thread(inspect_audio, content)
            attempt_id = await state.repo.reserve_upload(owner, ref, fingerprint, audio)
        if not existing or existing["state"] == "uploading":
            await state.repo.store_upload(owner, attempt_id, content, state.storage)
            state.worker.wake.set()
    return await state.repo.attempt(owner, attempt_id)


@app.get("/api/attempts/{attempt_id}")
async def get_attempt(request: Request, owner: Account, attempt_id: UUID,
                      evaluation_revision: Annotated[int | None, Query(ge=1, le=2147483647)] = None):
    return await request.app.state.repo.attempt(owner, attempt_id, evaluation_revision)


@app.put("/api/attempts/{attempt_id}/transcript")
async def edit_transcript(request: Request, owner: Account, attempt_id: UUID, edit: TranscriptEdit):
    text = edit.transcript.strip()
    if len(text.encode()) > TRANSCRIPT_BYTES:
        raise PracticeError("transcript_size", 422)
    if not any(character.isalpha() for character in text) or "\x00" in text:
        raise PracticeError("transcript_required", 422)
    repo = request.app.state.repo
    await repo.save_transcript(owner, attempt_id, text, edit.base_revision)
    return await repo.attempt(owner, attempt_id)


@app.post("/api/attempts/{attempt_id}/evaluate", status_code=202)
async def evaluate(request: Request, owner: Account, attempt_id: UUID, body: EvaluationRequest):
    state = request.app.state
    await state.repo.evaluate(owner, attempt_id, body.revision)
    state.worker.wake.set()
    return await state.repo.attempt(owner, attempt_id)


@app.post("/api/attempts/{attempt_id}/retry", status_code=202)
async def retry(request: Request, owner: Account, attempt_id: UUID):
    state = request.app.state
    await state.repo.attempt(owner, attempt_id)
    await limits.throttle(state.repo.pool, "http_retry", owner, 6, 36)
    await state.repo.retry(owner, attempt_id)
    state.worker.wake.set()
    return await state.repo.attempt(owner, attempt_id)


@app.delete("/api/attempts/{attempt_id}", status_code=204)
async def delete_attempt(request: Request, owner: Account, attempt_id: UUID):
    await request.app.state.repo.delete(owner, attempt_id)
    request.app.state.worker.wake.set()
    return Response(status_code=204)


def filter_dates(date_from, date_to):
    if date_to == date.max or (date_from and date_to and date_from > date_to):
        raise PracticeError("invalid_request", 422)
    start = datetime.combine(date_from, time.min, UTC) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, UTC) if date_to else None
    return start, end


@app.get("/api/attempts")
async def history(request: Request, owner: Account, topic: Topic | None = None,
                  date_from: date | None = None, date_to: date | None = None,
                  before: datetime | None = None, before_id: UUID | None = None,
                  size: Annotated[int, Query(ge=1, le=50)] = 20):
    if (before is None) != (before_id is None) or (before is not None and before.tzinfo is None):
        raise PracticeError("invalid_request", 422)
    return await request.app.state.repo.history(
        owner, topic, *filter_dates(date_from, date_to), size, before, before_id,
    )


@app.get("/api/dashboard")
async def dashboard(request: Request, owner: Account, topic: Topic | None = None,
                    date_from: date | None = None, date_to: date | None = None):
    return await request.app.state.repo.dashboard(owner, topic, *filter_dates(date_from, date_to))


DIST = ROOT / "frontend" / "dist"
if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
async def frontend(path: str):
    if path == "api" or path.startswith("api/") or not (DIST / "index.html").is_file():
        raise HTTPException(status_code=404)
    return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
