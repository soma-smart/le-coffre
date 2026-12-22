import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import PasswordActivityPanel from '@/components/passwords/PasswordActivityPanel.vue'
import { CONTAINER_KEY } from '@/plugins/container'
import { InMemoryPasswordRepository } from '@/infrastructure/in_memory/InMemoryPasswordRepository'
import type { Password } from '@/domain/password/Password'
import { createTestContext } from '@/test/componentTestHelpers'
import i18n from '@/i18n'

const t = i18n.global.t.bind(i18n.global)

const password: Password = {
  id: 'pwd-1',
  name: 'Gmail',
  folder: 'Mail',
  groupId: 'g',
  createdAt: '2024-01-01T00:00:00Z',
  lastUpdatedAt: '2024-02-01T00:00:00Z',
  canRead: true,
  canWrite: true,
  login: null,
  url: null,
  accessibleGroupIds: ['g'],
  accessExpiresAt: null,
}

describe('PasswordActivityPanel', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows an opened one-time link as read by an anonymous recipient, not by its issuer', async () => {
    const repo = new InMemoryPasswordRepository().seed(password)
    repo.addEvent('pwd-1', {
      eventId: 'e1',
      eventType: 'OneTimeLinkReadEvent',
      occurredOn: new Date().toISOString(),
      actorPrincipalId: 'u',
      actor: { kind: 'user', displayName: 'alice@example.com' },
      eventData: { linkId: 'l1', actor: 'anonymous' },
    })
    const { pinia, container } = createTestContext({ passwordRepository: repo })

    const wrapper = mount(PasswordActivityPanel, {
      props: { passwordId: 'pwd-1' },
      global: { plugins: [pinia], provide: { [CONTAINER_KEY as symbol]: container } },
    })
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()

    expect(wrapper.text()).toContain(t('common.eventTypes.OneTimeLinkReadEvent'))
    expect(wrapper.find('[data-testid="event-actor"]').text()).toBe(t('common.anonymousRecipient'))
    expect(wrapper.text()).not.toContain('alice@example.com')
  })
})
