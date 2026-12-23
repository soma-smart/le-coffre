/**
 * Turning a stored secret into a file the browser saves.
 *
 * Some secrets are not passwords but small text files: a VPN profile, a key,
 * a certificate. Copying those through the clipboard is where they get damaged
 * (a mobile keyboard that trims, a note app that rewraps), so the value is
 * handed over as a file instead, byte for byte.
 */

/** Extensions kept as they are when the entry is named after its file. */
const KNOWN_EXTENSIONS = new Set([
  'ovpn',
  'pem',
  'key',
  'crt',
  'cer',
  'pub',
  'txt',
  'conf',
  'cfg',
  'ini',
  'env',
  'json',
  'yaml',
  'yml',
  'toml',
  'xml',
  'csv',
])

const FALLBACK_BASE_NAME = 'secret'
const DEFAULT_EXTENSION = 'txt'
const MAX_NAME_LENGTH = 100

// How long the object URL stays alive after the click. Revoking it in the same
// tick cancels the download on Safari (iOS in particular), which only starts
// reading the blob once its own download prompt has been answered.
const REVOKE_DELAY_MS = 60_000

const LINE_BREAK = /\r\n|\r|\n/g

function extensionOf(fileName: string): string | null {
  const match = /\.([a-z0-9]+)$/i.exec(fileName)
  return match ? match[1].toLowerCase() : null
}

/**
 * A file name derived from the entry's name, safe to hand to any file system:
 * no path separator, no control or invisible direction character, nothing
 * Windows refuses. A known extension is kept, anything else gets `.txt`.
 */
export function secretFileName(entryName: string): string {
  const cleaned = entryName
    .normalize('NFC')
    // Control characters, plus the bidirectional overrides that let a name
    // display one extension while carrying another.
    .replace(/[\p{Cc}\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu, '')
    .replace(/[\\/:*?"<>|]/g, '-')
    .replace(/\s+/g, ' ')
    // No leading dot (hidden file, `..`), no trailing dot or space (Windows).
    .replace(/^[.\s]+/, '')
    .replace(/[.\s]+$/, '')

  const extension = extensionOf(cleaned)
  const known = extension !== null && KNOWN_EXTENSIONS.has(extension)
  const suffix = `.${known ? extension : DEFAULT_EXTENSION}`
  const base = (known ? cleaned.slice(0, -suffix.length) : cleaned)
    .slice(0, MAX_NAME_LENGTH - suffix.length)
    .replace(/[.\s]+$/, '')

  return `${base || FALLBACK_BASE_NAME}${suffix}`
}

/** The media type announced for the file, from its (already sanitised) name. */
export function secretFileMimeType(fileName: string): string {
  return extensionOf(fileName) === 'ovpn'
    ? 'application/x-openvpn-profile'
    : 'text/plain;charset=utf-8'
}

/**
 * The value as a file body. A string part is encoded as UTF-8 without a BOM,
 * and line endings are left alone (`endings` defaults to `transparent`), so
 * the bytes are exactly those of the stored value.
 */
export function secretFileBlob(value: string, fileName: string): Blob {
  return new Blob([value], { type: secretFileMimeType(fileName) })
}

/**
 * Saves the value as a file through a temporary `<a download>`, which is the
 * one route that works in desktop browsers, Chrome on Android and Safari on
 * iOS alike. Returns the file name used.
 */
export function downloadSecretAsFile(entryName: string, value: string): string {
  const fileName = secretFileName(entryName)
  const url = URL.createObjectURL(secretFileBlob(value, fileName))

  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  link.rel = 'noopener'
  link.style.display = 'none'
  // Attached for the click: some browsers ignore a detached anchor.
  document.body.appendChild(link)
  try {
    link.click()
  } finally {
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), REVOKE_DELAY_MS)
  }
  return fileName
}

/** Number of lines in a value; a final line break does not open a new line. */
export function countLines(value: string): number {
  if (!value) return 0
  const breaks = value.match(LINE_BREAK)?.length ?? 0
  return /[\r\n]$/.test(value) ? breaks : breaks + 1
}

/** Whether the value spans more than one line. */
export function isMultiline(value: string | null | undefined): boolean {
  return !!value && countLines(value) > 1
}
