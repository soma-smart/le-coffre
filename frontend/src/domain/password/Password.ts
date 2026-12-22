import type { EventActor } from '@/domain/principal/EventActor'

/**
 * Password domain types. Pure TypeScript — no Vue, no fetch, no SDK.
 *
 * Mirrors the fields the frontend actually consumes from the backend's
 * GetPasswordListResponse / ListPasswordAccessResponse / PasswordEventResponse,
 * in camelCase. BackendPasswordRepository is the single place that maps
 * between these domain types and the snake_case wire DTOs.
 */

export type PasswordPermission = 'read'

export interface Password {
  id: string
  name: string
  folder: string
  groupId: string
  createdAt: string
  lastUpdatedAt: string
  canRead: boolean
  canWrite: boolean
  login: string | null
  url: string | null
  accessibleGroupIds: string[]
  /**
   * When the viewer's own access to this password lapses. Null when they own it
   * or reach it through a permanent share. An owner's access never expires.
   */
  accessExpiresAt: string | null
}

/** OWNER vs MEMBER — used both for a user within a group and for a group on a password. */
export type AccessRole = 'owner' | 'member'

/**
 * One access link: a user reaches the password through a single group.
 * A user who reaches it through several groups produces several links.
 */
export interface UserAccessLink {
  userId: string
  groupId: string
  /** Whether the user is an owner or a plain member of `groupId`. */
  roleInGroup: AccessRole
  /** Whether `groupId` owns the password or is merely shared with it. */
  groupRole: AccessRole
  permissions: PasswordPermission[]
  /** When this share lapses. Null for a permanent share and for the owning group. */
  expiresAt: string | null
}

export interface GroupAccessEntry {
  groupId: string
  /** Whether this group owns the password or is shared with it. */
  role: AccessRole
  permissions: PasswordPermission[]
  /** When this share lapses. Null for a permanent share and for the owning group. */
  expiresAt: string | null
}

export interface PasswordAccess {
  resourceId: string
  users: UserAccessLink[]
  groups: GroupAccessEntry[]
}

export interface PasswordEvent {
  eventId: string
  eventType: string
  occurredOn: string
  actorPrincipalId: string
  actor: EventActor | null
  eventData: Record<string, unknown>
}

export type PasswordEventSeverity = 'success' | 'info' | 'warn' | 'danger' | 'secondary'

/**
 * Strips the "Event" suffix and inserts a space before every capital so
 * `PasswordSharedEvent` becomes `Password Shared`. Lives in the domain because
 * it's driven by the backend's event-type enum — any new event must update
 * this table in lockstep.
 */
export function humanizeEventType(eventType: string): string {
  return eventType
    .replace('Event', '')
    .replace(/([A-Z])/g, ' $1')
    .trim()
}

/**
 * Business-level importance of an audit event, used to pick the PrimeVue
 * tag colour. The severity strings happen to be PrimeVue's palette, but
 * they are also the semantic categories we'd pick in any UI library.
 */
export function eventSeverity(eventType: string): PasswordEventSeverity {
  if (eventType === 'PasswordCreatedEvent') return 'success'
  if (eventType === 'PasswordDeletedEvent') return 'danger'
  if (eventType === 'PasswordUpdatedEvent') return 'warn'
  if (
    eventType === 'PasswordSharedEvent' ||
    eventType === 'PasswordUnsharedEvent' ||
    eventType === 'PasswordShareExpirationUpdatedEvent'
  )
    return 'info'
  if (eventType === 'PasswordAccessedEvent') return 'secondary'
  // Issuing a one-time link is a form of sharing, so it matches the sharing
  // events. Redeeming one is the moment the secret actually left the vault to
  // someone with no account, which is what an auditor scans the log for.
  if (eventType === 'OneTimeLinkCreatedEvent') return 'info'
  if (eventType === 'OneTimeLinkReadEvent') return 'warn'
  return 'secondary'
}

/**
 * Whether the event was performed by someone with no account. A one-time link
 * read is filed under the link's issuer, who did not open it themselves.
 */
export function isReadByAnonymousRecipient(eventType: string): boolean {
  return eventType === 'OneTimeLinkReadEvent'
}

/**
 * Lifecycle of a share's deadline. `permanent` is not the same as `active`: a
 * share with no deadline needs no badge at all, while one that is merely still
 * alive is worth showing a countdown for.
 */
export type ShareStatus = 'permanent' | 'active' | 'expired'

/**
 * Reads the state of a share's deadline. The backend enforces expiry; this is
 * purely how the UI labels it. `now` is injectable so tests don't depend on
 * wall-clock time.
 */
export function shareStatusOf(expiresAt: string | null, now: Date = new Date()): ShareStatus {
  if (!expiresAt) return 'permanent'

  // An unreadable deadline counts as expired. Comparing an Invalid Date yields
  // false, so the naive form would report the share as live, which is the one
  // answer we must never give about a deadline we cannot read. It also keeps
  // the badge legible: the expired label is static, whereas the active one
  // interpolates a relative time that would render blank.
  const deadline = Date.parse(expiresAt)
  if (Number.isNaN(deadline)) return 'expired'

  return deadline <= now.getTime() ? 'expired' : 'active'
}

/** PrimeVue Tag severity for a share's deadline state. */
export function severityForShareStatus(status: ShareStatus): 'info' | 'warn' | 'danger' {
  if (status === 'expired') return 'danger'
  if (status === 'active') return 'warn'
  return 'info'
}

/**
 * Password URL rule: must be empty, or start with http:// or https://.
 * Anything else (ftp://, javascript:, raw text) is rejected at the use-case
 * boundary. Shared between the CreatePassword use case and the form
 * components that preview validation inline.
 */
export function isValidPasswordUrl(url: string | null | undefined): boolean {
  if (!url) return true
  return /^https?:\/\//i.test(url)
}

/**
 * Passwords older than this are flagged to the user as needing rotation. The
 * threshold is expressed in days because it's compared against wall-clock
 * update timestamps.
 */
export const PASSWORD_STALE_AFTER_DAYS = 90

const MILLISECONDS_PER_DAY = 1000 * 60 * 60 * 24

/**
 * A password is stale when it hasn't been rotated in `PASSWORD_STALE_AFTER_DAYS`
 * days. `now` is injectable so unit tests don't depend on wall-clock time.
 */
export function isPasswordStale(password: Password, now: Date = new Date()): boolean {
  const lastUpdated = new Date(password.lastUpdatedAt)
  const ageDays = (now.getTime() - lastUpdated.getTime()) / MILLISECONDS_PER_DAY
  return ageDays > PASSWORD_STALE_AFTER_DAYS
}

/**
 * The groups a share reached this viewer through and that they may drop: the
 * ones they own, never the owning group. Empty for the owners of the owning
 * group, who manage every share from the sharing dialog.
 */
export function removableIncomingShareGroupIds(
  password: Password,
  ownsGroup: (groupId: string) => boolean,
): string[] {
  if (ownsGroup(password.groupId)) return []
  return password.accessibleGroupIds.filter((id) => id !== password.groupId && ownsGroup(id))
}

/**
 * Every password has an owning `groupId`, and optionally an explicit list of
 * groups it's been shared with. When the list is empty the owning group is
 * the only group that can see the password — callers that want "every group
 * that can read this" must go through this helper instead of inlining the
 * fallback, so the invariant stays in one place.
 */
export function accessibleGroupIdsFor(password: Password): string[] {
  return password.accessibleGroupIds.length > 0 ? password.accessibleGroupIds : [password.groupId]
}

/**
 * The fields that participate in a free-text password search, plus the
 * containing group's name (passed in separately because `Password` itself
 * only stores `groupId`). Keeping this list in the domain ensures a new
 * searchable attribute (e.g. a future `tags` field) only needs to be added
 * in one place.
 */
export function matchesPasswordQuery(
  password: Password,
  query: string,
  groupName?: string,
): boolean {
  const needle = query.trim().toLowerCase()
  if (!needle) return true

  return (
    (groupName?.toLowerCase().includes(needle) ?? false) ||
    password.folder.toLowerCase().includes(needle) ||
    password.name.toLowerCase().includes(needle) ||
    (password.login?.toLowerCase().includes(needle) ?? false) ||
    (password.url?.toLowerCase().includes(needle) ?? false)
  )
}

/**
 * The backend coerces any falsy folder to this literal string (see the
 * server's `Password.__setattr__`), so it — and only it — means "at the
 * group root, no folder". Any other value is a real folder name.
 */
export const ROOT_FOLDER = 'default'

/** Matches the backend's own case/whitespace-insensitive treatment of "default". */
export function isRootFolder(folder: string): boolean {
  return folder.trim().toLowerCase() === ROOT_FOLDER
}

/** Display label for a folder name, e.g. for a sidebar or breadcrumb. */
export function folderLabelOf(t: (key: string) => string, folder: string): string {
  return isRootFolder(folder) ? t('common.noFolderLabel') : folder
}

/**
 * Every distinct folder name across a set of passwords, sorted alphabetically
 * with the root folder always pinned first (it represents "everything not in
 * a folder", so it reads best as the top of the list rather than sorted by
 * its literal name).
 */
export function folderNamesOf(passwords: readonly Password[]): string[] {
  const names = new Set(passwords.map((password) => password.folder))
  return Array.from(names).sort((a, b) => {
    if (isRootFolder(a)) return isRootFolder(b) ? 0 : -1
    if (isRootFolder(b)) return 1
    return a.localeCompare(b)
  })
}

/**
 * The middle pane's row subtitle: "Group / Folder - login" when the password
 * lives in a folder, "Group - login" at the group root, or just the login (or
 * nothing) when no group name is available — e.g. in a single-group context
 * where repeating the group name would be noise.
 */
export function passwordSubtitle(
  password: Password,
  context: { groupName?: string; showFolder?: boolean } = {},
): string {
  const { groupName, showFolder = true } = context
  const parts: string[] = []
  if (groupName) parts.push(groupName)
  if (showFolder && !isRootFolder(password.folder)) parts.push(password.folder)

  const breadcrumb = parts.join(' / ')
  if (breadcrumb && password.login) return `${breadcrumb} - ${password.login}`
  return breadcrumb || password.login || ''
}
