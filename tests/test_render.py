import posixpath
import re
from dataclasses import replace
from pathlib import Path

import pytest

from oees_agents import agents_md
from oees_agents.blocks import splice
from oees_agents.content import load_content
from oees_agents.context import context_block
from oees_agents.manifest import Extras, Manifest, Project, Target
from oees_agents.output import ManagedBlock, Output, RenderError, merge_outputs
from oees_agents.render import render

from conftest import CONTEXT_BEGIN, IN_PROJECT, PROJECT

KITS = ("django-drf", "htmx-alpine")


def manifest(**overrides: object) -> Manifest:
    base = Manifest(
        source="v1.0.0",
        targets=("claude",),
        project=PROJECT,
        defaults=("tdd", "git"),
        kits=KITS,
        extras=Extras(),
    )
    return replace(base, **overrides)  # type: ignore[arg-type]  # overrides are test inputs


def block_for(content_root: Path, project: Project = PROJECT, kits: tuple[str, ...] = KITS) -> str:
    return context_block(project, kits, load_content(content_root).context_template)


def test_the_context_block_states_the_project(content_root: Path) -> None:
    block = block_for(content_root)

    assert block == (
        "<!-- BEGIN OEES PROJECT CONTEXT -->\n"
        "## Project context\n"
        "**portal**: B2B multi-tenant platform where partners and vendors sell energy products.\n"
        "Used by: external partners, vendors, OEES operations. Blast radius: customer-facing.\n"
        "Stack: django-drf, htmx-alpine. Default branch: main.\n"
        "Checks: `make check-fast` while working, `make check` before handing over.\n"
        "Calibrate every judgement call to this context. Never assume the code is a throwaway.\n"
        "<!-- END OEES PROJECT CONTEXT -->\n"
    )


def test_the_context_block_without_kits_says_no_kit(content_root: Path) -> None:
    assert "Stack: no kit selected." in block_for(content_root, kits=())


def test_context_values_are_collapsed_to_one_line(content_root: Path) -> None:
    project = replace(PROJECT, description="Line one.\n\n  Line two.")

    assert "**portal**: Line one. Line two.\n" in block_for(content_root, project)


@pytest.mark.parametrize("value", ["<!-- sneaky", "ends here -->"])
def test_context_values_cannot_contain_comment_markers(content_root: Path, value: str) -> None:
    project = replace(PROJECT, users=value)

    with pytest.raises(RenderError, match=r"project\.users"):
        block_for(content_root, project)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"defaults": ("tdd", "yolo")}, "unknown default 'yolo'"),
        ({"kits": ("rails",)}, "unknown kit 'rails'"),
    ],
)
def test_render_refuses_names_the_content_does_not_have(
    content_root: Path, overrides: dict[str, object], message: str
) -> None:
    with pytest.raises(RenderError, match=message):
        render(manifest(**overrides), load_content(content_root), IN_PROJECT)


def test_render_is_deterministic(content_root: Path) -> None:
    content = load_content(content_root)

    assert render(manifest(), content, IN_PROJECT) == render(manifest(), content, IN_PROJECT)


def test_merging_outputs_refuses_two_owners_for_one_path() -> None:
    one = Output(files={"a.md": b"1"})
    two = Output(blocks={"a.md": ManagedBlock(body="x", placement="top")})

    with pytest.raises(RenderError, match=r"a\.md"):
        merge_outputs([one, two])


def test_merging_outputs_refuses_two_different_blocks_for_one_path() -> None:
    one = Output(blocks={"a.md": ManagedBlock(body="x", placement="bottom")})
    two = Output(blocks={"a.md": ManagedBlock(body="y", placement="bottom")})

    with pytest.raises(RenderError, match=r"a\.md"):
        merge_outputs([one, two])


def test_merging_outputs_keeps_one_copy_of_a_block_two_targets_share() -> None:
    shared = ManagedBlock(body="x", placement="bottom")

    merged = merge_outputs([Output(blocks={"a.md": shared}), Output(blocks={"a.md": shared})])

    assert merged.blocks == {"a.md": shared}


def test_merging_outputs_keeps_one_copy_of_a_file_two_targets_share() -> None:
    merged = merge_outputs([Output(files={"a.md": b"1"}), Output(files={"a.md": b"1"})])

    assert merged.files == {"a.md": b"1"}


def test_merging_outputs_refuses_two_different_files_for_one_path() -> None:
    with pytest.raises(RenderError, match=r"a\.md"):
        merge_outputs([Output(files={"a.md": b"1"}), Output(files={"a.md": b"2"})])


def test_merging_outputs_refuses_a_shared_path_with_different_advice() -> None:
    one = Output(files={"a.json": b"{}"}, optional={"a.json": "Add this to yours."})
    two = Output(files={"a.json": b"{}"})

    with pytest.raises(RenderError, match=r"a\.json"):
        merge_outputs([one, two])


def test_merging_outputs_requires_every_path_that_one_target_requires() -> None:
    one = Output(
        blocks={"a.md": ManagedBlock(body="x", placement="top")}, required=frozenset({"a.md"})
    )
    two = Output(files={"b.md": b"1"}, required=frozenset({"b.md"}))

    assert merge_outputs([one, two]).required == {"a.md", "b.md"}


@pytest.mark.parametrize("targets", [("claude",), ("claude", "codex")])
def test_claude_code_gets_the_same_agents_md_block_as_codex(
    content_root: Path, targets: tuple[Target, ...]
) -> None:
    content = load_content(content_root)

    rendered = render(manifest(targets=targets), content, IN_PROJECT)
    codex_only = render(manifest(targets=("codex",)), content, IN_PROJECT)

    assert rendered.blocks["AGENTS.md"] == codex_only.blocks["AGENTS.md"]


def test_all_three_targets_render_together(content_root: Path) -> None:
    rendered = render(
        manifest(targets=("claude", "cursor", "codex")), load_content(content_root), IN_PROJECT
    )

    assert {".claude/CLAUDE.md", "AGENTS.md"} <= set(rendered.blocks)
    assert ".cursor/rules/django-drf.mdc" in rendered.files
    assert ".claude/settings.json" in rendered.files


@pytest.mark.parametrize("target", ["claude", "cursor", "codex"])
def test_agents_md_targets_are_the_targets_that_write_the_block(
    content_root: Path, target: Target
) -> None:
    rendered = render(manifest(targets=(target,)), load_content(content_root), IN_PROJECT)

    assert ("AGENTS.md" in rendered.blocks) == (target in agents_md.TARGETS)


@pytest.mark.parametrize(
    "targets",
    [("cursor",), ("claude", "cursor"), ("codex", "cursor"), ("claude", "cursor", "codex")],
)
def test_cursor_reads_the_context_and_each_rule_once(
    content_root: Path, targets: tuple[Target, ...]
) -> None:
    content = load_content(content_root)
    rendered = render(manifest(targets=targets), content, IN_PROJECT)

    # Cursor reads the root AGENTS.md and every rule that always applies.
    read = [
        data.decode()
        for path, data in rendered.files.items()
        if path.startswith(".cursor/rules/") and b"\nalwaysApply: true\n" in data
    ]
    if "AGENTS.md" in rendered.blocks:
        read.append(splice(None, rendered.blocks["AGENTS.md"]).decode())
    text = "\n".join(read)

    assert text.count(CONTEXT_BEGIN) == 1
    for document in content.rules(("tdd", "git")):
        assert text.count(document.body.strip()) == 1, document.name


def test_this_repositorys_content_renders_every_target_with_resolvable_imports() -> None:
    content = load_content(Path(__file__).resolve().parents[1])
    everything = manifest(
        targets=("claude", "cursor", "codex"),
        defaults=tuple(content.defaults),
        kits=tuple(content.kits),
        extras=Extras(subagents="extended"),
    )

    rendered = render(everything, content, IN_PROJECT)

    paths = rendered.paths
    sources = {
        **{path: data.decode() for path, data in rendered.files.items() if path.endswith(".md")},
        ".claude/CLAUDE.md": rendered.blocks[".claude/CLAUDE.md"].body,
    }
    for path, text in sources.items():
        for target in re.findall(r"^@(\S+\.md)$", text, re.MULTILINE):
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            assert resolved in paths, f"{path} imports {target}"
    agents_md = splice(None, rendered.blocks["AGENTS.md"])
    assert len(agents_md) < 32 * 1024
    assert all(
        data.startswith(b"---\ndescription: ")
        for path, data in rendered.files.items()
        if path.startswith(".cursor/")
    )
