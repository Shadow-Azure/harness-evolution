"""Case-scoped stdio tools for Claude attribution on Linux without bubblewrap."""

from __future__ import annotations

import codecs
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

from mcp.server import MCPServer
from pydantic import BaseModel, ConfigDict, Field

_EVIDENCE = (
    "input_badcase.json",
    "session_tree.json",
    "traces.json",
    "trace_coverage.json",
    "attribute_source.md",
)
_PAGE_BYTES = 16_384


class LegacyReportFields(BaseModel):
    """Analysis fields supported by frozen writers predating model confidence."""

    model_config = ConfigDict(extra="forbid", strict=True)
    probe_object: str | None = None
    probe_type: Literal["skill", "agent", "knowledge"] | None = None
    object_version: str | None = None
    attribute_type: Literal["prompt", "model", "error", "flow", "context", "unknown"]
    conclusion: Literal["attributed", "non_target", "inconclusive"]
    root_cause: str
    evidence_references: list[str] = Field(default_factory=list)
    probe_description: str
    probe_analysis: str
    detail_description: str | None = None
    proposal_target_skill: str | None = None
    proposal_target_location: str | None = None
    proposal_change: str | None = None
    proposal_expected_behavior: str | None = None
    proposal_evaluation_plan: str | None = None


class ReportFields(LegacyReportFields):
    """Inputs to the current writer. Paths and case ID belong to the server."""

    confidence: float = Field(
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Confidence in the chosen verdict given the case evidence.",
    )


class CaseTools:
    """Expose only staged evidence, bound Skill text and the frozen platform writer."""

    def __init__(self, directory: Path) -> None:
        self.work = directory.resolve(strict=True)
        skills = self.work / "skills"
        (self.skill,) = skills.iterdir()
        if self.skill.resolve(strict=True) != self.skill or not self.skill.is_dir():
            raise ValueError("invalid staged Skill")
        self.files = {name: self.work / name for name in _EVIDENCE}
        self.files.update(
            (f"skill/{path.relative_to(self.skill)}", path)
            for path in self.skill.rglob("*")
            if path.name != "make_probe_report.py" and not path.is_symlink() and path.is_file()
        )
        self.files = {
            name: path
            for name, path in self.files.items()
            if path.is_file() and path.resolve() == path
        }

    def read_evidence(self, path: str = "", offset: int = 0) -> dict[str, Any]:
        """List files with no path, or read a UTF-8 page, continuing at the returned next_offset."""
        if not path:
            return {"files": sorted(self.files)}
        source = self.files.get(path)
        if source is None or source.resolve() != source or offset < 0:
            raise ValueError("unknown evidence file or invalid offset")
        with source.open("rb") as reader:
            size = os.fstat(reader.fileno()).st_size
            if offset > size:
                raise ValueError("offset exceeds file size")
            reader.seek(offset)
            block = reader.read(_PAGE_BYTES)
        decoder = codecs.getincrementaldecoder("utf-8")()
        end = offset + len(block)
        content = decoder.decode(block, final=end == size)
        cursor = end - len(decoder.getstate()[0])
        return {"text": content, "next_offset": cursor if cursor < size else None}

    def write_probe_report(self, report: LegacyReportFields) -> str:
        """Call make_probe_report.py for this case and write probe_report.json with its receipt."""
        input_path = self.files["input_badcase.json"]
        writer = self.skill / "make_probe_report.py"
        output = self.work / "probe_report.json"
        protected = (
            input_path,
            writer,
            output,
            self.work / ".platform/make_probe_report.py",
            self.work / ".platform/receipt.json",
        )
        if any(path.resolve() != path for path in protected):
            raise ValueError("invalid staged writer or report path")
        (case,) = json.loads(input_path.read_bytes())["bad_cases"]
        args = [
            sys.executable,
            "-I",
            str(writer),
            "--input-badcase",
            str(input_path),
            f"--bad-case-id={case['bad_case_id']}",
            "--output",
            str(output),
        ]
        for name, value in report.model_dump(
            exclude_none=True, exclude={"evidence_references"}
        ).items():
            flag = name if name in {"probe_type", "probe_object"} else name.replace("_", "-")
            args.append(f"--{flag}={value}")
        args.extend(f"--evidence-ref={reference}" for reference in report.evidence_references)
        result = subprocess.run(  # noqa: S603 - the verified shim and both paths are platform-owned.
            args,
            cwd=self.work,
            env={"PATH": os.defpath},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            text=True,
            check=False,
        )
        if result.returncode:
            raise ValueError(f"platform writer rejected the report: {result.stderr.strip()[:512]}")
        return "probe_report.json"


def create_server(directory: Path) -> MCPServer[Any]:
    tools = CaseTools(directory)
    server: MCPServer[Any] = MCPServer("attribution", log_level="WARNING")
    server.tool()(tools.read_evidence)
    if (tools.work / ".platform/model-confidence").is_file():

        @server.tool()
        def write_probe_report(report: ReportFields) -> str:
            """Write the verdict and your confidence given the case evidence."""
            return tools.write_probe_report(report)
    else:
        server.tool()(tools.write_probe_report)
    return server


if __name__ == "__main__":
    create_server(Path(sys.argv[1])).run(transport="stdio")
