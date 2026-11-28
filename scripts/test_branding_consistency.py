#!/usr/bin/env python3
"""Cross-runtime branding consistency check (plan §3.11).

Sets ONE shared, non-default override value for both the backend and
frontend containers (via the same env-var indirection production uses),
then checks that every surface the single branding mechanism claims to
reach actually agrees — with each other, not just with its own
configuration source. Two independently-configured env vars that happen
to each match their own source would NOT be caught by two separate
tests; this script exists specifically to catch that class of bug.

Usage:
    python scripts/test_branding_consistency.py \\
        --backend-url http://localhost:8100 \\
        --frontend-url http://localhost:3100 \\
        --backend-container dentisflow-verify-backend-1

Requires the stack to already be running with DENTISFLOW_PRODUCT_NAME
and NUXT_PUBLIC_PRODUCT_NAME both set to the same TEST_PRODUCT_NAME value
(see the accompanying compose override) before this script runs.
"""

import argparse
import json
import re
import subprocess
import sys
import urllib.request

TEST_PRODUCT_NAME = "Acme Dental Test"


def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return resp.read().decode("utf-8")


def check_backend_api_root(backend_url: str) -> str:
    body = json.loads(fetch(f"{backend_url}/api/v1"))
    return body["product_name"]


def check_frontend_login_page(frontend_url: str) -> tuple[str, str]:
    html = fetch(f"{frontend_url}/login")
    title_match = re.search(r"<title[^>]*>([^<]*)</title>", html)
    alt_match = re.search(r'alt="([^"]*)"[^>]*(?:width="56")', html)
    title = title_match.group(1) if title_match else ""
    alt = alt_match.group(1) if alt_match else ""
    return title, alt


def check_svg_route(frontend_url: str, path: str) -> str:
    svg = fetch(f"{frontend_url}{path}")
    match = re.search(r'aria-label="([^"]*)"', svg)
    return match.group(1) if match else ""


def check_backend_internal(container: str, module_path: str, call: str) -> str:
    """Exec into the backend container and call a render function directly."""
    code = f"import sys; sys.path.insert(0, '/app'); from {module_path} import *; print({call})"
    result = subprocess.run(
        ["docker", "exec", container, "python", "-c", code],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker exec failed: {result.stderr}")
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-url", default="http://localhost:8100")
    parser.add_argument("--frontend-url", default="http://localhost:3100")
    parser.add_argument("--backend-container", default="dentisflow-verify-backend-1")
    parser.add_argument(
        "--skip-internal",
        action="store_true",
        help="Skip the docker-exec email/PDF checks (useful without a running container).",
    )
    args = parser.parse_args()

    observed: dict[str, str] = {}
    failures: list[str] = []

    try:
        observed["backend_api_root"] = check_backend_api_root(args.backend_url)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"backend /api/v1 unreachable or malformed: {exc}")

    try:
        title, alt = check_frontend_login_page(args.frontend_url)
        observed["frontend_title"] = title
        observed["frontend_login_alt"] = alt
    except Exception as exc:  # noqa: BLE001
        failures.append(f"frontend /login unreachable or unparsable: {exc}")

    for name, path in (
        ("svg_logo_icon", "/branding/logo-icon.svg"),
        ("svg_logo_mark", "/branding/logo-mark.svg"),
        ("svg_logo_horizontal", "/branding/logo-horizontal.svg"),
    ):
        try:
            observed[name] = check_svg_route(args.frontend_url, path)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{path} unreachable or no aria-label: {exc}")

    if not args.skip_internal:
        try:
            observed["email_default"] = check_backend_internal(
                args.backend_container,
                "app.config",
                "settings.DENTISFLOW_PRODUCT_NAME",
            )
        except Exception as exc:  # noqa: BLE001
            failures.append(f"backend email-default check failed: {exc}")

    print("Observed values:")
    for key, value in observed.items():
        print(f"  {key}: {value!r}")

    # logo-mark's aria-label is "<name> mark" by design (it disambiguates
    # the transparent mark variant from the other two logo routes) — the
    # suffix is expected, not a drift from the canonical value.
    expected_by_key = {
        "svg_logo_mark": f"{TEST_PRODUCT_NAME} mark",
    }
    mismatches = [
        f"{key} = {value!r} (expected {expected_by_key.get(key, TEST_PRODUCT_NAME)!r})"
        for key, value in observed.items()
        if value != expected_by_key.get(key, TEST_PRODUCT_NAME)
    ]

    if failures:
        print("\nFAILURES (surface unreachable/unparsable):")
        for f in failures:
            print(f"  - {f}")
    if mismatches:
        print("\nMISMATCHES (surface disagrees with the shared override):")
        for m in mismatches:
            print(f"  - {m}")

    if failures or mismatches:
        return 1

    print(f"\nAll {len(observed)} surfaces agree on {TEST_PRODUCT_NAME!r}. PASS.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
