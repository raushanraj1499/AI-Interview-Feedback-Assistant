from datetime import UTC, datetime, timedelta

from .config import Settings
from .errors import PracticeError

ADMISSION_LOCK = 47608132


async def lock(connection):
    await connection.execute("select pg_advisory_xact_lock($1::bigint)", ADMISSION_LOCK)


async def event(connection, kind, owner=None, units=0):
    await connection.execute(
        "insert into usage_events (kind, owner_id, units) values ($1, $2, $3)",
        kind, owner, units,
    )


async def account_limit(connection, kind, owner, cap):
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    count = await connection.fetchval("""
        select count(*) from usage_events where kind=$1 and owner_id=$2 and created_at >= $3
    """, kind, owner, start)
    if count >= cap:
        raise PracticeError(kind, 429, start + timedelta(days=1))


async def throttle(pool, kind, owner, account_cap, global_cap):
    async with pool.acquire() as connection, connection.transaction():
        await lock(connection)
        start = datetime.now(UTC) - timedelta(minutes=1)
        totals = await connection.fetchrow("""
            select count(*) as shared, count(*) filter (where owner_id=$2) as personal,
                min(created_at) as shared_first,
                min(created_at) filter (where owner_id=$2) as personal_first
            from usage_events where kind=$1 and created_at > $3
        """, kind, owner, start)
        resets = []
        if totals["shared"] >= global_cap:
            resets.append(totals["shared_first"] + timedelta(minutes=1))
        if totals["personal"] >= account_cap:
            resets.append(totals["personal_first"] + timedelta(minutes=1))
        if resets:
            raise PracticeError("too_many_requests", 429, max(resets))
        await event(connection, kind, owner)


async def queue_limit(connection, settings: Settings):
    if await connection.fetchval("select count(*) from jobs") >= settings.queue_capacity:
        raise PracticeError("queue_full", 429, datetime.now(UTC) + timedelta(seconds=8))


async def reserve_provider(pool, settings: Settings, stage: str, units: int):
    if stage == "transcription":
        minute = (settings.whisper_requests_per_minute, settings.whisper_seconds_per_minute)
        day = (settings.whisper_requests_per_day, settings.whisper_seconds_per_day)
    else:
        minute = (settings.feedback_requests_per_minute, settings.feedback_tokens_per_minute)
        day = (settings.feedback_requests_per_day, settings.feedback_tokens_per_day)
    kind = f"provider_{stage}"
    now = datetime.now(UTC)

    async with pool.acquire() as connection, connection.transaction():
        await lock(connection)
        pause = await connection.fetchrow(
            "select code, until_at from provider_pauses where stage=$1 and until_at > now()", stage,
        )
        if pause:
            raise PracticeError(pause["code"], 429, pause["until_at"])

        records = await connection.fetch("""
            select units, created_at from usage_events
            where kind=$1 and owner_id is null and created_at > $2 order by created_at
        """, kind, now - timedelta(days=1))
        resets = []
        for window, (count_limit, unit_limit) in (
            (timedelta(minutes=1), minute), (timedelta(days=1), day),
        ):
            if units > unit_limit:
                raise PracticeError("shared_limit", 429)
            recent = [record for record in records if record["created_at"] > now - window]
            count = len(recent) + 1
            total = sum(record["units"] for record in recent) + units
            reset = None
            for record in recent:
                if count <= count_limit and total <= unit_limit:
                    break
                count -= 1
                total -= record["units"]
                reset = record["created_at"] + window
            if reset is not None:
                resets.append(reset)
        if resets:
            raise PracticeError("shared_limit", 429, max(resets))
        await event(connection, kind, units=units)


async def pause_provider(pool, stage: str, error: PracticeError):
    await pool.execute("""
        insert into provider_pauses (stage, code, until_at) values ($1, $2, $3)
        on conflict (stage) do update set code=excluded.code, until_at=excluded.until_at
        where provider_pauses.until_at < excluded.until_at
    """, stage, error.code, error.retry_at)
