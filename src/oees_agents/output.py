"""What a target renders: files it owns outright and blocks it manages inside files."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, TypeVar

from oees_agents.errors import OeesAgentsError

V = TypeVar("V")


class RenderError(OeesAgentsError):
    """The manifest asks for something the content cannot provide."""


@dataclass(frozen=True)
class ManagedBlock:
    """Text kept between the shared-rule markers inside a file the project also edits."""

    body: str
    placement: Literal["top", "bottom"]
    max_bytes: int | None = None


def _frozen(items: Mapping[str, V]) -> Mapping[str, V]:
    return MappingProxyType(dict(sorted(items.items())))


@dataclass(frozen=True)
class Output:
    """A render, with every mapping sorted by path and read-only."""

    files: Mapping[str, bytes] = field(default_factory=dict)
    blocks: Mapping[str, ManagedBlock] = field(default_factory=dict)
    optional: Mapping[str, str] = field(default_factory=dict)
    """Files written only where the user has no file of their own, each with the
    advice for a user who keeps theirs ("" when there is none)."""
    notes: Mapping[str, str] = field(default_factory=dict)
    """What to tell the user when a file is written, such as a step it needs."""
    required: frozenset[str] = frozenset()
    """Paths that a tool needs to get its rules at all, such as the rules file of
    Claude Code. If the writer must leave one untouched, it writes nothing."""

    def __post_init__(self) -> None:
        for name in ("files", "blocks", "optional", "notes"):
            object.__setattr__(self, name, _frozen(getattr(self, name)))
        object.__setattr__(self, "required", frozenset(self.required))

    @property
    def paths(self) -> set[str]:
        return {*self.files, *self.blocks}


def merge_outputs(outputs: Iterable[Output]) -> Output:
    files: dict[str, bytes] = {}
    blocks: dict[str, ManagedBlock] = {}
    optional: dict[str, str] = {}
    notes: dict[str, str] = {}
    required: set[str] = set()
    for output in outputs:
        for path in output.paths:
            # Targets may share a path only when they render it identically
            # (claude and codex both render AGENTS.md).
            ours = _render_of(path, files, blocks, optional, notes)
            theirs = _render_of(path, output.files, output.blocks, output.optional, output.notes)
            if (path in files or path in blocks) and ours != theirs:
                raise RenderError(f"{path} is rendered differently by more than one target")
        files.update(output.files)
        blocks.update(output.blocks)
        optional.update(output.optional)
        notes.update(output.notes)
        required.update(output.required)
    return Output(
        files=files, blocks=blocks, optional=optional, notes=notes, required=frozenset(required)
    )


def _render_of(path: str, *tables: Mapping[str, object]) -> tuple[object, ...]:
    """Everything one render says about `path`."""
    return tuple(table.get(path) for table in tables)
