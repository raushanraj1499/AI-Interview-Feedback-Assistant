import asyncio
import copy
import io
import json
import unittest
import wave
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import av
import httpx

from app.config import AUDIO_BYTES, ROOT, Settings, TRANSCRIPT_BYTES
from app.errors import PracticeError
from app.limits import reserve_provider
from app.main import app
from app.media import inspect_audio
from app.scoring import DIMENSIONS, feedback_request, validate_feedback
from app.services import Groq, Supabase

QUESTIONS = json.loads((ROOT / "backend" / "questions.json").read_text(encoding="utf-8"))
ANSWERS = json.loads((ROOT / "samples" / "answers.json").read_text(encoding="utf-8"))
SNAPSHOT = {**QUESTIONS[0], "original_prompt": QUESTIONS[0]["prompt"]}


def settings(**overrides):
    return Settings(_env_file=None, **{
        "supabase_url": "https://test.supabase.co",
        "supabase_public_key": "sb_publishable_fixture",
        "supabase_service_role_key": "sb_secret_fixture",
        "database_url": "postgresql://localhost/fixture",
        "groq_api_key": "fixture-key",
        **overrides,
    })


class MediaTest(unittest.TestCase):
    def test_sample_answers_pass_validation(self):
        for fixture in (item for item in ANSWERS if item.get("audio")):
            with self.subTest(fixture=fixture["id"]):
                content = (ROOT / "samples" / fixture["audio"]).read_bytes()
                audio = inspect_audio(content)
                self.assertIs(audio.content, content)
                self.assertEqual(audio.mime, "audio/wav")
                self.assertGreater(audio.seconds, 1)
                self.assertLess(audio.seconds, 180)

    def test_browser_container_is_preserved(self):
        content = (ROOT / "samples" / "indexes-partial.wav").read_bytes()
        encoded = io.BytesIO()
        with av.open(io.BytesIO(content)) as original, av.open(encoded, mode="w", format="webm") as browser:
            stream = browser.add_stream("libopus", rate=48000)
            stream.layout = "mono"
            resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
            for frame in original.decode(audio=0):
                for resampled in resampler.resample(frame):
                    for packet in stream.encode(resampled):
                        browser.mux(packet)
            for packet in stream.encode(None):
                browser.mux(packet)
        content = encoded.getvalue()
        result = inspect_audio(content)
        self.assertEqual(result.mime, "audio/webm")
        self.assertEqual(result.content, content)

    def test_invalid_oversized_and_silent_audio(self):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x00" * 32000)
        for data, code in [
            (b"not audio", "invalid_audio"),
            (b"\x00" * (AUDIO_BYTES + 1), "audio_size"),
            (buffer.getvalue(), "silent_audio"),
        ]:
            with self.subTest(code=code), self.assertRaises(PracticeError) as context:
                inspect_audio(data)
            self.assertEqual(context.exception.code, code)


class FeedbackTest(unittest.TestCase):
    def setUp(self):
        self.transcript = ANSWERS[1]["transcript"]
        self.evidence = "without looking through every record"
        self.response = {
            key: {"score": score, "note": "A concise answer with missing trade-offs.", "excerpt": self.evidence}
            for key, score in zip(DIMENSIONS, [4, 3, 4])
        }
        self.response.update({
            "concepts": [
                {"id": "index_lookup", "status": "covered", "rationale": "Explains avoiding a scan.",
                 "excerpt": self.evidence},
                {"id": "index_selectivity", "status": "missing", "rationale": "No selectivity example.",
                 "excerpt": None},
                {"id": "index_write_cost", "status": "missing", "rationale": "No write costs.",
                 "excerpt": None},
            ],
            "strengths": ["Explained the lookup benefit in your own words."],
            "actions": ["Describe how maintaining the index can slow writes."],
            "follow_ups": [{"prompt": "When can an index slow down an application?",
                            "concept_ids": ["index_write_cost"]}],
        })

    def test_paraphrase_and_exact_evidence(self):
        verified, overall = validate_feedback(json.dumps(self.response), SNAPSHOT, self.transcript)
        self.assertEqual(verified["concepts"][0]["status"], "covered")
        self.assertEqual(verified["technical_coverage"]["score"], 3)
        self.assertEqual(overall, 3.67)

    def test_rejects_range_false_evidence_duplicate_and_foreign_ids(self):
        mutations = (
            ("relevance", "score", 7),
            ("communication_clarity", "excerpt", "These words are invented"),
            ("concepts", 1, self.response["concepts"][0]),
            ("follow_ups", 0, {"prompt": "One more question?", "concept_ids": ["foreign_concept"]}),
        )
        for key, field, value in mutations:
            body = copy.deepcopy(self.response)
            body[key][field] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_feedback(json.dumps(body), SNAPSHOT, self.transcript)

    def test_default_token_budget_can_fit_each_seeded_rubric(self):
        for question in QUESTIONS:
            for prompt in (question["prompt"], "Which of these ideas applies to this scenario? " + "x" * 170):
                snapshot = {**question, "prompt": prompt, "original_prompt": question["prompt"]}
                _, units = feedback_request(snapshot, "a" * TRANSCRIPT_BYTES)
                self.assertLessEqual(units, settings().feedback_tokens_per_minute)


class ProviderTest(unittest.IsolatedAsyncioTestCase):
    async def test_provider_retry_after_is_preserved(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(429, headers={"Retry-After": "121"}))
        async with httpx.AsyncClient(transport=transport) as client:
            before = datetime.now(UTC)
            with self.assertRaises(PracticeError) as context:
                await Groq(settings(), client).evaluate({})
        self.assertEqual(context.exception.code, "provider_limit")
        self.assertGreaterEqual(context.exception.retry_at, before + timedelta(seconds=121))

    async def test_provider_timeout_and_incomplete_output(self):
        def slow(request):
            raise httpx.ReadTimeout("timed out", request=request)

        def incomplete(_request):
            return httpx.Response(200, json={"choices": [{"finish_reason": "length"}]})

        for handler, code in [(slow, "provider_timeout"), (incomplete, "invalid_feedback")]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                with self.assertRaises(PracticeError) as context:
                    await Groq(settings(), client).evaluate({})
                self.assertEqual(context.exception.code, code)

    async def test_auth_uses_verified_account_and_maps_invalid_session(self):
        account = uuid4()

        def auth(request):
            self.assertEqual(request.url.path, "/auth/v1/user")
            self.assertEqual(request.headers["apikey"], "sb_publishable_fixture")
            if request.headers["Authorization"] == "Bearer valid":
                return httpx.Response(200, json={"id": str(account)})
            return httpx.Response(401)

        async with httpx.AsyncClient(transport=httpx.MockTransport(auth)) as client:
            service = Supabase(settings(), client)
            self.assertEqual(await service.account("valid"), account)
            with self.assertRaises(PracticeError) as context:
                await service.account("invalid")
            self.assertEqual(context.exception.status, 401)


class QuotaTest(unittest.IsolatedAsyncioTestCase):
    async def test_shared_window_reopens_after_oldest_sufficient_usage_expires(self):
        now = datetime.now(UTC)
        connection = SimpleNamespace(
            execute=AsyncMock(),
            fetchrow=AsyncMock(return_value=None),
            fetch=AsyncMock(return_value=[
                {"units": 40, "created_at": now - timedelta(seconds=30)},
                {"units": 40, "created_at": now - timedelta(seconds=10)},
            ]),
        )

        @asynccontextmanager
        async def acquire():
            yield connection

        @asynccontextmanager
        async def transaction():
            yield

        connection.transaction = transaction
        pool = SimpleNamespace(acquire=acquire)
        with self.assertRaises(PracticeError) as context:
            await reserve_provider(pool, settings(whisper_seconds_per_minute=100), "transcription", 30)
        self.assertEqual(context.exception.code, "shared_limit")
        self.assertEqual(context.exception.retry_at, now + timedelta(seconds=30))
        self.assertEqual(connection.execute.await_count, 1)

    async def test_provider_pause_prevents_another_call(self):
        reset = datetime.now(UTC) + timedelta(minutes=2)
        connection = SimpleNamespace(
            execute=AsyncMock(), fetch=AsyncMock(),
            fetchrow=AsyncMock(return_value={"code": "provider_limit", "until_at": reset}),
        )

        @asynccontextmanager
        async def acquire():
            yield connection

        @asynccontextmanager
        async def transaction():
            yield

        connection.transaction = transaction
        with self.assertRaises(PracticeError) as context:
            await reserve_provider(SimpleNamespace(acquire=acquire), settings(), "evaluation", 500)
        self.assertEqual(context.exception.retry_at, reset)
        connection.fetch.assert_not_called()


class APITest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.owner = uuid4()
        self.attempt_id = uuid4()
        self.account = AsyncMock(return_value=self.owner)
        self.repo = SimpleNamespace(
            attempt=AsyncMock(return_value={"id": self.attempt_id, "state": "complete"}),
            submission=AsyncMock(return_value=None),
            reserve_upload=AsyncMock(return_value=self.attempt_id),
            store_upload=AsyncMock(),
            pool=None,
        )
        app.state.repo = self.repo
        app.state.storage = SimpleNamespace(account=self.account)
        app.state.settings = settings()
        app.state.upload_slots = asyncio.Semaphore(3)
        app.state.worker = SimpleNamespace(wake=asyncio.Event())
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.headers = {"Authorization": "Bearer account-session"}
        self.addAsyncCleanup(self.client.aclose)

    async def test_private_attempt_requires_verified_owner(self):
        path = "/api/attempts/" + str(self.attempt_id)
        self.assertEqual((await self.client.get(path)).status_code, 401)
        self.repo.attempt.assert_not_called()
        response = await self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.repo.attempt.assert_awaited_once_with(self.owner, self.attempt_id, None)

    async def test_duplicate_upload_returns_same_attempt_and_skips_storage(self):
        sample = (ROOT / "samples" / "indexes-partial.wav").read_bytes()
        form = {"question_id": SNAPSHOT["id"], "submission_key": str(uuid4())}
        files = {"audio": ("sample.wav", sample, "audio/wav")}
        with patch("app.main.limits.throttle", new_callable=AsyncMock) as throttle:
            first = await self.client.post("/api/attempts", data=form, files=files, headers=self.headers)
            self.assertEqual(first.status_code, 202, first.text)
            self.repo.submission.return_value = {
                "id": self.attempt_id, "state": "complete",
                "submission_fingerprint": self.repo.reserve_upload.await_args.args[2],
            }
            second = await self.client.post("/api/attempts", data=form, files=files, headers=self.headers)
            self.assertEqual(second.status_code, 202, second.text)
            changed = await self.client.post(
                "/api/attempts", data=form, files={"audio": ("sample.wav", b"different", "audio/wav")},
                headers=self.headers,
            )
            self.assertEqual(changed.status_code, 409)
            self.assertEqual(changed.json()["code"], "submission_conflict")
            self.assertEqual(first.json(), second.json())
            throttle.assert_awaited_once()
        self.repo.reserve_upload.assert_awaited_once()
        self.repo.store_upload.assert_awaited_once()
