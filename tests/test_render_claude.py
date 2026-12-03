import json
import posixpath
import re
from dataclasses import replace
from pathlib import Path

import pytest

from oees_agents import profiles
from oees_agents.blocks import BEGIN, END, splice
from oees_agents.content import Content, load_content
from oees_agents.manifest import Extras, Manifest
from oees_agents.output import Output
from oees_agents.scope import machine_layout
from oees_agents.targets.claude import render

from conftest import (
    COMMAND_SKILLS,
    CONDUCT,
    CONTEXT_BEGIN,
    CORE_SUBAGENTS,
    DEFAULTS,
    EXTENDED_SUBAGENTS,
    IN_PROJECT,
    KITS,
    PATTERN_SKILLS,
    PROJECT,
    under,
    write,
)

DENIED = (
    "Bash(git push*)",
    "Bash(git reset --hard*)",
    "Bash(git rebase -i*)",
    "Bash(git rebase --interactive*)",
    "Bash(git filter-branch*)",
)
PYTHON_ALLOWS = (
    "Bash(uv sync)",
    "Bash(uv run pytest *)",
    "Bash(pytest *)",
    "Bash(ruff *)",
    "Bash(mypy *)",
)
IMPORT = re.compile(r"^@(\S+\.md)$", re.MULTILINE)


def manifest(**overrides: object) -> Manifest:
    base = Manifest(
        source="v1.0.0",
        targets=("claude",),
        project=PROJECT,
        defaults=DEFAULTS,
        kits=("django-drf", "htmx-alpine"),
        extras=Extras(),
    )
    return replace(base, **overrides)  # type: ignore[arg-type]  # overrides are test inputs


@pytest.fixture
def content(content_root: Path) -> Content:
    return load_content(content_root)


def claude_block(output: Output) -> str:
    block = output.blocks[".claude/CLAUDE.md"]
    assert block.placement == "top"
    return block.body


def settings(output: Output) -> dict[str, dict[str, list[str]]]:
    data: dict[str, dict[str, list[str]]] = json.loads(output.files[".claude/settings.json"])
    return data


def test_a_project_claude_md_block_only_imports_the_root_agents_md(content: Content) -> None:
    body = claude_block(render(manifest(), content, IN_PROJECT))

    assert body == "@../AGENTS.md\n"


def test_the_agents_md_block_opens_with_the_project_context(content: Content) -> None:
    block = render(manifest(), content, IN_PROJECT).blocks["AGENTS.md"]

    assert block.placement == "bottom"
    assert block.body.startswith(CONTEXT_BEGIN)


def test_a_project_install_needs_both_files_that_carry_the_rules(content: Content) -> None:
    output = render(manifest(), content, IN_PROJECT)

    assert output.required == {"AGENTS.md", ".claude/CLAUDE.md"}


def test_a_project_install_writes_no_rule_files_for_claude_code(content: Content) -> None:
    output = render(manifest(), content, IN_PROJECT)

    assert under(output, ".claude/rules/") == set()


def test_the_import_appears_once_after_two_renders(content: Content) -> None:
    block = render(manifest(), content, IN_PROJECT).blocks[".claude/CLAUDE.md"]

    twice = splice(splice(b"# Project\n", block), block).decode()

    assert twice.count("@../AGENTS.md") == 1
    assert twice.count(BEGIN) == 1


def test_project_text_around_the_managed_block_survives_byte_for_byte(content: Content) -> None:
    block = render(manifest(), content, IN_PROJECT).blocks[".claude/CLAUDE.md"]
    before = b"# Portal\n\nLocal notes before.\n\n"
    after = b"\n## Local\n\nKeep  this   spacing.\n"
    existing = before + f"{BEGIN}\n\nold rules\n\n{END}\n".encode() + after

    result = splice(existing, block)

    assert result.startswith(before)
    assert result.endswith(after)
    assert b"old rules" not in result


def test_a_claude_md_without_markers_keeps_its_bytes_under_the_block(content: Content) -> None:
    block = render(manifest(), content, IN_PROJECT).blocks[".claude/CLAUDE.md"]
    existing = b"# Portal\n\nOur own instructions.\n"

    result = splice(existing, block)

    assert result.startswith(BEGIN.encode())
    assert result.endswith(existing)


def test_settings_deny_destructive_git_and_never_rm_or_hooks(content: Content) -> None:
    data = settings(render(manifest(), content, IN_PROJECT))

    assert set(data) == {"permissions", "claudeMdExcludes"}
    assert data["permissions"]["deny"] == list(DENIED)
    entries = [*data["permissions"]["allow"], *data["permissions"]["deny"]]
    assert not [entry for entry in entries if re.search(r"\brm\b", entry)]


def test_settings_are_formatted_json_with_a_trailing_newline(content: Content) -> None:
    raw = render(manifest(), content, IN_PROJECT).files[".claude/settings.json"]

    assert raw == (json.dumps(json.loads(raw), indent=2) + "\n").encode()


def test_settings_allow_the_project_checks(content: Content) -> None:
    allow = settings(render(manifest(), content, IN_PROJECT))["permissions"]["allow"]

    assert {"Bash(make check)", "Bash(make check *)"} <= set(allow)
    assert {"Bash(make check-fast)", "Bash(make check-fast *)"} <= set(allow)
    assert {"Bash(git status)", "Bash(git status *)"} <= set(allow)


def test_every_allow_rule_matches_one_whole_command(content: Content) -> None:
    everything = manifest(kits=("django-drf", "fastapi", "htmx-alpine"))
    allow = settings(render(everything, content, IN_PROJECT))["permissions"]["allow"]

    # "Bash(ls*)" also allows "lsof"; "Bash(ls *)" allows only ls and its arguments.
    assert [rule for rule in allow if "*" in rule and not rule.endswith(" *)")] == []


def test_no_allow_rule_runs_an_arbitrary_command(content: Content) -> None:
    everything = manifest(kits=("django-drf", "fastapi", "htmx-alpine"))
    allow = settings(render(everything, content, IN_PROJECT))["permissions"]["allow"]

    # `uv run`, `uvx` and `npx` run any program; `find` runs one with -exec or deletes.
    runners = ("Bash(uv *)", "Bash(uv run *)", "Bash(uvx", "Bash(npx *)", "Bash(find")
    assert [rule for rule in allow if rule.startswith(runners)] == []


def test_settings_json_is_optional_so_a_projects_own_file_wins(content: Content) -> None:
    assert ".claude/settings.json" in render(manifest(), content, IN_PROJECT).optional


def test_a_python_kit_allows_its_toolchain(content: Content) -> None:
    allow = settings(render(manifest(kits=("django-drf", "fastapi")), content, IN_PROJECT))[
        "permissions"
    ]["allow"]

    assert set(PYTHON_ALLOWS) <= set(allow)
    assert len(allow) == len(set(allow))


def test_a_kitless_manifest_allows_no_toolchain(content: Content) -> None:
    allow = settings(render(manifest(kits=()), content, IN_PROJECT))["permissions"]["allow"]

    assert not set(PYTHON_ALLOWS) & set(allow)
    assert "Bash(tsc *)" not in allow


def test_a_typescript_kit_allows_npm_tsc_and_eslint(
    content: Content, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(profiles.KIT_TOOLCHAINS, "htmx-alpine", ("typescript",))

    allow = settings(render(manifest(kits=("htmx-alpine",)), content, IN_PROJECT))["permissions"][
        "allow"
    ]

    assert {"Bash(npm run lint *)", "Bash(tsc *)", "Bash(eslint *)"} <= set(allow)
    assert "Bash(pytest *)" not in allow


def test_no_subagents_means_no_agents_and_no_reviewing_skill(content: Content) -> None:
    output = render(manifest(extras=Extras(subagents="none")), content, IN_PROJECT)

    assert not under(output, ".claude/agents/")
    assert not under(output, ".claude/skills/reviewing/")


def test_core_subagents_install_the_core_six_and_reviewing(content: Content) -> None:
    output = render(manifest(extras=Extras(subagents="core")), content, IN_PROJECT)

    assert under(output, ".claude/agents/") == {
        f".claude/agents/{name}.md" for name in CORE_SUBAGENTS
    }
    assert ".claude/skills/reviewing/SKILL.md" in output.paths


def test_extended_subagents_install_all_twelve(content: Content) -> None:
    output = render(manifest(extras=Extras(subagents="extended")), content, IN_PROJECT)

    assert under(output, ".claude/agents/") == {
        f".claude/agents/{name}.md" for name in (*CORE_SUBAGENTS, *EXTENDED_SUBAGENTS)
    }
    assert (
        output.files[".claude/agents/ui-reviewer.md"]
        == content.subagents["extended"]["ui-reviewer"].raw
    )


def test_commands_install_with_their_skills(content: Content) -> None:
    output = render(manifest(), content, IN_PROJECT)

    assert under(output, ".claude/commands/") == {
        f".claude/commands/{name}.md" for name in COMMAND_SKILLS
    }
    for name in (*COMMAND_SKILLS, *PATTERN_SKILLS):
        assert f".claude/skills/{name}/SKILL.md" in output.paths


def test_commands_off_installs_no_commands(content: Content) -> None:
    output = render(manifest(extras=Extras(commands=False)), content, IN_PROJECT)

    assert not under(output, ".claude/commands/")


def test_kit_templates_land_under_the_kit_skill(content: Content) -> None:
    output = render(manifest(kits=("fastapi",)), content, IN_PROJECT)

    assert (
        output.files[".claude/skills/fastapi/templates/Makefile"]
        == (content.kits["fastapi"].files["templates/Makefile"])
    )
    assert ".claude/skills/fastapi/SKILL.md" in output.paths
    for disabled in KITS:
        if disabled != "fastapi":
            assert not [path for path in output.paths if f"/{disabled}/" in path]


def test_kit_template_dotfiles_land_under_the_kit_skill(content_root: Path) -> None:
    dotfiles = ("templates/.github/workflows/ci.yml", "templates/.env.example")
    for relative in dotfiles:
        write(content_root / "content/kits/fastapi" / relative, f"{relative}\n")

    output = render(manifest(kits=("fastapi",)), load_content(content_root), IN_PROJECT)

    for relative in dotfiles:
        assert output.files[f".claude/skills/fastapi/{relative}"] == f"{relative}\n".encode()


def test_every_import_resolves_to_a_rendered_path(content: Content) -> None:
    output = render(manifest(), content, IN_PROJECT)
    importers = {path: data.decode() for path, data in output.files.items()}
    importers[".claude/CLAUDE.md"] = claude_block(output)
    rendered = output.paths

    imports = [
        (path, target)
        for path, text in importers.items()
        if path.startswith(".claude/commands/") or path == ".claude/CLAUDE.md"
        for target in IMPORT.findall(text)
    ]

    assert [target for path, target in imports if path == ".claude/CLAUDE.md"] == ["../AGENTS.md"]
    assert len(imports) == len(COMMAND_SKILLS) + 1  # each command imports its skill
    for path, target in imports:
        assert posixpath.normpath(posixpath.join(posixpath.dirname(path), target)) in rendered


def test_without_a_project_there_is_no_context_block_and_no_check_allows(
    content: Content,
) -> None:
    output = render(manifest(project=None), content, IN_PROJECT)

    body = output.blocks["AGENTS.md"].body
    assert CONTEXT_BEGIN not in body
    assert body.startswith("## Shared engineering rules")
    assert not any("make check" in entry for entry in settings(output)["permissions"]["allow"])


def test_files_are_sorted_by_path(content: Content) -> None:
    output = render(manifest(), content, IN_PROJECT)

    assert list(output.files) == sorted(output.files)


def test_a_blank_check_command_never_allows_every_command(content: Content) -> None:
    project = replace(PROJECT, check="make check", check_fast="  ")

    allow = settings(render(manifest(project=project), content, IN_PROJECT))["permissions"]["allow"]

    assert "Bash(*)" not in allow
    assert not [entry for entry in allow if entry.startswith("Bash( ")]
    assert "Bash(make check *)" in allow


def test_a_machine_install_writes_under_the_claude_config_dir(
    content: Content, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config/claude"))

    output = render(manifest(scope="machine", project=None), content, machine_layout())

    assert all(path.startswith("config/claude/") for path in output.paths)
    assert "config/claude/settings.json" in output.optional
    block = output.blocks["config/claude/CLAUDE.md"].body
    assert "oees-agents update --machine" in block
    assert CONTEXT_BEGIN not in block


MACHINE_RULES_EXCLUDE = ["**/rules/oees-agents/**"]


def test_a_project_install_tells_claude_code_to_skip_the_machine_rules(content: Content) -> None:
    data: dict[str, object] = json.loads(
        render(manifest(), content, IN_PROJECT).files[".claude/settings.json"]
    )

    assert data["claudeMdExcludes"] == MACHINE_RULES_EXCLUDE


def test_a_machine_install_keeps_its_rules_in_a_folder_a_project_can_skip(
    content: Content, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    output = render(manifest(scope="machine", project=None), content, machine_layout())

    assert under(output, ".claude/rules/") == {
        f".claude/rules/oees-agents/{name}.md" for name in (*CONDUCT, *DEFAULTS)
    }
    assert "`rules/oees-agents/`" in claude_block(output)
    assert "claudeMdExcludes" not in settings(output)
    assert not [path for path in output.paths if path.endswith("AGENTS.md")]
    assert output.required == frozenset()


def test_the_machine_claude_md_block_is_the_header_alone(
    content: Content, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    output = render(manifest(scope="machine", project=None), content, machine_layout())

    assert claude_block(output) == (
        "## Shared engineering rules\n"
        "Generated by oees-agents from `.oees-agents.toml`. Claude Code loads each rule from "
        "the `rules/oees-agents/` directory next to this file. A project with its own "
        "oees-agents install skips these rules. Edit the manifest and run "
        "`oees-agents update --machine`; keep your own instructions outside this block.\n"
    )
