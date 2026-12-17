/**
 * Browser-extension pairing, as the presentation ring sees it.
 *
 * Pure TypeScript: no Vue, no SDK. The backend speaks snake_case; the adapter
 * translates at the boundary and everything above this line is camelCase.
 */

/** A pairing request awaiting the user's decision. */
export interface ExtensionPairingDetails {
  /**
   * The code the user must match against the one shown in their extension.
   * This is the whole anti-phishing ceremony: it is what lets someone tell
   * "my extension asked for this" from "some page asked for this".
   */
  userCode: string
  /**
   * Reported by the extension itself, so it is untrusted input. The approval
   * page must label it as such rather than present it as fact.
   */
  deviceName: string
  createdAt: Date
  /**
   * When this *request* stops being approvable, minutes away. Not the lifetime
   * of the credential it would create: the approval page states that one, and
   * showing this in its place understated the grant by a factor of thousands.
   */
  expiresAt: Date
  /**
   * The same deadline as a duration, measured by the server when the page
   * loaded the pairing. The countdown runs from this rather than from
   * `expiresAt` and the local clock: a clock a minute fast disabled Approve a
   * minute before the server would have refused it, and a slow one showed a
   * live button that then failed.
   */
  secondsLeft: number
  /** How long the credential itself would last, which is what is consented to. */
  accessLifetimeSeconds: number
  /** How long it lasts once approved with the other-address confirmation, wherever from. */
  otherAddressAccessLifetimeSeconds: number
  /**
   * The address the pairing was requested from. A foreign one is what gives
   * away a remote attacker who started it.
   */
  createdFromIp: string | null
  /**
   * Whether the request comes from the address this page is viewed from. When
   * it does not, approving needs the user to confirm they started it on
   * another machine, and `accessLifetimeSeconds` is shortened.
   */
  fromViewerAddress: boolean
  /** Already approved or denied. The page must not offer to decide again. */
  isResolved: boolean
}

/** One browser extension connected to the account. */
export interface ConnectedExtension {
  id: string
  deviceName: string | null
  expiresAt: Date | null
  lastUsedAt: Date | null
  /** False once expired or unused for too long. A disconnected extension is not listed at all. */
  isActive: boolean
}

/**
 * Sort for the connected-devices list: live entries first, then most recently
 * used. Someone scanning the list is looking for what still has access.
 */
export function sortConnectedExtensions(
  extensions: readonly ConnectedExtension[],
): ConnectedExtension[] {
  return [...extensions].sort((left, right) => {
    if (left.isActive !== right.isActive) return left.isActive ? -1 : 1
    return (right.lastUsedAt?.getTime() ?? 0) - (left.lastUsedAt?.getTime() ?? 0)
  })
}
