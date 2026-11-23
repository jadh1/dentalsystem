"""Demo data seed for the contacts module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``contacts`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling contacts also removes this seed code.

Only non-supplier contacts are seeded here (``lab``/``delegate``/
``other``) — ``suppliers.seed`` creates the ``contact_type="supplier"``
rows itself since a Supplier is a 1:1 extension of a Contact.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import Contact

_CONTACTS: list[dict] = [
    {
        "name": "Dr. Laura Mendes — Oral Surgeon (referral)",
        "contact_type": "delegate",
        "phone": "+1-555-0147",
        "email": "laura.mendes@oralsurgeryreferrals.example",
        "address": "200 Maple Ave, Suite 4, Springfield",
        "notes": "Referral for impacted third molars and complex extractions.",
    },
    {
        "name": "Dr. Omar Haddad — Orthodontist (referral)",
        "contact_type": "delegate",
        "phone": "+1-555-0148",
        "email": "omar.haddad@smilealign.example",
        "address": "88 Orchard Rd, Springfield",
        "notes": "Referral partner for adult orthodontic cases.",
    },
    {
        "name": "BrightSmile Dental Lab",
        "contact_type": "lab",
        "phone": "+1-555-0201",
        "email": "orders@brightsmilelab.example",
        "address": "1200 Industrial Pkwy, Rivertown",
        "notes": "Crowns, bridges, and night guards. 7-10 business day turnaround.",
    },
    {
        "name": "Precision Dental Ceramics",
        "contact_type": "lab",
        "phone": "+1-555-0202",
        "email": "contact@precisionceramics.example",
        "address": "45 Foundry St, Rivertown",
        "notes": "Zirconia crowns and veneers, same-week rush option available.",
    },
    {
        "name": "ClearPath Orthodontic Lab",
        "contact_type": "lab",
        "phone": "+1-555-0203",
        "email": "lab@clearpathortho.example",
        "address": "9 Aligner Way, Rivertown",
        "is_active": False,
        "notes": "No longer used — switched to Precision Dental Ceramics in 2026.",
    },
    {
        "name": "DentaCare Insurance Group",
        "contact_type": "other",
        "phone": "+1-555-0301",
        "email": "providerrelations@dentacare.example",
        "notes": "Primary PPO network rep for claims escalation.",
    },
    {
        "name": "Metro Dental Insurance",
        "contact_type": "other",
        "phone": "+1-555-0302",
        "email": "providers@metrodentalins.example",
        "notes": "Secondary insurance network.",
    },
    {
        "name": "SafeTransit Medical Waste Disposal",
        "contact_type": "other",
        "phone": "+1-555-0401",
        "email": "service@safetransitmw.example",
        "notes": "Biohazard/sharps pickup, scheduled monthly.",
    },
    {
        "name": "CleanSpace Facility Services",
        "contact_type": "other",
        "phone": "+1-555-0402",
        "email": "office@cleanspacefs.example",
        "notes": "Evening cleaning crew, Mon/Wed/Fri.",
    },
]


async def seed_contacts_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Seed non-supplier external contacts (referrals, labs, insurers, services)."""
    created = 0
    for data in _CONTACTS:
        db.add(
            Contact(
                clinic_id=clinic_id,
                name=data["name"],
                contact_type=data["contact_type"],
                phone=data.get("phone"),
                email=data.get("email"),
                address=data.get("address"),
                notes=data.get("notes"),
                is_active=data.get("is_active", True),
            )
        )
        created += 1
    await db.flush()
    return {"contacts": created}
