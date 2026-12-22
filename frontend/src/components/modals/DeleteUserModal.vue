<script setup lang="ts">
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { useToast } from 'primevue'
import { useI18n } from 'vue-i18n'
import type { OrphanedGroupDecision, User, UserDeletionPreview } from '@/domain/user/User'
import { UserDeletionOutdatedError, UserDomainError } from '@/domain/user/errors'
import { useContainer } from '@/plugins/container'

const visible = defineModel<boolean>('visible', { required: true })

const props = defineProps<{
  user: User | null
  /** Who a group may be handed over to: never the deleted user nor the admin deleting them. */
  candidates: User[]
}>()

const emit = defineEmits<{
  (e: 'deleted', user: User): void
}>()

const { t } = useI18n()
const toast = useToast()
const { users: userUseCases } = useContainer()

interface GroupChoice {
  action: 'hand_over' | 'delete' | null
  newOwnerId: string | null
  confirmed: boolean
}

const preview = ref<UserDeletionPreview | null>(null)
const loading = ref(false)
const deleting = ref(false)
const choices = reactive<Record<string, GroupChoice>>({})

// Same pause as the other irreversible confirmations.
const COUNTDOWN_SECONDS = 6
const countdown = ref(0)
let countdownTimer: number | null = null

function stopCountdown() {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer)
    countdownTimer = null
  }
}

function startCountdown() {
  stopCountdown()
  countdown.value = COUNTDOWN_SECONDS
  countdownTimer = window.setInterval(() => {
    if (countdown.value > 0) countdown.value--
    if (countdown.value === 0) stopCountdown()
  }, 1000)
}

onUnmounted(() => stopCountdown())

const candidateOptions = computed(() =>
  props.candidates.map((candidate) => ({
    id: candidate.id,
    label: `${candidate.name} (${candidate.email})`,
  })),
)

const deleteButtonLabel = computed(() => {
  const label = t('components.admin.users.deleteButton')
  return countdown.value > 0
    ? t('common.confirmWithCountdown', { label, seconds: countdown.value })
    : label
})

const descriptionLines = computed(() => t('components.admin.users.deleteDescription').split('\n'))

// Each load bumps it, and so does closing: an answer for an older request is dropped.
let previewRequest = 0

function forgetPreview() {
  previewRequest++
  preview.value = null
  loading.value = false
}

async function loadPreview() {
  if (!props.user) return
  const request = ++previewRequest
  loading.value = true
  preview.value = null
  try {
    const loaded = await userUseCases.getDeletionPreview.execute({ userId: props.user.id })
    if (request !== previewRequest) return
    for (const key of Object.keys(choices)) delete choices[key]
    for (const group of loaded.groups) {
      choices[group.id] = { action: null, newOwnerId: null, confirmed: false }
    }
    preview.value = loaded
  } catch (error: unknown) {
    if (request !== previewRequest) return
    console.error('Failed to load the deletion preview:', error)
    toast.add({
      severity: 'error',
      summary: t('common.error'),
      detail:
        error instanceof UserDomainError
          ? error.message
          : t('components.admin.users.deletePreviewFailed'),
      life: 5000,
    })
    visible.value = false
  } finally {
    if (request === previewRequest) loading.value = false
  }
}

watch(
  [visible, () => props.user?.id],
  ([isVisible]) => {
    if (isVisible) {
      startCountdown()
      void loadPreview()
    } else {
      stopCountdown()
      forgetPreview()
    }
  },
  { immediate: true },
)

function isDecided(choice: GroupChoice | undefined): boolean {
  if (!choice) return false
  if (choice.action === 'hand_over') return choice.newOwnerId !== null
  return choice.action === 'delete' && choice.confirmed
}

const canDelete = computed(
  () =>
    preview.value !== null &&
    countdown.value === 0 &&
    !deleting.value &&
    preview.value.groups.every((group) => isDecided(choices[group.id])),
)

function decisions(): OrphanedGroupDecision[] {
  return (preview.value?.groups ?? []).map((group) => {
    const choice = choices[group.id]!
    return choice.action === 'hand_over'
      ? { groupId: group.id, action: 'hand_over', newOwnerId: choice.newOwnerId! }
      : { groupId: group.id, action: 'delete' }
  })
}

async function handleDelete() {
  const user = props.user
  if (!user || !canDelete.value) return
  deleting.value = true
  try {
    await userUseCases.delete.execute({ userId: user.id, decisions: decisions() })
    visible.value = false
    emit('deleted', user)
  } catch (error: unknown) {
    if (error instanceof UserDeletionOutdatedError) {
      toast.add({
        severity: 'warn',
        summary: t('common.error'),
        detail: t('components.admin.users.deleteOutdated'),
        life: 5000,
      })
      await loadPreview()
      return
    }
    console.error('Failed to delete user:', error)
    toast.add({
      severity: 'error',
      summary: t('common.error'),
      detail:
        error instanceof UserDomainError ? error.message : t('components.admin.users.deleteFailed'),
      life: 5000,
    })
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <Dialog
    v-model:visible="visible"
    :header="t('components.admin.users.deleteDialogTitle')"
    :modal="true"
    :closable="!deleting"
    :style="{ width: '36rem' }"
  >
    <div class="flex flex-col gap-4 py-4">
      <div class="flex items-start gap-3">
        <i class="pi pi-trash text-red-500 text-2xl"></i>
        <div class="flex-1 flex flex-col gap-3">
          <p class="font-semibold">
            {{ t('components.admin.users.deleteQuestion', { username: user?.username }) }}
          </p>
          <div class="text-sm text-muted-color space-y-1">
            <p v-for="(line, index) in descriptionLines" :key="index">{{ line }}</p>
          </div>

          <p v-if="loading" class="text-sm text-muted-color" data-testid="deletion-preview-loading">
            <i class="pi pi-spin pi-spinner mr-2"></i>
            {{ t('components.admin.users.deletePreviewLoading') }}
          </p>

          <template v-else-if="preview">
            <p class="text-sm" data-testid="personal-passwords">
              {{
                t(
                  'components.admin.users.deletePersonalPasswords',
                  { count: preview.personalPasswordCount },
                  preview.personalPasswordCount,
                )
              }}
            </p>

            <div v-if="preview.groups.length > 0" class="flex flex-col gap-3">
              <p class="text-sm">{{ t('components.admin.users.orphanedGroupsIntro') }}</p>
              <fieldset
                v-for="group in preview.groups"
                :key="group.id"
                class="border border-surface rounded p-3 flex flex-col gap-2 m-0"
                :data-testid="`orphaned-group-${group.id}`"
              >
                <legend class="font-semibold p-0">{{ group.name }}</legend>
                <div>
                  <p class="text-xs text-muted-color">
                    {{
                      t(
                        'components.admin.users.orphanedGroupOwned',
                        { count: group.ownedPasswordCount },
                        group.ownedPasswordCount,
                      )
                    }}
                    ·
                    {{
                      t(
                        'components.admin.users.orphanedGroupShared',
                        { count: group.sharedPasswordCount },
                        group.sharedPasswordCount,
                      )
                    }}
                  </p>
                </div>

                <div class="flex items-center gap-2">
                  <RadioButton
                    v-model="choices[group.id]!.action"
                    :inputId="`hand-over-${group.id}`"
                    :name="`decision-${group.id}`"
                    value="hand_over"
                    :disabled="deleting"
                  />
                  <label :for="`hand-over-${group.id}`">
                    {{ t('components.admin.users.handOverLabel') }}
                  </label>
                </div>
                <div
                  v-if="choices[group.id]!.action === 'hand_over'"
                  class="ml-7 flex flex-col gap-1"
                >
                  <Select
                    v-model="choices[group.id]!.newOwnerId"
                    :options="candidateOptions"
                    optionLabel="label"
                    optionValue="id"
                    filter
                    :placeholder="t('components.admin.users.handOverPlaceholder')"
                    :ariaLabel="
                      t('components.admin.users.handOverSelectLabel', { group: group.name })
                    "
                    :disabled="deleting"
                    :data-testid="`new-owner-${group.id}`"
                  />
                  <small class="text-muted-color">{{
                    t('components.admin.users.handOverHint')
                  }}</small>
                </div>

                <div class="flex items-center gap-2">
                  <RadioButton
                    v-model="choices[group.id]!.action"
                    :inputId="`delete-group-${group.id}`"
                    :name="`decision-${group.id}`"
                    value="delete"
                    :disabled="deleting"
                  />
                  <label :for="`delete-group-${group.id}`">
                    {{
                      t(
                        'components.admin.users.deleteGroupLabel',
                        { count: group.ownedPasswordCount },
                        group.ownedPasswordCount,
                      )
                    }}
                  </label>
                </div>
                <div
                  v-if="choices[group.id]!.action === 'delete'"
                  class="ml-7 flex items-center gap-2 text-red-600 dark:text-red-400"
                >
                  <Checkbox
                    v-model="choices[group.id]!.confirmed"
                    :inputId="`confirm-delete-${group.id}`"
                    binary
                    :disabled="deleting"
                  />
                  <label :for="`confirm-delete-${group.id}`" class="text-sm">
                    {{
                      t(
                        'components.admin.users.deleteGroupConfirm',
                        { count: group.ownedPasswordCount },
                        group.ownedPasswordCount,
                      )
                    }}
                  </label>
                </div>
                <p
                  v-if="choices[group.id]!.action === 'delete'"
                  class="ml-7 text-sm text-red-600 dark:text-red-400"
                  :data-testid="`delete-service-accounts-${group.id}`"
                >
                  {{ t('components.admin.users.deleteGroupServiceAccounts') }}
                </p>
              </fieldset>
            </div>
          </template>
        </div>
      </div>
    </div>

    <template #footer>
      <Button
        :label="t('common.cancel')"
        icon="pi pi-times"
        text
        :disabled="deleting"
        @click="visible = false"
      />
      <Button
        :label="deleteButtonLabel"
        icon="pi pi-check"
        severity="danger"
        :disabled="!canDelete"
        :loading="deleting"
        data-testid="confirm-delete-user"
        @click="handleDelete"
      />
    </template>
  </Dialog>
</template>
