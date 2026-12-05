"""Seed a two-member run with one member report and one object-level report."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from sqlalchemy import update

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api"))
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.db.crud.attributions import AttributionRepository  # noqa: E402
from app.db.crud.evolution import EvolutionRepository  # noqa: E402
from app.db.factory import create_database  # noqa: E402
from app.db.models.evolution import evolution_runs  # noqa: E402
from app.service.evolution.attribution import (  # noqa: E402
    AttributionRunner,
    RuleBasedEngine,
)
from tests.attribution.test_object_level_attribution import (  # noqa: E402
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    _member_target,
    _runner_cases,
    _seed_run,
)

RUN_ID = "run-object-level-smoke"


async def main() -> None:
    """Create the smoke run, run one attribution pass, and mark step 4 active."""
    database = create_database(Settings())
    await database.start()
    try:
        await _seed_run(
            database,
            RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
            session_members=[],
        )
        run = await EvolutionRepository(database).get_run(RUN_ID)
        assert run is not None
        await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: RuleBasedEngine(),
        ).run(run, _runner_cases(), cache_enabled=True)
        async with database.transaction() as session:
            await session.execute(
                update(evolution_runs)
                .where(evolution_runs.c.id == RUN_ID)
                .values(
                    status="running",
                    progress_unit=4,
                    stats={
                        "sessions": 1,
                        "badCases": 2,
                        "potential": 2,
                        "attributed": 2,
                        "sessionRows": [
                            {
                                "sessionId": "96000000-0000-4000-8000-000000000001",
                                "title": "对象级归因冒烟",
                                "members": [
                                    MEMBER_ONE_NAME,
                                    MEMBER_TWO_NAME,
                                    MEMBER_ONE_NAME,
                                ],
                                "badCaseCount": 2,
                                "potentialCount": 2,
                            },
                        ],
                        "byCategory": {"prompt": 2},
                    },
                )
            )
        print(RUN_ID)
    finally:
        await database.dispose()


if __name__ == "__main__":
    os.environ.setdefault("HE_DB_DIALECT", "sqlite")
    asyncio.run(main())
