"""Small rendering, probe and prompt helpers for the Skills Hub CLI.

Split out of ``hermes_cli/skills_hub.py`` to keep that module under its file cap;
``skills_hub`` re-exports every name here so existing callers and tests keep working.
"""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

_TRUST_STYLE = {"builtin": "bright_cyan", "trusted": "green", "community": "yellow", "local": "dim"}
_TRUST_RANK = {"builtin": 3, "trusted": 2, "community": 1}
_EXTRA_META_LABELS = (
    ("repo_url", "Repo"), ("detail_url", "Detail Page"), ("index_url", "Index"),
    ("endpoint", "Endpoint"), ("install_command", "Install Command"),
    ("installs", "Installs"), ("weekly_installs", "Weekly Installs"))


def _display_source(r) -> str:
    """Source label for a result row: GitHub-tap rows surface their per-tap provider label."""
    return ((r.extra or {}).get("provider") if r.source == "github" else None) or r.source


def _trust_cell(trust_level: str, source: str, official_label: str = "official") -> str:
    """Rich-styled trust cell; official-source rows show `official_label` instead of the level."""
    label = official_label if source == "official" else trust_level
    return f"[{_TRUST_STYLE.get(trust_level, 'dim')}]{label}[/]"


def _row(r, *fields) -> dict:
    """`{field: getattr(r, field)}` projection of a result/meta object, in the given order."""
    return {f: getattr(r, f) for f in fields}


def _truncate(text: str, width: int) -> str:
    return text[:width] + ("..." if len(text) > width else "")


def _ident_col(style: str) -> tuple:
    # overflow="fold" keeps the full slug visible (wraps instead of ellipsis-truncating):
    # browse.sh slugs end in a `-XXXXXX` hash that is part of the identifier users must
    # copy into `hermes skills install`.
    return "Identifier", {"style": style, "overflow": "fold", "no_wrap": False}


def _table(*columns, **table_kw) -> Table:
    """Rich table from (header, add_column-kwargs) pairs; a bare header is a dim column."""
    table = Table(**table_kw)
    for col in columns:
        header, kw = col if isinstance(col, tuple) else (col, {"style": "dim"})
        table.add_column(header, **kw)
    return table


def _try(fn, *args):
    """`fn(*args)`, or None when it raises (adapter probes are best-effort). A revoked skill is an
    answer, not a failed probe."""
    from tools.skill_revocation import SkillRevoked
    try:
        return fn(*args)
    except SkillRevoked:
        raise
    except Exception:
        return None


def _sources(identifier: str = ""):
    """Source router over all registries (authenticated GitHub when available), or only the adapters
    that may look ``identifier`` up as given."""
    from tools.skills_hub_github import GitHubAuth
    from tools.skills_hub_search import create_source_router, lookup_sources
    sources = create_source_router(GitHubAuth())
    return lookup_sources(sources, identifier) if identifier else sources


def _confirm() -> bool:
    """Prompt `Confirm [y/N]:`; EOF/Ctrl-C counts as no."""
    try:
        return input("Confirm [y/N]: ").strip().lower() in {"y", "yes"}
    except (EOFError, KeyboardInterrupt):
        return False
