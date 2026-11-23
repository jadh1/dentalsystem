"""Demo data seed for the treasury module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``treasury`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling treasury also removes this seed code.

Reuses ``TreasuryService`` for every movement (transfers, corrections)
instead of hand-inserting ``TreasuryEntry`` rows — the service owns the
sign/balance invariants and publishes the real events, so
``activity_journal`` (when installed) picks these up for free exactly
as it would for a clinic admin's own actions.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.seeds.demo_data import t

from .service import TreasuryService

_MEMOS = {
    "rent": {
        "es": "Pago de alquiler del local",
        "en": "Clinic rent payment",
        "fr": "Paiement du loyer du cabinet",
        "ta": "மருத்துவமனை வாடகை செலுத்தல்",
        "te": "క్లినిక్ అద్దె చెల్లింపు",
        "hi": "क्लिनिक किराया भुगतान",
    },
    "supplies": {
        "es": "Compra de material dental",
        "en": "Dental supplies purchase",
        "fr": "Achat de fournitures dentaires",
        "ta": "பல் பொருட்கள் வாங்குதல்",
        "te": "డెంటల్ సామాగ్రి కొనుగోలు",
        "hi": "दंत सामग्री खरीद",
    },
    "deposit": {
        "es": "Depósito de caja a cuenta bancaria",
        "en": "Cash drawer deposit to bank",
        "fr": "Dépôt de la caisse en banque",
        "ta": "பணப்பெட்டியிலிருந்து வங்கிக்கு டெபாசிட்",
        "te": "నగదు పెట్టె నుండి బ్యాంకుకు డిపాజిట్",
        "hi": "कैश ड्रॉअर से बैंक जमा",
    },
    "petty_cash_top_up": {
        "es": "Reposición de caja chica",
        "en": "Petty cash top-up",
        "fr": "Réapprovisionnement de la petite caisse",
        "ta": "சிறு பணப்பெட்டி நிரப்புதல்",
        "te": "చిల్లర నగదు రీఫిల్",
        "hi": "पेटी कैश टॉप-अप",
    },
    "count_adjustment_short": {
        "es": "Ajuste por descuadre de caja (faltante)",
        "en": "Till count adjustment (shortage)",
        "fr": "Ajustement de caisse (manquant)",
        "ta": "பணப்பெட்டி எண்ணிக்கை சரிசெய்தல் (பற்றாக்குறை)",
        "te": "నగదు లెక్కింపు సర్దుబాటు (కొరత)",
        "hi": "नकद गणना समायोजन (कमी)",
    },
    "count_adjustment_over": {
        "es": "Ajuste por descuadre de caja (sobrante)",
        "en": "Till count adjustment (overage)",
        "fr": "Ajustement de caisse (excédent)",
        "ta": "பணப்பெட்டி எண்ணிக்கை சரிசெய்தல் (உபரி)",
        "te": "నగదు లెక్కింపు సర్దుబాటు (మిగులు)",
        "hi": "नकद गणना समायोजन (अधिकता)",
    },
}


async def seed_treasury_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
) -> dict[str, int]:
    """Create 3 accounts + ~30 movements (weekly deposits, monthly top-ups,
    one transfer, a few corrections) spread over the last ~75 days.

    Returns ``{"accounts": N, "entries": N}``.
    """
    now = datetime.now(UTC)
    stats = {"accounts": 0, "entries": 0}

    checking = await TreasuryService.create_account(
        db,
        clinic_id,
        {"name": "Main checking", "kind": "bank", "opening_balance": Decimal("12000.00")},
    )
    petty_cash = await TreasuryService.create_account(
        db,
        clinic_id,
        {"name": "Petty cash", "kind": "cash", "opening_balance": Decimal("300.00")},
    )
    savings = await TreasuryService.create_account(
        db,
        clinic_id,
        {"name": "Savings", "kind": "bank", "opening_balance": Decimal("5000.00")},
    )
    stats["accounts"] = 3

    # Weekly cash-drawer deposits into checking, oldest first.
    for week in range(10, 0, -1):
        await TreasuryService.transfer(
            db,
            clinic_id,
            from_account=petty_cash,
            to_account=checking,
            amount=Decimal("150.00") + Decimal(week % 3) * Decimal("25.00"),
            memo=t(_MEMOS["deposit"]),
            at=now - timedelta(days=week * 7, hours=3),
            created_by=admin_id,
        )
        stats["entries"] += 2

    # Monthly top-ups from checking back into petty cash.
    for month in range(3, 0, -1):
        await TreasuryService.transfer(
            db,
            clinic_id,
            from_account=checking,
            to_account=petty_cash,
            amount=Decimal("100.00"),
            memo=t(_MEMOS["petty_cash_top_up"]),
            at=now - timedelta(days=month * 30, hours=5),
            created_by=admin_id,
        )
        stats["entries"] += 2

    # A transfer from checking to savings, mid-period.
    await TreasuryService.transfer(
        db,
        clinic_id,
        from_account=checking,
        to_account=savings,
        amount=Decimal("1500.00"),
        memo=t(_MEMOS["rent"]),
        at=now - timedelta(days=45, hours=2),
        created_by=admin_id,
    )
    stats["entries"] += 2

    # A couple of manual corrections (till count never matches exactly).
    await TreasuryService.correct(
        db,
        clinic_id,
        account=petty_cash,
        amount=Decimal("8.50"),
        direction="out",
        memo=t(_MEMOS["count_adjustment_short"]),
        at=now - timedelta(days=20, hours=1),
        created_by=admin_id,
    )
    stats["entries"] += 1

    await TreasuryService.correct(
        db,
        clinic_id,
        account=checking,
        amount=Decimal("22.00"),
        direction="in",
        memo=t(_MEMOS["count_adjustment_over"]),
        at=now - timedelta(days=10, hours=4),
        created_by=admin_id,
    )
    stats["entries"] += 1

    # One supplies-shaped outgoing correction on checking, recent.
    await TreasuryService.correct(
        db,
        clinic_id,
        account=checking,
        amount=Decimal("340.00"),
        direction="out",
        memo=t(_MEMOS["supplies"]),
        at=now - timedelta(days=3, hours=6),
        created_by=admin_id,
    )
    stats["entries"] += 1

    return stats
