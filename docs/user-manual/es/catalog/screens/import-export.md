---
module: catalog
screen: import-export
route: /settings/catalog/import-export
related_endpoints:
  - GET /api/v1/catalog/items/export.csv
  - GET /api/v1/catalog/items/export.xlsx
  - POST /api/v1/catalog/items/import.csv
  - GET /api/v1/catalog/items/import.csv/history
related_permissions:
  - catalog.read
  - catalog.write
related_paths:
  - backend/app/modules/catalog/frontend/pages/settings/catalog/import-export/index.vue
  - backend/app/modules/catalog/frontend/composables/useCatalogCsvImport.ts
last_verified_commit: 0c93590e
screenshots: []
---

# /settings/catalog/import-export

Exporta el catálogo de tratamientos a una hoja de cálculo, edita precios o
añade tratamientos en bloque, y vuelve a importar el mismo archivo
(GitHub #51).

## Permisos

- `catalog.read` — exportar el catálogo.
- `catalog.write` — subir un archivo para comprobar o confirmar una
  importación.

## Qué hace esta pantalla

- **Exportar CSV / Exportar Excel** — descarga todos los tratamientos de la
  clínica, incluidos los del sistema, en un formato editable en hoja de
  cálculo.
- **Reimportar** — elige un archivo `.csv` o `.xlsx`:
  - **Comprobar archivo** ejecuta una simulación: no se escribe nada.
    Informa de cuántas filas se crearán, cuántas actualizarán un
    tratamiento existente, y lista cualquier error por fila (precio
    incorrecto, categoría desconocida, id/código duplicado, etc.) antes de
    que ocurra nada.
  - **Confirmar** escribe las filas sin errores. Una fila con `id` en
    blanco crea un tratamiento nuevo; una fila con un `id` existente
    actualiza únicamente los campos comerciales de ese tratamiento (precio,
    coste, nombres, IVA, estado activo) — su código, categoría y
    estrategia de precio nunca cambian mediante esta importación.
    Reimportar el mismo archivo exportado es seguro: una fila "nueva" que
    ahora coincide con el código de un tratamiento existente lo actualiza
    en lugar de fallar.
  - Si el archivo completo tiene un problema estructural (cabecera
    incorrecta, codificación ilegible, por encima del límite de filas o
    tamaño), no se importa nada y el error se muestra directamente en la
    página.
- **Historial de importaciones** — una lista desplegable de confirmaciones
  anteriores (no simulaciones), cada una con su fecha, origen (CSV/Excel) y
  recuentos de creados/actualizados/errores.
