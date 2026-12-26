import asyncio
import json

import asyncpg

from .config import ROOT, Settings


async def setup():
    settings = Settings()
    connection = await asyncpg.connect(settings.database_url.get_secret_value())
    try:
        async with connection.transaction():
            await connection.execute("select pg_advisory_xact_lock(47608131)")
            await connection.execute("""
                create schema if not exists interview_migrations;
                create table if not exists interview_migrations.applied (
                    filename text primary key
                )
            """)
            for path in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
                if not await connection.fetchval(
                    "select 1 from interview_migrations.applied where filename = $1", path.name
                ):
                    await connection.execute(path.read_text(encoding="utf-8"))
                    await connection.execute(
                        "insert into interview_migrations.applied values ($1)", path.name
                    )
            questions = json.loads((ROOT / "backend" / "questions.json").read_text(encoding="utf-8"))
            await connection.executemany("""
                insert into interview.questions (id, position, topic, difficulty, title,
                    prompt, rubric_version, concepts)
                values ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                on conflict (id) do update set position=excluded.position, topic=excluded.topic,
                    difficulty=excluded.difficulty, title=excluded.title,
                    prompt=excluded.prompt, rubric_version=excluded.rubric_version,
                    concepts=excluded.concepts
                where interview.questions.rubric_version < excluded.rubric_version
            """, [
                (q["id"], position, q["topic"], q["difficulty"], q["title"], q["prompt"],
                 q["rubric_version"], json.dumps(q["concepts"]))
                for position, q in enumerate(questions, start=1)
            ])
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(setup())
