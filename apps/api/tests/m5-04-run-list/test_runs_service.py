"""Run-list service grouping, progress, and public-card projection."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

import pytest

from app.db.models.evolution import (
    EvolutionFinalRecord,
    EvolutionRunRecord,
    EvolutionRunSummaryRecord,
    EvolutionRunTargetRecord,
)
from app.service.evolution.runs import EvolutionRunService

NOW = datetime(2026, 10, 27, 8, 0, tzinfo=UTC)


def _run(
    run_id: str,
    status: str,
    *,
    progress_unit: int = 0,
    mode: str = "full",
    stats: dict[str, object] | None = None,
    error: tuple[str, str] | None = None,
    potential_policy: dict[str, object] | None = None,
    cache_enabled: bool = False,
    attribution_engine: str = "legacy-probe-import",
    created_at: datetime = NOW,
    target_name: str = "deep-research",
    targets: tuple[EvolutionRunTargetRecord, ...] = (),
    control_state: Literal["running", "pause_requested", "paused"] = "running",
) -> EvolutionRunRecord:
    """Build a complete run snapshot for a deterministic service test."""
    return EvolutionRunRecord(
        id=run_id,
        title=f"{run_id} title",
        mode=mode,
        engine_key="cluster_only" if mode == "cluster_only" else "full",
        eval_config={},
        target_config_id=None,
        target_type="skill",
        target_name=target_name,
        target_version="v2.0.0",
        repo_url="https://example.invalid/skills.git",
        sub_dir="skills/deep-research",
        repo_path=None,
        base_ref="v2.0.0",
        base_commit=None,
        branch_name=f"evo/{run_id}",
        workspace_path=None,
        remote_name="origin",
        push_status="succeeded",
        pushed_at=NOW,
        push_error=None,
        window_from=date(2026, 8, 20),
        window_to=date(2026, 9, 10),
        models=["glm-5.3"],
        status=status,
        blocked_stage="eval" if status == "blocked" else None,
        retry_attempts=0,
        next_retry_at=None,
        eval_status="pending",
        error_stage=error[0] if error else None,
        error_message=error[1] if error else None,
        error_at=NOW if error else None,
        progress_unit=progress_unit,
        stats=stats or {},
        created_by="user-1",
        created_at=created_at,
        targets=targets,
        control_state=control_state,
        finished_at=NOW if status in {"completed", "failed", "interrupted"} else None,
        potential_policy=potential_policy,
        cache_enabled=cache_enabled,
        attribution_engine=attribution_engine,
    )


def _summary(
    run: EvolutionRunRecord,
    *,
    clusters: int = 0,
    accepted: int = 0,
    final: EvolutionFinalRecord | None = None,
    creator: str | None = "Ada",
) -> EvolutionRunSummaryRecord:
    """Build the repository projection consumed by the run service."""
    return EvolutionRunSummaryRecord(
        run=run,
        cluster_count=clusters,
        accepted_count=accepted,
        final=final,
        created_by_name=creator,
    )


@dataclass
class FakeRunStore:
    """Return summaries in the exact repository order."""

    rows: tuple[EvolutionRunSummaryRecord, ...]

    async def list_summaries(
        self,
        *,
        workspace_ids: Sequence[str] | None = None,
    ) -> tuple[EvolutionRunSummaryRecord, ...]:
        """Return the preordered summaries in the optional scope."""
        return tuple(
            row
            for row in self.rows
            if workspace_ids is None or row.run.workspace_id in workspace_ids
        )

    async def get_summary(
        self,
        run_id: str,
        *,
        workspace_ids: Sequence[str] | None = None,
    ) -> EvolutionRunSummaryRecord | None:
        """Return one preordered in-scope summary by run id."""
        return next(
            (
                row
                for row in self.rows
                if row.run.id == run_id
                and (workspace_ids is None or row.run.workspace_id in workspace_ids)
            ),
            None,
        )


async def test_run_list_groups_by_status_without_reordering_repository_rows() -> None:
    """Working states stay in running and terminal states stay in history."""
    rows = (
        _summary(_run("preparing", "preparing")),
        _summary(_run("running", "running")),
        _summary(_run("blocked", "blocked")),
        _summary(_run("completed", "completed")),
        _summary(_run("failed", "failed", error=("eval", "sandbox timeout"))),
        _summary(_run("interrupted", "interrupted", error=("push", "network lost"))),
    )

    result = await EvolutionRunService(FakeRunStore(rows)).list()

    assert [item.run_id for item in result.running] == [
        "preparing",
        "running",
        "blocked",
    ]
    assert [item.run_id for item in result.history] == [
        "completed",
        "failed",
        "interrupted",
    ]


@pytest.mark.parametrize(
    ("unit", "label", "done_rounds", "percent"),
    [
        (0, "第 1/7 步 · 选择范围中…", 0, 0),
        (1, "第 2/7 步 · Session 关联中…", 0, 13),
        (2, "第 6/7 步 · 迭代优化 · 第 1/2 轮", 0, 63),
        (3, "第 6/7 步 · 迭代优化 · 第 1/2 轮", 0, 63),
        (4, "第 6/7 步 · 迭代优化 · 第 1/2 轮", 0, 63),
        (5, "第 6/7 步 · 迭代优化 · 第 2/2 轮", 1, 75),
        (6, "第 7/7 步 · 测试集终评中…", 2, 88),
        (7, "第 7/7 步 · 测试集终评中…", 2, 100),
    ],
)
async def test_progress_copy_and_percent_are_backend_owned(
    unit: int,
    label: str,
    done_rounds: int,
    percent: int,
) -> None:
    """Every displayed progress value comes from the service projection."""
    run = _run("run-progress", "running", progress_unit=unit)
    service = EvolutionRunService(FakeRunStore((_summary(run, clusters=2, accepted=1),)))

    card = (await service.list()).running[0]

    assert card.progress.total == 8
    assert card.progress.percent == percent
    assert card.progress.stage_label == label
    assert card.progress.done_rounds == done_rounds
    assert card.progress.accepted == 1


@pytest.mark.parametrize(
    ("unit", "label", "percent"),
    [
        (0, "第 1/5 步 · 选择范围中…", 0),
        (1, "第 2/5 步 · Session 关联中…", 20),
        (2, "第 3/5 步 · 筛选潜在 bad case 中…", 40),
        (3, "第 4/5 步 · 对象归因中…", 60),
        (4, "第 5/5 步 · 聚类与严重度排序中…", 80),
        (5, "第 5/5 步 · 聚类完成", 100),
    ],
)
async def test_cluster_only_progress_stops_at_the_cluster_step(
    unit: int,
    label: str,
    percent: int,
) -> None:
    """A cluster-only run never advertises iteration rounds on its card."""
    run = _run(
        "run-cluster",
        "running" if unit < 5 else "completed",
        progress_unit=unit,
        mode="cluster_only",
        attribution_engine="rule-v1",
    )
    service = EvolutionRunService(FakeRunStore((_summary(run, clusters=2, accepted=1),)))

    result = await service.list()
    card = result.running[0] if unit < 5 else result.history[0]

    assert card.mode == "cluster_only"
    assert card.progress.total == 5
    assert card.progress.unit == unit
    assert card.progress.percent == percent
    assert card.progress.stage_label == label
    assert card.progress.done_rounds == 0
    assert card.progress.accepted == 0


async def test_progress_percent_rounds_half_up() -> None:
    """A fractional percentage rounds up rather than using Python bankers rounding."""
    run = _run("run-half", "running", progress_unit=1)
    service = EvolutionRunService(FakeRunStore((_summary(run, clusters=3),)))

    card = (await service.list()).running[0]

    assert card.progress.total == 9
    assert card.progress.percent == 11


async def test_final_error_stats_and_creator_are_projected_for_the_card() -> None:
    """History keeps final and error facts while normalization fills absent stats."""
    final = EvolutionFinalRecord(
        run_id="run-final",
        best_version="v2.0.1-best",
        verdict=True,
        best_score=88.9,
        init_score=84.3,
        metrics=[],
    )
    run = _run(
        "run-final",
        "completed",
        progress_unit=7,
        stats={
            "sessions": 4,
            "probes": 3,
            "usedProbes": 0,
            "clusters": 99,
            "byAttributeType": {"model": 1, "prompt": 1, "error": 0, "nonIssue": 1},
            "unknown": "ignored",
        },
    )
    service = EvolutionRunService(
        FakeRunStore((_summary(run, clusters=2, accepted=1, final=final),)),
    )

    card = (await service.list()).history[0]

    assert card.created_by == "Ada"
    assert card.stats.sessions == 4
    assert card.stats.bad_cases == 3
    assert card.stats.potential == 0
    assert card.stats.clusters == 2
    assert card.stats.by_category.model == 1
    assert card.final is not None
    assert card.final.best_version == "v2.0.1-best"
    assert card.final.branch_name == "evo/run-final"
    assert card.final.push_status == "succeeded"
    assert card.final.verdict is True


async def test_card_projects_policy_preset_and_cache_switch() -> None:
    """Cards expose only the policy preset and the cache-reuse switch."""
    legacy = _run("run-legacy", "completed", potential_policy=None, cache_enabled=False)
    custom = _run(
        "run-custom",
        "completed",
        potential_policy={
            "preset": "custom",
            "includeSelfReport": True,
            "includeAfterObject": True,
            "sameObjectOnly": False,
        },
        cache_enabled=True,
    )
    service = EvolutionRunService(FakeRunStore((_summary(legacy), _summary(custom))))

    cards = (await service.list()).history

    assert cards[0].policy.preset == "default"
    assert cards[0].cache_enabled is False
    assert cards[1].policy.preset == "custom"
    assert cards[1].cache_enabled is True
    assert cards[1].policy.model_dump() == {"preset": "custom"}


async def test_card_normalizes_unknown_policy_preset_to_default() -> None:
    """A historical row with an unrecognized preset does not surface a new state."""
    run = _run("run-unknown", "completed", potential_policy={"preset": "legacy"})

    card = (await EvolutionRunService(FakeRunStore((_summary(run),))).list()).history[0]

    assert card.policy.preset == "default"


async def test_failed_run_error_keeps_only_the_sanitized_summary() -> None:
    """Failed history exposes stage, message, and timestamp for a tooltip."""
    run = _run("run-failed", "failed", error=("eval", "sandbox timeout"))

    card = (
        await EvolutionRunService(
            FakeRunStore((_summary(run),)),
        ).list()
    ).history[0]

    assert card.error is not None
    assert card.error.stage == "eval"
    assert card.error.message == "sandbox timeout"
    assert card.error.at == NOW


def _paged_rows() -> tuple[EvolutionRunSummaryRecord, ...]:
    """Build a run set that exercises every list filter and two pages."""
    multi_targets = (
        EvolutionRunTargetRecord(
            id="target-explore",
            run_id="run-multi",
            seq=1,
            object_type="agent",
            object_name="Explore",
            target_version="v1.5.0",
            target_revision=None,
            sub_dir="agents/explore",
        ),
        EvolutionRunTargetRecord(
            id="target-review",
            run_id="run-multi",
            seq=2,
            object_type="skill",
            object_name="code-review",
            target_version="v2.4.0",
            target_revision=None,
            sub_dir="skills/code-review",
        ),
    )
    return (
        _summary(
            _run(
                "run-active-new",
                "running",
                progress_unit=2,
                created_at=datetime(2026, 10, 27, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-blocked",
                "blocked",
                progress_unit=2,
                created_at=datetime(2026, 10, 26, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-paused",
                "running",
                progress_unit=2,
                control_state="paused",
                created_at=datetime(2026, 10, 25, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-done",
                "completed",
                progress_unit=7,
                created_at=datetime(2026, 10, 24, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-failed",
                "failed",
                progress_unit=2,
                error=("eval", "sandbox timeout"),
                created_at=datetime(2026, 10, 23, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-interrupted",
                "interrupted",
                progress_unit=7,
                created_at=datetime(2026, 10, 22, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
        _summary(
            _run(
                "run-multi",
                "completed",
                progress_unit=7,
                target_name="agent-skills",
                targets=multi_targets,
                potential_policy={"preset": "custom"},
                created_at=datetime(2026, 10, 21, 8, 0, tzinfo=UTC),
            ),
            clusters=2,
        ),
    )


async def test_list_page_orders_filters_and_paginates_flat_cards() -> None:
    """The flat page intersects filters, keeps stable order, and clamps pages."""
    service = EvolutionRunService(FakeRunStore(_paged_rows()))

    first = await service.list_page(page=1, page_size=2)
    last = await service.list_page(page=99, page_size=2)
    default = await service.list_page()

    assert [card.run_id for card in first.items] == [
        "run-active-new",
        "run-blocked",
    ]
    assert first.total == 7
    assert first.page == 1
    assert first.page_size == 2
    assert first.objects == [
        "Explore",
        "code-review",
        "deep-research",
    ]
    assert [card.run_id for card in last.items] == ["run-multi"]
    assert last.page == 4
    assert len(default.items) == 7
    assert default.page_size == 10


async def test_list_page_status_object_policy_and_date_filters() -> None:
    """Each filter narrows the same flat set and combinations intersect."""
    service = EvolutionRunService(FakeRunStore(_paged_rows()))

    active = await service.list_page(run_status="active")
    paused = await service.list_page(run_status="paused")
    done = await service.list_page(run_status="done")
    failed = await service.list_page(run_status="failed")
    explore = await service.list_page(object_name="Explore")
    custom = await service.list_page(policy="custom")
    window = await service.list_page(
        from_date=date(2026, 10, 24),
        to_date=date(2026, 10, 26),
    )
    combined = await service.list_page(
        run_status="done",
        policy="default",
        from_date=date(2026, 10, 24),
        to_date=date(2026, 10, 26),
    )

    assert [card.run_id for card in active.items] == [
        "run-active-new",
        "run-blocked",
    ]
    assert [card.run_id for card in paused.items] == ["run-paused"]
    assert [card.run_id for card in done.items] == [
        "run-done",
        "run-interrupted",
        "run-multi",
    ]
    assert [card.run_id for card in failed.items] == ["run-failed"]
    assert [card.run_id for card in explore.items] == ["run-multi"]
    assert [card.run_id for card in custom.items] == ["run-multi"]
    assert [card.run_id for card in window.items] == [
        "run-blocked",
        "run-paused",
        "run-done",
    ]
    assert [card.run_id for card in combined.items] == ["run-done"]
    assert active.objects == [
        "Explore",
        "code-review",
        "deep-research",
    ]


async def test_list_page_empty_result_keeps_filter_options() -> None:
    """A no-match filter returns an empty first page without losing objects."""
    service = EvolutionRunService(FakeRunStore(_paged_rows()))

    page = await service.list_page(
        run_status="failed",
        object_name="Explore",
    )

    assert page.items == []
    assert page.total == 0
    assert page.page == 1
    assert page.objects == [
        "Explore",
        "code-review",
        "deep-research",
    ]
