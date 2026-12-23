import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import type { Pinia } from 'pinia'
import PasswordDetailPane from '@/components/passwords/PasswordDetailPane.vue'
import type { Container } from '@/container'
import { CONTAINER_KEY } from '@/plugins/container'
import { InMemoryPasswordRepository } from '@/infrastructure/in_memory/InMemoryPasswordRepository'
import type { Password } from '@/domain/password/Password'
import { PasswordDomainError } from '@/domain/password/errors'
import { VaultLockedError } from '@/domain/vault/errors'
import { bytesOf, captureDownloads, utf8 } from '@/test/captureDownloads'
import { createTestContext } from '@/test/componentTestHelpers'
import { useGroupsStore } from '@/stores/groups'
import { useUserStore } from '@/stores/user'

// The reveal/copy/delete handlers surface failures through PrimeVue toasts,
// and delete goes through a confirm dialog — capture both through module
// mocks so the test can drive them without rendering the real overlays.
const { toastAdd } = vi.hoisted(() => ({ toastAdd: vi.fn() }))
vi.mock('primevue/usetoast', () => ({ useToast: () => ({ add: toastAdd }) }))

const { confirmRequire } = vi.hoisted(() => ({ confirmRequire: vi.fn() }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: confirmRequire }) }))

const samplePassword: Password = {
  id: 'pwd-1',
  name: 'Gmail',
  folder: 'Mail',
  groupId: 'group-personal',
  createdAt: '2024-01-01T00:00:00Z',
  lastUpdatedAt: '2024-01-02T00:00:00Z',
  canRead: true,
  canWrite: true,
  login: 'alice@example.com',
  url: 'https://mail.google.com',
  accessibleGroupIds: ['group-personal'],
  accessExpiresAt: null,
}

function mountPane(
  container: Container,
  pinia: Pinia,
  props: { password: Password | null; contextGroupId?: string | null } = {
    password: samplePassword,
    contextGroupId: 'group-personal',
  },
) {
  return mount(PasswordDetailPane, {
    props,
    global: { plugins: [pinia], provide: { [CONTAINER_KEY as symbol]: container } },
  })
}

describe('PasswordDetailPane', () => {
  let repo: InMemoryPasswordRepository
  let pinia: Pinia
  let container: Container

  beforeEach(() => {
    toastAdd.mockClear()
    confirmRequire.mockClear()
    repo = new InMemoryPasswordRepository().seed(samplePassword, 'super-secret')
    ;({ pinia, container } = createTestContext({ passwordRepository: repo }))
  })

  it('shows a placeholder when nothing is selected', () => {
    const wrapper = mountPane(container, pinia, { password: null })
    expect(wrapper.text()).toContain('Select a password to view its details.')
  })

  it('renders the password name and masked secret by default', () => {
    const wrapper = mountPane(container, pinia)
    expect(wrapper.text()).toContain('Gmail')
    expect(wrapper.text()).toContain('••••••••')
    expect(wrapper.text()).not.toContain('super-secret')
  })

  it('reveals the decrypted secret through GetPasswordUseCase when the eye button is clicked', async () => {
    const spy = vi.spyOn(repo, 'getDecryptedValue')
    const wrapper = mountPane(container, pinia)

    const revealButton = wrapper.find('button[aria-label="Show password"]')
    expect(revealButton.exists()).toBe(true)
    await revealButton.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('super-secret')
    expect(spy).toHaveBeenCalledTimes(1)

    // Toggling hide/show again reuses the cached value — no second fetch.
    await revealButton.trigger('click')
    await revealButton.trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('shows an error toast and keeps the secret masked on a non-vault failure', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      repo.getDecryptedValue = async () => {
        throw new PasswordDomainError('boom')
      }
      const wrapper = mountPane(container, pinia)

      await wrapper.find('button[aria-label="Show password"]').trigger('click')
      await flushPromises()

      expect(wrapper.text()).not.toContain('super-secret')
      expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'error' }))
    } finally {
      consoleError.mockRestore()
    }
  })

  it('suppresses the duplicate toast when the vault is locked (503 → VaultLockedError)', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      repo.getDecryptedValue = async () => {
        throw new VaultLockedError()
      }
      const wrapper = mountPane(container, pinia)

      await wrapper.find('button[aria-label="Show password"]').trigger('click')
      await flushPromises()

      expect(wrapper.text()).not.toContain('super-secret')
      expect(toastAdd).not.toHaveBeenCalledWith(expect.objectContaining({ severity: 'error' }))
    } finally {
      consoleError.mockRestore()
    }
  })

  it('re-masks and re-fetches when switching to a different selected password', async () => {
    const otherPassword: Password = { ...samplePassword, id: 'pwd-2', name: 'GitHub' }
    repo.seed(otherPassword, 'other-secret')
    const spy = vi.spyOn(repo, 'getDecryptedValue')

    const wrapper = mountPane(container, pinia)
    await wrapper.find('button[aria-label="Show password"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('super-secret')

    await wrapper.setProps({ password: otherPassword })
    expect(wrapper.text()).not.toContain('super-secret')
    expect(wrapper.text()).toContain('••••••••')

    await wrapper.find('button[aria-label="Show password"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('other-secret')
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('shows no expiry badge when the viewer owns the password', () => {
    const wrapper = mountPane(container, pinia)
    expect(wrapper.find('[data-testid="access-expiry"]').exists()).toBe(false)
  })

  it("counts down the viewer's own access when it is time-limited", () => {
    const wrapper = mountPane(container, pinia, {
      password: {
        ...samplePassword,
        accessExpiresAt: new Date(Date.now() + 3_600_000).toISOString(),
      },
      contextGroupId: 'group-personal',
    })
    expect(wrapper.get('[data-testid="access-expiry"]').text()).toContain('Expires')
  })

  it('says the access expired once the deadline has passed', () => {
    const wrapper = mountPane(container, pinia, {
      password: {
        ...samplePassword,
        accessExpiresAt: new Date(Date.now() - 3_600_000).toISOString(),
      },
      contextGroupId: 'group-personal',
    })
    expect(wrapper.get('[data-testid="access-expiry"]').text()).toContain('Access expired')
  })

  it('disables read actions when the viewer cannot read the password', () => {
    const wrapper = mountPane(container, pinia, {
      password: { ...samplePassword, canRead: false, canWrite: false },
      contextGroupId: 'group-personal',
    })
    const revealButton = wrapper.get('button[aria-label="Show password"]')
    expect(revealButton.attributes('disabled')).toBeDefined()
  })

  it('copies the identifier an automation reads the secret by, even without read access', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mountPane(container, pinia, {
      password: { ...samplePassword, canRead: false, canWrite: false },
      contextGroupId: 'group-personal',
    })

    expect(wrapper.get('[data-testid="password-id"]').text()).toBe('pwd-1')
    await wrapper.get('button[aria-label="Copy identifier"]').trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledWith('pwd-1')
    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'success' }))
  })

  it('disables write actions (edit/delete/one-time-link) when the viewer lacks write access', () => {
    const wrapper = mountPane(container, pinia, {
      password: { ...samplePassword, canWrite: false },
      contextGroupId: 'group-personal',
    })
    expect(wrapper.get('button[aria-label="Edit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button[aria-label="Delete"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button[aria-label="One-time link"]').attributes('disabled')).toBeDefined()
  })

  it('disables write actions when the context group is not the owning group, even with canWrite true', () => {
    const wrapper = mountPane(container, pinia, {
      password: samplePassword,
      contextGroupId: 'some-other-group',
    })
    expect(wrapper.get('button[aria-label="Edit"]').attributes('disabled')).toBeDefined()
  })

  it('emits "edit"/"oneTimeLink" with the password when their buttons are clicked', async () => {
    const wrapper = mountPane(container, pinia)
    await wrapper.get('button[aria-label="Edit"]').trigger('click')
    await wrapper.get('button[aria-label="One-time link"]').trigger('click')

    expect(wrapper.emitted('edit')?.[0]).toEqual([samplePassword])
    expect(wrapper.emitted('oneTimeLink')?.[0]).toEqual([samplePassword])
  })

  it('forwards PasswordActivityPanel\'s "viewAll" as "history" with the password', async () => {
    const wrapper = mountPane(container, pinia)
    await wrapper.findComponent({ name: 'PasswordActivityPanel' }).vm.$emit('viewAll')

    expect(wrapper.emitted('history')?.[0]).toEqual([samplePassword])
  })

  it('deletes through the use case and emits "deleted" once the confirmation is accepted', async () => {
    const deleteSpy = vi.spyOn(repo, 'delete')
    const wrapper = mountPane(container, pinia)

    await wrapper.get('button[aria-label="Delete"]').trigger('click')
    expect(confirmRequire).toHaveBeenCalledTimes(1)

    const { accept } = confirmRequire.mock.calls[0][0]
    await accept()
    await flushPromises()

    expect(deleteSpy).toHaveBeenCalledWith('pwd-1')
    expect(wrapper.emitted('deleted')).toHaveLength(1)
    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'success' }))
  })
})

describe('PasswordDetailPane, for a secret that is a file', () => {
  // A VPN profile: several lines, CRLF endings, a final newline.
  const PROFILE =
    ['client', 'remote vpn.example.com 1194', '<ca>', 'MIIB', '</ca>'].join('\r\n') + '\r\n'
  const profile: Password = { ...samplePassword, id: 'pwd-vpn', name: 'VPN Alice.ovpn' }
  let repo: InMemoryPasswordRepository
  let pinia: Pinia
  let container: Container
  let capture: ReturnType<typeof captureDownloads>

  beforeEach(() => {
    toastAdd.mockClear()
    repo = new InMemoryPasswordRepository()
      .seed(samplePassword, 'super-secret')
      .seed(profile, PROFILE)
    ;({ pinia, container } = createTestContext({ passwordRepository: repo }))
    capture = captureDownloads()
  })

  afterEach(() => {
    capture.restore()
  })

  const download = (wrapper: ReturnType<typeof mountPane>) =>
    wrapper.get('[data-testid="download-password"]')

  it('downloads the stored value byte for byte, named after the entry', async () => {
    const wrapper = mountPane(container, pinia, { password: profile })

    await download(wrapper).trigger('click')
    await flushPromises()

    expect(capture.downloads).toHaveLength(1)
    expect(capture.downloads[0].fileName).toBe('VPN Alice.ovpn')
    expect(capture.downloads[0].blob.type).toBe('application/x-openvpn-profile')
    expect(await bytesOf(capture.downloads[0].blob)).toEqual(utf8(PROFILE))
    expect(toastAdd).toHaveBeenCalledWith(
      expect.objectContaining({ severity: 'success', detail: 'Saved as VPN Alice.ovpn' }),
    )
  })

  it('saves an ordinary password as a .txt file', async () => {
    const wrapper = mountPane(container, pinia)

    await download(wrapper).trigger('click')
    await flushPromises()

    expect(capture.downloads[0].fileName).toBe('Gmail.txt')
    expect(capture.downloads[0].blob.type).toBe('text/plain;charset=utf-8')
    expect(await bytesOf(capture.downloads[0].blob)).toEqual(utf8('super-secret'))
  })

  it('reads the value through the same use case as reveal and copy, once', async () => {
    const spy = vi.spyOn(repo, 'getDecryptedValue')
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mountPane(container, pinia, { password: profile })

    await download(wrapper).trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy).toHaveBeenCalledWith('pwd-vpn')

    // The value fetched for the download serves the copy and the reveal too.
    await wrapper.get('button[aria-label="Copy password"]').trigger('click')
    await wrapper.get('button[aria-label="Show password"]').trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('does not reveal the value on screen when downloading it', async () => {
    const wrapper = mountPane(container, pinia, { password: profile })

    await download(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('••••••••')
    expect(wrapper.text()).not.toContain('vpn.example.com')
  })

  it('is disabled for a viewer who cannot read the password', async () => {
    const spy = vi.spyOn(repo, 'getDecryptedValue')
    const wrapper = mountPane(container, pinia, {
      password: { ...profile, canRead: false, canWrite: false },
    })

    expect(download(wrapper).attributes('disabled')).toBeDefined()
    await download(wrapper).trigger('click')
    await flushPromises()

    expect(spy).not.toHaveBeenCalled()
    expect(capture.downloads).toEqual([])
  })

  it('downloads nothing and reports the failure when the value cannot be read', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      repo.getDecryptedValue = async () => {
        throw new PasswordDomainError('boom')
      }
      const wrapper = mountPane(container, pinia, { password: profile })

      await download(wrapper).trigger('click')
      await flushPromises()

      expect(capture.downloads).toEqual([])
      expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'error' }))
    } finally {
      consoleError.mockRestore()
    }
  })

  it('still copies the exact value, line endings included', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mountPane(container, pinia, { password: profile })

    await wrapper.get('button[aria-label="Copy password"]').trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledWith(PROFILE)
    expect(capture.downloads).toEqual([])
  })

  it('still copies an ordinary password as before', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mountPane(container, pinia)

    await wrapper.get('button[aria-label="Copy password"]').trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledWith('super-secret')
    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ severity: 'success' }))
  })

  it('summarises a revealed multi-line value instead of truncating it', async () => {
    const wrapper = mountPane(container, pinia, { password: profile })

    await wrapper.get('button[aria-label="Show password"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="password-multiline-summary"]').text()).toBe(
      'Value on 5 lines',
    )
    expect(wrapper.find('[data-testid="password-multiline-value"]').exists()).toBe(false)
  })

  it('unfolds the whole value on request, and folds it back when hidden', async () => {
    const wrapper = mountPane(container, pinia, { password: profile })
    await wrapper.get('button[aria-label="Show password"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="toggle-multiline-value"]').trigger('click')
    const unfolded = wrapper.get('[data-testid="password-multiline-value"]')
    expect(unfolded.element.tagName).toBe('PRE')
    expect(unfolded.element.textContent).toBe(PROFILE)

    await wrapper.get('button[aria-label="Hide password"]').trigger('click')
    expect(wrapper.find('[data-testid="password-multiline-value"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('••••••••')
    expect(wrapper.text()).not.toContain('vpn.example.com')
  })

  it('shows a single-line password on one line, with nothing to unfold', async () => {
    const wrapper = mountPane(container, pinia)

    await wrapper.get('button[aria-label="Show password"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('super-secret')
    expect(wrapper.find('[data-testid="password-multiline-summary"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="toggle-multiline-value"]').exists()).toBe(false)
  })
})

describe('PasswordDetailPane, for a share the viewer received', () => {
  const received: Password = {
    ...samplePassword,
    id: 'pwd-received',
    name: 'Unsolicited',
    groupId: 'someone-elses-group',
    canWrite: false,
    accessibleGroupIds: ['someone-elses-group', 'my-personal-group'],
  }
  let repo: InMemoryPasswordRepository
  let pinia: Pinia
  let container: Container

  beforeEach(() => {
    toastAdd.mockClear()
    confirmRequire.mockClear()
    repo = new InMemoryPasswordRepository().seed(received, 'secret')
    ;({ pinia, container } = createTestContext({ passwordRepository: repo }))
    useUserStore().currentUser = {
      id: 'bob',
      username: 'bob',
      email: 'bob@example.com',
      name: 'Bob',
      roles: [],
      personalGroupId: 'my-personal-group',
      isSso: false,
    }
    const groupsStore = useGroupsStore()
    groupsStore.groups = [
      {
        id: 'my-personal-group',
        name: 'Bob',
        isPersonal: true,
        userId: 'bob',
        owners: ['bob'],
        members: [],
      },
      {
        id: 'my-team',
        name: 'Team',
        isPersonal: false,
        userId: null,
        owners: ['bob'],
        members: ['bob'],
      },
    ]
  })

  const removeButton = (wrapper: ReturnType<typeof mountPane>) =>
    wrapper.find('[data-testid="remove-incoming-share"]')

  it('offers to remove the share next to the other actions', () => {
    const wrapper = mountPane(container, pinia, { password: received })

    expect(removeButton(wrapper).exists()).toBe(true)
  })

  it('does not offer it to the owners of the password', () => {
    const owned = { ...received, groupId: 'my-team', canWrite: true }
    const wrapper = mountPane(container, pinia, { password: owned })

    expect(removeButton(wrapper).exists()).toBe(false)
  })

  it('does not offer it when the share reached a group the viewer only belongs to', () => {
    useGroupsStore().groups = [
      {
        id: 'my-personal-group',
        name: 'Bob',
        isPersonal: true,
        userId: 'bob',
        owners: ['carol'],
        members: ['bob'],
      },
    ]
    const wrapper = mountPane(container, pinia, { password: received })

    expect(removeButton(wrapper).exists()).toBe(false)
  })

  it('removes the share once confirmed and tells the workspace', async () => {
    const wrapper = mountPane(container, pinia, { password: received })

    await removeButton(wrapper).trigger('click')
    const { accept } = confirmRequire.mock.calls[0][0]
    await accept()
    await flushPromises()

    const access = await repo.listAccess('pwd-received')
    expect(access.groups.map((group) => group.groupId)).not.toContain('my-personal-group')
    expect(wrapper.emitted('unshared')).toHaveLength(1)
  })

  it('opens the sharing dialog to choose when the share reached several of the viewer groups', async () => {
    const twice = {
      ...received,
      accessibleGroupIds: ['someone-elses-group', 'my-personal-group', 'my-team'],
    }
    const wrapper = mountPane(container, pinia, { password: twice })

    await removeButton(wrapper).trigger('click')

    expect(confirmRequire).not.toHaveBeenCalled()
    expect(wrapper.emitted('share')).toEqual([[twice]])
  })
})
