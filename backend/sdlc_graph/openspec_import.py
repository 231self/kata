"""Read bounded OpenSpec deltas from a registered checkout, without following links."""

import hashlib
import json
import os
import re
import stat
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TypedDict

from pydantic import BaseModel, Field

SLUG = r"^[a-z0-9][a-z0-9-]{0,119}$"
MAX_ENTRIES = 250
MAX_DOCUMENT_BYTES = 32_768
MAX_CHANGE_BYTES = 131_072
MAX_REQUIREMENTS = 12
MAX_BRIEF = 8000
OPERATIONS = {"ADDED", "MODIFIED", "REMOVED", "RENAMED"}
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
RENAME = re.compile(r"^\s*-\s+(FROM|TO):\s*`?### Requirement:\s*(.*?)`?\s*$")


class OpenSpecError(ValueError):
    pass


class OpenSpecNotFound(OpenSpecError):
    pass


class OpenSpecStale(OpenSpecError):
    pass


class Requirement(BaseModel):
    id: int
    path: str
    operation: str
    name: str
    markdown: str


class Change(BaseModel):
    digest: str
    requirements: list[Requirement]
    source: str | None = None


class DeliverySpec(TypedDict):
    title: str
    brief: str
    acceptance: list[str]


class MarkdownInput(BaseModel, extra="forbid"):
    markdown: str = Field(min_length=1, max_length=MAX_DOCUMENT_BYTES)


class Selection(BaseModel, extra="forbid"):
    change: str = Field(pattern=SLUG)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    requirements: list[int] = Field(min_length=1, max_length=MAX_REQUIREMENTS)
    markdown: str | None = Field(
        default=None, min_length=1, max_length=MAX_DOCUMENT_BYTES
    )


@contextmanager
def _directory(path: Path | str, parent: int | None = None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _directories(fd: int) -> list[str]:
    with os.scandir(fd) as entries:
        names: list[str] = []
        for index, entry in enumerate(entries):
            if index == MAX_ENTRIES:
                raise OpenSpecError("The OpenSpec directory has too many entries.")
            if re.fullmatch(SLUG, entry.name) and entry.is_dir(follow_symlinks=False):
                names.append(entry.name)
        return sorted(names)


CHANGE_ROOTS = ("openspec/changes", "docs/openspec/changes")


@contextmanager
def _change_root(checkout: Path, prefix: str) -> Generator[int]:
    with ExitStack() as stack:
        fd = stack.enter_context(_directory(checkout))
        for part in prefix.split("/"):
            fd = stack.enter_context(_directory(part, fd))
        yield fd


def list_changes(checkout: Path) -> list[str]:
    names: set[str] = set()
    for prefix in CHANGE_ROOTS:
        try:
            with _change_root(checkout, prefix) as changes:
                names.update(_directories(changes))
        except FileNotFoundError:
            continue
        except OSError:
            raise OpenSpecError(
                "Could not read the checkout's OpenSpec changes."
            ) from None
    return sorted(names - {"archive"})


def _read_delta(directory: int) -> bytes:
    fd = os.open(
        "spec.md", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
    )
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise OpenSpecError("OpenSpec deltas must be regular Markdown files.")
        data = file.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise OpenSpecError("An OpenSpec delta exceeds 32 KiB.")
    return data


def _blocks(text: str, *, standalone: bool = False) -> Iterator[tuple[str, str, str]]:
    """Yield delta headings and complete requirement blocks, including scenarios."""
    lines = text.splitlines()
    fallback = "EXISTING" if standalone else ""
    operation = fallback
    start = None
    name = ""
    fence = ""
    for index, line in enumerate(lines):
        if marker := FENCE.match(line):
            run, suffix = marker.groups()
            if not fence:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence) and not suffix.strip():
                fence = ""
            continue
        if fence or not (heading := HEADING.match(line)):
            if not fence and operation == "RENAMED" and (rename := RENAME.match(line)):
                direction, value = rename.groups()
                if direction == "FROM":
                    start, name = index, value
                elif start is not None:
                    yield (
                        operation,
                        f"{name} → {value}",
                        "\n".join(lines[start : index + 1]),
                    )
                    start = None
            continue
        marks, title = heading.groups()
        if len(marks) > 3:
            continue
        if start is not None and operation != "RENAMED":
            yield operation, name, "\n".join(lines[start:index]).strip()
        start = None
        title = re.sub(r"\s+#+$", "", title)
        if len(marks) <= 2:
            category, _, suffix = title.partition(" ")
            operation = (
                category.upper()
                if len(marks) == 2
                and suffix.lower() == "requirements"
                and category.upper() in OPERATIONS
                else fallback
                if len(marks) == 1 or title.lower() == "requirements"
                else ""
            )
        elif (
            operation
            and operation != "RENAMED"
            and title.lower().startswith("requirement:")
        ):
            name = title.split(":", 1)[1].strip()
            if name:
                start = index
    if start is not None and operation != "RENAMED":
        yield operation, name, "\n".join(lines[start:]).strip()


def read_change(checkout: Path, name: str) -> Change:
    if not re.fullmatch(SLUG, name) or name == "archive":
        raise OpenSpecNotFound("Unknown OpenSpec change.")
    try:
        for prefix in CHANGE_ROOTS:
            with ExitStack() as stack:
                try:
                    changes = stack.enter_context(_change_root(checkout, prefix))
                    change = stack.enter_context(_directory(name, changes))
                except FileNotFoundError:
                    continue
                with _directory("specs", change) as specs:
                    return _read_requirements(specs, f"{prefix}/{name}")
    except FileNotFoundError:
        raise OpenSpecNotFound("The OpenSpec change has no specs directory.") from None
    except (OSError, UnicodeError):
        raise OpenSpecError(
            "Could not read the OpenSpec deltas as regular UTF-8 files."
        ) from None
    raise OpenSpecNotFound("Unknown OpenSpec change.")


def _read_requirements(specs: int, source: str) -> Change:
    requirements: list[Requirement] = []
    total = 0
    for capability in _directories(specs):
        with _directory(capability, specs) as directory:
            try:
                delta = _read_delta(directory)
            except FileNotFoundError:
                continue
        total += len(delta)
        if total > MAX_CHANGE_BYTES:
            raise OpenSpecError("OpenSpec deltas exceed 128 KiB in total.")
        _collect(requirements, f"specs/{capability}/spec.md", delta.decode("utf-8"))
    return _change(requirements, source)


def parse_markdown(markdown: str) -> Change:
    try:
        size = len(markdown.encode("utf-8"))
    except UnicodeError:
        raise OpenSpecError("Use UTF-8 Markdown.") from None
    if size > MAX_DOCUMENT_BYTES:
        raise OpenSpecError("The OpenSpec Markdown exceeds 32 KiB.")
    requirements: list[Requirement] = []
    _collect(requirements, "provided Markdown", markdown, standalone=True)
    return _change(requirements)


def _collect(
    requirements: list[Requirement], path: str, text: str, *, standalone: bool = False
) -> None:
    for operation, title, markdown in _blocks(text, standalone=standalone):
        if len(requirements) == MAX_ENTRIES:
            raise OpenSpecError("The OpenSpec document has too many requirements.")
        requirements.append(
            Requirement(
                id=len(requirements) + 1,
                path=path,
                operation=operation,
                name=title,
                markdown=markdown,
            )
        )


def _change(requirements: list[Requirement], source: str | None = None) -> Change:
    if not requirements:
        raise OpenSpecError(
            "No OpenSpec requirements found. Look for headings such as ‘### Requirement: Export invoices’."
        )
    digest_data = [item.model_dump() for item in requirements]
    encoded = json.dumps([source, digest_data] if source else digest_data).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    return Change(digest=digest, requirements=requirements, source=source)


def delivery_spec(change: Change, selection: Selection) -> DeliverySpec:
    if change.digest != selection.digest:
        raise OpenSpecStale(
            "The OpenSpec requirements changed. Reload the change and select the scope again."
        )
    ids = set(selection.requirements)
    picked = [item for item in change.requirements if item.id in ids]
    if len(picked) != len(selection.requirements):
        raise OpenSpecError("Select distinct requirements from this OpenSpec change.")
    source = (
        "Markdown provided in the dashboard"
        if selection.markdown is not None
        else change.source or f"openspec/changes/{selection.change}"
    )
    brief = (
        f"OpenSpec source: {source}\n"
        + "Deliver only the requirements selected below, including their scenarios. "
        + "Other requirements in the source change are out of scope.\n\n"
        + "\n\n".join(
            f"Selection {item.id} · {item.path}\n## {item.operation} Requirements\n{item.markdown}"
            for item in picked
        )
    )
    if len(brief) > MAX_BRIEF:
        raise OpenSpecError(
            "The selected scope exceeds the feature brief limit (8,000 characters). Select fewer or smaller requirements."
        )
    return {
        "title": picked[0].name[:120]
        if selection.markdown is not None
        else selection.change,
        "brief": brief,
        "acceptance": [
            f"Selection {item.id} ({item.operation}): {item.name}"[:500]
            for item in picked
        ],
    }
