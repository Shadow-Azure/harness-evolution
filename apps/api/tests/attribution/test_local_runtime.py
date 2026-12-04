"""SQLite acceptance test for one case, immutable Skill selection, and replay."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import runpy
import shutil
import sys
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest
from sqlalchemy import insert, select

from app.config import Settings
from app.db.crud.attribution_skill_packages import AttributionSkillPackageRepository
from app.db.crud.attribution_skills import AttributionSkillRepository
from app.db.crud.attributions import AttributionRepository
from app.db.crud.problems import ProblemRepository
from app.db.crud.read_scope import WorkspaceReadScope
from app.db.models.domain import evolution_targets, probe_reports
from app.errors import AppError, ErrorCode
from app.service.bad_cases.attribution import AttributionReadService
from app.service.evolution import local_attribution
from app.service.evolution.attribution import (
    AttributionEvidenceUnavailable,
    AttributionInput,
    AttributionRunner,
)
from app.service.evolution.attribution_skill_packages import AttributionSkillPackageService
from app.service.evolution.attribution_skills import AttributionSkillService
from app.service.evolution.engine.contracts import RunBlocked
from app.service.evolution.local_attribution import ENGINE, LocalAttribution, canonical_report
from app.third_party_api.ai_agent import (
    FakeAIAgentProvider,
    SkillRunRequest,
    build_agent_provider,
    factory,
)
from app.third_party_api.attribution import writer_entrypoint
from tests.attribution.support import CASE_ID, NOW, OTHER_RUN_ID, Harness, potential_case
from tests.attribution.test_m10_03_runner import load_run
from tests.support.fake_payload_store import StubRootPayloadStore
from tests.workspaces.helpers import create_user


class Source:
    async def read_file(self, *, repo_url: str, sub_dir: str, ref: str, file_name: str) -> str:
        return "# Deep research\nAlways inspect the evidence."


class ScriptAgent(FakeAIAgentProvider):
    """Zero-adaptation stub: declares the skill capability and stages no alias."""

    provider_id = "script-test"
    category = "flow"
    verdict = "attributed"
    confidence = 0.73
    cause = "流程缺少校验"
    capabilities: ClassVar[frozenset[str]] = frozenset({"analyze", "edit", "skill"})

    def stage_skill(self, work: Path, name: str, files: Mapping[str, bytes]) -> str:
        """Reuse the neutral layout unchanged and return no native prefix."""
        for relative, content in files.items():
            dest = work / "skills" / name / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        return ""

    async def run_skill(self, request: SkillRunRequest, *, diagnostics: dict[str, Any]) -> int:
        import asyncio

        directory, prompt = request.directory, request.prompt
        skill = next((directory / "skills").iterdir()).name
        assert prompt == (
            f"使用 {skill} skill：读取 skills/{skill}/SKILL.md 并严格遵循其中的全部指令，"  # noqa: RUF001
            "分析本目录的 input_badcase.json 并生成归因报告。"
        )
        assert not (directory / ".claude").exists()
        assert "--confidence" in (directory / "skills" / skill / "SKILL.md").read_text()
        assert (directory / "session_tree.json").is_file()
        assert (directory / "attribute_source.md").is_file()
        row = json.loads((directory / "input_badcase.json").read_bytes())["bad_cases"][0]
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            f"skills/{skill}/make_probe_report.py",
            "--input-badcase",
            "input_badcase.json",
            "--bad-case-id",
            row["bad_case_id"],
            "--conclusion",
            self.verdict,
            "--confidence",
            str(self.confidence),
            "--evidence-ref",
            "event:main:1",
            "--root-cause",
            self.cause,
            "--proposal-change",
            "复核并如实汇报验证结果",
            *(("--probe_object", row["object"]) if self.verdict != "inconclusive" else ()),
            "--attribute-type",
            self.category,
            "--probe-description",
            self.cause,
            "--probe-analysis",
            f"{self.cause}。依据见输入中的 {row['bad_case_id']}。",
            "--output",
            "probe_report.json",
            cwd=directory,
        )
        assert await proc.wait() == 0
        return 10


class FrozenTrackingAgent(ScriptAgent):
    """Frozen-snapshot backend: records who staged and who executed the case."""

    provider_id = "frozen-tracking"
    stage_calls = 0
    run_calls = 0

    def stage_skill(self, work: Path, name: str, files: Mapping[str, bytes]) -> str:
        type(self).stage_calls += 1
        return super().stage_skill(work, name, files)

    async def run_skill(self, request: SkillRunRequest, *, diagnostics: dict[str, Any]) -> int:
        type(self).run_calls += 1
        return await super().run_skill(request, diagnostics=diagnostics)


class DeployTrackingAgent(ScriptAgent):
    """Deployment backend after a provider switch: must not drive a frozen case."""

    provider_id = "deploy-tracking"
    stage_calls = 0
    run_calls = 0

    def stage_skill(self, work: Path, name: str, files: Mapping[str, bytes]) -> str:
        type(self).stage_calls += 1
        return super().stage_skill(work, name, files)

    async def run_skill(self, request: SkillRunRequest, *, diagnostics: dict[str, Any]) -> int:
        type(self).run_calls += 1
        return await super().run_skill(request, diagnostics=diagnostics)


@pytest.mark.parametrize(
    ("category", "verdict", "cause", "score"),
    [("flow", "attributed", "目标流程缺少校验", 0.73)]
    if os.environ.get("HE_TEST_LIVE_ATTRIBUTION") == "1"
    else [
        ("flow", "attributed", "目标流程缺少校验", 0.73),
        ("context", "attributed", "目标丢失输入上下文", 1.0),
        ("error", "non_target", "评分环境过期。修改目标只能改善汇报", 0.8635),
        ("error", "inconclusive", "已观测到错误。缺少判断归属的轨迹", 0.42),
        ("unknown", "inconclusive", "缺少轨迹", 0.0),
    ],
)
async def test_local_skill_report_to_sqlite(
    category: str,
    verdict: str,
    cause: str,
    score: float,
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use a real CLI only when explicitly enabled for a synthetic acceptance run."""
    db = attribution_harness.database
    monkeypatch.setattr(ScriptAgent, "category", category)
    monkeypatch.setattr(ScriptAgent, "verdict", verdict)
    monkeypatch.setattr(ScriptAgent, "cause", cause)
    monkeypatch.setattr(ScriptAgent, "confidence", score)
    use_claude = os.environ.get("HE_TEST_LIVE_ATTRIBUTION") == "1"
    monkeypatch.setitem(factory._REGISTRY, ScriptAgent.provider_id, ScriptAgent)
    settings = Settings(
        attribution_package_dir=tmp_path / "attribute",
        ai_agent_provider="claude-code" if use_claude else ScriptAgent.provider_id,
        attribution_timeout_seconds=150,
    )
    packages = AttributionSkillPackageService(
        AttributionSkillPackageRepository(db),
        settings.attribution_package_dir,
        settings.attribution_default_skill_path,
    )
    service = LocalAttribution(
        settings,
        packages,
        AttributionSkillService(AttributionSkillRepository(db)),
        db,
        Source(),
        build_agent_provider(settings),
        StubRootPayloadStore(),
    )
    run = await load_run(db)
    default = await service.resolve(run.workspace_id, "")
    assert default.skill_key == "attribute-badcases"
    zipout = io.BytesIO()
    with zipfile.ZipFile(zipout, "w") as archive:
        archive.writestr(
            "SKILL.md",
            "---\nname: acceptance-skill\ndescription: Attribution acceptance case\n---\n"
            "Read input_badcase.json. Treat the reported object as the actual target. "
            "Classify this synthetic case as flow. Use python3 "
            "skills/acceptance-skill/make_probe_report.py "
            "to write probe_report.json in the working directory. Stop after success.",
        )
    user_id = await create_user(db, username="acceptance")
    package = await packages.upload(
        workspace_id=run.workspace_id,
        uploader_id=user_id,
        uploader_name="admin",
        archive_name="acceptance.zip",
        archive=zipout.getvalue(),
    )
    async with db.transaction() as session:
        await session.execute(
            insert(evolution_targets).values(
                id="acceptance-target",
                workspace_id=run.workspace_id,
                object_type="skill",
                object_name=run.target_name,
                repo_url=run.repo_url,
                sub_dir=run.sub_dir,
                default_ref=run.target_version,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    bound = await service.bind(run.workspace_id, "acceptance-target", "default-attribute-badcases")
    assert bound.id == "default-attribute-badcases" and bound.source == "target"
    assert (
        await service.resolve(run.workspace_id, "acceptance-target")
    ).skill_key == default.skill_key
    assert (await packages.detail(run.workspace_id, "default-attribute-badcases")).targets == [
        run.target_name
    ]
    await service.bind(run.workspace_id, "acceptance-target", package.id)
    selected = await service.resolve(run.workspace_id, "acceptance-target")
    assert selected.skill_key == "acceptance-skill"
    assert (await packages.detail(run.workspace_id, package.id)).targets == [run.target_name]
    await service.bind(run.workspace_id, "acceptance-target", "default-attribute-badcases")
    await packages.delete(run.workspace_id, package.id)
    assert (await service.resolve(run.workspace_id, "")).content_hash == default.content_hash
    if os.environ.get("HE_TEST_PLATFORM_SKILL") == "1":
        selected = default
    run = replace(
        run,
        attribution_engine=ENGINE,
        attribution_skill_key=selected.skill_key,
        attribution_skill_revision=selected.revision,
        attribution_skill_content_hash=selected.content_hash,
    )
    store = AttributionRepository(db)
    runner = AttributionRunner(
        store,
        engine_factory=service.engine,
        skill_resolver=service,
        prepare_input=service.prepare_input,
    )
    if not use_claude:

        async def timeout(*args: object, **kwargs: object) -> int:
            raise TimeoutError

        with monkeypatch.context() as simulated_failure:
            simulated_failure.setattr(ScriptAgent, "run_skill", timeout)
            with pytest.raises(RunBlocked):
                await runner.run(run, [potential_case()], True)
        output = service.root(run.workspace_id) / "attribute_output" / run.id / CASE_ID
        failure = json.loads((output / "attribute_log.json").read_bytes())
        assert (failure["stage"], failure["status"]) == ("agent", "timeout")
        assert not (output / "probe_report.json").exists()
    summary = await runner.run(run, [potential_case()], True)
    assert summary.created == 1
    linked = await store.linked_probe_ids(run.id)
    async with db.session() as session:
        persisted = (
            (
                await session.execute(
                    select(probe_reports).where(probe_reports.c.probe_id == linked[CASE_ID])
                )
            )
            .mappings()
            .one()
        )
    artifact = (
        service.root(run.workspace_id) / "attribute_output" / run.id / CASE_ID / "probe_report.json"
    )
    audit = json.loads(artifact.with_name("attribute_log.json").read_bytes())
    assert audit["status"] == "report_validated" and audit["badcaseId"] == CASE_ID
    assert audit["prompt"].startswith(
        f"使用 {selected.skill_key} skill：读取 skills/"  # noqa: RUF001
    )
    assert audit["prompt"].endswith("并生成归因报告。")
    assert (service.root(run.workspace_id) / audit["inputManifest"]).is_file()
    history = artifact.parent / "logs" / audit["attempt"] / "attribute_log.json"
    assert json.loads(history.read_bytes()) == audit
    assert not (artifact.parent / audit["attempt"]).exists()
    assert audit["agent"] == settings.ai_agent_provider
    if not use_claude:
        assert audit["model"] == {"selection": "provider-default"}
        assert len(list(artifact.parent.glob("logs/*/attribute_log.json"))) == 2
        assert failure["attempt"] != audit["attempt"]
    assert persisted["report_payload"]["sourceReport"] == json.loads(artifact.read_bytes())
    source = persisted["report_payload"]["sourceReport"]
    reported = source["confidence"]
    assert isinstance(reported, float) and 0 <= reported <= 1
    assert reported == persisted["confidence"] == persisted["report_payload"]["confidence"]
    assert "CONFIDENCE_NOT_REPORTED" not in persisted["report_payload"]["warnings"]
    assert source["selected_target"]["name"] == run.target_name
    assert (
        persisted["conclusion"] == source["conclusion"] == persisted["report_payload"]["conclusion"]
    )
    if not use_claude:
        assert reported == score
        assert source["conclusion"] == verdict
        assert source["root_cause"] == cause
        assert source["proposal"]["change"]
        assert source["evidence_references"] == ["event:main:1"]
        assert any(
            e["reference"] == "event:main:1" for e in persisted["report_payload"]["evidence"]
        )
        assert persisted["attribute_type"] == (category if verdict == "attributed" else None)
    assert bool(await store.list_clusterable_probes(run.id)) == (
        source["conclusion"] == "attributed"
    )
    detail = await AttributionReadService(store, ProblemRepository(db)).detail(
        CASE_ID, linked[CASE_ID], WorkspaceReadScope.for_workspace(run.workspace_id)
    )
    assert detail.conclusion == source["conclusion"]
    assert detail.report is not None and detail.report.source_report == source
    assert detail.confidence == detail.report.confidence == reported
    tampered = persisted["report_payload"]["sourceReport"].copy()
    tampered["probe_id"] = "wrong-session"

    original = tampered["from_bad_cases"][0]
    input_text = json.dumps(
        {
            "session_id": run.id,
            "selected_target": source["selected_target"],
            "bad_cases": [original],
        }
    )
    with pytest.raises(ValueError, match="canonical"):
        canonical_report(packages.writer_path, input_text, tampered, artifact.parent)
    assert json.loads(artifact.read_bytes())["probe_id"] != "wrong-session"
    assert persisted["execution_manifest"]["modelConfigFingerprint"] != "none"
    replay = await runner.run(replace(run, id=OTHER_RUN_ID), [potential_case()], True)
    assert replay.reused == 1
    assert await store.list_clusterable_probes(OTHER_RUN_ID) == await store.list_clusterable_probes(
        run.id
    )


def test_stage_attempt_hands_the_writer_shim_to_the_provider(tmp_path: Path) -> None:
    """The staged file set carries the shim; the frozen writer lands in ``.platform``.

    A provider materializes the neutral layout (and may copy it when the host
    refuses symlinks); both the neutral path and the copy must expose the shim
    so an agent that follows the frozen guide still hits the platform receipt.
    """
    snapshot = tmp_path / "snapshot"
    skill = snapshot / "skill"
    skill.mkdir(parents=True)
    guide = b"# Guide\n"
    original_writer = b"print('frozen writer')\n"
    (skill / "SKILL.md").write_bytes(guide)
    (skill / "make_probe_report.py").write_bytes(original_writer)
    manifest = {
        "files": {
            "SKILL.md": hashlib.sha256(guide).hexdigest(),
            "make_probe_report.py": hashlib.sha256(original_writer).hexdigest(),
        }
    }
    work = tmp_path / "work"
    work.mkdir()
    shim = Path(writer_entrypoint.__file__).read_bytes()
    staged: dict[str, bytes] = {}

    class RecordingProvider(FakeAIAgentProvider):
        provider_id = "recording"

        def stage_skill(self, work: Path, name: str, files: Mapping[str, bytes]) -> str:
            staged.update(files)
            neutral = work / "skills" / name
            for relative, content in files.items():
                destination = neutral / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(content)
            # The copy-shaped alias a no-symlink host gets.
            shutil.copytree(neutral, work / ".claude" / "skills" / name)
            return ""

    prefix = LocalAttribution._stage_attempt(
        snapshot,
        work,
        "attribute-badcases",
        manifest,
        cast(Any, SimpleNamespace(local_input={"input_badcase.json": "{}"})),
        RecordingProvider(),
    )

    assert prefix == ""
    assert staged["SKILL.md"] == guide
    assert staged["make_probe_report.py"] == shim
    assert (work / ".platform" / "make_probe_report.py").read_bytes() == original_writer
    alias = work / ".claude" / "skills" / "attribute-badcases" / "make_probe_report.py"
    assert alias.read_bytes() == shim
    assert (work / "skills/attribute-badcases/SKILL.md").read_bytes() == guide
    assert (work / "input_badcase.json").read_text(encoding="utf-8") == "{}"


async def test_skill_case_drives_staging_from_the_frozen_provider(
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deployment switch still replays an old snapshot through its frozen provider."""
    db = attribution_harness.database
    FrozenTrackingAgent.stage_calls = 0
    FrozenTrackingAgent.run_calls = 0
    DeployTrackingAgent.stage_calls = 0
    DeployTrackingAgent.run_calls = 0
    monkeypatch.setitem(factory._REGISTRY, FrozenTrackingAgent.provider_id, FrozenTrackingAgent)
    monkeypatch.setitem(factory._REGISTRY, DeployTrackingAgent.provider_id, DeployTrackingAgent)
    # Canonical re-invocation is covered by its own tests; keep this case about provider identity.
    monkeypatch.setattr(local_attribution, "canonical_report", lambda *args, **kwargs: args[2])
    settings = Settings(
        attribution_package_dir=tmp_path / "attribute",
        ai_agent_provider=DeployTrackingAgent.provider_id,
        attribution_timeout_seconds=150,
    )
    packages = AttributionSkillPackageService(
        AttributionSkillPackageRepository(db),
        settings.attribution_package_dir,
        settings.attribution_default_skill_path,
    )
    skills = AttributionSkillService(AttributionSkillRepository(db))
    frozen_settings = Settings(
        attribution_package_dir=tmp_path / "attribute",
        ai_agent_provider=FrozenTrackingAgent.provider_id,
        attribution_timeout_seconds=150,
    )
    frozen_service = LocalAttribution(
        frozen_settings,
        packages,
        skills,
        db,
        Source(),
        build_agent_provider(frozen_settings),
        StubRootPayloadStore(),
    )
    service = LocalAttribution(
        settings,
        packages,
        skills,
        db,
        Source(),
        build_agent_provider(settings),
        StubRootPayloadStore(),
    )
    run = await load_run(db)
    selected = await frozen_service.resolve(run.workspace_id, "")
    assert selected.skill_key == "attribute-badcases"
    run = replace(
        run,
        attribution_engine=ENGINE,
        attribution_skill_key=selected.skill_key,
        attribution_skill_revision=selected.revision,
        attribution_skill_content_hash=selected.content_hash,
    )
    store = AttributionRepository(db)
    runner = AttributionRunner(
        store,
        engine_factory=service.engine,
        skill_resolver=service,
        prepare_input=service.prepare_input,
    )

    summary = await runner.run(run, [potential_case()], True)

    assert summary.created == 1
    assert (FrozenTrackingAgent.stage_calls, FrozenTrackingAgent.run_calls) == (1, 1)
    assert (DeployTrackingAgent.stage_calls, DeployTrackingAgent.run_calls) == (0, 0)


@pytest.mark.parametrize(
    "args",
    [
        ["--confidence=0.73"],
        ["--conclusion=maybe", "--confidence=0.73"],
        ["--conclusion=attributed", "--attribute-type=unknown", "--confidence=0.73"],
        ["--conclusion=attributed"],
        *[
            ["--conclusion=attributed", f"--confidence={value}"]
            for value in ("-0.01", "1.01", "nan", "inf", "-inf", "true", "text")
        ],
    ],
)
def test_writer_rejects_invalid_verdict_or_confidence(tmp_path: Path, args: list[str]) -> None:
    """Both a valid verdict and a finite confidence are required for every new report."""
    writer = Settings().attribution_default_skill_path.with_name("make_probe_report.py")
    data = tmp_path / "input_badcase.json"
    output = tmp_path / "probe_report.json"
    data.write_text(
        json.dumps(
            {
                "session_id": "session",
                "selected_target": {"name": "target", "type": "skill", "version": "v1"},
                "bad_cases": [{"bad_case_id": "case"}],
            }
        )
    )
    main = runpy.run_path(str(writer))["main"]
    argv = [
        "--input-badcase",
        str(data),
        "--bad-case-id",
        "case",
        "--root-cause",
        "Unknown",
        "--attribute-type",
        "error",
        "--probe-description",
        "Finding",
        "--probe-analysis",
        "Trace",
        "--output",
        str(output),
        *args,
    ]
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    assert code == 2
    assert not output.exists()


def test_handwritten_report_has_no_writer_receipt(tmp_path: Path) -> None:
    (tmp_path / "probe_report.json").write_text("{}")
    with pytest.raises(ValueError, match="did not invoke"):
        LocalAttribution._read_emission(tmp_path)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("skill", "skill"),
        ("agent", "agent"),
        ("agents", "agent"),
        ("knowledge", "knowledge"),
    ],
)
def test_writer_target_type_preserves_reported_source(kind: str, expected: str) -> None:
    writer = Settings().attribution_default_skill_path.with_name("make_probe_report.py")
    report = runpy.run_path(str(writer))["build_report"](
        session_id="root",
        selected_target={"name": "target", "type": "skill", "version": "v1"},
        conclusion="non_target",
        confidence=0.94,
        root_cause="upstream owner",
        evidence_references=[],
        bad_case={"bad_case_id": "case", "type": "skill", "object": "reporter"},
        probe_object="owner",
        object_version="v1",
        attribute_type="flow",
        probe_description="test",
        probe_analysis="test",
        probe_type=kind,
        detail_description=None,
        proposal=None,
    )
    assert report["probe_type"] == expected
    assert report["from_bad_cases"][0]["type"] == "skill"


def test_writer_generates_stable_bounded_ids_for_long_report_inputs() -> None:
    writer = Settings().attribution_default_skill_path.with_name("make_probe_report.py")
    build_report = runpy.run_path(str(writer))["build_report"]

    def report_id(name: str, case_id: str, revision: str = "tag:v1") -> str:
        report = build_report(
            session_id="10000000-0000-4000-8000-000000000001",
            selected_target={"type": "skill", "name": name, "version": "v1", "revision": revision},
            bad_case={"bad_case_id": case_id},
            conclusion="inconclusive",
            confidence=0.15,
            root_cause="missing trace",
            evidence_references=[],
            probe_object=None,
            object_version=None,
            attribute_type="unknown",
            probe_description="not enough evidence",
            probe_analysis="no trace",
            probe_type=None,
            detail_description=None,
            proposal=None,
        )
        return str(report["probe_id"])

    target = "长名称-" + "x" * 100
    case = "case-" + "y" * 59
    probe_id = report_id(target, case)
    assert re.fullmatch(r"[0-9a-f]{64}", probe_id)
    assert report_id(target, case) == probe_id
    assert report_id(target, case, "tag:v2") != probe_id
    assert report_id(target, case[:-1] + "z") != probe_id
    assert report_id("a*b", "c") != report_id("a", "b*c")


@pytest.mark.parametrize("explicit_verdict", [False, True])
def test_frozen_writer_is_validated_before_normalization(
    tmp_path: Path, explicit_verdict: bool
) -> None:
    row = {"bad_case_id": "case"}
    original = json.dumps({"bad_cases": [row]})
    draft: dict[str, Any] = {
        "probe_id": "immutable-id",
        "probe_type": "agents",
        "probe_object": "owner",
        "object_version": "v1",
        "attribute_type": "flow",
        "probe_description": "test",
        "probe_analysis": "test",
        "from_bad_cases": [{"bad_case_id": "case", "type": "skill"}],
    }
    if explicit_verdict:
        draft.update(conclusion="non_target", root_cause="upstream", evidence_references=[])
    writer = tmp_path / "frozen.py"
    writer.write_text(
        "import pathlib,sys\npathlib.Path(sys.argv[-1]).write_text(" + repr(json.dumps(draft)) + ")"
    )
    with pytest.raises(ValueError, match="provenance"):
        canonical_report(
            writer,
            original,
            {**draft, "probe_id": "tampered"},
            tmp_path,
            explicit_conclusion=explicit_verdict,
            model_confidence=False,
        )
    report = canonical_report(
        writer,
        original,
        draft,
        tmp_path,
        explicit_conclusion=explicit_verdict,
        model_confidence=False,
    )
    assert (
        json.loads((tmp_path / "probe_report.json").read_bytes())
        == report
        == {**draft, "probe_type": "agent"}
    )


async def test_historical_inline_binding_can_freeze_and_recover_its_exact_revision(
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Freeze the prior registry instructions and platform writer for an upgraded target."""
    from app.errors import AppError
    from app.service.evolution.attribution_skills import AttributionSkillCreate

    db = attribution_harness.database
    monkeypatch.setitem(factory._REGISTRY, ScriptAgent.provider_id, ScriptAgent)
    settings = Settings(attribution_package_dir=tmp_path, ai_agent_provider=ScriptAgent.provider_id)
    repo = AttributionSkillRepository(db)
    registry = AttributionSkillService(repo)
    packages = AttributionSkillPackageService(
        AttributionSkillPackageRepository(db), tmp_path, settings.attribution_default_skill_path
    )
    runtime = LocalAttribution(
        settings,
        packages,
        registry,
        db,
        Source(),
        build_agent_provider(settings),
        StubRootPayloadStore(),
    )
    workspace = "ws-default"
    target_id = "existing-inline-target"
    revision = await registry.create(
        workspace,
        AttributionSkillCreate(
            skill_key="inline-analysis",
            display_name="Old inline Skill",
            content={"instructions": "Inspect the saved trace and cite its evidence.", "tools": []},
        ),
    )
    run = await load_run(db)
    async with db.transaction() as session:
        await session.execute(
            insert(evolution_targets).values(
                id=target_id,
                workspace_id=workspace,
                object_type="skill",
                object_name=run.target_name,
                repo_url=run.repo_url,
                sub_dir=run.sub_dir,
                default_ref=run.target_version,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    await repo.bind(workspace_id=workspace, revision_id=revision.id, target_id=target_id)
    selected = await runtime.effective(workspace, target_id)
    assert selected.id == revision.id and selected.executor_type == "local_agent"
    frozen = await runtime.resolve(workspace, target_id)
    path = runtime.root(workspace) / "attribute_skill/snapshots" / frozen.content_hash
    assert "cite its evidence" in (path / "skill/SKILL.md").read_text()
    assert (path / "skill/make_probe_report.py").read_bytes() == packages.writer_path.read_bytes()
    saved = await runtime.resolve_snapshot(
        workspace, frozen.skill_key, frozen.revision, frozen.content_hash
    )
    assert saved.content["name"] == revision.skill_key
    with pytest.raises(ValueError, match="identity mismatch"):
        await runtime.resolve_snapshot(
            workspace, frozen.skill_key, frozen.revision + 1, frozen.content_hash
        )
    with pytest.raises(AppError):
        await runtime.resolve(workspace, "missing-target")
    with pytest.raises(AppError):
        await runtime.effective(workspace, "missing-target")
    stale = await runtime.resolve_snapshot(
        workspace, revision.skill_key, revision.revision, revision.content_hash
    )
    assert stale.content["instructions"] == selected.content["instructions"]


def test_canonical_report_retains_detail_and_proposal_for_verified_input(tmp_path: Path) -> None:
    """Keep optional fields and preserve the last valid report when validation fails."""
    writer = Settings().attribution_default_skill_path.with_name("make_probe_report.py")
    row = {"bad_case_id": "case", "type": "skill", "object": "reporter"}
    target = {"name": "target", "type": "skill", "version": "v1"}
    original = json.dumps({"session_id": "session", "selected_target": target, "bad_cases": [row]})
    report = runpy.run_path(str(writer))["build_report"](
        session_id="session",
        selected_target=target,
        conclusion="non_target",
        confidence=0.7345,
        root_cause="Missing input from upstream",
        evidence_references=["event:agent:1"],
        bad_case=row,
        probe_type="agent",
        probe_object="owner",
        object_version="main",
        attribute_type="context",
        probe_description="Missing input",
        probe_analysis="No input appeared in the trace.",
        detail_description="Test evidence",
        proposal={"change": "Pass the input."},
    )
    assert canonical_report(writer, original, report, tmp_path) == report
    assert report["confidence"] == 0.7345
    for invalid, reason in (
        ({"conclusion": None}, "report field conclusion"),
        ({"confidence": None}, "report field confidence"),
        ({"confidence": True}, "report field confidence"),
        ({"confidence": float("nan")}, "report field confidence"),
        ({"selected_target": {"name": "another"}}, "canonical"),
        ({"probe_type": None}, "probe_type"),
        ({"probe_object": ""}, "report field"),
        ({"from_bad_cases": []}, "provenance"),
        ({"proposal": {"omitted_field": "not in the input contract"}}, "proposal field"),
    ):
        with pytest.raises(ValueError, match=reason):
            canonical_report(writer, original, {**report, **invalid}, tmp_path)
        assert json.loads((tmp_path / "probe_report.json").read_bytes()) == report


def runtime_service(
    db: Any,
    tmp_path: Path,
    payload_store: StubRootPayloadStore,
) -> LocalAttribution:
    """Build the real local-Agent runtime without a paid provider."""
    settings = Settings(
        attribution_package_dir=tmp_path / "attribute",
        ai_agent_provider="fake",
    )
    return LocalAttribution(
        settings,
        AttributionSkillPackageService(
            AttributionSkillPackageRepository(db),
            settings.attribution_package_dir,
            settings.attribution_default_skill_path,
        ),
        AttributionSkillService(AttributionSkillRepository(db)),
        db,
        Source(),
        FakeAIAgentProvider(settings),
        payload_store,
    )


def evidence_item(session_id: str = "attribution-session") -> AttributionInput:
    """Build the minimal input consumed by the evidence classifier."""
    return AttributionInput(
        bad_case_id="case-skip",
        workspace_id="ws-default",
        session_id=session_id,
        probe_type="skill",
        probe_object="deep-research",
        object_version="tag:v2.0.0",
        policy_version="v1",
        attribution_engine=ENGINE,
        bad_case_type="self",
        title="synthetic case",
        description="synthetic description",
        hit_reason="self_report",
        order_state="comparable",
    )


async def test_session_evidence_maps_a_missing_tree_to_evidence_unavailable(
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing normalized tree is a skip, never a generic attribution failure."""
    service = runtime_service(attribution_harness.database, tmp_path, StubRootPayloadStore())

    async def missing(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(service.sessions, "tree_snapshot", missing)

    with pytest.raises(AttributionEvidenceUnavailable) as raised:
        await service._session_evidence(evidence_item())

    assert raised.value.reason == "SESSION_TREE_UNAVAILABLE"
    assert "Session tree" in raised.value.detail


@pytest.mark.parametrize(
    "code",
    [
        ErrorCode.PAYLOAD_LOCATOR_UNRESOLVED,
        ErrorCode.UPSTREAM_NOT_AVAILABLE,
        ErrorCode.UPSTREAM_INVALID_RESPONSE,
        ErrorCode.SESSION_QUERY_UNAVAILABLE,
        ErrorCode.SESSION_SOURCE_REQUEST_FAILED,
        ErrorCode.SESSION_SOURCE_TIMEOUT,
    ],
)
async def test_session_evidence_maps_upstream_codes_to_evidence_unavailable(
    code: ErrorCode,
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every locator/upstream-unavailable code becomes a bounded skip reason."""
    store = StubRootPayloadStore()
    service = runtime_service(attribution_harness.database, tmp_path, store)
    tree = await service.sessions.tree_snapshot(
        "96000000-0000-4000-8000-000000000001",
        WorkspaceReadScope.for_workspace("ws-default"),
    )
    assert tree is not None

    async def available(*_args: object, **_kwargs: object) -> object:
        return tree

    async def unavailable(_root: object) -> tuple[object, ...]:
        raise AppError(
            status_code=502,
            code=code,
            message="upstream trace is gone",
        )

    monkeypatch.setattr(service.sessions, "tree_snapshot", available)
    monkeypatch.setattr(store, "get_root", unavailable)

    with pytest.raises(AttributionEvidenceUnavailable) as raised:
        await service._session_evidence(evidence_item("96000000-0000-4000-8000-000000000001"))

    assert raised.value.reason == code.value
    assert raised.value.detail == "upstream trace is gone"


async def test_session_evidence_keeps_non_evidence_errors_as_failures(
    attribution_harness: Harness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the closed upstream set degrades to a skip; other AppErrors still fail."""
    store = StubRootPayloadStore()
    service = runtime_service(attribution_harness.database, tmp_path, store)
    tree = await service.sessions.tree_snapshot(
        "96000000-0000-4000-8000-000000000001",
        WorkspaceReadScope.for_workspace("ws-default"),
    )
    assert tree is not None

    async def available(*_args: object, **_kwargs: object) -> object:
        return tree

    async def not_found(_root: object) -> tuple[object, ...]:
        raise AppError(
            status_code=404,
            code=ErrorCode.NOT_FOUND,
            message="unexpected store failure",
        )

    monkeypatch.setattr(service.sessions, "tree_snapshot", available)
    monkeypatch.setattr(store, "get_root", not_found)

    with pytest.raises(AppError) as raised:
        await service._session_evidence(evidence_item("96000000-0000-4000-8000-000000000001"))

    assert raised.value.code == ErrorCode.NOT_FOUND
