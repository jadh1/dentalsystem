"""Demo data seed for the suppliers module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``suppliers`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling suppliers also removes this seed code.

A Supplier is a 1:1 extension of a ``Contact(contact_type="supplier")``
(see ``SupplierService.create_supplier``) — this seed creates both rows
per vendor, mirroring that atomic-create pattern directly rather than
going through the HTTP service layer.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contacts.models import Contact

from .models import Supplier

# (name, phone, email, address, website, payment_terms, lead_time_days, is_preferred, is_active)
_SUPPLIERS: list[dict] = [
    {
        "name": "Henry Schein Dental",
        "phone": "+1-555-0601",
        "email": "orders@henryscheindental.example",
        "address": "135 Duryea Rd, Melville",
        "website": "https://www.henryschein.example",
        "payment_terms": "NET30",
        "lead_time_days": 3,
        "is_preferred": True,
    },
    {
        "name": "Dentsply Sirona",
        "phone": "+1-555-0602",
        "email": "sales@dentsplysirona.example",
        "address": "221 W Philadelphia St, York",
        "website": "https://www.dentsplysirona.example",
        "payment_terms": "NET30",
        "lead_time_days": 5,
        "is_preferred": True,
    },
    {
        "name": "3M Oral Care",
        "phone": "+1-555-0603",
        "email": "orders@3moralcare.example",
        "address": "2510 Conway Ave, St. Paul",
        "website": "https://www.3m.example/oralcare",
        "payment_terms": "NET45",
        "lead_time_days": 7,
        "is_preferred": False,
    },
    {
        "name": "Patterson Dental Supply",
        "phone": "+1-555-0604",
        "email": "support@pattersondental.example",
        "address": "1031 Mendota Heights Rd, St. Paul",
        "website": "https://www.pattersondental.example",
        "payment_terms": "NET30",
        "lead_time_days": 4,
        "is_preferred": False,
    },
    {
        "name": "Springfield Medical Supply Co.",
        "phone": "+1-555-0605",
        "email": "info@springfieldmedsupply.example",
        "address": "48 Commerce Dr, Springfield",
        "website": None,
        "payment_terms": "COD",
        "lead_time_days": 1,
        "is_preferred": False,
    },
    {
        "name": "Riverside Dental Equipment",
        "phone": "+1-555-0606",
        "email": "sales@riversidedentalequip.example",
        "address": "77 Riverside Blvd, Rivertown",
        "website": "https://www.riversidedentalequip.example",
        "payment_terms": "NET60",
        "lead_time_days": 14,
        "is_preferred": False,
    },
    {
        "name": "QuickClean Disposables (discontinued)",
        "phone": "+1-555-0607",
        "email": "orders@quickcleandisposables.example",
        "address": "9 Industrial Loop, Rivertown",
        "website": None,
        "payment_terms": "NET15",
        "lead_time_days": 2,
        "is_preferred": False,
        "is_active": False,
    },
]


async def seed_suppliers_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Seed supplier vendors (Contact + Supplier extension, atomically per row)."""
    created = 0
    for data in _SUPPLIERS:
        contact = Contact(
            clinic_id=clinic_id,
            name=data["name"],
            contact_type="supplier",
            phone=data.get("phone"),
            email=data.get("email"),
            address=data.get("address"),
            is_active=data.get("is_active", True),
        )
        db.add(contact)
        await db.flush()

        db.add(
            Supplier(
                id=contact.id,
                clinic_id=clinic_id,
                website=data.get("website"),
                payment_terms=data.get("payment_terms"),
                lead_time_days=data.get("lead_time_days"),
                is_preferred=data.get("is_preferred", False),
            )
        )
        created += 1

    await db.flush()
    return {"suppliers": created}
