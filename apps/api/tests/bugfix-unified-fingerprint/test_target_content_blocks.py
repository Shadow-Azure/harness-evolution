"""Target content resolver splits Skill/Agent templates at the separator (#820)."""

from __future__ import annotations

from app.service.evolution.target_content import TargetContentResolver
from app.service.evolution.template_blocks import split_template
from app.utils.definition import definition_file_hash, definition_hash, normalize_definition_body
from tests.target_content_support import FakeDefinitionSource

FLAGGED = (
    "---\nname: report-writer\n---\n# 报告\n\n对 $ARGUMENTS 执行以下流程。\n"
    "\n## 尾部\n逐项确认后输出结论。"
)
EDGE = "---\nname: edge\n---\n$ARGUMENTS\n第二行\n第三行"
PLAIN = "---\nname: plain\n---\n无分隔符的正文\n第二行"


class BodySource(FakeDefinitionSource):
    """Definition source whose body the test controls."""

    def __init__(self, body: str) -> None:
        self.body = body


async def test_flagged_template_yields_blocks_and_diagnostics() -> None:
    resolver = TargetContentResolver(BodySource(FLAGGED))
    resolved = await resolver.resolve(
        object_type="skill",
        repo_url="https://example.invalid/r.git",
        sub_dir="skills/x",
        version="main",
    )
    body = normalize_definition_body(FLAGGED.split("---\n", 2)[2])
    assert body is not None
    structure = split_template(body, "$ARGUMENTS")
    assert resolved.target_revision == f"digest:{definition_file_hash(FLAGGED)}"
    assert resolved.blocks == structure.blocks
    assert resolved.has_separator
    assert not resolved.separator_edge
    assert resolved.empty_blocks == 0
    assert [block.line_count for block in resolved.blocks] == [2, 3]


async def test_edge_separator_and_custom_separator_are_reported() -> None:
    resolver = TargetContentResolver(BodySource(EDGE))
    resolved = await resolver.resolve(
        object_type="skill",
        repo_url="https://example.invalid/r.git",
        sub_dir="skills/x",
        version="main",
    )
    assert resolved.has_separator
    assert resolved.separator_edge
    assert resolved.blocks is not None
    assert [block.line_count for block in resolved.blocks] == [2]

    custom = TargetContentResolver(BodySource(FLAGGED), separator="执行")
    resolved_custom = await custom.resolve(
        object_type="skill",
        repo_url="https://example.invalid/r.git",
        sub_dir="skills/x",
        version="main",
    )
    body = normalize_definition_body(FLAGGED.split("---\n", 2)[2])
    assert body is not None
    assert resolved_custom.has_separator
    assert resolved_custom.blocks == split_template(body, "执行").blocks


async def test_plain_template_is_one_block_without_separator() -> None:
    resolver = TargetContentResolver(BodySource(PLAIN))
    resolved = await resolver.resolve(
        object_type="agent",
        repo_url="https://example.invalid/r.git",
        sub_dir="agents/x",
        version="main",
    )
    assert not resolved.has_separator
    assert resolved.blocks is not None
    assert len(resolved.blocks) == 1
    assert resolved.blocks[0].line_count == 2


KNOWLEDGE_BODY = "# 文档\n正文"


class _Knowledge:
    """Document seam returning one body for a bare revision."""

    def __init__(self, documents: dict[tuple[str, ...], str]) -> None:
        self._documents = documents

    async def read_document(self, *, repo_url: str, sub_dir: str, revision: str) -> str | None:
        del repo_url, sub_dir
        return self._documents.get((revision,))


async def test_prefixed_and_knowledge_inputs_have_no_blocks() -> None:
    resolver = TargetContentResolver(BodySource(PLAIN))
    prefixed = await resolver.resolve(
        object_type="skill",
        repo_url="https://example.invalid/r.git",
        sub_dir="skills/x",
        version="digest:" + "a" * 64,
    )
    assert prefixed.blocks is None
    assert not prefixed.has_separator
    assert prefixed.target_revision == "digest:" + "a" * 64

    knowledge = TargetContentResolver(
        BodySource(PLAIN), knowledge=_Knowledge({("v1",): KNOWLEDGE_BODY})
    )
    resolved = await knowledge.resolve(
        object_type="knowledge",
        repo_url="https://example.invalid/r.git",
        sub_dir="docs",
        version="v1",
    )
    assert resolved.target_revision == f"digest:{definition_hash(KNOWLEDGE_BODY)}"
    assert resolved.blocks is None
