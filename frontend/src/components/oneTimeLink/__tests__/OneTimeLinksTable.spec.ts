import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import OneTimeLinksTable from '@/components/oneTimeLink/OneTimeLinksTable.vue'
import type { AuditedOneTimeLink } from '@/domain/oneTimeLink/OneTimeLink'
import i18n from '@/i18n'

const t = i18n.global.t.bind(i18n.global)

const HOUR = 3_600_000

// Stands in for ConfirmationModal so the test can drive the confirm/cancel
// decision directly, exposing what the modal was asked to say.
const ConfirmationStub = defineComponent({
  props: { visible: Boolean, question: String, description: String },
  emits: ['update:visible', 'confirm'],
  setup(props, { emit }) {
    return () =>
      props.visible
        ? h('div', { 'data-testid': 'confirm' }, [
            h('div', { 'data-testid': 'confirm-question' }, props.question),
            h('div', { 'data-testid': 'confirm-description' }, props.description),
            h('button', { 'data-testid': 'confirm-yes', onClick: () => emit('confirm') }, 'yes'),
          ])
        : null
  },
})

function makeLink(overrides: Partial<AuditedOneTimeLink> = {}): AuditedOneTimeLink {
  const now = Date.now()
  return {
    id: 'link-1',
    passwordId: 'password-1',
    passwordName: 'Prod DB',
    createdByPrincipalId: 'alice',
    groupName: 'Platform team',
    createdByDisplayName: 'Alice Martin',
    createdAt: new Date(now - HOUR).toISOString(),
    expiresAt: new Date(now + HOUR).toISOString(),
    readAt: null,
    revokedAt: null,
    ...overrides,
  }
}

function mountTable(
  links: AuditedOneTimeLink[],
  showIssuer = false,
  missingPasswordLabel?: string,
) {
  return mount(OneTimeLinksTable, {
    props: { links, loading: false, showIssuer, missingPasswordLabel },
    global: { stubs: { ConfirmationModal: ConfirmationStub } },
  })
}

describe('OneTimeLinksTable', () => {
  it('says a link was revoked because its password changed', () => {
    const wrapper = mountTable([
      makeLink({ revokedAt: new Date().toISOString(), revocationReason: 'secret_changed' }),
    ])

    expect(wrapper.text()).toContain(t('common.oneTimeLinkStatus.revokedSecretChanged'))
  })

  it('renders a live link with its status and password', () => {
    const wrapper = mountTable([makeLink()])

    expect(wrapper.text()).toContain(t('common.oneTimeLinkStatus.active'))
    expect(wrapper.text()).toContain('Prod DB')
  })

  it('names a deleted password rather than showing an empty cell', () => {
    // The link outlives its password, so this row must still read sensibly.
    const wrapper = mountTable([makeLink({ passwordName: null })])

    expect(wrapper.text()).toContain(t('common.deletedPassword'))
  })

  it('lets the page name a missing password its own way', () => {
    // On your own links the name is also hidden once you lose access, so
    // "deleted" would not be true there.
    const wrapper = mountTable([makeLink({ passwordName: null })], false, 'unavailable password')

    expect(wrapper.text()).toContain('unavailable password')
    expect(wrapper.text()).not.toContain(t('common.deletedPassword'))
  })

  it('offers revoke only for links that can still be redeemed', () => {
    const wrapper = mountTable([
      makeLink({ id: 'live' }),
      makeLink({ id: 'spent', readAt: new Date().toISOString() }),
    ])

    expect(wrapper.find('[data-testid="revoke-live"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="revoke-spent"]').exists()).toBe(false)
  })

  it('asks for confirmation before emitting a revoke, never on the click alone', async () => {
    const wrapper = mountTable([makeLink({ id: 'live' })])

    await wrapper.find('[data-testid="revoke-live"]').trigger('click')
    // The click opens the prompt; nothing is revoked yet.
    expect(wrapper.emitted('revoke')).toBeUndefined()
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(true)

    await wrapper.find('[data-testid="confirm-yes"]').trigger('click')
    expect(wrapper.emitted('revoke')?.[0]?.[0]).toMatchObject({ id: 'live' })
  })

  it('names the password, group and creation time in the confirmation', async () => {
    const wrapper = mountTable([makeLink({ id: 'live', passwordName: 'Prod DB' })])

    await wrapper.find('[data-testid="revoke-live"]').trigger('click')

    expect(wrapper.find('[data-testid="confirm-question"]').text()).toContain('Prod DB')
    const description = wrapper.find('[data-testid="confirm-description"]').text()
    expect(description).toContain('Platform team')
    const createdPrefix = t('components.oneTimeLinksTable.revokeDescriptionCreated', {
      created: '',
    }).trim()
    expect(description).toMatch(new RegExp(`${createdPrefix} .*(hour|minute|second)`))
  })

  it('hides the issuer column unless asked, since the personal table has one issuer', () => {
    expect(mountTable([makeLink()]).text()).not.toContain('Alice Martin')
    expect(mountTable([makeLink()], true).text()).toContain('Alice Martin')
  })

  it('shows the owning group on both tables', () => {
    // Who else can already reach the secret is context you need even for your
    // own links, so it is not gated behind showIssuer.
    expect(mountTable([makeLink()]).text()).toContain('Platform team')
    expect(mountTable([makeLink()], true).text()).toContain('Platform team')
  })

  it('shows expiry as a duration, which cannot be misread as already past', () => {
    const wrapper = mountTable([makeLink()])

    expect(wrapper.text()).toMatch(/in \d+ (minute|hour|second)/)
  })

  it('translates the pagination summary once there are enough rows to paginate', () => {
    // The paginator (and its "Showing X to Y of Z" report) only renders
    // once there are more rows than fit on one page.
    const links = Array.from({ length: 11 }, (_, i) => makeLink({ id: `link-${i}` }))
    const wrapper = mountTable(links)

    // PrimeVue substitutes {first}/{last}/{totalRecords} itself — this
    // confirms our translated wording survives that substitution intact,
    // rather than regressing to the untranslated English default.
    expect(wrapper.text()).toContain(
      `${t('common.pagination.showing')} 1 ${t('common.pagination.to')} 10 ${t(
        'common.pagination.of',
      )} 11 ${t('components.oneTimeLinksTable.rowsNoun')}`,
    )
  })
})
