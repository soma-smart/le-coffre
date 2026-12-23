<script setup lang="ts">
import { ref, toRef, watch, onMounted, computed } from 'vue'
import { useToast } from 'primevue/usetoast'
import { useI18n } from 'vue-i18n'
import { storeToRefs } from 'pinia'
import { type Password } from '@/domain/password/Password'
import { PasswordDomainError } from '@/domain/password/errors'
import PasswordGenerator from '@/components/passwords/PasswordGenerator.vue'
import { useContainer } from '@/plugins/container'
import { useModelFromEntity } from '@/composables/useModelFromEntity'
import { useGroupsStore } from '@/stores/groups'
import { usePasswordsStore } from '@/stores/passwords'
import { isSafeHttpUrl, normalizeExternalHttpUrl } from '@/utils/safeUrl'
import { countLines } from '@/utils/secretFile'

const visible = defineModel<boolean>('visible', { required: true })

const props = defineProps<{
  editPassword?: Password | null
  defaultGroupId?: string | null
}>()

const emit = defineEmits<{
  (e: 'created'): void
  (e: 'updated'): void
}>()

const toast = useToast()
const { t } = useI18n()
const groupsStore = useGroupsStore()
const { groupsForPasswordCreation } = storeToRefs(groupsStore)
const passwordsStore = usePasswordsStore()
const { passwords } = storeToRefs(passwordsStore)

// Resolve use cases at setup time — inject() has no active instance
// inside async event handlers after an await.
const { passwords: passwordUseCases, oneTimeLinks } = useContainer()

// Form sync: every field except `password` is mirrored from `editPassword`
// when it's provided; `password` always starts blank (we never prefill the
// secret for security reasons).
const {
  form,
  isEditing,
  reset: resetForm,
} = useModelFromEntity({
  entity: toRef(props, 'editPassword'),
  initial: () => ({ name: '', password: '', login: '', url: '', folder: '' }),
  fromEntity: (p) => ({
    name: p.name,
    password: '',
    login: p.login || '',
    url: p.url || '',
    folder: p.folder || '',
  }),
})
const isEditMode = isEditing
const folderSuggestions = ref<string[]>([])
const selectedGroupId = ref<string>('')
const loading = ref(false)
const passwordFieldFocused = ref(false)
// A single-line input drops line breaks, which ruins a key, a certificate or a
// VPN profile. The editor can ask for a textarea, and gets one anyway as soon
// as the value holds a line break, so it can never be shown on one line.
const multilineRequested = ref(false)
const valueHasLineBreak = computed(() => /[\r\n]/.test(form.password))
const isMultilineValue = computed(() => multilineRequested.value || valueHasLineBreak.value)
const passwordLineCount = computed(() => countLines(form.password))
// Live one-time links of the password being edited: a new secret revokes them
// unless the editor chooses to keep them.
const activeLinkCount = ref(0)
const keepOneTimeLinks = ref(false)
const warnAboutActiveLinks = computed(
  () => isEditMode.value && !!form.password && activeLinkCount.value > 0,
)

// Reset and loaded on open, never on later refreshes: a reload after the
// editor ticked the box would silently untick it.
let linkCountRequest = 0
watch(
  [visible, () => props.editPassword?.id],
  async ([isVisible, passwordId]) => {
    const request = ++linkCountRequest
    activeLinkCount.value = 0
    keepOneTimeLinks.value = false
    if (!isVisible || !passwordId) return
    try {
      const page = await oneTimeLinks.list.execute(passwordId, false)
      // Dropped once the modal closed or reopened meanwhile, even on the same password.
      if (request === linkCountRequest) activeLinkCount.value = page.active
    } catch {
      // Only owners may list links, and only owners may save: nothing to warn about.
    }
  },
  { immediate: true },
)

const selectedGroup = computed(() =>
  groupsForPasswordCreation.value.find((g) => g.id === selectedGroupId.value),
)
const selectedGroupLabel = computed(() => selectedGroup.value?.name ?? '')

const resolveDefaultGroupId = (): string => {
  const preferredGroupId = props.defaultGroupId
  if (preferredGroupId && groupsForPasswordCreation.value.some((g) => g.id === preferredGroupId)) {
    return preferredGroupId
  }

  if (groupsStore.currentUserPersonalGroupId) {
    return groupsStore.currentUserPersonalGroupId
  }

  if (groupsForPasswordCreation.value.length > 0) {
    return groupsForPasswordCreation.value[0].id
  }

  return ''
}

// Unique, sorted folder names already used in the relevant group
const foldersForGroup = computed(() => {
  const groupId = isEditMode.value ? props.editPassword?.groupId : selectedGroupId.value
  if (!groupId) return []
  const folderSet = new Set<string>()
  passwords.value.forEach((p) => {
    if (p.groupId === groupId && p.folder) {
      folderSet.add(p.folder)
    }
  })
  return Array.from(folderSet).sort()
})

const searchFolders = (event: { query: string }) => {
  const query = event.query.trim().toLowerCase()
  const existing = foldersForGroup.value
  if (!query) {
    folderSuggestions.value = existing
  } else {
    folderSuggestions.value = existing.filter((f) => f.toLowerCase().includes(query))
  }
}

const urlError = computed(() =>
  !form.url || isSafeHttpUrl(form.url) ? '' : t('components.createPasswordModal.urlInvalid'),
)

// Display bullets when password field is not focused
const displayedPassword = computed(() => {
  if (passwordFieldFocused.value) {
    return form.password
  }
  return form.password ? '•'.repeat(form.password.length) : ''
})

// Same masking for the textarea, keeping the line breaks so the shape of the
// value (and that nothing was flattened) stays visible while it is hidden.
const displayedMultilinePassword = computed(() =>
  passwordFieldFocused.value ? form.password : form.password.replace(/[^\r\n]/g, '•'),
)

// Initialize groups on mount
onMounted(async () => {
  await groupsStore.fetchAllGroups()
  selectedGroupId.value = resolveDefaultGroupId()
})

// Refresh groups when modal becomes visible
watch(visible, async (isVisible) => {
  if (isVisible) {
    // Force refresh groups to get latest data
    await groupsStore.fetchAllGroups(true)

    if (!isEditMode.value) {
      selectedGroupId.value = resolveDefaultGroupId()
    } else if (!selectedGroupId.value) {
      selectedGroupId.value = resolveDefaultGroupId()
    }
  }
})

// When the entity is cleared (back to "create" mode), the form composable
// already wipes the fields; we just need to re-pick the default group.
watch(
  () => props.editPassword,
  (newValue) => {
    if (!newValue) {
      selectedGroupId.value = resolveDefaultGroupId()
    }
  },
)

watch(
  () => props.defaultGroupId,
  () => {
    if (visible.value && !isEditMode.value) {
      selectedGroupId.value = resolveDefaultGroupId()
    }
  },
)

const handleSubmit = async () => {
  if (!form.name) {
    toast.add({
      severity: 'error',
      summary: t('common.validationError'),
      detail: t('components.createPasswordModal.nameRequired'),
      life: 5000,
    })
    return
  }

  if (urlError.value) {
    toast.add({
      severity: 'error',
      summary: t('common.validationError'),
      detail: urlError.value,
      life: 5000,
    })
    return
  }

  if (!isEditMode.value && !form.password) {
    toast.add({
      severity: 'error',
      summary: t('common.validationError'),
      detail: t('components.createPasswordModal.passwordRequired'),
      life: 5000,
    })
    return
  }

  if (!isEditMode.value && !selectedGroupId.value) {
    toast.add({
      severity: 'error',
      summary: t('common.validationError'),
      detail: t('components.createPasswordModal.groupRequired'),
      life: 5000,
    })
    return
  }

  try {
    loading.value = true
    const normalizedUrl = normalizeExternalHttpUrl(form.url)

    if (isEditMode.value && props.editPassword) {
      await passwordUseCases.update.execute({
        id: props.editPassword.id,
        name: form.name,
        password: form.password || null,
        folder: form.folder,
        login: form.login || null,
        url: normalizedUrl,
        keepOneTimeLinks: warnAboutActiveLinks.value && keepOneTimeLinks.value,
      })

      toast.add({
        severity: 'success',
        summary: t('common.success'),
        detail: t('components.createPasswordModal.updatedDetail'),
        life: 5000,
      })

      visible.value = false
      emit('updated')
    } else {
      await passwordUseCases.create.execute({
        name: form.name,
        password: form.password,
        login: form.login || null,
        url: normalizedUrl,
        folder: form.folder,
        groupId: selectedGroupId.value!,
      })

      toast.add({
        severity: 'success',
        summary: t('common.success'),
        detail: t('components.createPasswordModal.createdDetail'),
        life: 5000,
      })

      visible.value = false
      emit('created')
    }

    resetForm()
    multilineRequested.value = false
    selectedGroupId.value = resolveDefaultGroupId()
  } catch (err: unknown) {
    const fallback = isEditMode.value
      ? t('components.createPasswordModal.updateFailedFallback')
      : t('components.createPasswordModal.createFailedFallback')
    // PasswordDomainError/Error messages come from the backend or an unknown
    // failure — not ours to translate. Only our own fallback text is.
    const errorMessage =
      err instanceof PasswordDomainError
        ? err.message
        : err instanceof Error && err.message
          ? err.message
          : fallback
    toast.add({
      severity: 'error',
      summary: t('common.error'),
      detail: errorMessage,
      life: 5000,
    })
    console.error(fallback, err)
  } finally {
    loading.value = false
  }
}

const handleCancel = () => {
  resetForm()
  multilineRequested.value = false
  selectedGroupId.value = resolveDefaultGroupId()
  visible.value = false
}

const handleGenerate = (generatedPassword: string) => {
  form.password = generatedPassword
}

const handlePasswordInput = (event: Event) => {
  const target = event.target as HTMLInputElement
  const cursorPosition = target.selectionStart || 0
  const inputValue = target.value

  if (inputValue.includes('•')) {
    form.password = inputValue.replace(/•/g, '')
  } else {
    form.password = inputValue
  }

  setTimeout(() => {
    target.setSelectionRange(cursorPosition, cursorPosition)
  }, 0)
}

const handleMultilinePasswordInput = (event: Event) => {
  form.password = (event.target as HTMLTextAreaElement).value
}

// A final line break alone is the usual leftover of copying a password from a
// terminal: that one keeps being dropped, as the single-line input always did.
const spansSeveralLines = (text: string) => /[\r\n]/.test(text.replace(/[\r\n]+$/, ''))

// The browser strips line breaks from text pasted into a single-line input,
// silently. A multi-line paste is taken as it is instead — which switches the
// field to the textarea.
const handlePasswordPaste = (event: ClipboardEvent) => {
  const text = event.clipboardData?.getData('text') ?? ''
  if (!spansSeveralLines(text)) return
  event.preventDefault()
  const target = event.target as HTMLInputElement
  const start = target.selectionStart ?? form.password.length
  const end = target.selectionEnd ?? start
  form.password = form.password.slice(0, start) + text + form.password.slice(end)
}

// A textarea rewrites every line ending to LF as text goes through it. Pasting
// into an empty one is how a whole file gets stored, so that case keeps the
// clipboard text untouched; later edits fall back to the browser's behaviour.
const handleMultilinePasswordPaste = (event: ClipboardEvent) => {
  if (form.password) return
  const text = event.clipboardData?.getData('text') ?? ''
  if (!text) return
  event.preventDefault()
  form.password = text
}

const handlePasswordFocus = () => {
  passwordFieldFocused.value = true
}

const handlePasswordBlur = () => {
  passwordFieldFocused.value = false
}
</script>

<template>
  <Dialog
    v-model:visible="visible"
    modal
    :header="
      isEditMode
        ? t('components.createPasswordModal.editTitle')
        : t('components.createPasswordModal.createTitle')
    "
    :style="{ width: '32rem' }"
  >
    <div class="flex flex-col gap-4" @keydown.enter.prevent="!loading && handleSubmit()">
      <div class="flex flex-col gap-2">
        <label for="password-name" class="font-semibold">{{
          t('components.createPasswordModal.nameLabel')
        }}</label>
        <InputText
          id="password-name"
          v-model="form.name"
          :placeholder="t('components.createPasswordModal.namePlaceholder')"
          :disabled="loading"
          autofocus
        />
      </div>

      <!-- Group Selection (only for create mode) -->
      <div v-if="!isEditMode" class="flex flex-col gap-2">
        <label for="password-group" class="font-semibold">{{
          t('components.createPasswordModal.ownerLabel')
        }}</label>
        <Select
          id="password-group"
          v-model="selectedGroupId"
          :options="groupsForPasswordCreation"
          optionLabel="name"
          optionValue="id"
          :placeholder="t('components.createPasswordModal.ownerPlaceholder')"
          :disabled="loading"
          class="w-full"
        >
          <template #option="slotProps">
            <div class="flex items-center gap-2">
              <i
                :class="slotProps.option.isPersonal ? 'pi pi-user' : 'pi pi-users'"
                class="text-sm"
              ></i>
              <span>{{ slotProps.option.name }}</span>
              <span v-if="slotProps.option.isPersonal" class="text-xs text-muted-color">
                {{ t('components.createPasswordModal.personalSuffix') }}
              </span>
            </div>
          </template>
          <template #value="slotProps">
            <div v-if="slotProps.value" class="flex items-center gap-2">
              <i
                :class="selectedGroup?.isPersonal ? 'pi pi-user' : 'pi pi-users'"
                class="text-sm"
              ></i>
              <span>{{ selectedGroupLabel }}</span>
              <span v-if="selectedGroup?.isPersonal" class="text-xs text-muted-color">
                {{ t('components.createPasswordModal.personalSuffix') }}
              </span>
            </div>
            <span v-else>{{ slotProps.placeholder }}</span>
          </template>
        </Select>
        <small class="text-muted-color">
          {{ t('components.createPasswordModal.ownerHelp') }}
        </small>
      </div>

      <div class="flex flex-col gap-2">
        <label for="password-value" class="font-semibold"
          >{{ t('components.createPasswordModal.passwordLabel')
          }}{{
            isEditMode ? t('components.createPasswordModal.passwordLabelEditSuffix') : ''
          }}</label
        >
        <!-- Enter adds a line here instead of submitting the form. -->
        <Textarea
          v-if="isMultilineValue"
          id="password-value"
          :value="displayedMultilinePassword"
          @input="handleMultilinePasswordInput"
          @paste="handleMultilinePasswordPaste"
          @focus="handlePasswordFocus"
          @blur="handlePasswordBlur"
          @keydown.enter.stop
          rows="6"
          wrap="off"
          :placeholder="t('components.createPasswordModal.passwordPlaceholderMultiline')"
          :disabled="loading"
          autocomplete="off"
          autocorrect="off"
          autocapitalize="off"
          spellcheck="false"
          name="stored-password-value"
          data-protonpass-ignore="true"
          data-1p-ignore="true"
          data-lpignore="true"
          class="font-mono text-xs"
          fluid
        />
        <InputText
          v-else
          id="password-value"
          :value="displayedPassword"
          @input="handlePasswordInput"
          @paste="handlePasswordPaste"
          @focus="handlePasswordFocus"
          @blur="handlePasswordBlur"
          type="text"
          :placeholder="
            isEditMode
              ? t('components.createPasswordModal.passwordPlaceholderEdit')
              : t('components.createPasswordModal.passwordPlaceholderCreate')
          "
          :disabled="loading"
          autocomplete="off"
          autocorrect="off"
          autocapitalize="off"
          spellcheck="false"
          name="stored-password-value"
          data-protonpass-ignore="true"
          data-1p-ignore="true"
          data-lpignore="true"
          class="font-mono"
          fluid
        />
        <div class="flex items-center gap-2">
          <Checkbox
            :modelValue="isMultilineValue"
            @update:modelValue="multilineRequested = $event"
            inputId="password-multiline"
            binary
            :disabled="loading || valueHasLineBreak"
          />
          <label for="password-multiline" class="text-sm">{{
            t('components.createPasswordModal.multilineToggle')
          }}</label>
        </div>
        <small v-if="valueHasLineBreak" class="text-muted-color" data-testid="password-line-count">
          {{
            t(
              'components.createPasswordModal.multilineCount',
              { count: passwordLineCount },
              passwordLineCount,
            )
          }}
        </small>
      </div>

      <div
        v-if="warnAboutActiveLinks"
        class="flex flex-col gap-2"
        data-testid="one-time-links-warning"
      >
        <Message severity="warn" :closable="false">
          {{
            t(
              'components.createPasswordModal.activeLinksWarning',
              { count: activeLinkCount },
              activeLinkCount,
            )
          }}
        </Message>
        <div class="flex items-center gap-2">
          <Checkbox
            v-model="keepOneTimeLinks"
            inputId="keep-one-time-links"
            binary
            :disabled="loading"
          />
          <label for="keep-one-time-links">{{
            t('components.createPasswordModal.keepOneTimeLinks')
          }}</label>
        </div>
      </div>

      <!-- Password Generator -->
      <PasswordGenerator @generate="handleGenerate" />

      <div class="flex flex-col gap-2">
        <label for="password-login" class="font-semibold">{{
          t('components.createPasswordModal.loginLabel')
        }}</label>
        <InputText
          id="password-login"
          v-model="form.login"
          :placeholder="t('components.createPasswordModal.loginPlaceholder')"
          :disabled="loading"
          autocomplete="off"
        />
      </div>

      <div class="flex flex-col gap-2">
        <label for="password-url" class="font-semibold">{{
          t('components.createPasswordModal.urlLabel')
        }}</label>
        <InputText
          id="password-url"
          v-model="form.url"
          :placeholder="t('components.createPasswordModal.urlPlaceholder')"
          :disabled="loading"
          :invalid="!!urlError"
          autocomplete="off"
        />
        <small v-if="urlError" class="text-red-500">{{ urlError }}</small>
      </div>

      <div class="flex flex-col gap-2">
        <label for="password-folder" class="font-semibold">{{
          t('components.createPasswordModal.folderLabel')
        }}</label>
        <AutoComplete
          id="password-folder"
          v-model="form.folder"
          :suggestions="folderSuggestions"
          @complete="searchFolders"
          dropdown
          :disabled="loading"
          :placeholder="t('components.createPasswordModal.folderPlaceholder')"
          class="w-full"
          fluid
        />
        <small class="text-muted-color">{{ t('components.createPasswordModal.folderHelp') }}</small>
      </div>
    </div>

    <template #footer>
      <Button
        :label="t('common.cancel')"
        severity="secondary"
        @click="handleCancel"
        :disabled="loading"
      />
      <Button
        :label="isEditMode ? t('common.update') : t('common.create')"
        @click="handleSubmit"
        :loading="loading"
        icon="pi pi-check"
      />
    </template>
  </Dialog>
</template>
