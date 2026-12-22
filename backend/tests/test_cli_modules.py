"""Tests for the ``dentisflow modules`` CLI commands.

Exercises the command handlers directly with the test ``db_session``
fixture, avoiding ``asyncio.run`` re-entrance inside the pytest event
loop. The subprocess path (``python -m app.cli modules list``) is
covered via the parser smoke test plus manual verification.
"""

from __future__ import annotations

import argparse
import json

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli.__main__ import build_parser
from app.cli.modules import _cmd_doctor, _cmd_info, _cmd_install_all, _cmd_list, _cmd_status
from app.core.plugins.loader import register_discovered
from app.core.plugins.restricted import RESTRICTED_MODULES
from app.core.plugins.service import ModuleService
from app.core.plugins.state import ModuleState


@pytest.mark.asyncio
async def test_cli_list_json(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_list(
        ModuleService(db_session),
        argparse.Namespace(as_json=True),
    )
    assert exit_code == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    names = {entry["name"] for entry in data}
    assert "patients" in names
    assert "billing" in names


@pytest.mark.asyncio
async def test_cli_list_text_table(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_list(
        ModuleService(db_session),
        argparse.Namespace(as_json=False),
    )
    assert exit_code == 0

    out = capsys.readouterr().out
    assert "NAME" in out
    assert "patients" in out


@pytest.mark.asyncio
async def test_cli_info_unknown_returns_nonzero(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_info(
        ModuleService(db_session),
        argparse.Namespace(name="does-not-exist", as_json=False),
    )
    assert exit_code == 2


@pytest.mark.asyncio
async def test_cli_info_known_module(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_info(
        ModuleService(db_session),
        argparse.Namespace(name="patients", as_json=True),
    )
    assert exit_code == 0

    data = json.loads(capsys.readouterr().out)
    assert data["name"] == "patients"
    assert data["state"] == "installed"


@pytest.mark.asyncio
async def test_cli_status_reports_counts(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_status(
        ModuleService(db_session),
        argparse.Namespace(as_json=True),
    )
    assert exit_code == 0

    data = json.loads(capsys.readouterr().out)
    assert data["total"] >= 9
    assert data["by_state"].get("installed", 0) >= 9


@pytest.mark.asyncio
async def test_cli_doctor_clean(db_session: AsyncSession, capsys) -> None:
    register_discovered()
    await ModuleService(db_session).reconcile_with_db()

    exit_code = await _cmd_doctor(
        ModuleService(db_session),
        argparse.Namespace(as_json=True),
    )
    # All modules discovered + reconciled → doctor should be happy.
    assert exit_code == 0

    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True


@pytest.mark.asyncio
async def test_cli_install_all_schedules_every_installable_module(
    db_session: AsyncSession, capsys
) -> None:
    """GitHub #208: the eight ``RESTRICTED_MODULES`` are deliberately
    never installable through this command (or any other path) — they
    are expected in the "Blocked" section (stderr), with a non-zero
    exit code, not among the scheduled names. Every *other* installable
    module must still be scheduled exactly as before.
    """
    register_discovered()
    svc = ModuleService(db_session)
    await svc.reconcile_with_db()

    exit_code = await _cmd_install_all(svc, argparse.Namespace(force=False))
    assert exit_code == 3  # non-zero: the eight restricted modules are reported blocked

    captured = capsys.readouterr()
    infos = await svc.list_modules()
    installable_not_installed = [
        info
        for info in infos
        if info.installable
        and info.state != ModuleState.INSTALLED
        and info.name not in RESTRICTED_MODULES
    ]
    for info in installable_not_installed:
        assert info.name in captured.out

    for name in RESTRICTED_MODULES:
        assert name not in captured.out
        assert name in captured.err


@pytest.mark.asyncio
async def test_cli_install_all_is_idempotent_once_everything_is_installed(
    db_session: AsyncSession, capsys
) -> None:
    """GitHub #208: the eight restricted modules are blocked on *every*
    run, not just the first — idempotency here means "nothing further
    to schedule", not "zero blocked", since those eight can never
    transition to installed through this command.
    """
    register_discovered()
    svc = ModuleService(db_session)
    await svc.reconcile_with_db()
    await _cmd_install_all(svc, argparse.Namespace(force=False))
    capsys.readouterr()  # discard the first run's output

    exit_code = await _cmd_install_all(svc, argparse.Namespace(force=False))
    assert exit_code == 3  # the eight restricted modules are still reported blocked
    out = capsys.readouterr().out
    assert "Nothing to install" in out


def test_parser_has_modules_subcommand() -> None:
    parser = build_parser()
    args = parser.parse_args(["modules", "list"])
    assert args.command == "modules"
    assert args.modules_command == "list"


def test_parser_supports_all_subcommands() -> None:
    parser = build_parser()
    for cmd in ("list", "info", "status", "doctor", "install-all"):
        args = parser.parse_args(["modules", cmd] + (["x"] if cmd == "info" else []))
        assert args.modules_command == cmd
