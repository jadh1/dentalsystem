export type ExpenseCategory
  = | 'rent'
    | 'utilities'
    | 'salaries'
    | 'supplies'
    | 'equipment'
    | 'insurance'
    | 'maintenance'
    | 'other'

// F6 Task 34 — mirrors backend models.EXPENSE_METHODS / EXPENSE_PAYMENT_STATUSES.
export type ExpenseMethod = 'cash' | 'bank_transfer' | 'card' | 'check' | 'other'
export type ExpensePaymentStatus = 'paid' | 'unpaid'

export interface Expense {
  id: string
  clinic_id: string
  category: ExpenseCategory
  amount: string
  expense_date: string
  description?: string | null
  created_by?: string | null
  created_at: string
  updated_at: string
  currency: string
  method: ExpenseMethod
  payment_status: ExpensePaymentStatus
  // F6 Task 23: set only on a row expenses' own treasury-fee-event
  // subscriber created — never user-settable. A client must treat any
  // non-null value as fully read-only (no correct/delete/mark-paid
  // control at all, not merely disabled ones), matching the backend's
  // own SystemGeneratedExpenseError guard.
  source_ref: string | null
}

export interface ExpenseCreatePayload {
  category: ExpenseCategory
  amount: number
  expense_date: string
  description?: string | null
  currency?: string
  method?: ExpenseMethod
  payment_status?: ExpensePaymentStatus
}

export interface ExpenseCorrectionPayload {
  category?: ExpenseCategory
  amount?: number
  expense_date?: string
  currency?: string
  method?: ExpenseMethod
  description?: string | null
  reason: string
  idempotency_key: string
}

export interface ExpenseMonthlyTotal {
  category: ExpenseCategory
  total: string
}

export interface ExpenseReceipt {
  id: string
  expense_id: string
  original_filename: string
  mime_type: string
  file_size: number
  uploaded_by: string
  created_at: string
}

interface ApiOk<T> { data: T, message?: string | null }
interface ApiPaged<T> { data: T[], total: number, page: number, page_size: number }

export interface ExpenseListFilters {
  category?: ExpenseCategory
  date_from?: string
  date_to?: string
  page?: number
  page_size?: number
}

export function useExpenses() {
  const api = useApi()
  const { csrfHeaders } = useSessionRequest()
  const auth = useAuth()
  const config = useRuntimeConfig()
  const apiBaseUrl = computed(() =>
    import.meta.server ? config.apiBaseUrlServer : config.public.apiBaseUrl
  )

  async function list(filters: ExpenseListFilters = {}): Promise<ApiPaged<Expense>> {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(filters)) {
      if (v === undefined || v === null || v === '') continue
      qs.append(k, String(v))
    }
    const url = `/api/v1/expenses/${qs.toString() ? `?${qs.toString()}` : ''}`
    return await api.get<ApiPaged<Expense>>(url)
  }

  async function create(payload: ExpenseCreatePayload): Promise<ApiOk<Expense>> {
    return await api.post<ApiOk<Expense>>('/api/v1/expenses/', payload)
  }

  async function remove(id: string): Promise<void> {
    await api.del(`/api/v1/expenses/${id}`)
  }

  async function monthlyTotals(year: number, month: number): Promise<ApiOk<ExpenseMonthlyTotal[]>> {
    return await api.get<ApiOk<ExpenseMonthlyTotal[]>>(
      `/api/v1/expenses/monthly-totals?year=${year}&month=${month}`
    )
  }

  async function markPaid(id: string): Promise<ApiOk<Expense>> {
    return await api.post<ApiOk<Expense>>(`/api/v1/expenses/${id}/mark-paid`, {})
  }

  async function markUnpaid(id: string): Promise<ApiOk<Expense>> {
    return await api.post<ApiOk<Expense>>(`/api/v1/expenses/${id}/mark-unpaid`, {})
  }

  async function correct(id: string, payload: ExpenseCorrectionPayload): Promise<ApiOk<Expense>> {
    return await api.post<ApiOk<Expense>>(`/api/v1/expenses/${id}/corrections`, payload)
  }

  async function listReceipts(expenseId: string): Promise<ApiOk<ExpenseReceipt[]>> {
    return await api.get<ApiOk<ExpenseReceipt[]>>(`/api/v1/expenses/${expenseId}/receipts`)
  }

  // Multipart upload stays on $fetch (not useApi) — it carries a
  // FormData body useApi doesn't model, same convention as
  // media's useDocuments.uploadDocument. Carries its own one-shot
  // 401 recovery for the same reason that one does.
  async function uploadReceipt(expenseId: string, file: File): Promise<ExpenseReceipt> {
    const formData = new FormData()
    formData.append('file', file)
    const send = () => $fetch<ApiOk<ExpenseReceipt>>(
      `/api/v1/expenses/${expenseId}/receipts`,
      {
        baseURL: apiBaseUrl.value,
        method: 'POST',
        body: formData,
        credentials: 'include',
        headers: csrfHeaders('POST')
      }
    )
    try {
      return (await send()).data
    } catch (error: unknown) {
      if ((error as { statusCode?: number })?.statusCode !== 401) throw error
      if (!(await auth.refresh())) {
        await auth.logout()
        throw error
      }
      return (await send()).data
    }
  }

  async function downloadReceipt(expenseId: string, receiptId: string, filename: string): Promise<void> {
    // api.raw carries session cookies and refreshes once on 401, same
    // convention as media.useDocuments.downloadDocument.
    const response = await api.raw(`/api/v1/expenses/${expenseId}/receipts/${receiptId}/download`)
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const url = window.URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(url)
  }

  return {
    list,
    create,
    remove,
    monthlyTotals,
    markPaid,
    markUnpaid,
    correct,
    listReceipts,
    uploadReceipt,
    downloadReceipt
  }
}
