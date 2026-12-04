import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from oees_agents import __version__, legacy, sources
from oees_agents.cli import app
from oees_agents.content import load_content
from oees_agents.manifest import MANIFEST_NAME, read_manifest, write_manifest
from oees_agents.output import ManagedBlock, Output
from oees_agents.writer import LOCK_NAME, sync

from conftest import DEFAULTS, REPO, build_content_tree

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "portal"
    path.mkdir()
    return path


def invoke(*args: str | Path, input: str | None = None) -> Result:
    return runner.invoke(app, [str(arg) for arg in args], input=input)


def init(project: Path, content_root: Path, *extra: str) -> Result:
    return invoke(
        "init",
        project,
        "--content-dir",
        content_root,
        "--yes",
        "--description",
        "B2B platform for energy partners.",
        "--users",
        "external partners",
        *extra,
    )


def test_init_with_flags_writes_the_manifest_files_and_lock(
    project: Path, content_root: Path
) -> None:
    result = init(
        project,
        content_root,
        "--target",
        "claude",
        "--target",
        "codex",
        "--kit",
        "fastapi",
        "--no-default",
        "tdd",
        "--blast-radius",
        "regulated",
        "--subagents",
        "extended",
    )

    assert result.exit_code == 0, result.output
    manifest = read_manifest(project / MANIFEST_NAME)
    assert manifest.targets == ("claude", "codex")
    assert manifest.kits == ("fastapi",)
    assert "tdd" not in manifest.defaults
    assert manifest.project is not None
    assert manifest.project.name == "portal"
    assert manifest.project.blast_radius == "regulated"
    assert manifest.extras.subagents == "extended"
    assert (project / LOCK_NAME).is_file()
    assert (project / ".claude/skills/fastapi/SKILL.md").is_file()
    assert (project / ".claude/rules/oees-agents.md").is_file()
    assert "`rules/oees-agents.md`" in (project / ".claude/CLAUDE.md").read_text()
    agents_md = (project / "AGENTS.md").read_text()
    assert "**portal**: B2B platform" in agents_md
    assert "content/defaults/tdd.md" not in agents_md
    assert not (project / ".cursor").exists()


def test_a_claude_only_install_writes_the_rules_file_and_agents_md(
    project: Path, content_root: Path
) -> None:
    result = init(project, content_root, "--target", "claude")
    check = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    rules = (project / ".claude/rules/oees-agents.md").read_text()
    assert "**portal**: B2B platform" in rules
    assert "<!-- Source: content/conduct/conduct.md -->" in rules
    assert "`rules/oees-agents.md`" in (project / ".claude/CLAUDE.md").read_text()
    assert "<!-- Source: content/conduct/conduct.md -->" in (project / "AGENTS.md").read_text()
    assert check.exit_code == 0, check.output


def test_init_answers_piped_questions_in_order(project: Path, content_root: Path) -> None:
    answers = "\n".join(
        [
            "",  # scope: this project
            "claude",  # targets
            "",  # name: keep the directory name
            "A platform.",  # description
            "vendors",  # users
            "customer-facing",  # blast radius
            "trunk",  # default branch
            "",  # check
            "make lint",  # fast check
            "django-drf, htmx-alpine",  # kits
            "tdd, git",  # defaults to keep
            "none",  # subagents
        ]
    )

    result = invoke("init", project, "--content-dir", content_root, input=answers + "\n")

    assert result.exit_code == 0, result.output
    manifest = read_manifest(project / MANIFEST_NAME)
    assert manifest.project is not None
    assert manifest.project.name == "portal"
    assert manifest.project.default_branch == "trunk"
    assert manifest.project.check == "make check"
    assert manifest.project.check_fast == "make lint"
    assert manifest.kits == ("django-drf", "htmx-alpine")
    assert manifest.defaults == ("tdd", "git")
    assert manifest.extras.subagents == "none"
    assert not (project / ".claude/agents").exists()


def test_init_without_a_required_flag_fails_and_writes_nothing(
    project: Path, content_root: Path
) -> None:
    result = invoke("init", project, "--content-dir", content_root, "--yes", "--users", "u")

    assert result.exit_code == 2
    assert "--description" in result.output
    assert list(project.iterdir()) == []


def test_init_rejects_an_unknown_kit(project: Path, content_root: Path) -> None:
    result = init(project, content_root, "--kit", "rails")

    assert result.exit_code == 2
    assert "unknown kit 'rails'" in result.output
    assert list(project.iterdir()) == []


def test_init_refuses_an_already_initialised_project(project: Path, content_root: Path) -> None:
    assert init(project, content_root).exit_code == 0

    again = init(project, content_root)

    assert again.exit_code == 1
    assert "oees-agents update" in again.output


def test_init_records_the_bundled_version_as_source(
    project: Path, content_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "bundled_root", lambda: content_root)

    result = invoke("init", project, "--yes", "--description", "d", "--users", "u")

    assert result.exit_code == 0, result.output
    assert read_manifest(project / MANIFEST_NAME).source == f"v{__version__}"


def test_init_from_a_content_dir_records_local_as_source(project: Path, content_root: Path) -> None:
    init(project, content_root)

    assert read_manifest(project / MANIFEST_NAME).source == "local"


def test_a_claude_install_beside_a_symlinked_agents_md_still_writes_the_rules_file(
    project: Path, content_root: Path
) -> None:
    (project / "CLAUDE.md").write_text("# Our notes\n")
    (project / "AGENTS.md").symlink_to("CLAUDE.md")

    result = init(project, content_root, "--target", "claude")

    assert result.exit_code == 0, result.output
    assert "AGENTS.md: is a symlink" in result.stdout
    assert (project / ".claude/rules/oees-agents.md").is_file()
    assert (project / "AGENTS.md").is_symlink()
    assert (project / "CLAUDE.md").read_text() == "# Our notes\n"


def test_init_writes_nothing_for_cursor_beside_codex_when_agents_md_is_a_symlink(
    project: Path, content_root: Path
) -> None:
    (project / "notes.md").write_text("# Our notes\n")
    (project / "AGENTS.md").symlink_to("notes.md")

    result = init(project, content_root, "--target", "cursor", "--target", "codex")

    assert result.exit_code == 1
    assert "AGENTS.md: is a symlink" in result.stderr
    assert "replace it with a regular file" in result.stderr
    assert not (project / ".cursor").exists()
    assert not (project / MANIFEST_NAME).exists()


V1_CLAUDE_MD = ManagedBlock(
    body="## Shared engineering rules\nClaude Code loads each rule from the `rules/` directory.\n",
    placement="top",
)


def v1_install(project: Path, content_root: Path) -> None:
    """What 1.0.0 left: one file per rule, CLAUDE.md naming rules/, and no AGENTS.md."""
    init(project, content_root, "--target", "claude")
    sync(
        project,
        Output(
            files={".claude/rules/git.md": b"# Git\n"}, blocks={".claude/CLAUDE.md": V1_CLAUDE_MD}
        ),
    )


def test_update_moves_a_v1_install_from_rule_files_to_one_rules_file(
    project: Path, content_root: Path
) -> None:
    v1_install(project, content_root)

    result = invoke("update", project, "--content-dir", content_root)
    check = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert not (project / ".claude/rules/git.md").exists()
    claude_md = (project / ".claude/CLAUDE.md").read_text()
    assert "`rules/oees-agents.md`" in claude_md
    assert "`rules/` directory" not in claude_md
    rules = (project / ".claude/rules/oees-agents.md").read_text()
    assert "<!-- Source: content/defaults/git.md -->" in rules
    assert check.exit_code == 0, check.output


def test_update_keeps_an_edited_v1_claude_md_block_and_still_moves_the_rules(
    project: Path, content_root: Path
) -> None:
    v1_install(project, content_root)
    claude_md = project / ".claude/CLAUDE.md"
    claude_md.write_text(claude_md.read_text().replace("directory.", "directory, as we like."))

    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert ".claude/CLAUDE.md: managed block modified" in result.stdout
    assert "directory, as we like." in claude_md.read_text()
    assert not (project / ".claude/rules/git.md").exists()
    assert (project / ".claude/rules/oees-agents.md").is_file()


def test_update_writes_nothing_while_the_rules_file_is_edited(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "claude")
    rules = project / ".claude/rules/oees-agents.md"
    rules.write_text(rules.read_text() + "Our own rule.\n")
    skill = next((project / ".claude/skills").rglob("SKILL.md"))
    skill.unlink()

    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert ".claude/rules/oees-agents.md: modified since oees-agents wrote it" in result.stderr
    assert rules.read_text().endswith("Our own rule.\n")
    assert not skill.exists()


def test_init_lists_files_it_would_not_overwrite(project: Path, content_root: Path) -> None:
    (project / ".claude/agents").mkdir(parents=True)
    (project / ".claude/agents/implementer.md").write_text("Our own implementer.\n")

    result = init(project, content_root, "--target", "claude")

    assert result.exit_code == 0, result.output
    assert ".claude/agents/implementer.md" in result.output
    assert "not written by oees-agents" in result.output
    assert (project / ".claude/agents/implementer.md").read_text() == "Our own implementer.\n"


def test_update_rerenders_from_the_manifest_and_removes_a_disabled_kit(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "claude", "--kit", "fastapi")
    manifest_path = project / MANIFEST_NAME
    write_manifest(manifest_path, replace(read_manifest(manifest_path), kits=()))

    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert not (project / ".claude/skills/fastapi").exists()


def test_update_never_re_adds_a_default_the_project_removed(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "claude", "--no-default", "tdd")

    invoke("update", project, "--content-dir", content_root)
    invoke("update", project, "--content-dir", content_root)

    assert "content/defaults/tdd.md" not in (project / "AGENTS.md").read_text()


def test_update_keeps_a_modified_file_unless_forced(project: Path, content_root: Path) -> None:
    init(project, content_root, "--target", "claude")
    agent = project / ".claude/agents/implementer.md"
    agent.write_text("our own implementer\n")
    (content_root / "content/subagents/core/implementer.md").write_text(
        '---\nname: implementer\ndescription: "Use for implementer: new."\n---\nNew.\n'
    )

    kept = invoke("update", project, "--content-dir", content_root)

    assert kept.exit_code == 0
    assert ".claude/agents/implementer.md" in kept.output
    assert agent.read_text() == "our own implementer\n"

    forced = invoke("update", project, "--content-dir", content_root, "--force")

    assert forced.exit_code == 0
    assert agent.read_text().endswith("New.\n")


def test_update_without_a_manifest_points_at_init(project: Path, content_root: Path) -> None:
    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert "oees-agents init" in result.output


def test_check_passes_right_after_init(project: Path, content_root: Path) -> None:
    init(project, content_root)

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert "up to date" in result.output


def test_check_fails_on_an_edited_generated_file(project: Path, content_root: Path) -> None:
    init(project, content_root, "--target", "cursor")
    (project / ".cursor/rules/git.mdc").write_text("edited\n")

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert ".cursor/rules/git.mdc" in result.output


def test_check_fails_when_the_manifest_changed_without_update(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "claude")
    manifest_path = project / MANIFEST_NAME
    manifest = read_manifest(manifest_path)
    write_manifest(
        manifest_path, replace(manifest, extras=replace(manifest.extras, subagents="none"))
    )

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert ".claude/agents/implementer.md" in result.output


def test_check_never_writes(project: Path, content_root: Path) -> None:
    init(project, content_root, "--target", "claude")
    (project / ".claude/agents/implementer.md").unlink()

    invoke("check", project, "--content-dir", content_root)

    assert not (project / ".claude/agents/implementer.md").exists()


def test_list_prints_kits_defaults_and_extras(content_root: Path) -> None:
    result = invoke("list", "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert "fastapi  The fastapi stack kit." in result.output
    assert "tdd  tdd default" in result.output
    assert "Conduct (always on)" in result.output
    assert "Loops" not in result.output
    assert "extended" in result.output


def test_a_malformed_manifest_is_reported_without_a_traceback(
    project: Path, content_root: Path
) -> None:
    (project / MANIFEST_NAME).write_text("version = 1\nsurprise = true\n")

    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert "unknown key 'surprise'" in result.output
    assert "Traceback" not in result.output


@pytest.fixture
def tagged_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repository = build_content_tree(tmp_path / "remote agents")
    (repository / "content/defaults/git.md").write_text("---\ndescription: g\n---\nTagged.\n")
    for command in (
        ["init", "-q", "-b", "main"],
        ["add", "."],
        ["commit", "-q", "-m", "content"],
        ["tag", "v9.9.9"],
    ):
        subprocess.run(["git", "-C", str(repository), *command], check=True)
    monkeypatch.setenv("OEES_AGENTS_REPOSITORY", str(repository))
    return repository


def test_init_with_ref_renders_that_tag_and_pins_it(project: Path, tagged_repository: Path) -> None:
    result = invoke(
        "init",
        project,
        "--ref",
        "v9.9.9",
        "--yes",
        "--description",
        "d",
        "--users",
        "u",
        "--target",
        "claude",
    )

    assert result.exit_code == 0, result.output
    assert read_manifest(project / MANIFEST_NAME).source == "v9.9.9"
    assert "Tagged.\n" in (project / "AGENTS.md").read_text()


def test_update_with_ref_changes_only_the_source_line(
    project: Path, content_root: Path, tagged_repository: Path
) -> None:
    init(project, content_root, "--target", "claude")
    manifest_path = project / MANIFEST_NAME
    with_comment = manifest_path.read_text().replace("[rules]", "# tdd stays\n[rules]")
    manifest_path.write_text(with_comment)

    result = invoke("update", project, "--ref", "v9.9.9")

    assert result.exit_code == 0, result.output
    assert manifest_path.read_text() == with_comment.replace('"local"', '"v9.9.9"')


def test_an_unknown_ref_fails_cleanly(project: Path, tagged_repository: Path) -> None:
    result = invoke(
        "init", project, "--ref", "v0.0.404", "--yes", "--description", "d", "--users", "u"
    )

    assert result.exit_code == 1
    assert "v0.0.404" in result.output
    assert list(project.iterdir()) == []


def test_verbose_logs_each_file_operation_as_json_with_a_run_id(
    project: Path, content_root: Path
) -> None:
    result = runner.invoke(
        app,
        [
            "--verbose",
            "init",
            str(project),
            "--content-dir",
            str(content_root),
            "--yes",
            "--description",
            "d",
            "--users",
            "u",
            "--target",
            "codex",
        ],
    )

    records = [json.loads(line) for line in result.stderr.splitlines() if line.startswith("{")]
    assert result.exit_code == 0, result.output
    expected = {"message": "wrote file", "path": "AGENTS.md"}.items()
    assert any(expected <= record.items() for record in records)
    assert len({record["run_id"] for record in records}) == 1
    assert all(record["run_id"] for record in records)


def test_check_reports_a_missing_block_without_creating_it(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "codex")
    (project / "AGENTS.md").unlink()

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert "stale or missing: AGENTS.md" in result.output
    assert not (project / "AGENTS.md").exists()


def test_check_reports_stale_rules_after_a_content_change(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "codex")
    before = (project / "AGENTS.md").read_bytes()
    with (content_root / "content/defaults/tdd.md").open("a") as handle:
        handle.write("\nAn additional canonical rule.\n")

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert "stale or missing: AGENTS.md" in result.output
    assert (project / "AGENTS.md").read_bytes() == before


LEGACY_FIXTURE = Path(__file__).resolve().parent / "fixtures/legacy/main"


@pytest.fixture
def legacy_project(project: Path) -> Path:
    shutil.copytree(LEGACY_FIXTURE, project, dirs_exist_ok=True, symlinks=True)
    return project


def init_legacy(project: Path, *extra: str) -> Result:
    return invoke(
        "init",
        project,
        "--content-dir",
        REPO,
        "--yes",
        "--description",
        "d",
        "--users",
        "u",
        *extra,
    )


def test_init_migrates_a_pre_manifest_install(legacy_project: Path) -> None:
    claude_md = legacy_project / ".claude/CLAUDE.md"
    claude_md.write_text("Project rule.\n" + claude_md.read_text())

    result = init_legacy(legacy_project)

    assert result.exit_code == 0, result.output
    assert "pre-manifest install" in result.output
    manifest = read_manifest(legacy_project / MANIFEST_NAME)
    assert set(manifest.defaults) == set(load_content(REPO).defaults)
    assert manifest.extras.subagents == "none"
    assert not (legacy_project / ".claude/skills/commit/commit.md").exists()
    assert (legacy_project / ".claude/skills/commit/SKILL.md").is_file()
    text = claude_md.read_text()
    assert "Project rule.\n" in text
    assert "@rules/" not in text
    check = invoke("check", legacy_project, "--content-dir", REPO)
    assert check.exit_code == 0, check.output


def test_init_keeps_a_legacy_install_when_agents_md_is_a_symlink_beside_cursor(
    legacy_project: Path,
) -> None:
    (legacy_project / "notes.md").write_text("# Notes\n")
    (legacy_project / "AGENTS.md").symlink_to("notes.md")
    rules = sorted(path.name for path in (legacy_project / ".claude/rules").iterdir())

    # Cursor beside claude reads its rules from AGENTS.md, so the symlink blocks the install.
    result = init_legacy(legacy_project, "--target", "claude", "--target", "cursor")

    assert result.exit_code == 1
    assert "AGENTS.md: is a symlink" in result.stderr
    assert sorted(path.name for path in (legacy_project / ".claude/rules").iterdir()) == rules
    assert not (legacy_project / MANIFEST_NAME).exists()


def test_init_keeps_and_lists_legacy_files_the_project_edited(legacy_project: Path) -> None:
    edited = legacy_project / ".claude/skills/plan/plan.md"
    edited.write_text("Our own tuned plan skill.\n")

    result = init_legacy(legacy_project)

    assert result.exit_code == 0, result.output
    assert ".claude/skills/plan/plan.md" in result.output
    assert edited.read_text() == "Our own tuned plan skill.\n"


def test_flags_override_what_a_legacy_install_implies(legacy_project: Path) -> None:
    result = init_legacy(legacy_project, "--subagents", "core", "--target", "claude")

    assert result.exit_code == 0, result.output
    manifest = read_manifest(legacy_project / MANIFEST_NAME)
    assert manifest.extras.subagents == "core"
    assert manifest.targets == ("claude",)


def test_init_treats_own_files_at_legacy_paths_as_a_new_install(
    project: Path, content_root: Path
) -> None:
    (project / ".claude").mkdir()
    (project / ".claude/CLAUDE.md").write_text("# Our notes\n")
    (project / ".cursor/rules").mkdir(parents=True)
    (project / ".cursor/rules/test.mdc").write_text("Our own test rule.\n")

    result = init(project, content_root)

    assert result.exit_code == 0, result.output
    assert "Migrated a pre-manifest install" not in result.output
    manifest = read_manifest(project / MANIFEST_NAME)
    assert manifest.targets == ("claude", "cursor")
    assert set(manifest.defaults) == set(DEFAULTS)
    assert manifest.extras.subagents == "core"


def test_a_projects_own_claude_settings_survive_init_and_pass_check(
    project: Path, content_root: Path
) -> None:
    own = project / ".claude/settings.json"
    own.parent.mkdir()
    own.write_text('{"permissions": {"allow": ["Bash(just test)"]}}\n')

    result = init(project, content_root, "--target", "claude")
    check = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 0, result.output
    assert ".claude/settings.json" in result.output
    assert own.read_text() == '{"permissions": {"allow": ["Bash(just test)"]}}\n'
    assert check.exit_code == 0, check.output


def test_init_without_a_terminal_or_yes_explains_how_to_run_unattended(
    project: Path, content_root: Path
) -> None:
    result = invoke("init", project, "--content-dir", content_root, input="")

    assert result.exit_code == 1
    assert "--yes" in result.stderr
    assert not (project / MANIFEST_NAME).exists()


def test_an_error_is_printed_once_without_json_logs(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_NAME).write_text("version = = 1\n")

    result = invoke("update", tmp_path)

    assert result.exit_code == 1
    assert result.stderr.count("error:") == 1
    assert '"level"' not in result.stderr


def test_check_says_to_force_when_a_file_was_edited_by_hand(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "codex", "--target", "claude")
    (project / ".claude/agents/implementer.md").write_text("Edited.\n")

    result = invoke("check", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert "update --force" in result.output


def test_update_changes_nothing_when_the_source_line_cannot_be_pinned(
    project: Path, content_root: Path
) -> None:
    init(project, content_root, "--target", "claude")
    manifest_path = project / MANIFEST_NAME
    manifest_path.write_text(
        manifest_path.read_text().replace('source = "local"', 'source = """v0.0.1"""')
    )
    (project / ".claude/agents/implementer.md").unlink()

    result = invoke("update", project, "--content-dir", content_root)

    assert result.exit_code == 1
    assert not (project / ".claude/agents/implementer.md").exists()


def test_a_legacy_error_is_reported_without_a_traceback(
    legacy_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise legacy.LegacyError("a legacy file changed; nothing removed")

    monkeypatch.setattr(legacy, "migrate", refuse)

    result = init_legacy(legacy_project)

    assert result.exit_code == 1
    assert "error: a legacy file changed; nothing removed" in result.stderr


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ("bad-content", "has no SKILL.md"),
        ("bad-lock", "is not valid TOML"),
        ("codex-home-outside", "CODEX_HOME points outside your home directory"),
    ],
)
def test_a_user_error_is_one_line_on_stderr_without_a_traceback(
    project: Path,
    content_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    setup: str,
    message: str,
) -> None:
    command = ["init", str(project), "--yes", "--content-dir", str(content_root)]
    command += ["--description", "d", "--users", "u", "--target", "codex"]
    if setup == "bad-content":
        (content_root / "skills/plan/SKILL.md").unlink()
    elif setup == "bad-lock":
        (project / LOCK_NAME).write_text("not = [toml\n")
    else:
        monkeypatch.setenv("CODEX_HOME", str(project.parent / "elsewhere"))
        command = ["init", "--machine", "--yes", "--content-dir", str(content_root)]

    result = runner.invoke(app, command)

    assert result.exit_code == 1
    assert [line for line in result.stderr.splitlines() if line.startswith("error:")] == [
        line for line in result.stderr.splitlines() if line.strip()
    ]
    assert message in result.stderr
    assert "Traceback" not in result.stderr
