import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import type { Pinia } from 'pinia'
import CreatePasswordModal from '@/components/modals/CreatePasswordModal.vue'
import type { Container } from '@/container'
import { CONTAINER_KEY } from '@/plugins/container'
import { InMemoryOneTimeLinkRepository } from '@/infrastructure/in_memory/InMemoryOneTimeLinkRepository'
import { InMemoryPasswordRepository } from '@/infrastructure/in_memory/InMemoryPasswordRepository'
import { useGroupsStore } from '@/stores/groups'
import { createTestContext } from '@/test/componentTestHelpers'
import i18n from '@/i18n'

const t = i18n.global.t.bind(i18n.global)

// Pass-through stub so Dialog doesn't teleport to document.body, which
// would make findAll() miss the form. The body still renders in place.
const DialogStub = defineComponent({
  props: ['visible'],
  setup(_, { slots }) {
    return () => h('div', { class: 'dialog-stub' }, [slots.default?.(), slots.footer?.()])
  },
})

const personalGroup = {
  id: 'group-personal',
  name: 'Personal',
  isPersonal: true,
  userId: 'user-1',
  owners: ['user-1'],
  members: [],
}

describe('CreatePasswordModal', () => {
  let repo: InMemoryPasswordRepository
  let linkRepo: InMemoryOneTimeLinkRepository
  let pinia: Pinia
  let container: Container

  beforeEach(() => {
    repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-new')
    linkRepo = new InMemoryOneTimeLinkRepository()
    ;({ pinia, container } = createTestContext({
      passwordRepository: repo,
      oneTimeLinkRepository: linkRepo,
    }))

    // Seed BOTH `groups` and `userPersonalGroup` — the modal's
    // `groupsForPasswordCreation` computed reads the filtered refs, not
    // the raw `groups` array, so seeding just `groups` isn't enough to
    // make resolveDefaultGroupId() return a non-empty id.
    const groupsStore = useGroupsStore()
    groupsStore.groups = [personalGroup]
    groupsStore.userPersonalGroup = personalGroup
    // Stub the async fetcher — without this, the modal's onMounted +
    // watch(visible) fire fetchAllGroups(true) against the SDK,
    // clobbering the seed on failure.
    groupsStore.fetchAllGroups = vi.fn(async () => {})
  })

  it('creates a password through the use case when the form is submitted', async () => {
    const wrapper = mount(CreatePasswordModal, {
      props: { visible: true, editPassword: null, defaultGroupId: 'group-personal' },
      global: {
        plugins: [pinia],
        provide: { [CONTAINER_KEY as symbol]: container },
        stubs: { Dialog: DialogStub },
      },
    })
    // Let onMounted + watch(visible) callbacks settle before filling the form.
    await flushPromises()

    // Target by id — `findAll('input')` returns the Select's hidden
    // input + AutoComplete's input in among our InputText fields, so
    // positional access is fragile.
    await wrapper.find('input#password-name').setValue('Gmail')
    await wrapper.find('input#password-value').setValue('super-secret')

    const createLabel = t('common.create')
    const submit = wrapper.findAll('button').find((b) => b.text().trim() === createLabel)
    expect(submit, 'expected a Create button in the footer').toBeTruthy()

    await submit!.trigger('click')
    await flushPromises()

    const stored = await repo.list()
    expect(stored).toHaveLength(1)
    expect(stored[0]).toMatchObject({ id: 'pwd-new', name: 'Gmail', groupId: 'group-personal' })
  })

  describe('editing a password with live one-time links', () => {
    const HOUR = 3_600_000

    async function mountEditing() {
      await repo.create({ name: 'Prod DB', password: 'old', groupId: 'group-personal' })
      const [password] = await repo.list()
      const wrapper = mount(CreatePasswordModal, {
        props: { visible: true, editPassword: password, defaultGroupId: null },
        global: {
          plugins: [pinia],
          provide: { [CONTAINER_KEY as symbol]: container },
          stubs: { Dialog: DialogStub },
        },
      })
      await flushPromises()
      return wrapper
    }

    function seedActiveLink() {
      linkRepo.seed({
        id: 'link-1',
        passwordId: 'pwd-new',
        createdByPrincipalId: 'user-1',
        createdAt: new Date(Date.now() - HOUR).toISOString(),
        expiresAt: new Date(Date.now() + HOUR).toISOString(),
        readAt: null,
        revokedAt: null,
      })
    }

    async function submit(wrapper: Awaited<ReturnType<typeof mountEditing>>) {
      const updateLabel = t('common.update')
      await wrapper
        .findAll('button')
        .find((b) => b.text().trim() === updateLabel)!
        .trigger('click')
      await flushPromises()
    }

    it('warns only once a new secret is typed', async () => {
      seedActiveLink()
      const wrapper = await mountEditing()

      expect(wrapper.find('[data-testid="one-time-links-warning"]').exists()).toBe(false)

      await wrapper.find('input#password-value').setValue('new-secret')

      const warning = wrapper.find('[data-testid="one-time-links-warning"]')
      expect(warning.exists()).toBe(true)
      expect(warning.text()).toContain(
        t('components.createPasswordModal.activeLinksWarning', { count: 1 }, 1),
      )
    })

    it('stays quiet when the password has no live link', async () => {
      const wrapper = await mountEditing()

      await wrapper.find('input#password-value').setValue('new-secret')

      expect(wrapper.find('[data-testid="one-time-links-warning"]').exists()).toBe(false)
    })

    it('revokes the links by default', async () => {
      seedActiveLink()
      const wrapper = await mountEditing()
      const update = vi.spyOn(repo, 'update')

      await wrapper.find('input#password-value').setValue('new-secret')
      await submit(wrapper)

      expect(update.mock.calls[0][0].keepOneTimeLinks).toBe(false)
    })

    it('keeps the ticked box while the group refresh is still running', async () => {
      seedActiveLink()
      await repo.create({ name: 'Prod DB', password: 'old', groupId: 'group-personal' })
      const [password] = await repo.list()
      const groupsStore = useGroupsStore()
      const wrapper = mount(CreatePasswordModal, {
        props: { visible: false, editPassword: null, defaultGroupId: null },
        global: {
          plugins: [pinia],
          provide: { [CONTAINER_KEY as symbol]: container },
          stubs: { Dialog: DialogStub },
        },
      })
      await flushPromises()
      let finishGroupRefresh = () => {}
      groupsStore.fetchAllGroups = vi.fn(
        () => new Promise<void>((resolve) => (finishGroupRefresh = resolve)),
      )
      const update = vi.spyOn(repo, 'update')

      await wrapper.setProps({ visible: true, editPassword: password })
      await flushPromises()
      await wrapper.find('input#password-value').setValue('new-secret')
      await wrapper.find('input#keep-one-time-links').setValue(true)
      finishGroupRefresh()
      await flushPromises()
      await submit(wrapper)

      expect(update.mock.calls[0][0].keepOneTimeLinks).toBe(true)
    })

    it('ignores a count that arrives after the modal was reopened', async () => {
      seedActiveLink()
      const listForPassword = linkRepo.listForPassword.bind(linkRepo)
      let finishFirstCount = () => {}
      vi.spyOn(linkRepo, 'listForPassword').mockImplementationOnce(async (...args) => {
        const page = await listForPassword(...args)
        await new Promise<void>((resolve) => (finishFirstCount = resolve))
        return { ...page, active: 0 }
      })
      const wrapper = await mountEditing()

      await wrapper.setProps({ visible: false })
      await wrapper.setProps({ visible: true })
      await flushPromises()
      finishFirstCount()
      await flushPromises()
      await wrapper.find('input#password-value').setValue('new-secret')

      expect(wrapper.find('[data-testid="one-time-links-warning"]').exists()).toBe(true)
    })

    it('keeps the links when the box is ticked', async () => {
      seedActiveLink()
      const wrapper = await mountEditing()
      const update = vi.spyOn(repo, 'update')

      await wrapper.find('input#password-value').setValue('new-secret')
      await wrapper.find('input#keep-one-time-links').setValue(true)
      await submit(wrapper)

      expect(update.mock.calls[0][0].keepOneTimeLinks).toBe(true)
    })
  })
})
