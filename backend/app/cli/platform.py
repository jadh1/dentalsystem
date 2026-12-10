"""``dentisflow platform ...`` subcommands.

Break-glass bootstrap only (platform administration foundation,
2026-12-10) — see ``PlatformContext``/``require_platform_permission``'s
own docstrings for the ongoing admin surface (``POST /platform/admins``).
The chicken-and-egg problem this solves: the very first ``platform_owner``
can't be granted through an HTTP endpoint gated by
``require_platform_permission("platform.admins.manage")``, because no one
holds that permission yet.

``python -m app.cli platform grant-owner <email>`` requires direct access
to run backend commands against the database — the same trust tier
self-hosted ops already requires for ``db upgrade``/``seed-demo`` — never
exposed over HTTP. Idempotent: re-running it against an email that
already has a ``PlatformMembership`` promotes that membership to
``platform_owner`` rather than erroring, so it also doubles as the
break-glass recovery path if every ``platform_owner`` account is ever
locked out.
"""

from __future__ import annotations

import argparse
import sys
from uuid import uuid4

from sqlalchemy import select

from app.database import async_session_maker


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("platform", help="Platform administration bootstrap")
    platform_sub = parser.add_subparsers(dest="platform_command", required=True)

    p_grant_owner = platform_sub.add_parser(
        "grant-owner",
        help="Grant (or promote) a user to platform_owner — break-glass bootstrap only",
    )
    p_grant_owner.add_argument("email")
    p_grant_owner.set_defaults(func=_run(_cmd_grant_owner))


def _run(coro_fn):
    async def wrapper(args: argparse.Namespace) -> int:
        # Discovery registers every module's models (incl. cross-model
        # string-named relationships like Clinic -> "Patient") with
        # SQLAlchemy's mapper registry before the first query runs —
        # same reason modules.py's own _run does this first.
        from app.core.plugins.loader import register_discovered

        register_discovered()

        async with async_session_maker() as session:
            return await coro_fn(session, args)

    return wrapper


async def _cmd_grant_owner(session, args: argparse.Namespace) -> int:
    from app.core.auth.models import PlatformMembership, Role, User
    from app.core.auth.rbac import invalidate_rbac_cache

    user = (
        await session.execute(select(User).where(User.email == args.email))
    ).scalar_one_or_none()
    if user is None:
        print(f"No user with email {args.email}", file=sys.stderr)
        return 2

    role = (
        await session.execute(
            select(Role).where(Role.name == "platform_owner", Role.scope == "platform")
        )
    ).scalar_one_or_none()
    if role is None:
        print(
            "platform_owner role is not seeded — run `dentisflow db upgrade` first",
            file=sys.stderr,
        )
        return 3

    membership = (
        await session.execute(
            select(PlatformMembership).where(PlatformMembership.user_id == user.id)
        )
    ).scalar_one_or_none()
    if membership is None:
        membership = PlatformMembership(id=uuid4(), user_id=user.id, role_id=role.id)
        session.add(membership)
        verb = "Granted"
    else:
        membership.role_id = role.id
        verb = "Promoted"

    await session.commit()
    invalidate_rbac_cache()
    print(f"{verb} platform_owner to {args.email}.")
    return 0


__all__ = ["register"]
