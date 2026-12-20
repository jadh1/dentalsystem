<script setup lang="ts">
import { PERMISSIONS } from '~~/app/config/permissions'
import { checkPhoneValid, type PhoneInputHandle } from '~~/app/utils/phoneInputGate'
import { useContacts, type Contact, type ContactType } from '../../composables/useContacts'

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { can } = usePermissions()
const contactsApi = useContacts()
const toast = useToast()
const phoneRef = useTemplateRef<PhoneInputHandle>('phoneRef')

if (!can(PERMISSIONS.contacts.read)) {
  await navigateTo('/')
}

const canWrite = computed(() => can(PERMISSIONS.contacts.write))

const TYPES: ContactType[] = ['lab', 'supplier', 'delegate', 'other']
const ALL_TYPES = 'all' as const
const typeOptions = computed(() => [
  { value: ALL_TYPES, label: t('contacts.allTypes') },
  ...TYPES.map(ty => ({ value: ty, label: t(`contacts.types.${ty}`) }))
])
const formTypeOptions = computed(() =>
  TYPES.map(ty => ({ value: ty, label: t(`contacts.types.${ty}`) }))
)

const items = ref<Contact[]>([])
const total = ref(0)
const loading = ref(false)
const filterType = ref<ContactType | typeof ALL_TYPES>(ALL_TYPES)
const search = ref('')
const page = ref(1)
const PAGE_SIZE = 20
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

async function load() {
  loading.value = true
  try {
    const res = await contactsApi.list({
      contact_type: filterType.value === ALL_TYPES ? undefined : filterType.value,
      search: search.value,
      page: page.value,
      page_size: PAGE_SIZE
    })
    items.value = res.data
    total.value = res.total
    // A filter change can drop us past the last page.
    if (page.value > totalPages.value) {
      page.value = totalPages.value
      await load()
    }
  } finally {
    loading.value = false
  }
}

function onPage(p: number) {
  page.value = p
  load()
}

onMounted(load)
watch([filterType, search], () => {
  page.value = 1
  load()
})

// --- Add/edit contact modal ---
const showModal = ref(false)
const saving = ref(false)
const editingId = ref<string | null>(null)
const form = ref({
  name: '',
  contact_type: 'lab' as ContactType,
  phone: '',
  email: '',
  address: '',
  notes: ''
})

function openCreate() {
  editingId.value = null
  form.value = { name: '', contact_type: 'lab', phone: '', email: '', address: '', notes: '' }
  showModal.value = true
}

function openEdit(contact: Contact) {
  editingId.value = contact.id
  form.value = {
    name: contact.name,
    contact_type: contact.contact_type,
    phone: contact.phone ?? '',
    email: contact.email ?? '',
    address: contact.address ?? '',
    notes: contact.notes ?? ''
  }
  showModal.value = true
}

async function submit() {
  if (!checkPhoneValid(phoneRef.value)) {
    toast.add({ title: t('validation.phone'), color: 'error' })
    return
  }
  saving.value = true
  try {
    const payload = {
      name: form.value.name,
      contact_type: form.value.contact_type,
      phone: form.value.phone || null,
      email: form.value.email || null,
      address: form.value.address || null,
      notes: form.value.notes || null
    }

    if (editingId.value) {
      await contactsApi.update(editingId.value, payload)
    } else {
      await contactsApi.create(payload)
    }

    showModal.value = false
    await load()
  } finally {
    saving.value = false
  }
}

// --- Delete confirmation ---
const showDeleteConfirm = ref(false)
const contactToDelete = ref<Contact | null>(null)
const deleting = ref(false)

function confirmDelete(contact: Contact) {
  contactToDelete.value = contact
  showDeleteConfirm.value = true
}

async function handleDelete() {
  if (!contactToDelete.value) return
  deleting.value = true
  try {
    await contactsApi.remove(contactToDelete.value.id)
    showDeleteConfirm.value = false
    contactToDelete.value = null
    await load()
  } finally {
    deleting.value = false
  }
}

// Type/phone/email/notes hide on narrow screens so name and actions stay
// reachable without horizontal scrolling (mobile-first, same pattern as
// the inventory table).
const columns = [
  { accessorKey: 'name', header: t('contacts.name') },
  {
    accessorKey: 'contact_type', header: t('contacts.type'),
    meta: { class: { th: 'hidden sm:table-cell', td: 'hidden sm:table-cell' } }
  },
  {
    accessorKey: 'phone', header: t('contacts.phone'),
    meta: { class: { th: 'hidden md:table-cell', td: 'hidden md:table-cell' } }
  },
  {
    accessorKey: 'email', header: t('contacts.email'),
    meta: { class: { th: 'hidden lg:table-cell', td: 'hidden lg:table-cell' } }
  },
  {
    accessorKey: 'notes', header: t('contacts.notes'),
    meta: { class: { th: 'hidden lg:table-cell', td: 'hidden lg:table-cell' } }
  },
  { accessorKey: 'actions', header: '' }
]
</script>

<template>
  <div class="p-4 space-y-4">
    <div class="flex items-center justify-between">
      <h1 class="text-h2 text-default">
        {{ t('contacts.title') }}
      </h1>
      <UButton
        v-if="canWrite"
        icon="i-lucide-plus"
        @click="openCreate"
      >
        {{ t('contacts.add') }}
      </UButton>
    </div>

    <div class="flex flex-wrap gap-2">
      <UInput
        v-model="search"
        icon="i-lucide-search"
        :placeholder="t('contacts.search')"
        class="max-w-xs"
      />
      <USelect
        v-model="filterType"
        :items="typeOptions"
        :placeholder="t('contacts.filterByType')"
        :aria-label="t('contacts.filterByType')"
        class="max-w-xs"
      />
    </div>

    <UTable
      :data="items"
      :columns="columns"
      :loading="loading"
    >
      <template #contact_type-cell="{ row }">
        {{ t(`contacts.types.${row.original.contact_type}`) }}
      </template>
      <template #notes-cell="{ row }">
        <span
          v-if="row.original.notes"
          class="text-caption text-subtle line-clamp-1"
          :title="row.original.notes"
        >
          {{ row.original.notes }}
        </span>
      </template>
      <template #actions-cell="{ row }">
        <div
          v-if="canWrite"
          class="flex gap-1"
        >
          <UButton
            icon="i-lucide-pencil"
            :aria-label="t('common.edit')"
            variant="ghost"
            size="xs"
            @click="openEdit(row.original)"
          />
          <UButton
            icon="i-lucide-trash-2"
            :aria-label="t('common.delete')"
            variant="ghost"
            color="error"
            size="xs"
            @click="confirmDelete(row.original)"
          />
        </div>
      </template>
    </UTable>

    <PaginationBar
      :page="page"
      :total-pages="totalPages"
      :total="total"
      :page-size="PAGE_SIZE"
      @update:page="onPage"
    />

    <UModal
      v-model:open="showModal"
      :title="editingId ? t('contacts.edit') : t('contacts.add')"
    >
      <template #content>
        <div class="p-4 space-y-4">
          <h2 class="text-h3 text-default">
            {{ editingId ? t('contacts.edit') : t('contacts.add') }}
          </h2>
          <UFormField :label="t('contacts.name')">
            <UInput
              v-model="form.name"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('contacts.type')">
            <USelect
              v-model="form.contact_type"
              :items="formTypeOptions"
              class="w-full"
            />
          </UFormField>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <UFormField :label="t('contacts.phone')">
              <PhoneInput
                ref="phoneRef"
                v-model="form.phone"
              />
            </UFormField>
            <UFormField :label="t('contacts.email')">
              <UInput
                v-model="form.email"
                type="email"
                class="w-full"
              />
            </UFormField>
          </div>
          <UFormField :label="t('contacts.address')">
            <UInput
              v-model="form.address"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('contacts.notes')">
            <UTextarea
              v-model="form.notes"
              class="w-full"
            />
          </UFormField>

          <div class="flex justify-end gap-2">
            <UButton
              variant="ghost"
              @click="showModal = false"
            >
              {{ t('actions.cancel') }}
            </UButton>
            <UButton
              :loading="saving"
              :disabled="!form.name.trim()"
              @click="submit"
            >
              {{ t('actions.save') }}
            </UButton>
          </div>
        </div>
      </template>
    </UModal>

    <UModal
      v-model:open="showDeleteConfirm"
      :title="t('contacts.delete')"
      :description="t('contacts.deleteConfirm', { name: contactToDelete?.name ?? '' })"
    >
      <template #content>
        <div class="p-4 space-y-4">
          <h2 class="text-h3 text-default">
            {{ t('contacts.delete') }}
          </h2>
          <p class="text-caption text-subtle">
            {{ t('contacts.deleteConfirm', { name: contactToDelete?.name ?? '' }) }}
          </p>
          <div class="flex justify-end gap-2">
            <UButton
              variant="ghost"
              @click="showDeleteConfirm = false"
            >
              {{ t('actions.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="deleting"
              @click="handleDelete"
            >
              {{ t('common.delete') }}
            </UButton>
          </div>
        </div>
      </template>
    </UModal>
  </div>
</template>
