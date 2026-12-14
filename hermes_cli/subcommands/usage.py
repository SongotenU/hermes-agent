"""``hermes usage`` — the account-limits block of the REPL ``/usage`` without starting a session.

Script-friendly Codex / Anthropic / OpenRouter quota view (issue #33094): same fetch and renderer as
``/usage`` (``agent.account_usage``), same credential resolution as a session with no live agent, plus
``--json`` for cron jobs and shell loops. Slim redo of #81819 (@himanusia).
"""

from __future__ import annotations

import argparse
import json
import sys


def usage_snapshot_document(snapshot, budget: dict | None = None) -> dict:
    """``hermes usage --json`` document. Schema is documented in apps/docs/content/en/reference/cli-commands.md —
    keep the keys stable; extend only by adding keys."""
    doc = {
        "provider": snapshot.provider,
        "source": snapshot.source,
        "title": snapshot.title,
        "plan": snapshot.plan,
        "fetched_at": snapshot.fetched_at.isoformat(),
        "windows": [
            {
                "label": window.label,
                "used_percent": window.used_percent,
                "resets_at": window.reset_at.isoformat() if window.reset_at else None,
                "detail": window.detail,
            }
            for window in snapshot.windows
        ],
        "details": list(snapshot.details),
        "unavailable_reason": snapshot.unavailable_reason,
    }
    if budget is not None:
        doc["budget"] = budget
    return doc


def _usage_failure(provider: str, failures: list[BaseException]) -> str:
    """Cause of an empty fetch for the stderr line: the fetch exception when there is one, otherwise
    the missing prerequisite."""
    if failures:
        from agent.account_usage import UsageCredentialUnavailable, describe_fetch_error
        if isinstance(failures[0], UsageCredentialUnavailable):
            return str(failures[0])
        return f"the fetch failed: {describe_fetch_error(failures[0])}"
    from agent.account_usage_cache import has_account_usage
    if not has_account_usage(provider):
        return "the provider has no usage endpoint"
    return "no credential is configured for it"


def cmd_usage(args: argparse.Namespace) -> int:
    """Print the configured (or ``--provider``) account's usage windows; exit 1 when nothing could be fetched."""
    from agent.account_usage import fetch_account_usage, render_account_usage_lines
    from hermes_cli.runtime_provider import resolve_requested_provider

    budget_doc = _budget_document()
    provider = resolve_requested_provider(getattr(args, "provider", None))
    # No explicit key: the fetcher resolves the credential exactly as a session without a live agent
    # would (singleton store, then credential pool). On a 401 it refreshes only the pool entry that
    # issued the rejected token, the same entry a session would use; it never adopts anything else.
    failures: list[BaseException] = []
    snapshot = fetch_account_usage(provider, on_error=failures.append)
    if snapshot is None:
        # stdout stays empty on failure (documented); the one stderr line names the cause.
        print(f"No account usage available for provider '{provider}': {_usage_failure(provider, failures)}.",
              file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(usage_snapshot_document(snapshot, budget=budget_doc), indent=2))
    else:
        print("\n".join(render_account_usage_lines(snapshot)))
        _print_budget_block(budget_doc)
    return 0


def _budget_document() -> dict | None:
    """Today's local spend vs ``budget.daily_tokens`` (None when the state DB is unavailable)."""
    try:
        from hermes_cli.budget import budget_snapshot
        from persistence_assembly import open_persistence, profile_scope

        with open_persistence(profile_scope(), eager=True) as db:
            return budget_snapshot(db.usage)
    except Exception:
        return None


def _print_budget_block(snap: dict | None, *, as_json: bool = False) -> None:
    """Human line (stderr-safe block) or nothing; JSON callers get the key via the document."""
    if snap is None or as_json:
        return
    from agent.i18n import t

    from hermes_cli.budget import render_budget_line
    print()
    print(render_budget_line(snap, markdown=False, keys_prefix="cli.usage"))
    if not snap["daily_tokens"]:
        print(t("cli.usage.budget_hint"))


def build_usage_parser(subparsers) -> None:
    """Attach the ``usage`` subcommand to ``subparsers``."""
    usage_parser = subparsers.add_parser(
        "usage", help="Show account rate-limit windows (the /usage block) without starting a session",
        description="Fetch the configured provider's account limits (Codex 5h/weekly windows, plan, banked "
                    "resets; Anthropic OAuth windows; OpenRouter credits) — the same block the /usage slash "
                    "command prints — and exit. Exit code 1 when no credential is configured or the fetch fails.",
    )
    usage_parser.add_argument(
        "--provider", default=None, help="Provider to query (default: the configured model provider)")
    usage_parser.add_argument(
        "--json", action="store_true", help="Print one JSON document instead of the human-readable block")
    usage_parser.set_defaults(func=cmd_usage)
