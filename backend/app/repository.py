import json
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID, uuid4

from . import limits
from .config import SCORING_VERSION, TRANSCRIPT_BYTES, Settings
from .errors import PracticeError, error_details
from .scoring import DIMENSIONS

ACTIVE = {"uploading", "transcribing", "evaluating"}
FEEDBACK_FIELDS = """
    select e.transcript_revision, e.transcript, e.feedback, e.overall_score,
        e.scoring_version, e.rubric_version, e.model, e.created_at
    from evaluations e where e.attempt_id=a.id
"""
LATEST_FEEDBACK = FEEDBACK_FIELDS + " order by e.transcript_revision desc limit 1"
RECENT_FIELDS = """
    a.id, a.snapshot->>'title' as title, a.snapshot->>'topic' as topic,
    a.snapshot->>'difficulty' as difficulty,
    a.snapshot->>'prompt' <> a.snapshot->>'original_prompt' as is_follow_up,
    a.created_at, a.state, e.overall_score, e.scoring_version
"""
ATTEMPT_SELECTION = f"""
    select a.id, a.question_id, a.parent_id, a.source_follow_up, a.snapshot, a.state,
        a.transcript, a.transcript_revision, a.transcription_model, a.created_at, a.updated_at,
        a.error_code, a.retry_at, a.audio_key is not null and a.audio_expires_at > now() as has_audio,
        case when e.transcript_revision is not null then to_jsonb(e) else null end as evaluation
    from attempts a left join lateral (
        {FEEDBACK_FIELDS} and ($2::integer is null or e.transcript_revision=$2)
        order by e.transcript_revision desc limit 1
    ) e on true where a.id=$1
"""
DATE_FILTERS = """
    ($1::text is null or a.snapshot->>'topic'=$1)
    and ($2::timestamptz is null or a.created_at >= $2)
    and ($3::timestamptz is null or a.created_at < $3)
"""


async def init_connection(connection):
    await connection.set_type_codec("jsonb", schema="pg_catalog", encoder=json.dumps, decoder=json.loads)


class Repository:
    def __init__(self, pool, settings: Settings):
        self.pool = pool
        self.settings = settings

    @asynccontextmanager
    async def reading_as(self, account: UUID):
        async with self.pool.acquire() as connection, connection.transaction():
            await connection.execute("set local role authenticated")
            await connection.execute(
                "select set_config('request.jwt.claims', $1, true)",
                json.dumps({"sub": str(account), "role": "authenticated"}),
            )
            yield connection

    async def questions(self, topic, difficulty):
        rows = await self.pool.fetch("""
            select id, topic, difficulty, title, prompt from questions
            where ($1::text is null or topic=$1) and ($2::text is null or difficulty=$2)
            order by position
        """, topic, difficulty)
        return [dict(row) for row in rows]

    async def attempt(self, owner, attempt_id, evaluation_revision=None):
        async with self.reading_as(owner) as connection:
            row = await connection.fetchrow(ATTEMPT_SELECTION, attempt_id, evaluation_revision)
        if not row:
            raise PracticeError("not_found", 404)
        result = dict(row)
        code = result.pop("error_code")
        retry_at = result.pop("retry_at")
        if code and result["state"] == "transcription_failed" and not result["has_audio"] and code != "silent_audio":
            code, retry_at = "audio_expired", None
        result["error"] = error_details(code, retry_at) if code else None
        result["can_retry"] = result["state"] == "evaluation_failed" or (
            result["state"] == "transcription_failed" and result["has_audio"] and code != "silent_audio"
        )
        snapshot = result["snapshot"]
        result["snapshot"] = {
            **{key: snapshot[key] for key in ("title", "topic", "difficulty", "prompt", "original_prompt")},
            "concepts": [{"id": concept["id"], "label": concept["label"]} for concept in snapshot["concepts"]],
        }
        return result

    async def submission(self, owner, key):
        return await self.pool.fetchrow("""
            select id, state, submission_fingerprint from attempts where owner_id=$1 and submission_key=$2
        """, owner, key)

    async def prompt(self, connection, owner, ref):
        if ref.repeat_attempt_id:
            original = await connection.fetchrow("""
                select question_id, snapshot from attempts where id=$1 and owner_id=$2
            """, ref.repeat_attempt_id, owner)
            if not original:
                raise PracticeError("not_found", 404)
            return original["question_id"], original["snapshot"]
        if ref.parent_id is None:
            question = await connection.fetchrow("select * from questions where id=$1", ref.question_id)
            if not question:
                raise PracticeError("not_found", 404)
            snapshot = {name: question[name] for name in (
                "title", "topic", "difficulty", "prompt", "rubric_version", "concepts",
            )}
            snapshot["original_prompt"] = question["prompt"]
            return question["id"], snapshot

        parent = await connection.fetchrow("""
            select a.question_id, a.snapshot, e.feedback from attempts a
            join evaluations e on e.attempt_id=a.id and e.transcript_revision=$3
            where a.id=$1 and a.owner_id=$2 for key share of a
        """, ref.parent_id, owner, ref.follow_up_revision)
        if not parent or ref.follow_up_index >= len(parent["feedback"]["follow_ups"]):
            raise PracticeError("not_found", 404)
        target = parent["feedback"]["follow_ups"][ref.follow_up_index]
        snapshot = {**parent["snapshot"], "prompt": target["prompt"]}
        snapshot["concepts"] = [
            concept for concept in snapshot["concepts"] if concept["id"] in target["concept_ids"]
        ]
        return parent["question_id"], snapshot

    async def reserve_upload(self, owner, ref, fingerprint, audio):
        async with self.pool.acquire() as connection, connection.transaction():
            await limits.lock(connection)
            existing = await connection.fetchrow("""
                select id, submission_fingerprint from attempts where owner_id=$1 and submission_key=$2
            """, owner, ref.submission_key)
            if existing:
                if existing["submission_fingerprint"] != fingerprint:
                    raise PracticeError("submission_conflict")
                return existing["id"]
            question_id, snapshot = await self.prompt(connection, owner, ref)
            await limits.account_limit(connection, "daily_recordings", owner, self.settings.account_daily_recordings)
            await limits.queue_limit(connection, self.settings)
            attempt_id = uuid4()
            key = f"{owner}/{attempt_id}.{audio.extension}"
            await connection.execute("""
                insert into attempts (id, owner_id, submission_key, submission_fingerprint,
                    question_id, parent_id, source_follow_up, snapshot, state, audio_key,
                    audio_type, audio_seconds, audio_expires_at)
                values ($1,$2,$3,$4,$5,$6,$7,$8,'uploading',$9,$10,$11,
                    now()+make_interval(hours=>$12))
            """, attempt_id, owner, ref.submission_key, fingerprint, question_id, ref.parent_id,
                ref.follow_up_index, snapshot, key, audio.mime, audio.seconds, self.settings.audio_retention_hours)
            await connection.execute("""
                insert into jobs (attempt_id, stage, revision, available_at)
                values ($1, 'transcription', 0, now()+interval '60 seconds')
            """, attempt_id)
            await limits.event(connection, "daily_recordings", owner)
            return attempt_id

    async def store_upload(self, owner, attempt_id, content, storage):
        async with self.pool.acquire() as connection, connection.transaction():
            attempt = await self.lock_attempt(connection, owner, attempt_id)
            if attempt["state"] != "uploading":
                return
            await storage.upload(attempt["audio_key"], content, attempt["audio_type"])
            await connection.execute("""
                update attempts set state='transcribing', updated_at=now() where id=$1
            """, attempt_id)
            await connection.execute("update jobs set available_at=now() where attempt_id=$1", attempt_id)

    async def lock_attempt(self, connection, owner, attempt_id):
        row = await connection.fetchrow("""
            select *, audio_key is not null and audio_expires_at > now() as has_audio
            from attempts where id=$1 and owner_id=$2 for update
        """, attempt_id, owner)
        if not row:
            raise PracticeError("not_found", 404)
        return row

    async def save_transcript(self, owner, attempt_id, transcript, base_revision):
        async with self.pool.acquire() as connection, connection.transaction():
            row = await self.lock_attempt(connection, owner, attempt_id)
            if row["transcript"] == transcript:
                return
            if row["state"] in ACTIVE:
                raise PracticeError("busy")
            if row["transcript"] is None:
                raise PracticeError("transcript_required")
            if row["transcript_revision"] != base_revision:
                raise PracticeError("revision_changed")
            await connection.execute("""
                update attempts set transcript=$2, transcript_revision=transcript_revision+1,
                    state='transcript_ready', error_code=null, retry_at=null, updated_at=now()
                where id=$1
            """, attempt_id, transcript)

    async def evaluate(self, owner, attempt_id, revision):
        async with self.pool.acquire() as connection, connection.transaction():
            await limits.lock(connection)
            row = await self.lock_attempt(connection, owner, attempt_id)
            if row["transcript_revision"] != revision:
                raise PracticeError("revision_changed")
            if row["state"] in {"complete", "evaluating", "evaluation_failed"}:
                return
            if row["state"] != "transcript_ready":
                raise PracticeError("transcript_required")
            if len(row["transcript"].encode()) > TRANSCRIPT_BYTES:
                raise PracticeError("transcript_size", 422)
            await limits.account_limit(connection, "daily_evaluations", owner, self.settings.account_daily_evaluations)
            await limits.queue_limit(connection, self.settings)
            await self.enqueue(connection, attempt_id, "evaluation", revision)
            await limits.event(connection, "daily_evaluations", owner)

    async def retry(self, owner, attempt_id):
        async with self.pool.acquire() as connection, connection.transaction():
            await limits.lock(connection)
            row = await self.lock_attempt(connection, owner, attempt_id)
            if row["state"] == "evaluation_failed":
                stage = "evaluation"
            elif row["state"] == "transcription_failed":
                if row["error_code"] == "silent_audio":
                    raise PracticeError("silent_audio", 422)
                if not row["has_audio"]:
                    raise PracticeError("audio_expired", 410)
                stage = "transcription"
            else:
                return
            if row["retry_at"] and await connection.fetchval("select now() < $1", row["retry_at"]):
                raise PracticeError(row["error_code"], 429, row["retry_at"])
            await limits.queue_limit(connection, self.settings)
            await self.enqueue(connection, attempt_id, stage, row["transcript_revision"])

    async def enqueue(self, connection, attempt_id, stage, revision):
        status = "transcribing" if stage == "transcription" else "evaluating"
        await connection.execute("""
            insert into jobs (attempt_id, stage, revision) values ($1, $2, $3)
        """, attempt_id, stage, revision)
        await connection.execute("""
            update attempts set state=$2, error_code=null, retry_at=null, updated_at=now() where id=$1
        """, attempt_id, status)

    async def delete(self, owner, attempt_id):
        result = await self.pool.execute("delete from attempts where id=$1 and owner_id=$2", attempt_id, owner)
        if result == "DELETE 0":
            raise PracticeError("not_found", 404)

    async def history(self, owner, topic, start, end, size, before, before_id):
        async with self.reading_as(owner) as connection:
            rows = await connection.fetch(f"""
                select {RECENT_FIELDS} from attempts a
                left join lateral ({LATEST_FEEDBACK}) e on true
                where {DATE_FILTERS}
                    and ($4::timestamptz is null or (a.created_at, a.id) < ($4, $5::uuid))
                order by a.created_at desc, a.id desc limit $6
            """, topic, start, end, before, before_id, size + 1)
        items = [dict(row) for row in rows[:size]]
        cursor = {"before": items[-1]["created_at"], "before_id": items[-1]["id"]} if len(rows) > size else None
        return {"items": items, "next": cursor}

    async def dashboard(self, owner, topic, start, end):
        async with self.reading_as(owner) as connection:
            rows = await connection.fetch(f"""
                select {RECENT_FIELDS}, e.feedback, a.snapshot->'concepts' as rubric
                from attempts a join lateral ({LATEST_FEEDBACK}) e on true
                where {DATE_FILTERS} and e.scoring_version = $4
                order by a.created_at desc, a.id desc
            """, topic, start, end, SCORING_VERSION)
        count = len(rows)
        sums = dict.fromkeys(DIMENSIONS, 0)
        gaps = {}
        trend = []
        for index, row in enumerate(rows):
            scores = {name: row["feedback"][name]["score"] for name in DIMENSIONS}
            for name, score in scores.items():
                sums[name] += score
            labels = {concept["id"]: concept["label"] for concept in row["rubric"]}
            for concept in row["feedback"]["concepts"]:
                gap = gaps.setdefault(concept["id"], {"id": concept["id"], "label": labels[concept["id"]],
                                                       "applicable": 0, "gaps": 0})
                gap["applicable"] += 1
                gap["gaps"] += concept["status"] != "covered"
            if index < 15:
                trend.append({"id": row["id"], "created_at": row["created_at"], **scores})
        recurring = sorted(
            (gap for gap in gaps.values() if gap["gaps"] >= 2),
            key=lambda gap: (-gap["gaps"], -gap["gaps"] / gap["applicable"], gap["label"]),
        )
        recent = [{key: value for key, value in row.items() if key not in {"feedback", "rubric"}} for row in rows[:5]]
        return {
            "scoring_version": SCORING_VERSION, "count": count,
            "overall": round(float(sum(row["overall_score"] for row in rows) / count), 2) if count else None,
            "averages": {name: round(total / count, 2) if count else None for name, total in sums.items()},
            "trend": list(reversed(trend)), "recurring_gaps": recurring[:6], "recent": recent,
        }
