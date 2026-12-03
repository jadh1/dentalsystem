---
module: reports
screen: organization
route: /reports/organization
related_endpoints:
  - GET /api/v1/reports/organization/billing-summary
related_permissions:
  - reports.organization.read
related_paths:
  - backend/app/modules/reports/frontend/pages/reports/organization.vue
  - backend/app/core/auth/router_organizations.py
last_verified_commit: b9e1a99b
---

# Informe de facturación de la organización

Resumen de facturación entre clínicas para quien tiene acceso a nivel
de organización: totales y desglose por clínica de todas las clínicas
de tu organización, no solo la clínica en la que estás conectado.

## Resumen

- **Rango de fechas** — elige una fecha de inicio/fin; el informe se
  recarga automáticamente al cambiar cualquiera de las dos.
- **Fila de totales** — total facturado, total cobrado, total
  pendiente y número de facturas vencidas en toda la organización para
  el rango elegido.
- **Por clínica** — las mismas cifras desglosadas por clínica, en una
  tabla.
- Usa el mismo límite "fuera de libros" que el informe de facturación
  de una sola clínica: muestra lo facturado y lo cobrado, nunca cruza
  ambos datos entre sí (ADR 0010).

## Quién puede verlo

El acceso es a nivel de organización, no de clínica: **no** depende de
tu rol habitual en la clínica. Necesitas una membresía de organización
con uno de estos dos roles:

- **`org_admin`** — administración completa de la organización,
  incluida la gestión del acceso de otros miembros (ver *Ajustes →
  Organización*), o
- **`org_reporting_viewer`** — acceso de solo lectura a este informe
  únicamente.

Un administrador de clínica (incluso con el rol `admin` con acceso
total) **no** ve automáticamente este informe — la membresía de
organización es una concesión aparte y explícita. Si crees que
deberías tener acceso, pide a quien tenga `org_admin` en tu
organización que te añada desde *Ajustes → Organización*.

## Permisos

| Qué puedes ver / hacer | Permiso |
|-------------------------|---------|
| Ver este informe | `reports.organization.read` (concedido tanto a `org_admin` como a `org_reporting_viewer`) |
| Gestionar la membresía de la organización | `admin.organizations.write` (solo `org_admin`) |

## Solución de problemas

- **"No tienes acceso de administración de la organización aquí" / la
  página aparece vacía.** No tienes actualmente una membresía de
  organización, o la que tienes no incluye `reports.organization.read`.
  Esto es independiente de tu rol en la clínica — pídeselo al
  administrador de tu organización.
- **Falta una clínica en el desglose.** El informe incluye todas las
  clínicas de tu organización, no solo aquellas en las que tienes
  acceso personal — si aún falta una clínica, comprueba que esté
  realmente asignada a esta organización en los ajustes de esa clínica.
