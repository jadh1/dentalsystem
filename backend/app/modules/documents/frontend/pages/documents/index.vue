<template>
  <div class="space-y-6">
    <!-- Header -->
    <div class="flex items-center justify-between">
      <div>
        <h1 class="text-2xl font-bold">
          {{ t('documents.title') }}
        </h1>
        <p class="text-sm text-muted-foreground">
          {{ t('documents.subtitle') }}
        </p>
      </div>
      <UButton
        v-if="can(PERMISSIONS.generatedDocuments.write)"
        icon="i-lucide-plus"
        @click="openCreateModal"
      >
        {{ t('documents.newDocument') }}
      </UButton>
    </div>

    <!-- Filters -->
    <div class="flex items-center gap-4">
      <USelect
        v-model="filterType"
        :items="documentTypeOptions"
        :placeholder="t('documents.filterType')"
        :aria-label="t('documents.filterType')"
        class="w-48"
      />
      <USelect
        v-model="filterStatus"
        :items="statusOptions"
        :placeholder="t('documents.filterStatus')"
        :aria-label="t('documents.filterStatus')"
        class="w-40"
      />
    </div>

    <!-- Document list -->
    <div
      v-if="loading"
      class="space-y-4"
    >
      <USkeleton
        v-for="i in 5"
        :key="i"
        class="h-16 w-full"
      />
    </div>

    <div
      v-else-if="documents.length === 0"
      class="text-center py-12"
    >
      <p class="text-muted-foreground">
        {{ t('documents.empty') }}
      </p>
    </div>

    <UTable
      v-else
      :data="documents"
      :columns="columns"
    >
      <template #title-cell="{ row }">
        <div class="flex items-center gap-3">
          <UIcon
            :name="getDocTypeIcon(row.original.document_type)"
            class="h-5 w-5 text-muted-foreground shrink-0"
          />
          <span class="font-medium">{{ row.original.title }}</span>
        </div>
      </template>
      <template #document_type-cell="{ row }">
        {{ getDocTypeLabel(row.original.document_type) }}
      </template>
      <template #created_at-cell="{ row }">
        <span class="tnum">{{ formatDate(row.original.created_at) }}</span>
      </template>
      <template #status-cell="{ row }">
        <UBadge
          :color="getStatusColor(row.original.status)"
          variant="soft"
        >
          {{ getStatusLabel(row.original.status) }}
        </UBadge>
      </template>
      <template #actions-cell="{ row }">
        <div
          v-if="can(PERMISSIONS.generatedDocuments.write)"
          class="flex items-center gap-1"
        >
          <UButton
            v-if="row.original.status === 'draft'"
            variant="ghost"
            size="sm"
            icon="i-lucide-pencil"
            :aria-label="t('common.edit')"
            @click="openEditModal(row.original)"
          />
          <UButton
            v-if="row.original.status === 'draft'"
            variant="ghost"
            size="sm"
            icon="i-lucide-file-down"
            :aria-label="t('documents.generate')"
            @click="generateDocument(row.original)"
          />
          <UButton
            v-if="row.original.status === 'generated'"
            variant="ghost"
            size="sm"
            icon="i-lucide-download"
            :aria-label="t('documents.download')"
            @click="downloadDocument(row.original)"
          />
          <UButton
            variant="ghost"
            size="sm"
            icon="i-lucide-archive"
            :aria-label="t('documents.archive')"
            @click="archiveDocument(row.original)"
          />
        </div>
      </template>
    </UTable>

    <!-- Pagination -->
    <div
      v-if="totalPages > 1"
      class="flex justify-center"
    >
      <UPagination
        v-model:page="currentPage"
        :items-per-page="pageSize"
        :total="total"
      />
    </div>

    <!-- Create/Edit Modal -->
    <DocumentCreateModal
      v-model:open="showCreateModal"
      :document="editingDocument"
      @created="onDocumentCreated"
      @updated="onDocumentUpdated"
    />
  </div>
</template>

<script setup lang="ts">
import { PERMISSIONS } from '~~/app/config/permissions'
import { errorMessage } from '~~/app/utils/error'
import { parseDateOnly } from '~~/app/utils/wallClock'

const { t, locale } = useI18n()
const { formatDate: formatOrgDate } = useOrgDateTime()
const { can } = usePermissions()
const toast = useToast()
const { listDocuments, deleteDocument, generateDocument: generateDocumentRequest, downloadDocument: downloadDocumentRequest } = useManagedDocuments()

// State
const documents = ref<ManagedDocument[]>([])
const loading = ref(true)
const filterType = ref<GeneratedDocumentType | 'all'>('all')
const filterStatus = ref<'draft' | 'generated' | 'archived' | 'all'>('all')
const currentPage = ref(1)
const pageSize = 20
const total = ref(0)
const showCreateModal = ref(false)
const editingDocument = ref<ManagedDocument | null>(null)

const totalPages = computed(() => Math.ceil(total.value / pageSize))

// Options — the SelectItems use an explicit ``all`` sentinel (never the
// empty string) so a "reset" selection is a distinct, well-defined value
// that is simply dropped from the API query.
const documentTypeOptions = computed(() => [
  { label: t('documents.types.all'), value: 'all' },
  { label: t('documents.types.prescription'), value: 'prescription' },
  { label: t('documents.types.medical_certificate'), value: 'medical_certificate' },
  { label: t('documents.types.referral'), value: 'referral' },
  { label: t('documents.types.radiology_request'), value: 'radiology_request' }
])

const columns = computed(() => [
  { accessorKey: 'title', header: t('documents.titleLabel') },
  { accessorKey: 'document_type', header: t('documents.type') },
  { accessorKey: 'created_at', header: t('documents.createdAt') },
  { accessorKey: 'status', header: t('documents.statusLabel') },
  { accessorKey: 'actions', header: '' }
])

const statusOptions = computed(() => [
  { label: t('documents.status.all'), value: 'all' },
  { label: t('documents.status.draft'), value: 'draft' },
  { label: t('documents.status.generated'), value: 'generated' },
  { label: t('documents.status.archived'), value: 'archived' }
])

// Methods
async function fetchDocuments() {
  loading.value = true
  try {
    const response = await listDocuments({
      page: currentPage.value,
      page_size: pageSize,
      document_type: filterType.value === 'all' ? undefined : filterType.value,
      status: filterStatus.value === 'all' ? undefined : filterStatus.value
    })
    documents.value = response.data
    total.value = response.total
  } finally {
    loading.value = false
  }
}

function getDocTypeIcon(type: string) {
  const icons: Record<string, string> = {
    prescription: 'i-lucide-pill',
    medical_certificate: 'i-lucide-clipboard-check',
    referral: 'i-lucide-send',
    radiology_request: 'i-lucide-scan'
  }
  return icons[type] || 'i-lucide-file'
}

function getDocTypeLabel(type: string) {
  return t(`documents.types.${type}`)
}

function getStatusColor(status: string): 'neutral' | 'success' | 'warning' {
  const colors: Record<string, 'neutral' | 'success' | 'warning'> = {
    draft: 'neutral',
    generated: 'success',
    archived: 'warning'
  }
  return colors[status] || 'neutral'
}

function getStatusLabel(status: string) {
  return t(`documents.status.${status}`)
}

function formatDate(date: string) {
  return formatOrgDate(parseDateOnly(date))
}

function openCreateModal() {
  editingDocument.value = null
  showCreateModal.value = true
}

function openEditModal(doc: ManagedDocument) {
  editingDocument.value = doc
  showCreateModal.value = true
}

async function generateDocument(doc: ManagedDocument) {
  try {
    await generateDocumentRequest(doc.id, locale.value)
    toast.add({ title: t('documents.messages.generated'), color: 'success' })
    await fetchDocuments()
  } catch (error: unknown) {
    toast.add({ title: errorMessage(error, t('common.error')), color: 'error' })
  }
}

async function downloadDocument(doc: ManagedDocument) {
  try {
    await downloadDocumentRequest(doc.id)
    toast.add({ title: t('documents.messages.downloaded'), color: 'success' })
  } catch (error: unknown) {
    toast.add({ title: errorMessage(error, t('documents.messages.downloadFailed')), color: 'error' })
  }
}

async function archiveDocument(doc: ManagedDocument) {
  try {
    await deleteDocument(doc.id)
    toast.add({ title: t('documents.messages.archived'), color: 'success' })
    await fetchDocuments()
  } catch (error: unknown) {
    toast.add({ title: errorMessage(error, t('common.error')), color: 'error' })
  }
}

function onDocumentCreated() {
  showCreateModal.value = false
  fetchDocuments()
}

function onDocumentUpdated() {
  showCreateModal.value = false
  editingDocument.value = null
  fetchDocuments()
}

// Watchers
watch([filterType, filterStatus, currentPage], () => {
  fetchDocuments()
})

// Initial load
onMounted(() => {
  fetchDocuments()
})
</script>
