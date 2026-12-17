import {
  approveExtensionPairingExtensionPairingUserCodeApprovePost,
  denyExtensionPairingExtensionPairingUserCodeDenyPost,
  getExtensionPairingExtensionPairingUserCodeGet,
  listExtensionTokensExtensionTokensGet,
  revokeAllExtensionTokensExtensionTokensDelete,
  revokeAllExtensionTokensForUserAdminUsersUserIdExtensionTokensDelete,
  revokeExtensionTokenExtensionTokensTokenIdDelete,
} from '@/client/sdk.gen'
import type { ExtensionGateway } from '@/application/ports/ExtensionGateway'
import type { ConnectedExtension, ExtensionPairingDetails } from '@/domain/extension/Extension'
import {
  ConnectedExtensionNotFoundError,
  ExtensionDomainError,
  ExtensionPairingUnavailableError,
  PairingFromAnotherAddressError,
  ExtensionServerError,
  ExtensionSessionLostError,
  TooManyConnectedExtensionsError,
} from '@/domain/extension/errors'

/**
 * Backend adapter for ExtensionGateway, and the only @/client touchpoint for
 * the extension feature. Translates snake_case DTOs to camelCase domain types
 * and HTTP status to domain errors at the boundary.
 */
export class BackendExtensionGateway implements ExtensionGateway {
  async getPairing(userCode: string): Promise<ExtensionPairingDetails> {
    const response = await getExtensionPairingExtensionPairingUserCodeGet({
      path: { user_code: userCode },
    })

    if (response.error || !response.data) {
      // 404 and 400 alike: the backend deliberately refuses to say which,
      // so neither does this.
      throw new ExtensionPairingUnavailableError(extractDetail(response.error) ?? undefined)
    }

    return {
      userCode: response.data.user_code,
      deviceName: response.data.device_name,
      createdAt: new Date(response.data.created_at),
      expiresAt: new Date(response.data.expires_at),
      secondsLeft: response.data.seconds_left,
      accessLifetimeSeconds: response.data.access_lifetime_seconds,
      otherAddressAccessLifetimeSeconds: response.data.other_address_access_lifetime_seconds,
      createdFromIp: response.data.created_from_ip ?? null,
      fromViewerAddress: response.data.from_viewer_address,
      isResolved: response.data.is_resolved,
    }
  }

  async approvePairing(userCode: string, confirmOtherAddress: boolean): Promise<void> {
    const response = await approveExtensionPairingExtensionPairingUserCodeApprovePost({
      path: { user_code: userCode },
      body: { confirm_other_address: confirmOtherAddress },
    })

    if (response.error) {
      if (response.response?.status === 409) {
        throw new TooManyConnectedExtensionsError(extractDetail(response.error) ?? undefined)
      }
      if (response.response?.status === 428) {
        throw new PairingFromAnotherAddressError(extractDetail(response.error) ?? undefined)
      }
      throw toDecisionError(response.response?.status, response.error)
    }
  }

  async denyPairing(userCode: string): Promise<void> {
    const response = await denyExtensionPairingExtensionPairingUserCodeDenyPost({
      path: { user_code: userCode },
    })

    if (response.error) {
      throw toDecisionError(response.response?.status, response.error)
    }
  }

  async listConnectedExtensions(): Promise<ConnectedExtension[]> {
    const response = await listExtensionTokensExtensionTokensGet()

    if (response.error || !response.data) {
      throw new ExtensionDomainError(
        extractDetail(response.error) ?? 'Failed to load connected extensions',
      )
    }

    return response.data.tokens.map((token) => ({
      id: token.id,
      deviceName: token.device_name ?? null,
      expiresAt: token.expires_at ? new Date(token.expires_at) : null,
      lastUsedAt: token.last_used_at ? new Date(token.last_used_at) : null,
      isActive: token.is_active,
    }))
  }

  async disconnectExtension(extensionId: string): Promise<void> {
    const response = await revokeExtensionTokenExtensionTokensTokenIdDelete({
      path: { token_id: extensionId },
    })

    if (response.error) {
      if (response.response?.status === 404) {
        throw new ConnectedExtensionNotFoundError(extractDetail(response.error) ?? undefined)
      }
      throw new ExtensionDomainError(
        extractDetail(response.error) ?? 'Failed to disconnect the extension',
      )
    }
  }

  async disconnectAllExtensions(): Promise<number> {
    const response = await revokeAllExtensionTokensExtensionTokensDelete()

    if (response.error || !response.data) {
      throw new ExtensionDomainError(
        extractDetail(response.error) ?? 'Failed to disconnect the extensions',
      )
    }

    return response.data.revoked_count
  }

  async disconnectAllExtensionsOfUser(userId: string): Promise<number> {
    const response = await revokeAllExtensionTokensForUserAdminUsersUserIdExtensionTokensDelete({
      path: { user_id: userId },
    })

    if (response.error || !response.data) {
      throw new ExtensionDomainError(
        extractDetail(response.error) ?? "Failed to disconnect the user's extensions",
      )
    }

    return response.data.revoked_count
  }
}

/**
 * Approve and Refuse share this. Two statuses mean something other than "the
 * pairing is gone", and telling the user to start again from the extension
 * would be wrong for both: a 403 is the CSRF token, which only a reload
 * restores, and a 5xx is the backend, which a retry may get past. Everything
 * else (400, 404) is the deliberately indistinguishable "invalid or expired".
 */
function toDecisionError(status: number | undefined, error: unknown): ExtensionDomainError {
  // The backend's own wording ("CSRF token missing", "Internal Server Error")
  // names the cause, not the remedy, so these two keep their fixed message.
  if (status === 403) return new ExtensionSessionLostError()
  if (status !== undefined && status >= 500) return new ExtensionServerError()
  return new ExtensionPairingUnavailableError(extractDetail(error) ?? undefined)
}

function extractDetail(error: unknown): string | null {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
  }
  return null
}
