"""A value wider than its column answers 422, not 500.

Request schemas don't all mirror their column widths (NUMERIC(10,2) prices,
VARCHAR(n) codes), so Postgres is the last check. Its data exceptions are the
client's to fix. The end-to-end case (a catalog price) lives in
``test_catalog.py`` next to its fixture.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError
from starlette.requests import Request

from app.main import db_data_exception_handler


def _db_error(sqlstate: str) -> DBAPIError:
    return DBAPIError("INSERT ...", {}, SimpleNamespace(sqlstate=sqlstate))


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


@pytest.mark.asyncio
async def test_text_past_the_column_answers_422():
    response = await db_data_exception_handler(_request(), _db_error("22001"))
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_other_database_errors_stay_500():
    response = await db_data_exception_handler(_request(), _db_error("40P01"))
    assert response.status_code == 500


@pytest.mark.asyncio
async def test_a_number_out_of_range_answers_422():
    response = await db_data_exception_handler(_request(), _db_error("22003"))
    assert response.status_code == 422


# GitHub #383/#384 (Schemathesis): a string containing a lone UTF-16
# surrogate or another code point the server's encoding can't store
# previously reached Postgres and crashed as a raw 500
# (CharacterNotInRepertoireError/UntranslatableCharacterError) across
# several unrelated endpoints (copilot sessions, integrations tokens,
# inventory, suppliers, leads) - the client's string is what's wrong,
# so this is a 422 like every other data exception here, not a 500.
@pytest.mark.asyncio
async def test_a_character_the_server_cannot_store_answers_422():
    for sqlstate in ("22021", "22P05"):
        response = await db_data_exception_handler(_request(), _db_error(sqlstate))
        assert response.status_code == 422, sqlstate


# A client-supplied page/limit whose derived OFFSET/LIMIT went negative
# or overflowed also previously reached Postgres as a raw 500
# (InvalidRowCountInLimitClauseError) - see the medical_reference and
# pagination `le=` bound fixes for the validation-layer half of this.
@pytest.mark.asyncio
async def test_an_invalid_pagination_value_answers_422():
    for sqlstate in ("2201W", "2201X"):
        response = await db_data_exception_handler(_request(), _db_error(sqlstate))
        assert response.status_code == 422, sqlstate
