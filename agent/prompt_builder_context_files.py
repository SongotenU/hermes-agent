"""Project-context file finders for the system prompt.

``prompt_builder`` and ``agent/context_file_sources.py`` both enumerate project-context files
through these finders, so the prompt build and the /context manifest cannot drift. Re-exported
by ``agent.prompt_builder`` so existing callers keep resolving them there.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def _project_root(cwd_path: Path, directory: Optional[Path] = None) -> Path:
    """Containment root for a project context file found in *directory* (default: the cwd): the git root, else
    the cwd; a root at or above ``$HOME`` narrows to *directory* (``subdirectory_hints._containment_root``)."""
    from agent.prompt_builder import _find_git_root
    from agent.subdirectory_hints import _containment_root  # late import: that module imports prompt_builder
    return _containment_root(_find_git_root(cwd_path) or cwd_path.resolve(), (directory or cwd_path).resolve())


# ``(label, path, content)``; content None = refused by containment (``_read_context_file``).
_ContextCandidate = tuple[str, Path, Optional[str]]


def _hermes_md_candidates(cwd_path: Path) -> list[_ContextCandidate]:
    """.hermes.md / HERMES.md — nearest match walking up to the git root."""
    from agent.prompt_builder import _find_hermes_md, _read_context_file
    path = _find_hermes_md(cwd_path)
    if path is None:
        return []
    label = str(path.relative_to(cwd_path)) if path.is_relative_to(cwd_path) else path.name
    return [(label, path, _read_context_file(path, _project_root(cwd_path, path.parent)))]


def _agents_md_directory_chain(cwd_path: Path) -> list[Path]:
    """Directories to check for AGENTS.md: git root first, cwd last (deeper = precedence); cwd only without a root."""
    from agent.prompt_builder import _find_git_root
    current = cwd_path.resolve()
    root = _find_git_root(current)
    if root is None or root == current or not current.is_relative_to(root):
        return [current]
    parts = current.relative_to(root).parts
    return [root] + [root.joinpath(*parts[: i + 1]) for i in range(len(parts))]


def _agents_md_candidates(cwd_path: Path) -> list[_ContextCandidate]:
    """AGENTS.md chain from git root down to cwd; per directory the first NON-EMPTY of ``AGENTS.override.md`` /
    ``AGENTS.md`` / ``agents.md`` wins (empty or unreadable files are listed but fall through)."""
    from agent.prompt_builder import _exists_or_denied, _read_context_file
    cwd_resolved = cwd_path.resolve()
    found: list[_ContextCandidate] = []
    for directory in _agents_md_directory_chain(cwd_resolved):
        root = _project_root(cwd_resolved, directory)
        for name in ("AGENTS.override.md", "AGENTS.md", "agents.md"):
            candidate = directory / name
            if not _exists_or_denied(candidate):
                continue
            content = _read_context_file(candidate, root)
            label = name if directory == cwd_resolved else os.path.relpath(candidate, cwd_resolved)
            found.append((label, candidate, content))
            if content:
                break  # first name match wins per directory
    return found


def _claude_md_candidates(cwd_path: Path) -> list[_ContextCandidate]:
    """CLAUDE.md / claude.md — cwd only, first non-empty wins."""
    from agent.prompt_builder import _exists_or_denied, _read_context_file
    root = _project_root(cwd_path)
    found: list[_ContextCandidate] = []
    for name in ("CLAUDE.md", "claude.md"):
        candidate = cwd_path / name
        if not _exists_or_denied(candidate):
            continue
        content = _read_context_file(candidate, root)
        found.append((name, candidate, content))
        if content:
            break
    return found


def _cursorrules_candidates(cwd_path: Path) -> list[_ContextCandidate]:
    """.cursorrules + .cursor/rules/*.mdc — cwd only; every non-empty file is concatenated."""
    from agent.prompt_builder import _exists_or_denied, _is_dir_or_denied, _read_context_file
    candidates: list[tuple[str, Path]] = [(".cursorrules", cwd_path / ".cursorrules")]
    cursor_rules_dir = cwd_path / ".cursor" / "rules"
    if _is_dir_or_denied(cursor_rules_dir):
        candidates += [(f".cursor/rules/{f.name}", f) for f in sorted(cursor_rules_dir.glob("*.mdc"))]
    root = _project_root(cwd_path)
    return [(label, path, _read_context_file(path, root)) for label, path in candidates if _exists_or_denied(path)]


# Project-context types in priority order: the first type with any non-empty file wins, later types are
# shadowed. Both the prompt build (loaders in prompt_builder) and the /context manifest
# (``agent/context_file_sources.py``) enumerate files through these finders, so the two cannot drift.
_CONTEXT_FILE_CANDIDATES = {
    "hermes_md": _hermes_md_candidates,
    "agents_md": _agents_md_candidates,
    "claude_md": _claude_md_candidates,
    "cursorrules": _cursorrules_candidates,
}


def discover_context_files(cwd_path: Path) -> list[tuple[str, str, Path, Optional[str]]]:
    """Every project-context file on disk as ``(kind, label, path, content)`` in priority order.
    ``content == ""`` means empty or unreadable, ``None`` refused by containment; neither is ever loaded."""
    return [(kind, label, path, content)
            for kind, finder in _CONTEXT_FILE_CANDIDATES.items() for label, path, content in finder(cwd_path)]


def _context_cwd_path(cwd: Optional[str]) -> Optional[Path]:
    """Resolved discovery root, or None when the launch dir is gone: a Kanban worker's workspace is
    removed on ``kanban_complete`` while the process still sits in it, and a prompt rebuild then must
    not raise from ``os.getcwd()`` — project context is skipped, as ``runtime_cwd`` skips a missing
    TERMINAL_CWD (#138015)."""
    try:
        return Path(cwd if cwd is not None else os.getcwd()).resolve()
    except OSError as exc:
        logger.warning("skipping project-context discovery: could not resolve the working directory — "
                       "set terminal.cwd to your project directory: %s", exc)
        return None


def _project_context_suppressed(cwd: Optional[str], cwd_path: Path, allow_install_tree_fallback: bool) -> bool:
    """A FALLBACK-picked cwd inside the Hermes install tree must not gain system-prompt authority (the desktop
    default would load this repo's contributor AGENTS.md). An explicitly configured cwd is honored verbatim —
    the Hermes tree is a legitimate workspace when the user deliberately points a session at it — and
    CLI-style surfaces pass allow_install_tree_fallback=True because their launch dir IS the user's shell cwd
    (developing Hermes in-tree). See #64590."""
    from agent.runtime_cwd import _is_install_tree
    return cwd is None and not allow_install_tree_fallback and _is_install_tree(cwd_path)
