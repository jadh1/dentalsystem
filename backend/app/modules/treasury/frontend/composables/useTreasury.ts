import type { ApiResponse } from '~~/app/types'

export interface TreasuryAccount {
  id: string
  name: string
  kind: string
  opening_balance: string
  is_active: boolean
  balance: string
  currency: string | null
  is_default: boolean
}

export interface TreasuryEntry {
  id: string
  account_id: string
  group_id: string
  kind: string
  amount: string
  at: string
  memo: string | null
  // F6 Task 27/33: cross-currency transfer legs only — null otherwise.
  fx_rate: string | null
  counter_amount: string | null
  counter_currency: string | null
  // F6 Task 33: 'pending' | 'confirmed' — needed to pick which entries
  // are candidates for a settlement confirmation.
  status: string
}

export type SettlementStatus = 'confirmed' | 'reversed' | 'partially_reversed'
export type SettlementReversalType = 'correction' | 'processor_reversal'

export interface Settlement {
  id: string
  card_clearing_account_id: string
  bank_account_id: string
  currency: string
  gross_amount: string
  fee_amount: string
  net_amount: string
  status: SettlementStatus
  settled_at: string
  confirmed_by: string
  reversed_amount: string
  fee_reversed_amount: string
  reversal_type: SettlementReversalType | null
  reversal_reason: string | null
  reversed_at: string | null
  reversed_by: string | null
}

export interface SettlementSelection {
  source_entry_id: string
  amount: string
}

export interface SettlementReversalResult {
  settlement: Settlement
  reopened_amount: string
  fee_reversed: string
  partial: boolean
  blocking_refund_ids: string[]
}

export function useTreasury() {
  const api = useApi()

  async function listAccounts(): Promise<TreasuryAccount[]> {
    const response = await api.get<ApiResponse<TreasuryAccount[]>>('/api/v1/treasury/accounts')
    return response.data
  }

  async function createAccount(name: string, kind: string, opening?: string): Promise<TreasuryAccount> {
    const response = await api.post<ApiResponse<TreasuryAccount>>(
      '/api/v1/treasury/accounts',
      opening ? { name, kind, opening_balance: opening } : { name, kind },
      // The page surfaces failures itself — keep useApi's toast off.
      { errorToast: false }
    )
    return response.data
  }

  async function updateAccount(id: string, isActive: boolean): Promise<TreasuryAccount> {
    const response = await api.patch<ApiResponse<TreasuryAccount>>(
      `/api/v1/treasury/accounts/${id}`,
      { is_active: isActive },
      { errorToast: false }
    )
    return response.data
  }

  // F6 Task 11/33: makes this account the routing default for its own
  // (clinic, kind, currency) triple — 422 if the account has no currency set.
  async function setDefaultAccount(id: string): Promise<TreasuryAccount> {
    const response = await api.patch<ApiResponse<TreasuryAccount>>(
      `/api/v1/treasury/accounts/${id}/set-default`,
      {},
      { errorToast: false }
    )
    return response.data
  }

  async function transfer(
    fromId: string,
    toId: string,
    amount: string,
    memo?: string,
    idempotencyKey?: string,
    // F6 Task 27/33: required by the backend when the two accounts'
    // currencies differ, rejected otherwise.
    fxRate?: string
  ): Promise<TreasuryEntry[]> {
    const response = await api.post<ApiResponse<TreasuryEntry[]>>(
      '/api/v1/treasury/transfers',
      {
        from_account_id: fromId,
        to_account_id: toId,
        amount,
        memo: memo || null,
        idempotency_key: idempotencyKey,
        fx_rate: fxRate || null
      },
      { errorToast: false }
    )
    return response.data
  }

  async function statement(
    accountId: string, beforeId?: string
  ): Promise<{ entries: TreasuryEntry[], hasMore: boolean }> {
    const query = beforeId ? `?before_id=${beforeId}` : ''
    const response = await api.get<ApiResponse<{ entries: TreasuryEntry[], has_more: boolean }>>(
      `/api/v1/treasury/accounts/${accountId}/entries${query}`
    )
    return { entries: response.data.entries, hasMore: response.data.has_more }
  }

  async function correct(
    accountId: string,
    amount: string,
    direction: 'in' | 'out',
    memo: string,
    idempotencyKey?: string
  ): Promise<TreasuryEntry> {
    const response = await api.post<ApiResponse<TreasuryEntry>>(
      `/api/v1/treasury/accounts/${accountId}/corrections`,
      { amount, direction, memo, idempotency_key: idempotencyKey },
      { errorToast: false }
    )
    return response.data
  }

  // --- Settlements (F6 Task 19/33) ------------------------------------------

  async function listSettlements(): Promise<Settlement[]> {
    const response = await api.get<ApiResponse<Settlement[]>>('/api/v1/treasury/settlements')
    return response.data
  }

  async function confirmSettlement(payload: {
    idempotencyKey: string
    cardClearingAccountId: string
    bankAccountId: string
    selections: SettlementSelection[]
    feeAmount: string
  }): Promise<Settlement> {
    const response = await api.post<ApiResponse<Settlement>>(
      '/api/v1/treasury/settlements',
      {
        idempotency_key: payload.idempotencyKey,
        card_clearing_account_id: payload.cardClearingAccountId,
        bank_account_id: payload.bankAccountId,
        selections: payload.selections,
        fee_amount: payload.feeAmount
      },
      { errorToast: false }
    )
    return response.data
  }

  // reversal_type has no default here either — the UI must not let staff
  // skip stating it (Task 33's own requirement, mirroring the backend's
  // SettlementReverseRequest, which has no default of its own either).
  async function reverseSettlement(
    settlementId: string,
    payload: {
      reversalIdempotencyKey: string
      reversalType: SettlementReversalType
      reason: string
      feeWasIncurred?: boolean
      feeWaivedAmount?: string
    }
  ): Promise<SettlementReversalResult> {
    const response = await api.post<ApiResponse<SettlementReversalResult>>(
      `/api/v1/treasury/settlements/${settlementId}/reverse`,
      {
        reversal_idempotency_key: payload.reversalIdempotencyKey,
        reversal_type: payload.reversalType,
        reason: payload.reason,
        fee_was_incurred: payload.feeWasIncurred ?? null,
        fee_waived_amount: payload.feeWaivedAmount || undefined
      },
      { errorToast: false }
    )
    return response.data
  }

  return {
    listAccounts,
    createAccount,
    updateAccount,
    setDefaultAccount,
    transfer,
    statement,
    correct,
    listSettlements,
    confirmSettlement,
    reverseSettlement
  }
}
