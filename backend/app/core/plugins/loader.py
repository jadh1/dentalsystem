"""Module discovery and loading.

Discovery happens in two stages:

1. **Entry points** — the primary mechanism. Modules (internal or
   third-party) declare an entry point in the ``dentisflow.modules``
   group. This is how published PyPI packages plug in without any
   filesystem layout assumptions.

2. **Filesystem scan** — a dev-mode fallback that walks
   ``backend/app/modules/`` and imports any package containing a
   ``BaseModule`` subclass. Controlled by
   ``settings.DENTISFLOW_DEV_MODULE_SCAN``. The fallback skips modules
   that an entry point already provided, so entry points win when both
   are present.

Discovery and mounting are two steps on purpose (issue #91):

* :func:`register_discovered` — discover, topo-sort and register every
  module in the :data:`module_registry`. Nothing is mounted; the
  lifecycle machinery (reconcile, pending processor) needs the full list.
* :func:`mount_modules` — mount a chosen subset: router, event handlers,
  tools, ``on_activate()``, and mark it active. The lifespan passes the
  modules whose ``core_module.state`` is ``installed``; tests and scripts
  that want everything pass the full discovered list explicitly.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

from fastapi import FastAPI

from app.config import settings

from .base import BaseModule
from .registry import module_registry
from .restricted import is_restricted, restriction_reason
from .topology import topological_sort

logger = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "dentisflow.modules"


def _resolve_load_order(modules: list[BaseModule]) -> list[BaseModule]:
    return topological_sort(
        modules,
        key=lambda m: m.name,
        deps_of=lambda m: m.dependencies,
    )


def _instantiate_module_class(cls: type) -> BaseModule | None:
    """Instantiate a BaseModule subclass, return None on failure."""
    if not (isinstance(cls, type) and issubclass(cls, BaseModule) and cls is not BaseModule):
        return None
    try:
        return cls()
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Failed to instantiate module class %s: %s", cls.__name__, exc)
        return None


def _discover_entry_points() -> list[BaseModule]:
    """Discover modules registered as ``dentisflow.modules`` entry points."""
    modules: list[BaseModule] = []

    try:
        eps = metadata.entry_points(group=ENTRY_POINT_GROUP)
    except TypeError:
        # Python <3.10 fallback (not expected here but cheap).
        eps = metadata.entry_points().get(ENTRY_POINT_GROUP, [])  # type: ignore[union-attr]

    for ep in eps:
        try:
            cls = ep.load()
        except Exception as exc:
            logger.error("Failed to load entry point %s: %s", ep.name, exc)
            continue

        instance = _instantiate_module_class(cls)
        if instance is None:
            logger.warning("Entry point %s did not resolve to a BaseModule subclass", ep.name)
            continue

        modules.append(instance)
        logger.info("Discovered module via entry point: %s", instance.name)

    return modules


def _discover_filesystem(seen: set[str]) -> list[BaseModule]:
    """Filesystem scan fallback for dev mode.

    Skips modules already present in ``seen`` (names discovered via
    entry points).
    """
    modules: list[BaseModule] = []
    modules_path = Path(__file__).parent.parent.parent / "modules"

    if not modules_path.exists():
        logger.warning("Modules directory not found: %s", modules_path)
        return modules

    for module_info in pkgutil.iter_modules([str(modules_path)]):
        if not module_info.ispkg:
            continue

        try:
            pkg = importlib.import_module(f"app.modules.{module_info.name}")
        except Exception as exc:
            logger.error("Failed to import module %s: %s", module_info.name, exc)
            continue

        for attr_name in dir(pkg):
            cls = getattr(pkg, attr_name)
            instance = _instantiate_module_class(cls)
            if instance is None:
                continue
            if instance.name in seen:
                # Entry point already provided this module.
                break
            modules.append(instance)
            seen.add(instance.name)
            logger.info("Discovered module via filesystem scan: %s", instance.name)
            break

    return modules


def discover_modules() -> list[BaseModule]:
    """Run both discovery stages and return all unique modules."""
    modules = _discover_entry_points()
    seen = {m.name for m in modules}

    if settings.DENTISFLOW_DEV_MODULE_SCAN:
        modules.extend(_discover_filesystem(seen))
    else:
        logger.info("DENTISFLOW_DEV_MODULE_SCAN disabled; skipping filesystem discovery")

    return modules


def register_discovered() -> list[BaseModule]:
    """Discover every module and register it; return them in load order.

    Idempotent: modules already in the registry (tests, CLI re-entry)
    are kept as-is. Raises on a dependency cycle — fail loud at boot.
    """
    for module in discover_modules():
        if not module_registry.is_discovered(module.name):
            module_registry.register(module)

    ordered = _resolve_load_order(module_registry.list_discovered())
    if not ordered:
        logger.warning("No modules discovered")
    return ordered


def _dependency_blocks_mount(dep_name: str) -> bool:
    """Whether an inactive ``dep_name`` should actually prevent mounting
    the module that declares it (GitHub #150).

    A dependency that isn't discovered at all always blocks — there is no
    manifest to say otherwise. Among discovered ones: a dependency that
    is itself an optional, admin-activated module (``auto_install=False``
    — ships inactive "by repo policy for new non-core modules", per that
    module's own manifest comment) is never a hard mount requirement for
    an ``auto_install=True`` dependent that merely *reacts to its events*
    (e.g. ``notifications`` -> ``prescriptions``/``staff_tasks``/
    ``lab_orders``: the subscribed event can only ever be published by
    the source module's own active code, so the handler is simply never
    invoked while that module is inactive — not a latent crash waiting
    to happen). Blocking the mount anyway left ``notifications`` recorded
    ``INSTALLED`` but never actually mounted on a fresh registry, contra
    the "prefer keeping core notifications usable when optional producers
    are absent" resolution for this issue. A dependency that is itself
    expected to be active by default (``auto_install=True``) still blocks
    — that combination has no real-world instance in this codebase today
    (checked directly), but would indicate a genuine structural
    requirement, not an optional event producer.
    """
    dep_module = module_registry.get(dep_name)
    if dep_module is None:
        return True
    try:
        return dep_module.get_manifest().auto_install
    except Exception:
        return True


def mount_modules(
    app: FastAPI, modules: Iterable[BaseModule], *, include_restricted: bool = False
) -> list[BaseModule]:
    """Mount ``modules`` (router, event handlers, tools) and mark them active.

    ``modules`` must come in dependency order (``register_discovered``
    output, possibly filtered). A module whose declared dependency is
    missing entirely, or is itself a hard (auto-install) dependency that
    isn't active, is skipped with an error — that state is only reachable
    through ``uninstall --force`` and mounting it would fail at first
    request anyway. An inactive *optional* dependency (see
    ``_dependency_blocks_mount``, GitHub #150) does not block mounting.
    Already-active modules are skipped silently.

    GitHub #208: a module named in ``restricted.RESTRICTED_MODULES`` is
    never mounted here — no router, no event handlers, no tools, no
    scheduler jobs, no provider calls — regardless of its persisted
    ``core_module.state``. This is what makes an *already*-``installed``
    instance from before the policy existed (or a direct DB/migration
    edit bypassing ``ModuleService.install``'s own guard) inactive at
    runtime without ever touching that row: "preserve historical state
    and records" is explicit in the issue, so the fix lives here, at the
    one place every module becomes live, rather than in a migration that
    would rewrite the state column.

    ``include_restricted`` is the one deliberate, narrow escape hatch —
    every real runtime caller (the app lifespan, ``ModuleService``, the
    CLI) leaves it at the default ``False`` and gets the restriction
    above unconditionally. It exists only for ``tests/conftest.py``'s
    single shared-app fixture, which mounts *every* discovered module
    once so each module's own test suite can exercise its router/events
    directly — the ADR's own "the eight modules' own code, models,
    migrations, tests... are left completely unchanged" promise would be
    broken otherwise (confirmed: without this, every HTTP-level test in
    e.g. ``tests/modules/india_gst/`` 404s, since its router is never
    registered on the shared test app). This does not weaken the product
    restriction itself — it only affects an isolated test double of the
    app, never one reachable by a real request.
    """
    from app.core.agents.tools.registry import tool_registry
    from app.core.erasure.registry import erasure_registry
    from app.core.events import event_bus

    mounted: list[BaseModule] = []
    for module in modules:
        if module_registry.is_active(module.name):
            continue
        if is_restricted(module.name) and not include_restricted:
            logger.error(
                "Not mounting %s: excluded/deferred by product decision (%s)",
                module.name,
                restriction_reason(module.name),
            )
            continue
        missing = [
            dep
            for dep in module.dependencies
            if not module_registry.is_active(dep) and _dependency_blocks_mount(dep)
        ]
        if missing:
            logger.error("Not mounting %s: dependencies not active: %s", module.name, missing)
            continue

        app.include_router(
            module.get_router(),
            prefix=f"/api/v1/{module.name}",
            tags=[module.name],
        )
        for event_type, handler in module.get_event_handlers().items():
            event_bus.subscribe(event_type, handler)
        tool_registry.register_from(module)
        erasure_registry.register_from(module)
        module.on_activate()
        module_registry.activate(module.name)
        mounted.append(module)
        logger.info("Mounted module: %s", module.name)

    return mounted
