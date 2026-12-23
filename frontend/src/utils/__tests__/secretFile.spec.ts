import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  countLines,
  downloadSecretAsFile,
  isMultiline,
  secretFileBlob,
  secretFileMimeType,
  secretFileName,
} from '@/utils/secretFile'
import { bytesOf, captureDownloads, utf8 } from '@/test/captureDownloads'

// Shaped like a real profile: directives, a blank line, inline PEM blocks.
const OVPN_LINES = [
  'client',
  'dev tun',
  'remote vpn.example.com 1194 udp',
  '',
  '<ca>',
  '-----BEGIN CERTIFICATE-----',
  'MIIBszCCAVmgAwIBAgIUexampleexampleexampleexample0wCgYIKoZIzj0EAwIw',
  '-----END CERTIFICATE-----',
  '</ca>',
  '# é ü — non-ASCII comment',
]

describe('secretFileName', () => {
  it('keeps a name that already carries a known extension', () => {
    expect(secretFileName('alice.ovpn')).toBe('alice.ovpn')
    expect(secretFileName('VPN Alice Martin.ovpn')).toBe('VPN Alice Martin.ovpn')
    expect(secretFileName('server.pem')).toBe('server.pem')
    expect(secretFileName('id_ed25519.key')).toBe('id_ed25519.key')
    expect(secretFileName('notes.txt')).toBe('notes.txt')
    expect(secretFileName('wg0.conf')).toBe('wg0.conf')
    expect(secretFileName('service-account.json')).toBe('service-account.json')
  })

  it('writes a known extension in lower case', () => {
    expect(secretFileName('ALICE.OVPN')).toBe('ALICE.ovpn')
  })

  it('falls back to .txt when the name has no known extension', () => {
    expect(secretFileName('Gmail')).toBe('Gmail.txt')
    expect(secretFileName('Prod DB v1.2')).toBe('Prod DB v1.2.txt')
    // Never an extension the system would run or open in something else.
    expect(secretFileName('setup.exe')).toBe('setup.exe.txt')
    expect(secretFileName('page.html')).toBe('page.html.txt')
  })

  it('removes path separators and the characters a file system refuses', () => {
    expect(secretFileName('../../etc/passwd')).toBe('-..-etc-passwd.txt')
    expect(secretFileName('C:\\Users\\alice\\vpn.ovpn')).toBe('C--Users-alice-vpn.ovpn')
    expect(secretFileName('a/b\\c:d*e?f"g<h>i|j')).toBe('a-b-c-d-e-f-g-h-i-j.txt')
    expect(secretFileName('vpn/alice.ovpn')).not.toMatch(/[\\/]/)
  })

  it('removes control characters and direction overrides', () => {
    expect(secretFileName('ali\u0000ce\u0007.ovpn')).toBe('alice.ovpn')
    expect(secretFileName('line\r\nbreak\ttab')).toBe('linebreaktab.txt')
    // A right-to-left override makes a name display another extension than its own.
    expect(secretFileName('alice\u202Etxt.ovpn')).toBe('alicetxt.ovpn')
  })

  it('never yields a hidden, relative or empty name', () => {
    expect(secretFileName('.ovpn')).toBe('ovpn.txt')
    expect(secretFileName('..')).toBe('secret.txt')
    expect(secretFileName('   ')).toBe('secret.txt')
    expect(secretFileName('')).toBe('secret.txt')
    expect(secretFileName('trailing dot. ')).toBe('trailing dot.txt')
  })

  it('collapses runs of white space', () => {
    expect(secretFileName('  VPN   Alice  .ovpn')).toBe('VPN Alice.ovpn')
  })

  it('caps the length while keeping the extension', () => {
    const name = secretFileName(`${'a'.repeat(300)}.ovpn`)
    expect(name).toHaveLength(100)
    expect(name.endsWith('.ovpn')).toBe(true)
  })
})

describe('secretFileMimeType', () => {
  it('announces an OpenVPN profile for .ovpn, so the phone offers OpenVPN Connect', () => {
    expect(secretFileMimeType('alice.ovpn')).toBe('application/x-openvpn-profile')
  })

  it('announces plain UTF-8 text for everything else', () => {
    expect(secretFileMimeType('server.pem')).toBe('text/plain;charset=utf-8')
    expect(secretFileMimeType('Gmail.txt')).toBe('text/plain;charset=utf-8')
    expect(secretFileMimeType('config.json')).toBe('text/plain;charset=utf-8')
  })
})

describe('secretFileBlob', () => {
  it.each([
    ['LF line endings', OVPN_LINES.join('\n')],
    ['LF line endings and a final newline', OVPN_LINES.join('\n') + '\n'],
    ['CRLF line endings', OVPN_LINES.join('\r\n')],
    ['CRLF line endings and a final newline', OVPN_LINES.join('\r\n') + '\r\n'],
    ['mixed line endings', 'a\r\nb\nc\rd\n\n'],
    ['leading and trailing white space', '  \t value \n\n  '],
    ['a single-line password', 'p@ss w0rd•é'],
  ])('holds the exact bytes of a value with %s', async (_label, value) => {
    const bytes = await bytesOf(secretFileBlob(value, 'alice.ovpn'))

    expect(bytes).toEqual(utf8(value))
  })

  it('writes every line ending as it was given, byte for byte', async () => {
    expect(await bytesOf(secretFileBlob('a\r\nb\n', 'x.txt'))).toEqual([97, 13, 10, 98, 10])
    expect(await bytesOf(secretFileBlob('a\nb', 'x.txt'))).toEqual([97, 10, 98])
  })

  it('does not prepend a byte-order mark', async () => {
    const bytes = await bytesOf(secretFileBlob('é', 'x.txt'))

    expect(bytes).toEqual([0xc3, 0xa9])
  })

  it('has the size of the value in UTF-8', () => {
    const value = OVPN_LINES.join('\r\n') + '\r\n'
    expect(secretFileBlob(value, 'alice.ovpn').size).toBe(utf8(value).length)
  })

  it('carries the media type of the file name', () => {
    expect(secretFileBlob('x', 'alice.ovpn').type).toBe('application/x-openvpn-profile')
    expect(secretFileBlob('x', 'Gmail.txt').type).toBe('text/plain;charset=utf-8')
  })
})

describe('downloadSecretAsFile', () => {
  let capture: ReturnType<typeof captureDownloads>

  beforeEach(() => {
    vi.useFakeTimers()
    capture = captureDownloads()
  })

  afterEach(() => {
    capture.restore()
    vi.useRealTimers()
  })

  it('clicks a download anchor named after the entry, holding the exact value', async () => {
    const value = OVPN_LINES.join('\r\n') + '\r\n'

    const fileName = downloadSecretAsFile('VPN Alice.ovpn', value)

    expect(fileName).toBe('VPN Alice.ovpn')
    expect(capture.downloads).toHaveLength(1)
    const [download] = capture.downloads
    expect(download.fileName).toBe('VPN Alice.ovpn')
    expect(download.blob.type).toBe('application/x-openvpn-profile')
    // Reading a blob settles on a real timer.
    vi.useRealTimers()
    expect(await bytesOf(download.blob)).toEqual(utf8(value))
  })

  it('attaches the anchor for the click and leaves nothing behind', () => {
    downloadSecretAsFile('Gmail', 'secret')

    expect(capture.downloads[0].attached).toBe(true)
    expect(document.querySelector('a[download]')).toBeNull()
  })

  it('frees the object URL, but only once the browser had time to read it', () => {
    downloadSecretAsFile('Gmail', 'secret')

    // Revoking in the same tick cancels the download on Safari.
    expect(capture.revoked).toEqual([])

    vi.runAllTimers()
    expect(capture.revoked).toEqual([capture.downloads[0].url])
  })

  it('frees the object URL and removes the anchor even when the click throws', () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('blocked')
    })

    expect(() => downloadSecretAsFile('Gmail', 'secret')).toThrow('blocked')

    expect(document.querySelector('a[download]')).toBeNull()
    vi.runAllTimers()
    expect(capture.revoked).toHaveLength(1)
  })
})

describe('countLines / isMultiline', () => {
  it('counts lines whatever the line ending', () => {
    expect(countLines('a\nb\nc')).toBe(3)
    expect(countLines('a\r\nb\r\nc')).toBe(3)
    expect(countLines('a\rb')).toBe(2)
  })

  it('does not count a final line break as one more line', () => {
    expect(countLines('a\nb\n')).toBe(2)
    expect(countLines('a\r\nb\r\n')).toBe(2)
    expect(countLines('a\n')).toBe(1)
  })

  it('counts blank lines in the middle', () => {
    expect(countLines('a\n\nb')).toBe(3)
  })

  it('counts nothing for an empty value', () => {
    expect(countLines('')).toBe(0)
  })

  it('tells a multi-line value from a password', () => {
    expect(isMultiline('a\nb')).toBe(true)
    expect(isMultiline('just-a-password')).toBe(false)
    // A stray final newline does not make a password a file.
    expect(isMultiline('just-a-password\n')).toBe(false)
    expect(isMultiline('')).toBe(false)
    expect(isMultiline(null)).toBe(false)
  })
})
