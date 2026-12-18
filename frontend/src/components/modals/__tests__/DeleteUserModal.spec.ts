import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import DeleteUserModal from '@/components/modals/DeleteUserModal.vue'
import { CONTAINER_KEY } from '@/plugins/container'
import { createTestContext } from '@/test/componentTestHelpers'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import type { User, UserDeletionPreview } from '@/domain/user/User'

const { toastAdd } = vi.hoisted(() => ({ toastAdd: vi.fn() }))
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
  props: ['modelValue', 'value', 'inputId'],
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    return () =>
      h('input', {
        type: 'radio',
        id: props.inputId,
        checked: props.modelValue === props.value,
        onChange: () => emit('update:modelValue', props.value),
      })
  },
})

const SelectStub = defineComponent({
  props: ['modelValue', 'options'],
  emits: ['update:modelValue'],
  setup(props, { emit, attrs }) {
    return () =>
      h(
        'select',
        {
          'data-testid': attrs['data-testid'],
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

async function mountModal(preview: UserDeletionPreview) {
  const userRepository = new InMemoryUserRepository()
    .seed(leaver)
    .seed(carol)
    .seedDeletionPreview(leaver.id, preview)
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
  vi.advanceTimersByTime(3000)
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
})
