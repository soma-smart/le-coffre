/**
 * User domain types. Pure TypeScript — no Vue, no fetch, no SDK.
 *
 * Mirrors the union of GetUserMeResponse (the current user, with the
 * two extra bits of context the UI needs) and GetUserResponse /
 * ListUserResponse (the minimal form returned by admin endpoints).
 * Fields that only exist on /users/me are typed as nullable so the
 * minimal form fits the same shape.
 */
export interface User {
  id: string
  username: string
  email: string
  name: string
  roles: string[]
  /** Only populated when fetched via /users/me — null for list/get entries. */
  personalGroupId: string | null
  /** Only meaningful for /users/me; defaults to false for list entries. */
  isSso: boolean
}

/**
 * Minimal shape returned by the user-search endpoint. Deliberately not a
 * subset of User via optional fields: search doesn't know a user's roles or
 * SSO status, so it must not be handed out as a full User with those fields
 * faked (no roles, isSso: false). It carries the email, which tells two
 * namesakes apart.
 */
export interface SearchUser {
  id: string
  username: string
  name: string
  email: string
}

export const ADMIN_ROLE = 'admin'

/** A group the user is the only owner of, still holding passwords: deleting the user needs a decision for it. */
export interface OrphanedGroup {
  id: string
  name: string
  ownedPasswordCount: number
  sharedPasswordCount: number
}

export interface UserDeletionPreview {
  personalPasswordCount: number
  groups: OrphanedGroup[]
}

export type OrphanedGroupDecision =
  | { groupId: string; action: 'hand_over'; newOwnerId: string }
  | { groupId: string; action: 'delete' }

/**
 * One password-audit event from the actor (user) perspective.
 * Returned by the admin user-history endpoint.
 */
export interface UserPasswordEvent {
  eventId: string
  eventType: string
  occurredOn: string
  passwordId: string
  actorPrincipalId: string
  eventData: Record<string, unknown>
}

export function isUserAdmin(user: User | null): boolean {
  return !!user && user.roles.includes(ADMIN_ROLE)
}
