"""Input visibility and writer integrity in the Linux attribution tool server."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from pydantic import ValidationError

from app.third_party_api.ai_agent import attribution_case_tools
from app.third_party_api.ai_agent.attribution_case_tools import CaseTools, ReportFields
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
    first_page = "xx" + "树" * 87_380
    prompt = first_page + "树尾"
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
    first = server.read_evidence("attribute_source.md")
    assert first == {"text": first_page, "next_offset": 262_142}
    assert server.read_evidence("attribute_source.md", first["next_offset"]) == {
        "text": "树尾",
        "next_offset": None,
    }
    with pytest.raises(ValueError, match="offset"):
        server.read_evidence("skill/SKILL.md", 1000)
    (skill / "SKILL.md").unlink()
    (skill / "SKILL.md").symlink_to(other)
    with pytest.raises(ValueError, match="unknown evidence"):
        server.read_evidence("skill/SKILL.md")


async def test_large_evidence_page_and_inline_limit_over_stdio(case: Path) -> None:
    page = "x" * 262_144
    (case / "traces.json").write_text(page + "end", encoding="utf-8")
    spec = StdioServerParameters(
        command=sys.executable,
        args=["-I", attribution_case_tools.__file__, str(case)],
    )
    async with Client(spec) as client:
        reader = next(
            tool for tool in (await client.list_tools()).tools if tool.name == "read_evidence"
        )
        assert reader.meta == {"anthropic/maxResultSizeChars": 500_000}
        first = await client.call_tool("read_evidence", {"path": "traces.json"})
        assert not first.is_error
        assert first.structured_content == {"text": page, "next_offset": 262_144}
        second = await client.call_tool("read_evidence", {"path": "traces.json", "offset": 262_144})
        assert not second.is_error
        assert second.structured_content == {"text": "end", "next_offset": None}


def test_only_platform_writer_chooses_paths_and_case_identity(case: Path) -> None:
    fields = {
        "probe_object": "reporter",
        "probe_type": "agent",
        "attribute_type": "context",
        "conclusion": "attributed",
        "root_cause": "平台 writer 校验根因字段",
        "probe_description": "--output=just literal analysis",
        "probe_analysis": "说明",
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
