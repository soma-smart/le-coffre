import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import OneTimeLinkPage from '@/pages/OneTimeLinkPage.vue'
import { CONTAINER_KEY } from '@/plugins/container'
import { createTestContext } from '@/test/componentTestHelpers'
import { bytesOf, captureDownloads, utf8 } from '@/test/captureDownloads'
import { InMemoryOneTimeLinkRepository } from '@/infrastructure/in_memory/InMemoryOneTimeLinkRepository'
import i18n from '@/i18n'

const t = i18n.global.t.bind(i18n.global)

const SECRET = {
  name: 'Production database',
  password: 's3cret-value',
  login: 'dba',
  url: 'https://db.example.com',
}

function setFragment(fragment: string) {
  window.history.replaceState(null, '', `/one-time-link${fragment}`)
}

function mountPage(oneTimeLinkRepository: InMemoryOneTimeLinkRepository) {
  const { pinia, container } = createTestContext({ oneTimeLinkRepository })
  return mount(OneTimeLinkPage, {
    global: {
      plugins: [pinia],
      provide: { [CONTAINER_KEY as symbol]: container },
      stubs: { BlankLayout: { template: '<div><slot /></div>' } },
    },
  })
}

describe('OneTimeLinkPage', () => {
  beforeEach(() => {
    setFragment('')
  })

  it('does not reveal anything before the visitor asks', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.vm.$nextTick()

    // A link scanner or mail previewer loading this page must not spend the link.
    expect(wrapper.text()).not.toContain('s3cret-value')
  })

  it('shows the metadata once the visitor clicks, with the password still masked', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.find('[data-testid="revealed-secret"]').exists()).toBe(true),
    )

    expect(wrapper.text()).toContain('Production database')
    expect(wrapper.find('[data-testid="login-value"]').text()).toBe('dba')
    // Masked by default: the recipient often opens this with someone nearby.
    expect(wrapper.find('[data-testid="password-value"]').text()).not.toContain('s3cret-value')
  })

  it('unmasks the password only when the visitor asks for it', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.find('[data-testid="toggle-password"]').exists()).toBe(true),
    )

    await wrapper.find('[data-testid="toggle-password"]').trigger('click')

    expect(wrapper.find('[data-testid="password-value"]').text()).toBe('s3cret-value')
  })

  it('offers a copy button for the login as well as the password', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.find('[data-testid="copy-login"]').exists()).toBe(true))

    await wrapper.find('[data-testid="copy-login"]').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith('dba')

    // Copying the password does not require unmasking it first.
    await wrapper.find('[data-testid="copy-password"]').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith('s3cret-value')
  })

  it('drops the token from the address bar once it is spent', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.find('[data-testid="revealed-secret"]').exists()).toBe(true),
    )

    expect(window.location.hash).toBe('')
  })

  it('keeps the router history entry while scrubbing the address bar', async () => {
    // vue-router keeps its own entry in history.state (back, current,
    // position). The scrub used to replace it with null, which leaves the
    // router unable to tell where it is on the next back navigation.
    const routerState = { back: '/', current: '/one-time-link', position: 3 }
    window.history.replaceState(routerState, '', '/one-time-link#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.find('[data-testid="revealed-secret"]').exists()).toBe(true),
    )

    expect(window.location.hash).toBe('')
    expect(window.history.state).toEqual(routerState)
  })

  it('shows a neutral error for a spent or unknown token', async () => {
    setFragment('#unknown')

    const wrapper = mountPage(new InMemoryOneTimeLinkRepository())
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.text()).toContain('This link is invalid or has already been used'),
    )
  })

  it('tells the visitor the URL is incomplete when there is no fragment', async () => {
    setFragment('')

    const wrapper = mountPage(new InMemoryOneTimeLinkRepository())
    await wrapper.vm.$nextTick()

    // This string is one we author (unlike the domain error messages
    // elsewhere in this file, which stay in English regardless of locale).
    expect(wrapper.text()).toContain(t('pages.oneTimeLink.errors.incompleteLink'))
  })

  it('offers a copy button for the URL', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.find('[data-testid="copy-url"]').exists()).toBe(true))

    await wrapper.find('[data-testid="copy-url"]').trigger('click')

    expect(writeText).toHaveBeenLastCalledWith('https://db.example.com')
  })

  it('opens an http URL in a new tab, isolated from this page', async () => {
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: SECRET,
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.find('[data-testid="open-url"]').exists()).toBe(true))

    const link = wrapper.find('[data-testid="open-url"]')
    expect(link.attributes('href')).toBe('https://db.example.com/')
    expect(link.attributes('target')).toBe('_blank')
    // noopener stops the opened page reaching back via window.opener;
    // noreferrer keeps the vault's hostname out of the third party's logs.
    expect(link.attributes('rel')).toBe('noopener noreferrer')
  })

  it('refuses to turn a non-http URL into a link', async () => {
    // The URL is whatever an owner typed into the vault, rendered on a page
    // anyone can open. A javascript: target would execute on click.
    setFragment('#tok')
    const repository = new InMemoryOneTimeLinkRepository().seedSecret({
      token: 'tok',
      secret: { ...SECRET, url: 'javascript:alert(document.domain)' },
    })

    const wrapper = mountPage(repository)
    await wrapper.find('[data-testid="reveal-button"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.find('[data-testid="url-value"]').exists()).toBe(true))

    expect(wrapper.find('[data-testid="open-url"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="unsafe-url"]').exists()).toBe(true)
    expect(wrapper.html()).not.toContain('href="javascript:')
  })

  describe('when the secret is a file', () => {
    // A VPN profile: several lines, CRLF endings, a final newline.
    const PROFILE =
      ['client', 'remote vpn.example.com 1194', '<ca>', 'MIIB', '</ca>'].join('\r\n') + '\r\n'
    let capture: ReturnType<typeof captureDownloads>

    beforeEach(() => {
      capture = captureDownloads()
    })

    afterEach(() => {
      capture.restore()
    })

    async function reveal(secret: typeof SECRET) {
      setFragment('#tok')
      const repository = new InMemoryOneTimeLinkRepository().seedSecret({ token: 'tok', secret })
      const wrapper = mountPage(repository)
      await wrapper.find('[data-testid="reveal-button"]').trigger('click')
      await vi.waitFor(() =>
        expect(wrapper.find('[data-testid="download-password"]').exists()).toBe(true),
      )
      return wrapper
    }

    it('downloads the value byte for byte, named after the entry', async () => {
      const wrapper = await reveal({ ...SECRET, name: 'VPN Alice.ovpn', password: PROFILE })

      await wrapper.find('[data-testid="download-password"]').trigger('click')

      expect(capture.downloads).toHaveLength(1)
      expect(capture.downloads[0].fileName).toBe('VPN Alice.ovpn')
      expect(capture.downloads[0].blob.type).toBe('application/x-openvpn-profile')
      expect(await bytesOf(capture.downloads[0].blob)).toEqual(utf8(PROFILE))
    })

    it('downloads without unmasking, and without spending anything more', async () => {
      const repository = new InMemoryOneTimeLinkRepository().seedSecret({
        token: 'tok',
        secret: SECRET,
      })
      const consume = vi.spyOn(repository, 'consume')
      setFragment('#tok')
      const wrapper = mountPage(repository)
      await wrapper.find('[data-testid="reveal-button"]').trigger('click')
      await vi.waitFor(() =>
        expect(wrapper.find('[data-testid="download-password"]').exists()).toBe(true),
      )

      await wrapper.find('[data-testid="download-password"]').trigger('click')

      expect(capture.downloads[0].fileName).toBe('Production database.txt')
      expect(await bytesOf(capture.downloads[0].blob)).toEqual(utf8('s3cret-value'))
      expect(wrapper.find('[data-testid="password-value"]').text()).not.toContain('s3cret-value')
      expect(consume).toHaveBeenCalledTimes(1)
    })

    it('still copies the exact value, line endings included', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined)
      Object.assign(navigator, { clipboard: { writeText } })
      const wrapper = await reveal({ ...SECRET, name: 'VPN Alice.ovpn', password: PROFILE })

      await wrapper.find('[data-testid="copy-password"]').trigger('click')

      expect(writeText).toHaveBeenLastCalledWith(PROFILE)
      expect(capture.downloads).toEqual([])
    })

    it('says a multi-line value is better kept as a file, and shows it with its lines', async () => {
      const wrapper = await reveal({ ...SECRET, name: 'VPN Alice.ovpn', password: PROFILE })

      expect(wrapper.find('[data-testid="password-multiline-hint"]').text()).toContain('5 lines')
      // Masked by default, like any other secret.
      expect(wrapper.find('[data-testid="password-value"]').text()).toBe('••••••••')

      await wrapper.find('[data-testid="toggle-password"]').trigger('click')

      const value = wrapper.find('[data-testid="password-value"]')
      expect(value.element.tagName).toBe('PRE')
      expect(value.element.textContent).toBe(PROFILE)
    })

    it('shows no such hint for an ordinary password', async () => {
      const wrapper = await reveal(SECRET)

      expect(wrapper.find('[data-testid="password-multiline-hint"]').exists()).toBe(false)
    })
  })
})
