<script setup lang="ts">
/**
 * Treasury page: cash/bank accounts with derived balances, transfers
 * between accounts, and per-account statements. Balances are
 * transfer-derived; payment/expense auto-posting is explicitly Later
 * (see module CLAUDE.md).
 */
import type { Settlement, TreasuryAccount, TreasuryEntry } from '../../composables/useTreasury'
import { PERMISSIONS } from '~~/app/config/permissions'
import { errorDetail } from '~~/app/utils/error'

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { can } = usePermissions()
const {
  listAccounts,
  createAccount,
  updateAccount,
  setDefaultAccount,
  transfer,
  statement,
  correct,
  listSettlements
} = useTreasury()
const { formatDateTime } = useOrgDateTime()
const { format: formatMoney, symbol: currencySymbol } = useCurrency()
const toast = useToast()

const canWrite = computed(() => can(PERMISSIONS.treasury.write))
const canConfirmSettlement = computed(() => can(PERMISSIONS.treasury.confirm))
const canReverseSettlement = computed(() => can(PERMISSIONS.treasury.reverse))

if (!can(PERMISSIONS.treasury.read)) await navigateTo('/')

const accounts = ref<TreasuryAccount[]>([])
const entries = ref<TreasuryEntry[]>([])
const selectedId = ref<string | null>(null)
const isLoading = ref(false)
const entriesLoading = ref(false)
const entriesError = ref<string | null>(null)
// GitHub #197: the statement endpoint now pages — entries.length can
// exceed the old 500-row hard cap by loading further pages.
const hasMoreEntries = ref(false)
const isLoadingMoreEntries = ref(false)
// GitHub #196: monotonic generation guard — two code paths used to write
// `entries.value` independently after their own await, with no check that
// a response still belonged to the currently-selected account. Switching
// A -> B while A's slower response was still in flight could overwrite
// B's just-displayed entries with A's once it resolved.
let entriesRequestId = 0

const showAccountModal = ref(false)
const newName = ref('')
const newKind = ref('cash')
const newOpening = ref('')

const settingDefaultId = ref<string | null>(null)

const showTransferModal = ref(false)
const transferFrom = ref<string | undefined>(undefined)
const transferTo = ref<string | undefined>(undefined)
const transferAmount = ref('')
const transferMemo = ref('')
// F6 Task 27/33: shown only when the two selected accounts' currencies
// differ — the backend rejects (422) an fx_rate on a same-currency
// transfer, and requires one when the currencies genuinely differ.
const transferFxRate = ref('')
// GitHub #193: one key per *attempt* — stable across a retry of the
// same submission (double-click, lost-response resubmit) so the
// backend's idempotency check can recognize it as the same operation;
// reset only when the modal is freshly opened, i.e. a genuinely new
// attempt. isSubmittingTransfer is the in-flight guard the submit
// button disables on.
const transferIdempotencyKey = ref('')
const isSubmittingTransfer = ref(false)

const showCorrectModal = ref(false)
const correctAmount = ref('')
const correctDirection = ref<'in' | 'out'>('in')
const correctMemo = ref('')
const correctIdempotencyKey = ref('')
const isSubmittingCorrect = ref(false)

const settlements = ref<Settlement[]>([])
const settlementsLoading = ref(false)
const showConfirmSettlementModal = ref(false)
const reversingSettlement = ref<Settlement | null>(null)

watch(showTransferModal, (open) => {
  if (open) transferIdempotencyKey.value = crypto.randomUUID()
  else transferFxRate.value = ''
})
watch(showCorrectModal, (open) => {
  if (open) correctIdempotencyKey.value = crypto.randomUUID()
})

const selected = computed(() => accounts.value.find(a => a.id === selectedId.value))
const activeAccounts = computed(() => accounts.value.filter(a => a.is_active))

const transferFromAccount = computed(() => accounts.value.find(a => a.id === transferFrom.value))
const transferToAccount = computed(() => accounts.value.find(a => a.id === transferTo.value))
const transferIsCrossCurrency = computed(() => {
  const from = transferFromAccount.value
  const to = transferToAccount.value
  return !!from?.currency && !!to?.currency && from.currency !== to.currency
})
// A same-currency pair never carries an fx_rate — the backend 422s if one
// is sent, so clear it the moment the pair stops being cross-currency
// instead of leaving a stale value a later submit would wrongly send.
watch(transferIsCrossCurrency, (crossCurrency) => {
  if (!crossCurrency) transferFxRate.value = ''
})

function fail(e: unknown) {
  const description = errorDetail(e) ?? String(e)
  toast.add({ title: t('treasury.title'), description, color: 'error' })
}

// Spanish keyboards type 25,50 — the API only accepts 25.50.
// With a comma present the input follows the Spanish convention
// (dots are thousand separators): 1.234,50 → 1234.50.
function normAmount(raw: string): string {
  return raw.includes(',') ? raw.replace(/\./g, '').replace(',', '.') : raw
}

function formatDate(iso: string): string {
  return formatDateTime(iso)
}

function isOut(kind: string): boolean {
  return kind.endsWith('_out')
}

const entryColumns = [
  { accessorKey: 'at', header: t('treasury.date') },
  { accessorKey: 'kind', header: t('treasury.type') },
  { accessorKey: 'memo', header: t('treasury.entryMemo') },
  { accessorKey: 'amount', header: t('treasury.amount') }
]

// GitHub #196: the one path that ever writes `entries.value`/`entriesError`.
// Clears stale data immediately (so a mismatched statement is never shown
// under the newly-selected account's name) and ignores an out-of-order
// response — one whose generation or target account no longer matches the
// latest request by the time it resolves.
async function loadEntries(accountId: string) {
  const requestId = ++entriesRequestId
  entries.value = []
  hasMoreEntries.value = false
  entriesError.value = null
  entriesLoading.value = true
  try {
    const result = await statement(accountId)
    if (requestId !== entriesRequestId || accountId !== selectedId.value) return
    entries.value = result.entries
    hasMoreEntries.value = result.hasMore
  } catch (e: unknown) {
    if (requestId !== entriesRequestId || accountId !== selectedId.value) return
    entriesError.value = errorDetail(e) ?? String(e)
  } finally {
    if (requestId === entriesRequestId) entriesLoading.value = false
  }
}

// GitHub #197: appends the next older page — guarded by the same
// generation id so a stale "load more" response (account switched
// mid-flight) never gets appended onto the wrong account's list.
async function loadMoreEntries() {
  if (!selectedId.value || !hasMoreEntries.value || isLoadingMoreEntries.value) return
  const accountId = selectedId.value
  const requestId = entriesRequestId
  const lastId = entries.value.at(-1)?.id
  if (!lastId) return
  isLoadingMoreEntries.value = true
  try {
    const result = await statement(accountId, lastId)
    if (requestId !== entriesRequestId || accountId !== selectedId.value) return
    entries.value = [...entries.value, ...result.entries]
    hasMoreEntries.value = result.hasMore
  } catch (e: unknown) {
    if (requestId !== entriesRequestId || accountId !== selectedId.value) return
    entriesError.value = errorDetail(e) ?? String(e)
  } finally {
    isLoadingMoreEntries.value = false
  }
}

function selectAccount(id: string) {
  if (id === selectedId.value) return
  selectedId.value = id
  void loadEntries(id)
}

async function refresh() {
  isLoading.value = true
  try {
    accounts.value = await listAccounts()
    if (!selectedId.value && accounts.value.length > 0) selectedId.value = accounts.value[0]!.id
    if (selectedId.value) await loadEntries(selectedId.value)
  } finally {
    isLoading.value = false
  }
}

async function loadSettlements() {
  settlementsLoading.value = true
  try {
    settlements.value = await listSettlements()
  } catch (e: unknown) {
    fail(e)
  } finally {
    settlementsLoading.value = false
  }
}

function onSettlementConfirmed() {
  void loadSettlements()
  void refresh()
}

function onSettlementReversed() {
  reversingSettlement.value = null
  void loadSettlements()
  void refresh()
}

async function create() {
  if (!newName.value.trim()) return
  try {
    const opening = newOpening.value.trim()
    await createAccount(newName.value.trim(), newKind.value, opening ? normAmount(opening) : undefined)
    newName.value = ''
    newOpening.value = ''
    showAccountModal.value = false
    await refresh()
  } catch (e: unknown) { fail(e) }
}

async function toggleActive() {
  if (!selected.value) return
  try {
    await updateAccount(selected.value.id, !selected.value.is_active)
    await refresh()
  } catch (e: unknown) { fail(e) }
}

async function setAsDefault(account: TreasuryAccount) {
  if (settingDefaultId.value) return
  settingDefaultId.value = account.id
  try {
    await setDefaultAccount(account.id)
    await refresh()
    toast.add({ title: t('treasury.setDefault'), description: t('treasury.setDefaultSuccess'), color: 'success' })
  } catch (e: unknown) {
    fail(e)
  } finally {
    settingDefaultId.value = null
  }
}

// GitHub #193: the write and the follow-up refresh() are deliberately
// in separate try/catch blocks — a refresh() failure must never be
// reported as if the transfer/correction itself failed; the money
// movement already succeeded by that point.
async function doTransfer() {
  if (!transferFrom.value || !transferTo.value || !transferAmount.value || isSubmittingTransfer.value) return
  if (transferIsCrossCurrency.value && !transferFxRate.value) return
  isSubmittingTransfer.value = true
  try {
    await transfer(
      transferFrom.value,
      transferTo.value,
      normAmount(transferAmount.value),
      transferMemo.value || undefined,
      transferIdempotencyKey.value,
      transferIsCrossCurrency.value ? normAmount(transferFxRate.value) : undefined
    )
  } catch (e: unknown) {
    isSubmittingTransfer.value = false
    fail(e)
    return
  }
  showTransferModal.value = false
  transferMemo.value = ''
  transferFxRate.value = ''
  isSubmittingTransfer.value = false
  try {
    await refresh()
  } catch {
    toast.add({ title: t('treasury.transfer'), description: t('treasury.refreshFailedAfterWrite'), color: 'warning' })
  }
}

async function doCorrect() {
  if (!selectedId.value || !correctAmount.value || !correctMemo.value.trim() || isSubmittingCorrect.value) return
  isSubmittingCorrect.value = true
  try {
    await correct(
      selectedId.value,
      normAmount(correctAmount.value),
      correctDirection.value,
      correctMemo.value.trim(),
      correctIdempotencyKey.value
    )
  } catch (e: unknown) {
    isSubmittingCorrect.value = false
    fail(e)
    return
  }
  showCorrectModal.value = false
  correctAmount.value = ''
  correctMemo.value = ''
  isSubmittingCorrect.value = false
  try {
    await refresh()
  } catch {
    toast.add({ title: t('treasury.correct'), description: t('treasury.refreshFailedAfterWrite'), color: 'warning' })
  }
}

function settlementStatusColor(status: Settlement['status']): 'success' | 'error' | 'warning' {
  if (status === 'confirmed') return 'success'
  if (status === 'reversed') return 'error'
  return 'warning'
}

onMounted(() => {
  void refresh()
  void loadSettlements()
})
</script>

<template>
  <div
    v-if="can(PERMISSIONS.treasury.read)"
    class="space-y-4 p-4"
  >
    <div class="flex items-center justify-between">
      <h1 class="text-h2">
        {{ t('treasury.title') }}
      </h1>
      <div
        v-if="canWrite"
        class="flex flex-wrap gap-2"
      >
        <UButton
          color="neutral"
          variant="outline"
          icon="i-lucide-plus"
          @click="showAccountModal = true"
        >
          {{ t('treasury.newAccount') }}
        </UButton>
        <UButton
          icon="i-lucide-arrow-left-right"
          :disabled="accounts.length < 2"
          @click="showTransferModal = true"
        >
          {{ t('treasury.transfer') }}
        </UButton>
        <UButton
          color="neutral"
          variant="outline"
          icon="i-lucide-pencil"
          :disabled="!selectedId"
          @click="showCorrectModal = true"
        >
          {{ t('treasury.correct') }}
        </UButton>
      </div>
    </div>

    <div class="grid gap-4 md:grid-cols-3">
      <UCard>
        <template #header>
          {{ t('treasury.accounts') }}
        </template>
        <!-- FIN-07 (GitHub #13, DF-12): these balances are opening
             balance + manual transfer/correction entries only —
             automatic posting from payments/expenses is a deliberate,
             not-yet-built scope boundary (see this module's own
             CLAUDE.md, "Later"). Staff must not read this as a
             complete cash position. -->
        <p class="mb-2 text-xs text-muted">
          {{ t('treasury.balanceScopeNote') }}
        </p>
        <USkeleton
          v-if="isLoading"
          class="h-24"
        />
        <p
          v-else-if="accounts.length === 0"
          class="text-sm text-muted"
        >
          {{ t('treasury.noAccounts') }}
        </p>
        <ul
          v-else
          class="space-y-1 text-sm"
        >
          <li
            v-for="account in accounts"
            :key="account.id"
          >
            <div
              class="w-full flex items-center justify-between gap-2 rounded px-2 py-1 hover:bg-surface"
              :class="{ 'bg-surface': account.id === selectedId }"
            >
              <button
                type="button"
                class="flex min-w-0 flex-1 items-center gap-1.5 text-start"
                @click="selectAccount(account.id)"
              >
                <span class="truncate">{{ account.name }}</span>
                <UBadge
                  v-if="account.is_default"
                  size="xs"
                  color="primary"
                  variant="subtle"
                >
                  {{ t('treasury.default') }}
                </UBadge>
                <span
                  v-else-if="account.currency"
                  class="shrink-0 text-xs text-muted"
                >{{ account.currency }}</span>
              </button>
              <UButton
                v-if="canWrite && account.currency && !account.is_default"
                size="xs"
                color="neutral"
                variant="ghost"
                :loading="settingDefaultId === account.id"
                :disabled="settingDefaultId !== null"
                @click="setAsDefault(account)"
              >
                {{ t('treasury.setDefault') }}
              </UButton>
              <span
                class="shrink-0 font-mono text-sm"
                :class="{ 'text-[var(--color-danger-text)]': Number(account.balance) < 0 }"
              >{{ formatMoney(account.balance) }}</span>
            </div>
          </li>
        </ul>
      </UCard>

      <UCard class="md:col-span-2">
        <template #header>
          <div class="flex items-center justify-between gap-2">
            <span>{{ selected ? selected.name : t('treasury.statement') }}</span>
            <div
              v-if="selected && canWrite"
              class="flex items-center gap-2"
            >
              <UBadge
                v-if="!selected.is_active"
                color="neutral"
              >
                {{ t('treasury.inactive') }}
              </UBadge>
              <UButton
                size="xs"
                color="neutral"
                variant="ghost"
                @click="toggleActive"
              >
                {{ t(selected.is_active ? 'treasury.deactivate' : 'treasury.activate') }}
              </UButton>
            </div>
          </div>
        </template>
        <USkeleton
          v-if="entriesLoading"
          class="h-24"
        />
        <p
          v-else-if="entriesError"
          class="text-sm text-[var(--color-danger-text)]"
        >
          {{ entriesError }}
        </p>
        <p
          v-else-if="entries.length === 0"
          class="text-sm text-muted"
        >
          {{ t('treasury.noEntries') }}
        </p>
        <UTable
          v-else
          :data="entries"
          :columns="entryColumns"
          :ui="{ root: 'focus:outline-none' }"
          tabindex="0"
        >
          <template #at-cell="{ row }">
            {{ formatDate(row.original.at) }}
          </template>
          <template #kind-cell="{ row }">
            {{ t(`treasury.kind.${row.original.kind}`) }}
          </template>
          <template #memo-cell="{ row }">
            <span class="truncate">{{ row.original.memo || '—' }}</span>
          </template>
          <template #amount-cell="{ row }">
            <span
              class="font-mono"
              :class="{ 'text-[var(--color-danger-text)]': isOut(row.original.kind) }"
            >{{ isOut(row.original.kind) ? '−' : '' }}{{ formatMoney(row.original.amount) }}</span>
          </template>
        </UTable>
        <div
          v-if="!entriesLoading && !entriesError && hasMoreEntries"
          class="flex justify-center pt-2"
        >
          <UButton
            variant="ghost"
            size="sm"
            :loading="isLoadingMoreEntries"
            :disabled="isLoadingMoreEntries"
            @click="loadMoreEntries"
          >
            {{ t('treasury.loadMoreEntries') }}
          </UButton>
        </div>
      </UCard>
    </div>

    <UCard>
      <template #header>
        <div class="flex items-center justify-between gap-2">
          <span>{{ t('treasury.settlements') }}</span>
          <UButton
            v-if="canConfirmSettlement"
            size="xs"
            icon="i-lucide-receipt-text"
            @click="showConfirmSettlementModal = true"
          >
            {{ t('treasury.confirmSettlement') }}
          </UButton>
        </div>
      </template>
      <USkeleton
        v-if="settlementsLoading"
        class="h-16"
      />
      <p
        v-else-if="settlements.length === 0"
        class="text-sm text-muted"
      >
        {{ t('treasury.noSettlements') }}
      </p>
      <ul
        v-else
        class="divide-y divide-default text-sm"
      >
        <li
          v-for="s in settlements"
          :key="s.id"
          class="flex items-center justify-between gap-2 py-2"
        >
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <span class="font-mono">{{ formatMoney(s.net_amount) }}</span>
              <UBadge
                size="xs"
                :color="settlementStatusColor(s.status)"
                variant="subtle"
              >
                {{ t(`treasury.settlementStatusValues.${s.status}`) }}
              </UBadge>
            </div>
            <div class="truncate text-xs text-muted">
              {{ formatDate(s.settled_at) }} · {{ t('treasury.feeAmount') }}: {{ formatMoney(s.fee_amount) }}
            </div>
          </div>
          <UButton
            v-if="canReverseSettlement && s.status !== 'reversed'"
            size="xs"
            color="error"
            variant="ghost"
            @click="reversingSettlement = s"
          >
            {{ t('treasury.reverse') }}
          </UButton>
        </li>
      </ul>
    </UCard>

    <ConfirmSettlementModal
      v-model:open="showConfirmSettlementModal"
      :accounts="accounts"
      @confirmed="onSettlementConfirmed"
    />
    <ReverseSettlementModal
      v-if="reversingSettlement"
      :open="!!reversingSettlement"
      :settlement="reversingSettlement"
      @update:open="(v: boolean) => { if (!v) reversingSettlement = null }"
      @reversed="onSettlementReversed"
    />

    <UModal
      v-model:open="showAccountModal"
      :title="t('treasury.newAccount')"
    >
      <template #body>
        <div class="space-y-3 p-4">
          <UFormField :label="t('treasury.accountName')">
            <UInput
              v-model="newName"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.accountKind')">
            <USelectMenu
              v-model="newKind"
              value-key="value"
              :items="[
                { label: t('treasury.kindCash'), value: 'cash' },
                { label: t('treasury.kindBank'), value: 'bank' }
              ]"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.openingBalance')">
            <UInput
              v-model="newOpening"
              inputmode="decimal"
              placeholder="0.00"
              class="w-full"
            >
              <template #leading>
                <span class="text-sm text-muted">{{ currencySymbol() }}</span>
              </template>
            </UInput>
          </UFormField>
        </div>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 p-2">
          <UButton
            color="neutral"
            variant="ghost"
            @click="showAccountModal = false"
          >
            {{ t('common.close') }}
          </UButton>
          <UButton @click="create">
            {{ t('treasury.create') }}
          </UButton>
        </div>
      </template>
    </UModal>

    <UModal
      v-model:open="showTransferModal"
      :title="t('treasury.transfer')"
    >
      <template #body>
        <div class="space-y-3 p-4">
          <UFormField :label="t('treasury.fromAccount')">
            <USelectMenu
              v-model="transferFrom"
              value-key="value"
              :placeholder="t('treasury.fromAccount')"
              :items="activeAccounts.map(a => ({ label: a.name, value: a.id }))"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.toAccount')">
            <USelectMenu
              v-model="transferTo"
              value-key="value"
              :placeholder="t('treasury.toAccount')"
              :items="activeAccounts.map(a => ({ label: a.name, value: a.id }))"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.amount')">
            <UInput
              v-model="transferAmount"
              inputmode="decimal"
              class="w-full"
            >
              <template #leading>
                <span class="text-sm text-muted">{{ currencySymbol() }}</span>
              </template>
            </UInput>
          </UFormField>
          <UFormField
            v-if="transferIsCrossCurrency"
            :label="t('treasury.exchangeRate')"
            :hint="t('treasury.exchangeRateHint')"
          >
            <UInput
              v-model="transferFxRate"
              inputmode="decimal"
              :placeholder="`1 ${transferFromAccount?.currency} = ? ${transferToAccount?.currency}`"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.memo')">
            <UInput
              v-model="transferMemo"
              class="w-full"
            />
          </UFormField>
        </div>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 p-2">
          <UButton
            color="neutral"
            variant="ghost"
            @click="showTransferModal = false"
          >
            {{ t('common.close') }}
          </UButton>
          <UButton
            :disabled="isSubmittingTransfer || (transferIsCrossCurrency && !transferFxRate)"
            :loading="isSubmittingTransfer"
            @click="doTransfer"
          >
            {{ t('treasury.transfer') }}
          </UButton>
        </div>
      </template>
    </UModal>

    <UModal
      v-model:open="showCorrectModal"
      :title="t('treasury.correct')"
    >
      <template #body>
        <div class="space-y-3 p-4">
          <UFormField :label="t('treasury.correctionDirection')">
            <USelectMenu
              v-model="correctDirection"
              value-key="value"
              :items="[
                { label: t('treasury.kind.correction_in'), value: 'in' },
                { label: t('treasury.kind.correction_out'), value: 'out' }
              ]"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('treasury.amount')">
            <UInput
              v-model="correctAmount"
              inputmode="decimal"
              class="w-full"
            >
              <template #leading>
                <span class="text-sm text-muted">{{ currencySymbol() }}</span>
              </template>
            </UInput>
          </UFormField>
          <UFormField :label="t('treasury.correctMemo')">
            <UInput
              v-model="correctMemo"
              class="w-full"
            />
          </UFormField>
        </div>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 p-2">
          <UButton
            color="neutral"
            variant="ghost"
            @click="showCorrectModal = false"
          >
            {{ t('common.close') }}
          </UButton>
          <UButton
            :disabled="!correctMemo.trim() || isSubmittingCorrect"
            :loading="isSubmittingCorrect"
            @click="doCorrect"
          >
            {{ t('treasury.correct') }}
          </UButton>
        </div>
      </template>
    </UModal>
  </div>
</template>
