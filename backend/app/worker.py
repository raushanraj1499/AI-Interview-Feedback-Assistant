import asyncio
import logging
import math
import time
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from uuid import uuid4

import httpx

from . import limits
from .config import FEEDBACK_MODEL, SCORING_VERSION
from .errors import PracticeError
from .scoring import feedback_request, validate_feedback

logger = logging.getLogger(__name__)
WORKER_LOCK = 47608133


class Worker:
    def __init__(self, repository, storage, groq):
        self.pool = repository.pool
        self.settings = repository.settings
        self.storage = storage
        self.groq = groq
        self.wake = asyncio.Event()
        self.maintenance_at = 0.0

    async def run(self):
        while True:
            try:
                async with self.pool.acquire() as leader:
                    if await leader.fetchval("select pg_try_advisory_lock($1::bigint)", WORKER_LOCK):
                        try:
                            await self.work_as_leader(leader)
                        finally:
                            if not leader.is_closed():
                                await leader.execute("select pg_advisory_unlock($1::bigint)", WORKER_LOCK)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Worker loop interrupted type=%s", type(exc).__name__)
            await asyncio.sleep(3)

    async def work_as_leader(self, leader):
        while not leader.is_closed():
            if time.monotonic() >= self.maintenance_at:
                await self.maintenance()
                self.maintenance_at = time.monotonic() + 20
            cleaned = await self.clean_one()
            job = await self.claim()
            if job:
                await self.process(job)
            elif not cleaned:
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=1)
                except TimeoutError:
                    pass
                self.wake.clear()

    async def claim(self):
        return await self.pool.fetchrow("""
            update jobs set lease_until=now()+interval '110 seconds',
                claim_token=$1, claims=claims+1
            where id=(
                select id from jobs where available_at <= now()
                    and (lease_until is null or lease_until <= now())
                order by available_at, id limit 1 for update skip locked
            )
            returning *, extract(epoch from now()-enqueued_at) as queue_seconds
        """, uuid4())

    async def process(self, job):
        stage = job["stage"]
        started = time.monotonic()
        try:
            if job["claims"] > 3:
                raise PracticeError("interrupted")
            row = await self.prepare(job)
            if not row:
                return
            if stage == "transcription":
                result = await self.transcription(row)
            else:
                result = await self.evaluation(row)
            await self.finish(job, started, result=result)
        except PracticeError as error:
            if (error.code == "shared_limit" and error.retry_at is not None
                    and error.retry_at - datetime.now(UTC) <= timedelta(seconds=70)):
                await self.reschedule(job, error.retry_at)
                return
            if error.code in {"provider_limit", "model_unavailable"}:
                await limits.pause_provider(self.pool, stage, error)
            await self.finish(job, started, error=error)

    async def reschedule(self, job, retry_at):
        async with self.pool.acquire() as connection, connection.transaction():
            attempt = await connection.fetchval(
                "select id from attempts where id=$1 for update", job["attempt_id"],
            )
            if not attempt:
                return
            deferred = await connection.fetchval("""
                update jobs set available_at=$3, lease_until=null, claim_token=null,
                    claims=claims-1 where id=$1 and claim_token=$2 returning id
            """, job["id"], job["claim_token"], retry_at)
            if deferred:
                await connection.execute("""
                    update attempts set error_code='shared_limit', retry_at=$2, updated_at=now()
                    where id=$1
                """, attempt, retry_at)

    async def prepare(self, job):
        if job["stage"] == "transcription":
            # Lock the attempt first, so an upload already in progress can finish.
            await self.pool.execute("""
                update attempts set state='transcribing', updated_at=now()
                where id=$1 and state='uploading'
            """, job["attempt_id"])
        row = await self.pool.fetchrow("""
            select a.*, a.audio_expires_at > now() as audio_fresh
            from attempts a join jobs j on j.attempt_id=a.id where j.id=$1 and j.claim_token=$2
        """, job["id"], job["claim_token"])
        if row and job["stage"] == "evaluation" and (
            row["transcript_revision"] != job["revision"] or row["state"] != "evaluating"
        ):
            await self.pool.execute("delete from jobs where id=$1 and claim_token=$2", job["id"], job["claim_token"])
            return None
        return row

    async def transcription(self, attempt):
        key = attempt["audio_key"]
        if not key or not attempt["audio_fresh"]:
            raise PracticeError("audio_expired", 410)
        content = await self.storage.download(key)
        units = max(10, math.ceil(attempt["audio_seconds"]))
        await limits.reserve_provider(self.pool, self.settings, "transcription", units)
        result = await self.groq.transcribe(content, PurePosixPath(key).name, attempt["audio_type"])
        segments = result.segments
        no_speech = isinstance(segments, list) and segments and all(
            isinstance(segment, dict) and isinstance(segment.get("no_speech_prob"), (float, int))
            and segment["no_speech_prob"] >= 0.85 for segment in segments
        )
        if no_speech or not any(character.isalpha() for character in result.transcript):
            raise PracticeError("silent_audio", 422)
        return result

    async def evaluation(self, attempt):
        request, units = feedback_request(attempt["snapshot"], attempt["transcript"])
        await limits.reserve_provider(self.pool, self.settings, "evaluation", units)
        response = await self.groq.evaluate(request)
        try:
            return validate_feedback(response, attempt["snapshot"], attempt["transcript"])
        except ValueError as exc:
            raise PracticeError("invalid_feedback", 502) from exc

    async def finish(self, job, started, result=None, error=None):
        duration = time.monotonic() - started
        attempt_id = job["attempt_id"]
        stage = job["stage"]
        async with self.pool.acquire() as connection, connection.transaction():
            attempt = await connection.fetchrow("select * from attempts where id=$1 for update", attempt_id)
            if not attempt or not await connection.fetchval("""
                select 1 from jobs where id=$1 and claim_token=$2 for update
            """, job["id"], job["claim_token"]):
                return
            if stage == "evaluation" and attempt["transcript_revision"] != job["revision"]:
                await connection.execute("delete from jobs where id=$1", job["id"])
                return
            if error:
                state = "transcription_failed" if stage == "transcription" else "evaluation_failed"
                await connection.execute("""
                    update attempts set state=$2, error_code=$3, retry_at=$4, updated_at=now()
                    where id=$1
                """, attempt_id, state, error.code, error.retry_at)
                if error.code in {"audio_expired", "silent_audio"} and stage == "transcription":
                    await self.release_audio(connection, attempt)
            elif stage == "transcription":
                await connection.execute("""
                    update attempts set state='transcript_ready', transcript=$2,
                        transcript_revision=1, transcription_model=$3, transcription_seconds=$4,
                        error_code=null, retry_at=null, updated_at=now() where id=$1
                """, attempt_id, result.transcript, result.model, duration)
                await self.release_audio(connection, attempt)
            else:
                feedback, overall = result
                await connection.execute("""
                    insert into evaluations (attempt_id, transcript_revision, transcript, feedback,
                        overall_score, scoring_version, rubric_version, model, processing_seconds)
                    values ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                    on conflict (attempt_id, transcript_revision) do nothing
                """, attempt_id, job["revision"], attempt["transcript"], feedback,
                    overall, SCORING_VERSION, attempt["snapshot"]["rubric_version"], FEEDBACK_MODEL, duration)
                await connection.execute("""
                    update attempts set state='complete', error_code=null, retry_at=null, updated_at=now()
                    where id=$1
                """, attempt_id)
            await connection.execute("delete from jobs where id=$1", job["id"])
        logger.info("Job stage=%s status=%s queue_seconds=%.2f processing_seconds=%.2f",
                    stage, error.code if error else "success", job["queue_seconds"], duration)

    async def release_audio(self, connection, attempt):
        if attempt["audio_key"]:
            await connection.execute("""
                insert into audio_cleanup (audio_key) values ($1) on conflict do nothing
            """, attempt["audio_key"])
            await connection.execute("""
                update attempts set audio_key=null, audio_type=null, audio_expires_at=null where id=$1
            """, attempt["id"])

    async def maintenance(self):
        async with self.pool.acquire() as connection, connection.transaction():
            expired = await connection.fetch("""
                select id, audio_key from attempts where audio_key is not null
                    and audio_expires_at <= now() for update skip locked
            """)
            for row in expired:
                await self.release_audio(connection, row)
            await connection.execute("delete from usage_events where created_at < now()-interval '2 days'")
            await connection.execute("delete from provider_pauses where until_at <= now()")

    async def clean_one(self):
        key = await self.pool.fetchval("""
            update audio_cleanup set available_at=now()+interval '60 seconds'
            where audio_key=(
                select audio_key from audio_cleanup where available_at <= now()
                order by available_at limit 1 for update skip locked
            ) returning audio_key
        """)
        if key:
            try:
                await self.storage.remove(key)
            except (httpx.HTTPError, TimeoutError) as exc:
                logger.info("Deferred temporary audio cleanup type=%s", type(exc).__name__)
            else:
                await self.pool.execute("delete from audio_cleanup where audio_key=$1", key)
        return bool(key)
