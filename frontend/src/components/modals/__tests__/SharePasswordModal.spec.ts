import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import type { Pinia } from 'pinia'
import SharePasswordModal from '@/components/modals/SharePasswordModal.vue'
import type { Container } from '@/container'
import type { PasswordRepository } from '@/application/ports/PasswordRepository'
import { CONTAINER_KEY } from '@/plugins/container'
import { InMemoryPasswordRepository } from '@/infrastructure/in_memory/InMemoryPasswordRepository'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import { useGroupsStore } from '@/stores/groups'
import { useUserStore } from '@/stores/user'
import type { Password, PasswordAccess } from '@/domain/password/Password'
import type { User } from '@/domain/user/User'
import { createTestContext } from '@/test/componentTestHelpers'
import i18n from '@/i18n'

const t = i18n.global.t.bind(i18n.global)

// Accepting every confirmation lets a spec drive a confirmed action end to end.
const { confirmRequire } = vi.hoisted(() => ({
  confirmRequire: vi.fn((options: { accept?: () => unknown }) => options.accept?.()),
}))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: confirmRequire }) }))

const DialogStub = defineComponent({
  props: ['visible'],
  setup(_, { slots }) {
    return () => h('div', { class: 'dialog-stub' }, [slots.default?.(), slots.footer?.()])
  },
})

const ownerPassword: Password = {
  id: 'pwd-1',
  name: 'Gmail',
  folder: 'Mail',
  groupId: 'owner-group',
  createdAt: '2024-01-01T00:00:00Z',
  lastUpdatedAt: '2024-01-02T00:00:00Z',
  canRead: true,
  canWrite: true,
  login: null,
  url: null,
  accessibleGroupIds: ['owner-group'],
  accessExpiresAt: null,
}

function makeUser(id: string, name: string): User {
  return {
    id,
    username: name.toLowerCase(),
    email: `${name.toLowerCase()}@example.com`,
    name,
    roles: [],
    personalGroupId: `personal-${id}`,
    isSso: false,
  }
}

function seedGroups() {
  const groupsStore = useGroupsStore()
  groupsStore.groups = [
    {
      id: 'owner-group',
      name: 'Owner',
      isPersonal: true,
      userId: 'user-1',
      owners: ['user-1'],
      members: [],
    },
    {
      id: 'team-group',
      name: 'Team',
      isPersonal: false,
      userId: null,
      owners: ['user-1'],
      members: ['user-1', 'user-2'],
    },
  ]
  // The modal's onMounted + watch(visible) call fetchAllGroups(); stub it so
  // the SDK call doesn't fire into the void during the test.
  groupsStore.fetchAllGroups = vi.fn(async () => {})
}

// PrimeVue's TabList schedules a timer to position its ink bar. Left mounted,
// that timer fires after the test's DOM is gone and surfaces as an unhandled
// "HTMLElement is not defined". Tracking the wrappers and unmounting them keeps
// the teardown clean.
const mountedWrappers: { unmount: () => void }[] = []

function mountModal(container: Container, pinia: Pinia, password: Password = ownerPassword) {
  const wrapper = mount(SharePasswordModal, {
    props: { visible: true, password },
    global: {
      plugins: [pinia],
      provide: { [CONTAINER_KEY as symbol]: container },
      stubs: { Dialog: DialogStub },
    },
  })
  mountedWrappers.push(wrapper)
  return wrapper
}

describe('SharePasswordModal', () => {
  afterEach(() => {
    while (mountedWrappers.length) mountedWrappers.pop()?.unmount()
  })

  let repo: InMemoryPasswordRepository
  let pinia: Pinia
  let container: Container

  beforeEach(() => {
    repo = new InMemoryPasswordRepository().seed(ownerPassword, 'secret')
    ;({ pinia, container } = createTestContext({ passwordRepository: repo }))
    seedGroups()
    useUserStore().currentUser = makeUser('user-1', 'Owner')
  })

  it('lists the groups that have access in the group access view', async () => {
    await repo.share('pwd-1', 'team-group')

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    expect(wrapper.text()).toContain('Owner')
    expect(wrapper.text()).toContain('Team')
  })

  it('shows a group member in the user access view, linked via the shared group', async () => {
    // Backend access links: an owner (via the owning group) and a plain member
    // (via the shared group) — the member is the case that used to be missing.
    const access: PasswordAccess = {
      resourceId: 'pwd-1',
      users: [
        {
          userId: 'user-1',
          groupId: 'owner-group',
          roleInGroup: 'owner',
          groupRole: 'owner',
          permissions: ['read'],
          expiresAt: null,
        },
        {
          userId: 'user-2',
          groupId: 'team-group',
          roleInGroup: 'member',
          groupRole: 'member',
          permissions: ['read'],
          expiresAt: null,
        },
      ],
      groups: [
        { groupId: 'owner-group', role: 'owner', permissions: ['read'], expiresAt: null },
        { groupId: 'team-group', role: 'member', permissions: ['read'], expiresAt: null },
      ],
    }
    const accessRepo = { listAccess: async () => access } as unknown as PasswordRepository
    const userRepo = new InMemoryUserRepository()
    userRepo.seed(makeUser('user-1', 'Alice'))
    userRepo.seed(makeUser('user-2', 'Bob'))

    const ctx = createTestContext({ passwordRepository: accessRepo, userRepository: userRepo })
    seedGroups()

    const wrapper = mountModal(ctx.container, ctx.pinia)
    await flushPromises()

    const text = wrapper.text()
    // The member now appears (the bug fix) alongside the owner.
    expect(text).toContain('Alice')
    expect(text).toContain('Bob')
    // Bob's access is via the Team group, shown as a shared link.
    expect(text).toContain('Team')
    expect(text).toContain(t('components.sharePasswordModal.sharedTag'))
    // The owner link is labelled as owning the password.
    expect(text).toContain(t('components.sharePasswordModal.ownsTag'))
  })

  it('badges a live temporary share with its countdown', async () => {
    await repo.share('pwd-1', 'team-group', new Date(Date.now() + 3_600_000).toISOString())

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    const badge = wrapper.get('[data-testid="group-share-expiry"]')
    // relativeTime.ts is deliberately pinned to en-GB regardless of locale, so
    // only the "expire" prefix is ours to check here.
    const expiresPrefix = t('components.sharePasswordModal.expiresLabel', { relative: '' }).trim()
    expect(badge.text()).toContain(expiresPrefix)
  })

  it('badges a lapsed share as expired rather than counting down', async () => {
    await repo.share('pwd-1', 'team-group', new Date(Date.now() - 3_600_000).toISOString())

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    expect(wrapper.get('[data-testid="group-share-expiry"]').text()).toContain(
      t('components.sharePasswordModal.expiredLabel'),
    )
  })

  it('shows no badge on a permanent share', async () => {
    await repo.share('pwd-1', 'team-group')

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    expect(wrapper.find('[data-testid="group-share-expiry"]').exists()).toBe(false)
  })

  it('never offers to retime the owning group', async () => {
    await repo.share('pwd-1', 'team-group')

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    // Owner + Team are listed, but only the shared group gets the clock button.
    expect(wrapper.findAll('[data-testid="change-duration"]')).toHaveLength(1)
  })

  it('lifts the deadline of an existing share through the retime form', async () => {
    await repo.share('pwd-1', 'team-group', new Date(Date.now() + 3_600_000).toISOString())

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    await wrapper.get('[data-testid="change-duration"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="retime-form"]').exists()).toBe(true)

    // Two pickers are on screen: the share form's, then the retime form's.
    const pickers = wrapper.findAllComponents({ name: 'ShareDurationPicker' })
    expect(pickers).toHaveLength(2)
    // The picker opens on the current deadline; saving null makes it permanent.
    await pickers[1].vm.$emit('update:modelValue', null)
    await flushPromises()
    const saveLabel = t('components.sharePasswordModal.saveButton')
    await wrapper
      .findAll('button')
      .find((button) => button.text() === saveLabel)
      ?.trigger('click')
    await flushPromises()

    const access = await repo.listAccess('pwd-1')
    expect(access.groups.find((group) => group.groupId === 'team-group')?.expiresAt).toBeNull()
  })

  it('passes the chosen deadline through when sharing with a new group', async () => {
    const wrapper = mountModal(container, pinia)
    await flushPromises()

    const deadline = new Date(Date.now() + 86_400_000).toISOString()
    await wrapper
      .findComponent({ name: 'ShareDurationPicker' })
      .vm.$emit('update:modelValue', deadline)
    await wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', 'team-group')
    await flushPromises()
    const shareLabel = t('components.sharePasswordModal.shareButton')
    await wrapper
      .findAll('button')
      .find((button) => button.text().includes(shareLabel))
      ?.trigger('click')
    await flushPromises()

    const access = await repo.listAccess('pwd-1')
    expect(access.groups.find((group) => group.groupId === 'team-group')?.expiresAt).toBe(deadline)
  })
})

// Seen by someone it was shared with: owned by a group they are not in, reaching
// them through team-group, which user-1 owns and user-2 is a plain member of.
const receivedPassword: Password = {
  ...ownerPassword,
  id: 'pwd-received',
  name: 'Unsolicited',
  groupId: 'someone-elses-group',
  canWrite: false,
  accessibleGroupIds: ['team-group'],
}

describe('SharePasswordModal, for a share someone received', () => {
  afterEach(() => {
    while (mountedWrappers.length) mountedWrappers.pop()?.unmount()
  })

  let repo: InMemoryPasswordRepository
  let pinia: Pinia
  let container: Container

  beforeEach(() => {
    confirmRequire.mockClear()
    repo = new InMemoryPasswordRepository().seed(receivedPassword, 'secret')
    ;({ pinia, container } = createTestContext({ passwordRepository: repo }))
    seedGroups()
  })

  const signIn = (userId: string) => {
    useUserStore().currentUser = makeUser(userId, userId)
  }

  it('offers an owner of the receiving group to remove the share', async () => {
    signIn('user-1')

    const wrapper = mountModal(container, pinia, receivedPassword)
    await flushPromises()

    expect(wrapper.findAll('[data-testid="remove-incoming-share"]')).toHaveLength(1)
  })

  it('does not offer it to a plain member of the receiving group', async () => {
    signIn('user-2')

    const wrapper = mountModal(container, pinia, receivedPassword)
    await flushPromises()

    expect(wrapper.find('[data-testid="remove-incoming-share"]').exists()).toBe(false)
  })

  it('does not offer it to the owner of the password, who revokes shares as usual', async () => {
    const ownerRepo = new InMemoryPasswordRepository().seed(ownerPassword, 'secret')
    await ownerRepo.share('pwd-1', 'team-group')
    ;({ pinia, container } = createTestContext({ passwordRepository: ownerRepo }))
    seedGroups()
    signIn('user-1')

    const wrapper = mountModal(container, pinia)
    await flushPromises()

    expect(wrapper.find('[data-testid="remove-incoming-share"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="change-duration"]')).toHaveLength(1)
  })

  it('removes the share once confirmed, then closes', async () => {
    signIn('user-1')

    const wrapper = mountModal(container, pinia, receivedPassword)
    await flushPromises()
    await wrapper.get('[data-testid="remove-incoming-share"]').trigger('click')
    await flushPromises()

    expect(confirmRequire).toHaveBeenCalledTimes(1)
    const access = await repo.listAccess('pwd-received')
    expect(access.groups.map((group) => group.groupId)).not.toContain('team-group')
    expect(wrapper.emitted('unshared')).toHaveLength(1)
    const visibility = wrapper.emitted('update:visible') ?? []
    expect(visibility[visibility.length - 1]).toEqual([false])
  })

  it('leaves Enter on the remove button to the button itself', async () => {
    signIn('user-1')

    const wrapper = mountModal(container, pinia, receivedPassword)
    await flushPromises()
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
    wrapper.get('[data-testid="remove-incoming-share"]').element.dispatchEvent(enter)

    expect(enter.defaultPrevented).toBe(false)
  })

  it('offers it to a plain member of the owning group, who cannot manage its shares', async () => {
    const memberPassword: Password = {
      ...receivedPassword,
      id: 'pwd-member',
      groupId: 'members-group',
      canWrite: true,
    }
    const memberRepo = new InMemoryPasswordRepository().seed(memberPassword, 'secret')
    ;({ pinia, container } = createTestContext({ passwordRepository: memberRepo }))
    seedGroups()
    useGroupsStore().groups.push({
      id: 'members-group',
      name: 'Members',
      isPersonal: false,
      userId: null,
      owners: ['user-2'],
      members: ['user-1', 'user-2'],
    })
    signIn('user-1')

    const wrapper = mountModal(container, pinia, memberPassword)
    await flushPromises()

    expect(wrapper.findAll('[data-testid="remove-incoming-share"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="change-duration"]').exists()).toBe(false)
  })
})
