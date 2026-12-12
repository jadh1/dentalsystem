"""``dentisflow modules ...`` subcommands.

Etapa 1 covers read-only queries: ``list``, ``info``, ``status``,
``doctor``, and the recovery command ``orphan``. Install, uninstall
and upgrade land in Etapa 3.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plugins import ModuleOperationError, ModuleService
from app.core.plugins.loader import register_discovered
from app.core.plugins.state import TRANSIENT_STATES, ModuleState
from app.database import async_session_maker


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("modules", help="Manage installed modules")
    mod_sub = parser.add_subparsers(dest="modules_command", required=True)

    p_list = mod_sub.add_parser("list", help="List all known modules")
    _add_json_flag(p_list)
    p_list.set_defaults(func=_run(_cmd_list))

    p_info = mod_sub.add_parser("info", help="Show module details")
    p_info.add_argument("name")
    _add_json_flag(p_info)
    p_info.set_defaults(func=_run(_cmd_info))

    p_status = mod_sub.add_parser("status", help="Summary of pending operations")
    _add_json_flag(p_status)
    p_status.set_defaults(func=_run(_cmd_status))

    p_doctor = mod_sub.add_parser("doctor", help="Diagnose module system health")
    _add_json_flag(p_doctor)
    p_doctor.set_defaults(func=_run(_cmd_doctor))

    p_orphan = mod_sub.add_parser(
        "orphan",
        help="Mark a module missing from disk as uninstalled (recovery)",
    )
    p_orphan.add_argument("name")
    p_orphan.set_defaults(func=_run(_cmd_orphan))

    p_install = mod_sub.add_parser("install", help="Schedule a module install")
    p_install.add_argument("name")
    p_install.add_argument(
        "--force",
        action="store_true",
        help="Override installable=False checks",
    )
    p_install.set_defaults(func=_run(_cmd_install))

    p_install_all = mod_sub.add_parser(
        "install-all",
        help="Schedule an install for every installable, not-yet-installed module",
    )
    p_install_all.add_argument(
        "--force",
        action="store_true",
        help="Override installable=False checks",
    )
    p_install_all.set_defaults(func=_run(_cmd_install_all))

    p_uninstall = mod_sub.add_parser("uninstall", help="Schedule a module uninstall")
    p_uninstall.add_argument("name")
    p_uninstall.add_argument(
        "--force",
        action="store_true",
        help="Override removable=False / reverse-dep checks (cannot bypass legacy block)",
    )
    p_uninstall.set_defaults(func=_run(_cmd_uninstall))

    p_upgrade = mod_sub.add_parser("upgrade", help="Schedule a module upgrade")
    p_upgrade.add_argument("name")
    p_upgrade.set_defaults(func=_run(_cmd_upgrade))

    p_restart = mod_sub.add_parser(
        "restart",
        help="Terminate backend process so docker respawns and applies pending operations",
    )
    p_restart.set_defaults(func=_run(_cmd_restart))

    p_sync = mod_sub.add_parser(
        "sync-frontend",
        help="Regenerate frontend/modules.json from installed modules",
    )
    p_sync.set_defaults(func=_run(_cmd_sync_frontend))

    p_rebuild = mod_sub.add_parser(
        "rebuild-frontend",
        help="Print the docker compose command the host should run to rebuild the Nuxt frontend",
    )
    p_rebuild.set_defaults(func=_run(_cmd_rebuild_frontend))


# --- Runners --------------------------------------------------------------


def _add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output raw JSON",
    )


def _run(
    coro_fn: Callable[[ModuleService, argparse.Namespace], Awaitable[int]],
) -> Callable[[argparse.Namespace], Awaitable[int]]:
    async def wrapper(args: argparse.Namespace) -> int:
        # Discovery populates the in-memory registry so CLI can see modules
        # even without a running app lifespan (nothing is mounted).
        register_discovered()

        async with async_session_maker() as session:
            service = ModuleService(session)
            return await coro_fn(service, args)

    return wrapper


# --- Commands -------------------------------------------------------------


async def _cmd_list(svc: ModuleService, args: argparse.Namespace) -> int:
    infos = await svc.list_modules()
    data = [info.to_dict() for info in infos]

    if args.as_json:
        _print_json(data)
        return 0

    header = f"{'NAME':<20} {'VERSION':<10} {'STATE':<14} {'CATEGORY':<10} {'DEPENDS'}"
    print(header)
    print("-" * len(header))
    for info in infos:
        deps = ",".join(info.depends) if info.depends else "-"
        print(
            f"{info.name:<20} {info.version:<10} {info.state.value:<14} "
            f"{info.category.value:<10} {deps}"
        )
    return 0


async def _cmd_info(svc: ModuleService, args: argparse.Namespace) -> int:
    info = await svc.get_info(args.name)
    if info is None:
        print(f"Module not found: {args.name}", file=sys.stderr)
        return 2

    data = info.to_dict()
    if args.as_json:
        _print_json(data)
        return 0

    for key, value in data.items():
        print(f"{key}: {value}")
    return 0


async def _cmd_status(svc: ModuleService, args: argparse.Namespace) -> int:
    report = await svc.status()
    if args.as_json:
        _print_json(report)
        return 0

    print(f"Total modules: {report['total']}")
    print("By state:")
    for state, count in sorted(report["by_state"].items()):
        print(f"  {state:<14} {count}")

    if report["pending"]:
        print(f"Pending: {', '.join(report['pending'])}")
    if report["errored"]:
        print(f"Errored: {', '.join(report['errored'])}")
    return 0


async def _cmd_doctor(svc: ModuleService, args: argparse.Namespace) -> int:
    report = await svc.doctor()
    data = report.to_dict()

    if args.as_json:
        _print_json(data)
        return 0 if report.ok else 1

    if report.ok:
        print("All checks passed.")
        return 0

    if report.orphans:
        print("Orphan modules (in DB, missing from disk):")
        for name in report.orphans:
            print(f"  - {name}")
    if report.missing_dependencies:
        print("Missing dependencies:")
        for module, missing in report.missing_dependencies:
            print(f"  - {module} requires {missing}")
    if report.manifest_errors:
        print("Manifest errors:")
        for module, err in report.manifest_errors:
            print(f"  - {module}: {err}")
    if report.errored_modules:
        print("Modules with persisted errors:")
        for module, err in report.errored_modules:
            print(f"  - {module}: {err}")
    return 1


async def _cmd_orphan(svc: ModuleService, args: argparse.Namespace) -> int:
    updated = await svc.orphan(args.name)
    if not updated:
        print(f"Module not found: {args.name}", file=sys.stderr)
        return 2
    print(f"Marked {args.name} as uninstalled.")
    return 0


async def _cmd_install(svc: ModuleService, args: argparse.Namespace) -> int:
    try:
        scheduled = await svc.install(args.name, force=args.force)
    except ModuleOperationError as exc:
        print(f"Install blocked: {exc}", file=sys.stderr)
        return 3

    if not scheduled:
        print(f"{args.name} is already installed.")
        return 0

    print("Scheduled for install on next restart:")
    for item in scheduled:
        print(f"  - {item}")
    print("\nRun `dentisflow modules restart` to apply.")
    return 0


async def _cmd_install_all(svc: ModuleService, args: argparse.Namespace) -> int:
    """Schedule every installable module, deterministically.

    For SA-10 (accessibility scan coverage, route-catalog.ts): CI/local
    environments otherwise only have auto_install modules active, so
    most of the 128-route catalog's screens 404 under the module-gate
    middleware and seed_demo.py's per-module blocks silently no-op —
    this closes both gaps in one deterministic pass instead of hand
    -picking modules one at a time.
    """
    infos = await svc.list_modules()
    candidates = [
        info
        for info in infos
        if info.state not in (ModuleState.INSTALLED, *TRANSIENT_STATES)
        and (info.installable or args.force)
    ]

    scheduled: dict[str, None] = {}  # insertion-ordered dedup
    failed: list[tuple[str, str]] = []
    for info in candidates:
        try:
            for name in await svc.install(info.name, force=args.force):
                scheduled[name] = None
        except ModuleOperationError as exc:
            failed.append((info.name, str(exc)))

    if scheduled:
        print("Scheduled for install on next restart:")
        for name in scheduled:
            print(f"  - {name}")
    else:
        print("Nothing to install — every installable module is already installed.")

    if failed:
        print("\nBlocked:", file=sys.stderr)
        for name, err in failed:
            print(f"  - {name}: {err}", file=sys.stderr)

    if scheduled:
        print("\nRun `dentisflow modules restart` to apply.")

    return 3 if failed else 0


async def _cmd_uninstall(svc: ModuleService, args: argparse.Namespace) -> int:
    try:
        await svc.uninstall(args.name, force=args.force)
    except ModuleOperationError as exc:
        print(f"Uninstall blocked: {exc}", file=sys.stderr)
        return 3

    print(f"Scheduled uninstall for {args.name}.")
    print("A data backup will be taken before Alembic downgrade.")
    print("Run `dentisflow modules restart` to apply.")
    return 0


async def _cmd_upgrade(svc: ModuleService, args: argparse.Namespace) -> int:
    try:
        changed = await svc.upgrade(args.name)
    except ModuleOperationError as exc:
        print(f"Upgrade blocked: {exc}", file=sys.stderr)
        return 3

    if not changed:
        print(f"{args.name} is already at the declared version.")
        return 0

    print(f"Scheduled upgrade for {args.name}.")
    print("Run `dentisflow modules restart` to apply.")
    return 0


async def _cmd_sync_frontend(svc: ModuleService, args: argparse.Namespace) -> int:
    from app.core.plugins.frontend_layers import (
        DEFAULT_FRONTEND_ROOT,
        collect_layers,
        write_modules_json,
    )

    installed_infos = [info for info in await svc.list_modules() if info.state.value == "installed"]
    discovered = {m.name: m for m in svc.discovered()}
    installed = [discovered[i.name] for i in installed_infos if i.name in discovered]

    entries = collect_layers(installed)
    path = write_modules_json(entries, DEFAULT_FRONTEND_ROOT)
    print(f"Wrote {path} with {len(entries)} layer(s):")
    for entry in entries:
        print(f"  - {entry.module_name}: {entry.path}")
    if not entries:
        print("  (no modules declare a frontend.layer_path)")
    return 0


async def _cmd_rebuild_frontend(svc: ModuleService, args: argparse.Namespace) -> int:
    print("Run this from the repo root on the host to rebuild the Nuxt bundle:")
    print("  docker compose build frontend && docker compose up -d frontend")
    print("\nThe CLI runs inside the backend container and cannot invoke docker compose itself.")
    return 0


async def _cmd_restart(svc: ModuleService, args: argparse.Namespace) -> int:
    import os
    import signal

    pid = os.getpid()
    # The CLI runs in a separate process from the backend; signal to
    # the backend container happens via docker restart. Here we surface
    # the recommended command instead of pretending to kill ourselves.
    print(
        "The CLI cannot restart the backend from inside its own "
        "process. Either:\n"
        "  1. Hit POST /api/v1/modules/-/restart (requires auth), or\n"
        "  2. Run `docker compose restart backend` from the host."
    )
    # For completeness if ever run inside the backend container process.
    _ = pid, signal
    return 0


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


__all__ = ["register"]

# Convenience alias so typing stays tidy when imported elsewhere.
AsyncDbSession = AsyncSession
