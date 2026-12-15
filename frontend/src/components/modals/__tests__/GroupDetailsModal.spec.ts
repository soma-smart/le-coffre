import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import GroupDetailsModal from '@/components/modals/GroupDetailsModal.vue'
import { CONTAINER_KEY } from '@/plugins/container'
import { createTestContext } from '@/test/componentTestHelpers'
import { InMemoryGroupRepository } from '@/infrastructure/in_memory/InMemoryGroupRepository'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import type { Group } from '@/domain/group/Group'
import type { User } from '@/domain/user/User'
import { useUserStore } from '@/stores/user'

const { toastAdd } = vi.hoisted(() => ({ toastAdd: vi.fn() }))
vi.mock('primevue', async (importOriginal) => {
  const actual = await importOriginal<typeof import('primevue')>()
  return { ...actual, useToast: () => ({ add: toastAdd }) }
})

const USER_ID = 'user-1'

const currentUser: User = {
  id: USER_ID,
  username: 'ada',
  email: 'ada@example.com',
  name: 'Ada',
  roles: [],
  personalGroupId: 'group-personal',
  isSso: false,
}

const groupAlpha: Group = {
  id: 'group-alpha',
  name: 'Alpha',
  isPersonal: false,
  userId: null,
  owners: [USER_ID],
  members: ['member-1'],
}

const groupBeta: Group = {
  id: 'group-beta',
  name: 'Beta',
  isPersonal: false,
  userId: null,
  owners: [USER_ID, 'owner-2'],
  members: [],
}

/** Lets a single test fail `get()` for one chosen group id, once. */
class FlakyGroupRepository extends InMemoryGroupRepository {
  private failOnceFor: string | null = null

  failNextGetFor(groupId: string): this {
    this.failOnceFor = groupId
    return this
  }

  async get(groupId: string): Promise<Group> {
    if (this.failOnceFor === groupId) {
      this.failOnceFor = null
      throw new Error(`network error fetching ${groupId}`)
    }
    return super.get(groupId)
  }
}

// Pass-through so PrimeVue's Dialog teleport does not move content out of the wrapper.
const DialogStub = defineComponent({
  props: ['visible', 'header'],
  setup(props, { slots }) {
    return () =>
      h('div', { 'data-testid': 'dialog' }, [props.header, slots.default?.(), slots.footer?.()])
  },
})

async function mountModal(
  groupRepository: InMemoryGroupRepository,
  group: Group | null,
  {
    viewer = currentUser,
    otherUsers = [],
    stubs = {},
  }: { viewer?: User; otherUsers?: User[]; stubs?: Record<string, unknown> } = {},
) {
  const userRepository = new InMemoryUserRepository()
    .setCurrent(viewer)
    .seed({ ...currentUser, id: 'member-1', name: 'Member One', email: 'member1@example.com' })
    .seed({ ...currentUser, id: 'owner-2', name: 'Owner Two', email: 'owner2@example.com' })
  for (const user of otherUsers) userRepository.seed(user)

  const { pinia, container } = createTestContext({ groupRepository, userRepository })

  // GroupDetailsModal ne récupère pas l'utilisateur courant lui-même
  // (GroupsPage le fait, dans l'app réelle) — on amorce le store ici, sinon
  // currentUserId reste null et aucune action « sur ma propre ligne »
  // (quitter, se rétrograder) ne rend.
  await useUserStore().fetchCurrentUser()

  const wrapper = mount(GroupDetailsModal, {
    props: { visible: true, group },
    global: {
      plugins: [pinia],
      provide: { [CONTAINER_KEY as symbol]: container },
      stubs: { Dialog: DialogStub, ...stubs },
    },
  })
  await flushPromises()
  return wrapper
}

describe('GroupDetailsModal leave action', () => {
  it('is enabled for a plain member and emits leaveGroup with the group', async () => {
    const group: Group = { ...groupAlpha, owners: [], members: [USER_ID] }
    const repo = new InMemoryGroupRepository().seed(group)
    const wrapper = await mountModal(repo, group)

    const button = wrapper.find('.pi-sign-out').element.closest('button')
    expect(button?.disabled).toBe(false)

    await wrapper.find('.pi-sign-out').trigger('click')

    expect(wrapper.emitted('leaveGroup')).toBeTruthy()
    expect(wrapper.emitted('leaveGroup')![0][0]).toMatchObject({ id: group.id })
  })

  it('is enabled for an owner with a co-owner and emits leaveGroup', async () => {
    const repo = new InMemoryGroupRepository().seed(groupBeta)
    const wrapper = await mountModal(repo, groupBeta)

    const button = wrapper.find('.pi-sign-out').element.closest('button')
    expect(button?.disabled).toBe(false)
    expect(button?.getAttribute('aria-describedby')).toBeNull()

    await wrapper.find('.pi-sign-out').trigger('click')

    expect(wrapper.emitted('leaveGroup')![0][0]).toMatchObject({ id: groupBeta.id })
  })

  it('is disabled for the last owner, with the reason described', async () => {
    const group: Group = { ...groupBeta, owners: [USER_ID], members: ['member-2'] }
    const repo = new InMemoryGroupRepository().seed(group)
    const wrapper = await mountModal(repo, group)

    const button = wrapper.find('.pi-sign-out').element.closest('button')
    expect(button?.disabled).toBe(true)
    expect(button?.getAttribute('aria-describedby')).toBe('leave-blocked-reason-modal')
    expect(wrapper.text()).toContain('Promote another member to owner first')
  })

  it('leaves no trace of the prior group when the new group fails to load', async () => {
    // Regression: opening Alpha, closing, then opening Beta while its
    // groups.get() fails (network error) used to leave `groupDetails` holding
    // Alpha's data. `loadAll` now resets `groupDetails` as soon as the group
    // prop changes, so a failed fetch must show neither Alpha's data nor any
    // action — there's nothing loaded to act on.
    const repo = new FlakyGroupRepository()
    repo.seed(groupAlpha).seed(groupBeta)

    const wrapper = await mountModal(repo, groupAlpha)
    expect(wrapper.text()).toContain('Alpha')

    await wrapper.setProps({ visible: false })
    await flushPromises()

    repo.failNextGetFor(groupBeta.id)
    await wrapper.setProps({ group: groupBeta, visible: true })
    await flushPromises()

    expect(wrapper.text()).toContain('Beta')
    expect(wrapper.text()).not.toContain('Alpha')
    expect(wrapper.text()).not.toContain('Member One')
    expect(wrapper.find('.pi-sign-out').exists()).toBe(false)
  })

  it('emits the live group prop, never stale groupDetails from the prior group', async () => {
    // `groupDetails` is a fetch snapshot; `props.group` is live (backed by
    // the store on GroupsPage). The watcher only reacts to `props.group?.id`,
    // so replacing the prop with a same-id-but-fresher object doesn't
    // refetch: `groupDetails` keeps the old snapshot while `props.group` is
    // up to date. `handleLeaveGroup` must emit the live prop, not the stale
    // snapshot — this test fails if it emits `groupForLeaveCheck` instead.
    const alpha: Group = { ...groupAlpha, owners: [USER_ID], members: [] }
    const repo = new InMemoryGroupRepository().seed(alpha)

    const wrapper = await mountModal(repo, alpha)
    expect(wrapper.text()).toContain('Alpha')

    const freshAlpha: Group = { ...alpha, members: [...alpha.members, 'member-2'] }
    await wrapper.setProps({ group: freshAlpha })
    await flushPromises()

    await wrapper.find('.pi-sign-out').trigger('click')

    expect(wrapper.emitted('leaveGroup')).toBeTruthy()
    expect(wrapper.emitted('leaveGroup')![0][0]).toMatchObject({
      id: freshAlpha.id,
      members: expect.arrayContaining(['member-2']),
    })
  })
})

describe('GroupDetailsModal add member action', () => {
  // By label: the add dialog's own confirm button carries the same icon.
  const addMemberButton = (wrapper: Awaited<ReturnType<typeof mountModal>>) =>
    wrapper.findAll('button').some((button) => button.text() === 'Add Member')

  it('is offered to an administrator who is not in the group', async () => {
    const group: Group = { ...groupAlpha, owners: ['owner-2'], members: [] }
    const admin: User = { ...currentUser, roles: ['admin'] }
    const wrapper = await mountModal(new InMemoryGroupRepository().seed(group), group, {
      viewer: admin,
    })

    expect(addMemberButton(wrapper)).toBe(true)
  })

  it('is not offered to a plain member', async () => {
    const group: Group = { ...groupAlpha, owners: ['owner-2'], members: [USER_ID] }
    const wrapper = await mountModal(new InMemoryGroupRepository().seed(group), group)

    expect(addMemberButton(wrapper)).toBe(false)
  })
})

// Renders each suggestion through the component's own option template, and
// searches on demand.
const AutoCompleteStub = defineComponent({
  props: ['suggestions'],
  emits: ['complete'],
  setup(props, { slots, emit }) {
    return () =>
      h('div', [
        h('button', { 'data-testid': 'search', onClick: () => emit('complete', { query: 'Bob' }) }),
        ...(props.suggestions ?? []).map((option: unknown) =>
          h('div', { 'data-testid': 'suggestion' }, slots.option?.({ option })),
        ),
      ])
  },
})

describe('GroupDetailsModal member picker', () => {
  it('tells namesakes apart by their full email', async () => {
    const namesake = (id: string, email: string): User => ({
      ...currentUser,
      id,
      username: 'bob',
      name: 'Bob Durand',
      email,
      personalGroupId: null,
    })
    const repo = new InMemoryGroupRepository().seed(groupAlpha)
    const wrapper = await mountModal(repo, groupAlpha, {
      otherUsers: [
        namesake('bob-1', 'bob.durand@example.com'),
        namesake('bob-2', 'bob.durand@partner.example'),
      ],
      stubs: { AutoComplete: AutoCompleteStub },
    })

    await wrapper.find('[data-testid="search"]').trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 350))
    await flushPromises()

    const suggestions = wrapper.findAll('[data-testid="suggestion"]').map((s) => s.text())
    expect(suggestions).toEqual([
      expect.stringContaining('bob.durand@example.com'),
      expect.stringContaining('bob.durand@partner.example'),
    ])
  })
})
