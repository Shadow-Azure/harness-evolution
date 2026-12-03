"""Seed one blocked run with a synthetic deletable target for cancellation smoke."""
import asyncio
from sqlalchemy import insert, update
from app.config import Settings
from app.db.factory import create_database
from app.db.models.domain import evolution_targets
from app.db.models.evolution import evolution_runs
from app.utils.time import now_shanghai
from m10_06_run_detail_fixture import main as seed_detail

async def main():
    await seed_detail()
    database = create_database(Settings())
    await database.start()
    try:
        async with database.transaction() as session:
            await session.execute(insert(evolution_targets).values(
                id="cancel-target-691", workspace_id="ws-default", object_type="skill",
                object_name="cancel-smoke-691", repo_url="https://example.invalid/cancel.git",
                sub_dir="skills/cancel", default_ref="main", enabled=False,
                created_at=now_shanghai(), updated_at=now_shanghai(),
            ))
            await session.execute(update(evolution_runs).where(
                evolution_runs.c.id=="run-v2-blocked-attribution"
            ).values(evolution_object_id="cancel-target-691", title="取消冒烟 · 阻塞运行", next_retry_at=None))
    finally:
        await database.dispose()

if __name__ == "__main__":
    asyncio.run(main())
