import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import DeleteUserModal from '@/components/modals/DeleteUserModal.vue'
import { CONTAINER_KEY } from '@/plugins/container'
import { createTestContext } from '@/test/componentTestHelpers'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import type { User, UserDeletionPreview } from '@/domain/user/User'
import i18n from '@/i18n'

const { toastAdd } = vi.hoisted(() => ({ toastAdd: vi.fn() }))
const t = i18n.global.t.bind(i18n.global)

vi.mock('primevue', async (importOriginal) => {
  const actual = await importOriginal<typeof import('primevue')>()
  return { ...actual, useToast: () => ({ add: toastAdd }) }
})

const leaver: User = {
  id: 'leaver',
  username: 'leaver',
  email: 'leaver@example.com',
  name: 'Leaver',
  roles: [],
  personalGroupId: null,
  isSso: false,
}
const carol: User = {
  ...leaver,
  id: 'carol',
  username: 'carol',
  email: 'carol@example.com',
  name: 'Carol',
}

const payroll = { id: 'payroll', name: 'Payroll', ownedPasswordCount: 3, sharedPasswordCount: 1 }
const finance = { id: 'finance', name: 'Finance', ownedPasswordCount: 2, sharedPasswordCount: 0 }

const DialogStub = defineComponent({
  props: ['visible', 'header'],
  setup(props, { slots }) {
    return () =>
      h('div', { 'data-testid': 'dialog' }, [props.header, slots.default?.(), slots.footer?.()])
  },
})

// Plain inputs stand in for PrimeVue's, which are awkward to drive from a test.
const RadioButtonStub = defineComponent({
  props: ['modelValue', 'value', 'inputId', 'name'],
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    return () =>
      h('input', {
        type: 'radio',
        id: props.inputId,
        name: props.name,
        checked: props.modelValue === props.value,
        onChange: () => emit('update:modelValue', props.value),
      })
  },
})

const SelectStub = defineComponent({
  props: ['modelValue', 'options', 'ariaLabel'],
  emits: ['update:modelValue'],
  setup(props, { emit, attrs }) {
    return () =>
      h(
        'select',
        {
          'data-testid': attrs['data-testid'],
          'aria-label': props.ariaLabel,
          onChange: (event: Event) =>
            emit('update:modelValue', (event.target as HTMLSelectElement).value),
        },
        [
          h('option', { value: '' }),
          ...(props.options as { id: string; label: string }[]).map((option) =>
            h('option', { value: option.id }, option.label),
          ),
        ],
      )
  },
})

const CheckboxStub = defineComponent({
  props: ['modelValue', 'inputId'],
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    return () =>
      h('input', {
        type: 'checkbox',
        id: props.inputId,
        checked: props.modelValue,
        onChange: (event: Event) =>
          emit('update:modelValue', (event.target as HTMLInputElement).checked),
      })
  },
})

/** Answers each preview request only when the test says so. */
class DeferredPreviewRepository extends InMemoryUserRepository {
  readonly pending: { userId: string; resolve: (preview: UserDeletionPreview) => void }[] = []

  async getDeletionPreview(userId: string): Promise<UserDeletionPreview> {
    return new Promise((resolve) => this.pending.push({ userId, resolve }))
  }
}

async function mountModal(
  preview: UserDeletionPreview,
  userRepository: InMemoryUserRepository = new InMemoryUserRepository(),
  elapsedMs = 6000,
) {
  userRepository.seed(leaver).seed(carol).seedDeletionPreview(leaver.id, preview)
  const { pinia, container } = createTestContext({ userRepository })
  const wrapper = mount(DeleteUserModal, {
    props: { visible: true, user: leaver, candidates: [carol] },
    global: {
      plugins: [pinia],
      provide: { [CONTAINER_KEY as symbol]: container },
      stubs: {
        Dialog: DialogStub,
        RadioButton: RadioButtonStub,
        Select: SelectStub,
        Checkbox: CheckboxStub,
      },
    },
  })
  await flushPromises()
  vi.advanceTimersByTime(elapsedMs)
  await flushPromises()
  return { wrapper, userRepository }
}

function deleteButton(wrapper: Awaited<ReturnType<typeof mountModal>>['wrapper']) {
  return wrapper.find('[data-testid="confirm-delete-user"]')
}

describe('DeleteUserModal', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    toastAdd.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('deletes a user without orphaned groups once the countdown ends', async () => {
    const { wrapper, userRepository } = await mountModal({ personalPasswordCount: 2, groups: [] })

    expect(wrapper.find('[data-testid="personal-passwords"]').text()).toContain('2')
    await deleteButton(wrapper).trigger('click')
    await flushPromises()

    expect(userRepository.deletionDecisions.get(leaver.id)).toEqual([])
    expect(wrapper.emitted('deleted')![0]![0]).toMatchObject({ id: leaver.id })
  })

  it('keeps the button disabled for six seconds', async () => {
    const { wrapper } = await mountModal({ personalPasswordCount: 0, groups: [] }, undefined, 5000)
    const button = () => deleteButton(wrapper).element as HTMLButtonElement

    expect(button().disabled).toBe(true)
    vi.advanceTimersByTime(1000)
    await flushPromises()
    expect(button().disabled).toBe(false)
  })

  it('warns that deleting a group revokes its service accounts', async () => {
    const { wrapper } = await mountModal({ personalPasswordCount: 0, groups: [finance] })
    const warning = () => wrapper.find('[data-testid="delete-service-accounts-finance"]')

    expect(warning().exists()).toBe(false)
    await wrapper.find('#delete-group-finance').trigger('change')

    expect(warning().text()).toBe(t('components.admin.users.deleteGroupServiceAccounts'))
  })

  it('keeps the button disabled until every orphaned group has a complete choice', async () => {
    const { wrapper } = await mountModal({ personalPasswordCount: 0, groups: [payroll, finance] })
    const button = () => deleteButton(wrapper).element as HTMLButtonElement

    expect(button().disabled).toBe(true)

    await wrapper.find('#hand-over-payroll').trigger('change')
    expect(button().disabled).toBe(true)
    await wrapper.find('[data-testid="new-owner-payroll"]').setValue(carol.id)
    expect(button().disabled).toBe(true)

    await wrapper.find('#delete-group-finance').trigger('change')
    expect(button().disabled).toBe(true)
    await wrapper.find('#confirm-delete-finance').setValue(true)

    expect(button().disabled).toBe(false)
  })

  it('sends the decision taken for each group', async () => {
    const { wrapper, userRepository } = await mountModal({
      personalPasswordCount: 0,
      groups: [payroll, finance],
    })
    await wrapper.find('#hand-over-payroll').trigger('change')
    await wrapper.find('[data-testid="new-owner-payroll"]').setValue(carol.id)
    await wrapper.find('#delete-group-finance').trigger('change')
    await wrapper.find('#confirm-delete-finance').setValue(true)

    await deleteButton(wrapper).trigger('click')
    await flushPromises()

    expect(userRepository.deletionDecisions.get(leaver.id)).toEqual([
      { groupId: 'payroll', action: 'hand_over', newOwnerId: carol.id },
      { groupId: 'finance', action: 'delete' },
    ])
    expect(wrapper.emitted('deleted')).toBeTruthy()
  })

  it('reloads the groups when another one needs a decision since the preview', async () => {
    const { wrapper, userRepository } = await mountModal({
      personalPasswordCount: 0,
      groups: [payroll],
    })
    await wrapper.find('#delete-group-payroll').trigger('change')
    await wrapper.find('#confirm-delete-payroll').setValue(true)
    userRepository.seedDeletionPreview(leaver.id, {
      personalPasswordCount: 0,
      groups: [payroll, finance],
    })

    await deleteButton(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.emitted('deleted')).toBeFalsy()
    expect(wrapper.find('[data-testid="orphaned-group-finance"]').exists()).toBe(true)
    expect((deleteButton(wrapper).element as HTMLButtonElement).disabled).toBe(true)
    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'warn' }))
  })

  it('ignores a preview that answers after the dialog moved on to another user', async () => {
    const repository = new DeferredPreviewRepository()
    const { wrapper } = await mountModal({ personalPasswordCount: 0, groups: [] }, repository)
    const first = repository.pending[0]!

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ user: carol, visible: true })
    const second = repository.pending[1]!
    second.resolve({ personalPasswordCount: 7, groups: [] })
    await flushPromises()
    first.resolve({ personalPasswordCount: 1, groups: [payroll] })
    await flushPromises()

    expect(second.userId).toBe(carol.id)
    expect(wrapper.find('[data-testid="personal-passwords"]').text()).toContain('7')
    expect(wrapper.find('[data-testid="orphaned-group-payroll"]').exists()).toBe(false)
  })

  it('names each decision group and its new owner field', async () => {
    const { wrapper } = await mountModal({ personalPasswordCount: 0, groups: [payroll] })
    await wrapper.find('#hand-over-payroll').trigger('change')

    const radios = wrapper.findAll('input[type="radio"]')
    expect(radios.map((radio) => radio.attributes('name'))).toEqual([
      'decision-payroll',
      'decision-payroll',
    ])
    expect(wrapper.find('[data-testid="new-owner-payroll"]').attributes('aria-label')).toContain(
      'Payroll',
    )
    const card = wrapper.find('[data-testid="orphaned-group-payroll"]')
    expect(card.element.tagName).toBe('FIELDSET')
    expect(card.element.firstElementChild?.tagName).toBe('LEGEND')
    expect(card.find('legend').text()).toBe('Payroll')
  })
})
