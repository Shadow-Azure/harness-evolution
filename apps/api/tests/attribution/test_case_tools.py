"""Input visibility and writer integrity in the Linux attribution tool server."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.third_party_api.ai_agent.attribution_case_tools import (
    CaseTools,
    ReportFields,
    create_server,
)
from app.third_party_api.attribution import writer_entrypoint


@pytest.fixture
def case(tmp_path: Path) -> Path:
    work = tmp_path / "case"
    skill = work / "skills/original"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Use this case.")
    (skill / "references").mkdir()
    (skill / "references/guide.md").write_text("Read these examples.")
    shutil.copyfile(writer_entrypoint.__file__, skill / "make_probe_report.py")
    platform = work / ".platform"
    platform.mkdir()
    source = Path(__file__).resolve().parents[4] / "attribute-badcases/make_probe_report.py"
    shutil.copyfile(source, platform / source.name)
    (work / "input_badcase.json").write_text(
        json.dumps(
            {
                "session_id": "one-session",
                "selected_target": {
                    "name": "reporter",
                    "type": "skill",
                    "version": "v1",
                    "revision": "v1",
                },
                "bad_cases": [
                    {
                        "bad_case_id": "case-one",
                        "type": "skill",
                        "object": "reporter",
                        "object_version": "v1",
                        "bad_case_type": "discovery",
                    }
                ],
            }
        )
    )
    return work


def test_only_frozen_evidence_and_selected_skill_are_readable(case: Path) -> None:
    other = case.parent / "another-case.txt"
    other.write_text("another case")
    skill = case / "skills/original"
    (skill / "other.md").symlink_to(other)
    (case / "traces.json").symlink_to(other)
    # Create a page boundary inside a multibyte UTF-8 character.
    prompt = "x" + "树" * 14_000
    (case / "attribute_source.md").write_text(prompt)
    server = CaseTools(case)
    assert set(server.read_evidence()["files"]) == {
        "skill/SKILL.md",
        "skill/references/guide.md",
        "input_badcase.json",
        "attribute_source.md",
    }
    for denied in (
        "../another-case.txt",
        str(other),
        ".platform/receipt.json",
        "home",
        "skill/other.md",
        "traces.json",
        "skill/make_probe_report.py",
    ):
        with pytest.raises(ValueError, match="unknown evidence"):
            server.read_evidence(denied)
    parts = []
    offset = 0
    while True:
        page = server.read_evidence("attribute_source.md", offset)
        parts.append(page["text"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] > offset
        offset = page["next_offset"]
    assert len(parts) > 1 and "".join(parts) == prompt
    with pytest.raises(ValueError, match="offset"):
        server.read_evidence("skill/SKILL.md", 1000)
    (skill / "SKILL.md").unlink()
    (skill / "SKILL.md").symlink_to(other)
    with pytest.raises(ValueError, match="unknown evidence"):
        server.read_evidence("skill/SKILL.md")


def test_only_platform_writer_chooses_paths_and_case_identity(case: Path) -> None:
    fields = {
        "probe_object": "reporter",
        "probe_type": "agent",
        "attribute_type": "context",
        "conclusion": "attributed",
        "confidence": 0.73,
        "root_cause": "平台 writer 校验根因字段",
        "probe_description": "--output=just literal analysis",
        "probe_analysis": "说明",
        "evidence_references": ["event:main:1", "event:sub:2"],
    }
    for key in ("bad_case_id", "output", "input_badcase", "command"):
        with pytest.raises(ValidationError):
            ReportFields.model_validate({**fields, key: "outside"})
    tools = CaseTools(case)
    with pytest.raises(ValueError, match="platform writer rejected"):
        tools.write_probe_report(ReportFields.model_validate({**fields, "probe_object": "other"}))
    assert not (case / "probe_report.json").exists()
    assert tools.write_probe_report(ReportFields.model_validate(fields)) == "probe_report.json"
    output = case / "probe_report.json"
    report = json.loads(output.read_bytes())
    assert report["from_bad_cases"][0]["bad_case_id"] == "case-one"
    assert report["probe_description"] == fields["probe_description"]
    assert report["confidence"] == 0.73
    assert report["evidence_references"] == fields["evidence_references"]
    assert json.loads((case / ".platform/receipt.json").read_bytes()) == {
        "path": output.name,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    output.unlink()
    other = case.parent / "another-output"
    output.symlink_to(other)
    with pytest.raises(ValueError, match="invalid staged writer"):
        tools.write_probe_report(ReportFields.model_validate(fields))
    assert not other.exists()


def test_inconclusive_case_tool_report_without_a_causal_object(case: Path) -> None:
    fields = ReportFields(
        conclusion="inconclusive",
        confidence=0.35,
        attribute_type="unknown",
        root_cause="缺少轨迹",
        probe_analysis="执行结果缺失",
        probe_description="归属待确认",
    )
    CaseTools(case).write_probe_report(fields)
    report = json.loads((case / "probe_report.json").read_bytes())
    assert report["confidence"] == 0.35
    assert "probe_object" not in report


@pytest.mark.parametrize("score", [True, "0.8", None, -0.1, 1.1, float("nan"), float("inf")])
def test_case_tool_rejects_invalid_model_confidence(score: object) -> None:
    with pytest.raises(ValidationError, match="confidence"):
        ReportFields.model_validate(
            {
                "confidence": score,
                "conclusion": "non_target",
                "attribute_type": "error",
                "root_cause": "外部错误",
                "probe_analysis": "核对执行结果",
                "probe_description": "外部错误",
            }
        )


@pytest.mark.parametrize("scored", [False, True])
async def test_advertised_tool_schema_matches_frozen_writer(case: Path, scored: bool) -> None:
    if scored:
        (case / ".platform/model-confidence").touch()
    tools = await create_server(case).list_tools()
    schema = next(tool.input_schema for tool in tools if tool.name == "write_probe_report")
    report = schema["properties"]["report"]
    if "$ref" in report:
        report = schema["$defs"][report["$ref"].split("/")[-1]]
    assert ("confidence" in report["properties"]) is scored
    assert ("confidence" in report["required"]) is scored
