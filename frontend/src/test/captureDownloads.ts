import { vi } from 'vitest'

export interface CapturedDownload {
  /** The `download` attribute of the anchor that was clicked. */
  fileName: string
  /** The blob behind the anchor's object URL. */
  blob: Blob
  url: string
  /** Whether the anchor was in the document when clicked. */
  attached: boolean
}

/**
 * Stands in for the browser's "save this blob as a file": jsdom implements
 * neither object URLs nor downloads. Every click on an `<a download>` is
 * recorded with the blob it pointed at, so a test can read back the exact
 * bytes a user would have received.
 */
export function captureDownloads() {
  const downloads: CapturedDownload[] = []
  const blobs = new Map<string, Blob>()
  const revoked: string[] = []
  const original = { create: URL.createObjectURL, revoke: URL.revokeObjectURL }

  URL.createObjectURL = (blob: Blob | MediaSource) => {
    const url = `blob:test/${blobs.size + 1}`
    blobs.set(url, blob as Blob)
    return url
  }
  URL.revokeObjectURL = (url: string) => {
    revoked.push(url)
  }
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    const url = this.getAttribute('href') ?? ''
    const blob = blobs.get(url)
    if (!blob) return
    downloads.push({ fileName: this.download, blob, url, attached: this.isConnected })
  })

  return {
    downloads,
    revoked,
    restore() {
      click.mockRestore()
      URL.createObjectURL = original.create
      URL.revokeObjectURL = original.revoke
    },
  }
}

/** The raw bytes of a blob, as they would land on disk. */
export async function bytesOf(blob: Blob): Promise<number[]> {
  return Array.from(new Uint8Array(await blob.arrayBuffer()))
}

/** The UTF-8 bytes of a string, with no BOM and no line-ending conversion. */
export function utf8(value: string): number[] {
  return Array.from(new TextEncoder().encode(value))
}
