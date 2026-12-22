---
module: catalog
screen: bundles
route: /settings/catalog/bundles
related_endpoints:
  - GET /api/v1/catalog/bundles
  - POST /api/v1/catalog/bundles
  - GET /api/v1/catalog/bundles/{bundle_id}
  - PUT /api/v1/catalog/bundles/{bundle_id}
  - DELETE /api/v1/catalog/bundles/{bundle_id}
related_permissions:
  - catalog.read
  - catalog.write
related_paths:
  - backend/app/modules/catalog/frontend/pages/settings/catalog/bundles/index.vue
  - backend/app/modules/catalog/frontend/composables/useCatalogBundles.ts
last_verified_commit: 0c93590e
screenshots: []
---

# /settings/catalog/bundles

Agrupa varios tratamientos del catálogo en un solo precio, para que el
personal pueda añadirlos a un presupuesto o plan de tratamiento como una
única línea agrupada (GitHub #50).

## Permisos

- `catalog.read` — ver la lista de paquetes.
- `catalog.write` — crear, editar y eliminar paquetes (mismo nivel que
  editar un tratamiento, no `catalog.admin`, reservado para
  categorías/tipos de IVA).

## Qué hace esta pantalla

- **Lista de paquetes** — cada fila muestra el nombre del paquete, el
  número de miembros y sus códigos, el precio del paquete, y el ahorro
  implícito (si el precio está por debajo del total actual de los
  miembros) o el total de los miembros.
- **Nuevo paquete** — elige miembros desde el buscador del catálogo, fija
  una cantidad por miembro e introduce un precio de paquete. El precio
  nunca puede superar la suma actual de los precios de los miembros (el
  servidor lo revalida en cada guardado); el descuento implícito siempre
  se calcula a partir del precio *actual* del catálogo, nunca se almacena.
- **Editar paquete** — mismo formulario, precargado; subir el precio de un
  miembro después de crear el paquete no lo deja en un estado inválido — el
  precio se revalida contra el total actual al guardar.
- **Eliminar paquete** — bloqueado mientras eliminar un tratamiento del
  catálogo dejaría inválido a este paquete; eliminar (soft-delete) un
  tratamiento que sigue siendo miembro activo de un paquete también se
  rechaza por el mismo motivo.
- Una vez creado un paquete, los botones "Añadir paquete" del editor de
  presupuestos (`/budgets/{id}`) y del editor de planes de tratamiento
  (`/treatment-plans/{id}`) permiten al personal añadir todos los miembros
  en una sola acción agrupada.
