"""Schemas for treasury."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["cash", "bank"] = "cash"
    # max_digits=13, decimal_places=3 matches TreasuryAccount.opening_balance's own
    # Numeric(13, 3) column (widened from (12, 2) in tre_0006 for 3-decimal
    # currencies like KWD/BHD/OMR) — this field's only job is to stop rejecting a
    # value the DATABASE can legitimately hold. It is deliberately NOT
    # currency-aware: at validation time there is no account row yet, so this
    # schema cannot know whether 3 decimals is actually correct for the
    # currency being used. The real, per-currency rounding (e.g. still 2
    # decimals for USD) is applied afterward by TreasuryService.create_account's
    # already-fixed quantize-to-minor_unit logic (5b7cec37) — this field and
    # that service method have two different, complementary jobs.
    opening_balance: Decimal = Field(default=Decimal("0"), ge=0, max_digits=13, decimal_places=3)


class AccountUpdate(BaseModel):
    """All-optional: PATCH semantics with exclude_unset (M4).

    Both fields are ``NOT NULL`` columns (GitHub #175): the ``| None``
    default here means "omitted, leave unchanged," never "clear this
    field." An explicit ``null`` previously reached
    ``TreasuryService.update_account`` and hit a NOT NULL violation at
    flush time, which the service's own except block then mis-reported
    as "An account with this name already exists" (409) even for the
    unrelated ``is_active`` field — see that method's own fix.
    """

    name: str | None = Field(default=None, min_length=1, max_length=60)
    is_active: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ("name", "is_active"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be set to null — omit it to leave unchanged")
        return data


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    kind: str
    opening_balance: Decimal
    is_active: bool
    balance: Decimal = Decimal("0")
    # Task 11 (F6): surfaced so a client can render/consume routing state
    # (eligible-accounts list, set-default confirmation) without a second
    # round trip. Nullable currency mirrors the column itself (an account
    # created before currency reconciliation may have none yet).
    currency: str | None = None
    is_default: bool = False


class TransferRequest(BaseModel):
    from_account_id: UUID
    to_account_id: UUID
    # max_digits=13, decimal_places=3, le=9999999999.999 matches
    # TreasuryEntry.amount's own Numeric(13, 3) column (widened from (12, 2) in
    # tre_0006 for 3-decimal currencies like KWD/BHD/OMR) — this field's only
    # job is to stop rejecting a value the DATABASE can legitimately hold. It
    # is deliberately NOT currency-aware: at validation time the two accounts
    # aren't loaded yet, so this schema cannot know whether 3 decimals is
    # actually correct for either leg's currency. The real, per-currency
    # rounding (e.g. still 2 decimals for USD) is applied afterward by
    # TreasuryService.transfer's already-fixed quantize-to-minor_unit logic
    # (8017700f) — this field and that service method have two different,
    # complementary jobs.
    amount: Decimal = Field(gt=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)
    memo: str | None = Field(default=None, max_length=500)
    at: datetime | None = None
    # Retry-safe transfer (GitHub #193): same key => the original two
    # legs are returned. Capped shorter than payments' 100 to leave room
    # for the ":out"/":in" suffix derived in TreasuryService.transfer.
    idempotency_key: str | None = Field(default=None, max_length=94)


class CorrectionRequest(BaseModel):
    # max_digits=13, decimal_places=3, le=9999999999.999 matches
    # TreasuryEntry.amount's own Numeric(13, 3) column (widened from (12, 2) in
    # tre_0006 for 3-decimal currencies like KWD/BHD/OMR) — this field's only
    # job is to stop rejecting a value the DATABASE can legitimately hold. It
    # is deliberately NOT currency-aware: at validation time the account isn't
    # loaded yet, so this schema cannot know whether 3 decimals is actually
    # correct for that account's currency. The real, per-currency rounding
    # (e.g. still 2 decimals for USD) is applied afterward by
    # TreasuryService.correct's already-fixed quantize-to-minor_unit logic
    # (8017700f) — this field and that service method have two different,
    # complementary jobs.
    amount: Decimal = Field(gt=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)
    direction: Literal["in", "out"]
    memo: str = Field(min_length=1, max_length=500)
    at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=100)


class EntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    group_id: UUID
    kind: str
    amount: Decimal
    at: datetime
    memo: str | None
    created_by: UUID | None = None


class StatementPageResponse(BaseModel):
    """One cursor page of an account statement (GitHub #197).

    ``has_more`` is true when an older page exists — the client pages
    further into history by passing the id of the oldest entry already
    seen (the last one in ``entries``) as the next request's
    ``before_id``.
    """

    entries: list[EntryResponse]
    has_more: bool
