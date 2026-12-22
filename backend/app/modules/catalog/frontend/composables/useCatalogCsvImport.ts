import type {
  ApiResponse,
  CatalogImportLogEntry,
  CatalogImportReport,
  PaginatedResponse
} from '~~/app/types'

/**
 * Catalog CSV/XLSX import (GitHub #51, DF-50 · B11): a thin client over
 * ``POST /api/v1/catalog/items/import.csv``. Parsing, validation and
 * the create/update resolution all stay on the server (``csv_import.py``);
 * this only uploads the file, downloads the export, and returns the
 * report/history.
 */
export function useCatalogCsvImport() {
  const api = useApi()

  const history = ref<CatalogImportLogEntry[]>([])

  async function upload(file: File, dryRun: boolean): Promise<CatalogImportReport> {
    const form = new FormData()
    form.append('file', file)
    const response = await api.post<ApiResponse<CatalogImportReport>>(
      '/api/v1/catalog/items/import.csv',
      form,
      {
        query: { dry_run: dryRun },
        // A whole-file rejection (bad header, encoding, over the caps)
        // answers 422; the page renders it inline instead of a toast.
        errorToast: false
      }
    )
    return response.data
  }

  async function fetchHistory(page = 1, pageSize = 20) {
    const response = await api.get<PaginatedResponse<CatalogImportLogEntry>>(
      '/api/v1/catalog/items/import.csv/history',
      { query: { page, page_size: pageSize } }
    )
    history.value = response.data
    return { history: response.data, total: response.total }
  }

  async function downloadExport(format: 'csv' | 'xlsx') {
    const res = await api.raw(`/api/v1/catalog/items/export.${format}`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = blobUrl
    a.download = `catalog_items.${format}`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(blobUrl)
  }

  return {
    /** Validate only: nothing is written. */
    check: (file: File) => upload(file, true),
    /** Create/update the error-free rows; writes one CatalogImportLog row. */
    commit: (file: File) => upload(file, false),
    fetchHistory,
    downloadExport,
    history: readonly(history)
  }
}
