"""Read-only audit: find Payment rows a pre-fix bug (GitHub #157) could
have recorded without the FX conversion their own currency needed.

Root cause (fixed in app/modules/payments/router.py's create_payment):
the router only forwarded organization_id to record_payment when the
client's request body *explicitly* set a currency. When the currency
was omitted and resolved via effective_currency(clinic) to the
organization's own secondary currency (a legitimate clinic-level
override, independent of this request), organization_id stayed None -
and _resolve_currency_conversion(organization_id=None, ...) always
returns (amount, None): no conversion, base_currency_equivalent ==
amount. A payment genuinely collected in the secondary currency was
recorded as if that raw amount were already the base-currency
equivalent (e.g. a 4,000,000 LBP payment recorded as 4,000,000 "USD").

This script only *identifies* candidates for manual review - it never
rewrites a historical row. Applying today's exchange rate retroactively
would be its own, different kind of wrong: the rate in effect when the
payment was actually collected is gone unless it was recorded via
ExchangeRate's own history, and guessing is worse than flagging.

A candidate is a Payment whose:
  - currency does not equal its organization's base_currency, AND
  - fx_rate_applied IS NULL (the "no conversion applied" signature)

This signature is exactly what the bug produces and essentially never
occurs through any other path post-fix: record_payment's own
_resolve_currency_conversion raises PaymentWorkflowError (never silently
succeeds) when a *known* secondary-currency payment has no exchange rate
configured, and returns a real fx_rate_applied whenever a conversion is
actually performed. A legitimate organization-less clinic also matches
this shape (organization_id=None is still a valid, intentional
no-conversion case) - filtered out here by requiring a resolvable
organization with a currency actually different from the payment's.

Usage::

    docker-compose exec backend python scripts/find_unconverted_secondary_currency_payments.py
    docker-compose exec backend python scripts/find_unconverted_secondary_currency_payments.py --clinic-id <uuid>

Prints one line per candidate (clinic_id, payment_id, currency, amount,
recorded_base_currency_equivalent, organization's actual base_currency,
payment_date) for manual review. Touches nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.plugins.loader import register_discovered  # noqa: E402
from app.database import async_session_maker  # noqa: E402

for _module in register_discovered():
    _module.get_models()

from app.core.auth.models import Clinic, Organization  # noqa: E402
from app.modules.payments.models import Payment  # noqa: E402


async def _find(clinic_id: UUID | None) -> list[Payment]:
    async with async_session_maker() as db:
        query = (
            select(Payment, Organization.base_currency)
            .join(Clinic, Clinic.id == Payment.clinic_id)
            .join(Organization, Organization.id == Clinic.organization_id)
            .where(
                Payment.fx_rate_applied.is_(None),
                Payment.currency != Organization.base_currency,
            )
            .order_by(Payment.payment_date)
        )
        if clinic_id is not None:
            query = query.where(Payment.clinic_id == clinic_id)
        rows = (await db.execute(query)).all()
        return rows


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clinic-id", type=UUID, default=None)
    args = parser.parse_args()

    rows = await _find(args.clinic_id)
    if not rows:
        print("No candidates found - no Payment row shows this bug's signature.")
        return

    print(f"{len(rows)} candidate(s) for manual review (never auto-corrected):\n")
    for payment, base_currency in rows:
        print(
            f"clinic={payment.clinic_id} payment={payment.id} "
            f"date={payment.payment_date} "
            f"recorded_currency={payment.currency} recorded_amount={payment.amount} "
            f"recorded_base_currency_equivalent={payment.base_currency_equivalent} "
            f"organization_base_currency={base_currency}"
        )


if __name__ == "__main__":
    asyncio.run(main())
