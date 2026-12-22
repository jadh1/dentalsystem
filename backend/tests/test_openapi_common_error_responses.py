"""GitHub #383/#384 (Schemathesis): 78 real endpoints across one run were
flagged by status_code_conformance for returning an "undocumented" status
code that was, in every case checked, the app's own documented convention
(root CLAUDE.md's API-conventions table) firing correctly - a permission
denial, a not-found, a conflict - not a behavioral bug. FastAPI's default
OpenAPI generation only documents a route's own declared success status
(plus 422, but only when there's a request body); every other code a route
can genuinely return via a shared dependency (require_permission,
get_clinic_context, a service-layer lookup) stays invisible to the schema
unless hand-declared per route.

``app.main._custom_openapi`` merges the app's fixed error-status vocabulary
(400/401/403/404/409/422) into every operation's ``responses`` without
touching whatever the route already documents.
"""

from __future__ import annotations

from app.main import app


def _schema() -> dict:
    # Force regeneration - app.openapi_schema may already be cached from an
    # earlier call in this same process.
    app.openapi_schema = None
    return app.openapi()


def test_every_operation_documents_the_common_error_vocabulary():
    schema = _schema()
    missing: list[tuple[str, str, list[str]]] = []
    expected = {"400", "401", "403", "404", "409", "422"}
    for path, path_item in schema["paths"].items():
        for method, operation in path_item.items():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            present = set(operation["responses"].keys())
            absent = sorted(expected - present)
            if absent:
                missing.append((method, path, absent))
    assert missing == []


def test_a_routes_own_declared_responses_are_not_overwritten():
    schema = _schema()
    # POST .../members declares 201 for success - the merge must add the
    # common error codes alongside it, never replace or drop it.
    responses = schema["paths"]["/api/v1/organizations/members"]["post"]["responses"]
    assert "201" in responses
    assert {"400", "401", "403", "404", "409", "422"} <= responses.keys()


def test_error_response_schema_is_registered_and_referenced():
    schema = _schema()
    assert "ErrorResponse" in schema["components"]["schemas"]
    responses = schema["paths"]["/api/v1/organizations/members"]["get"]["responses"]
    ref = responses["403"]["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/ErrorResponse"


def test_schema_is_still_valid_json_and_openapi_3_1():
    import json

    schema = _schema()
    assert schema["openapi"] == "3.1.0"
    json.dumps(schema)  # raises if anything non-serializable slipped in
