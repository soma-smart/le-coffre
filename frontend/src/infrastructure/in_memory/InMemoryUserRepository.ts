import type {
  CreateUserInput,
  ListUserPasswordEventsFilters,
  UpdateUserInput,
  UpdateUserPasswordInput,
  UserRepository,
} from '@/application/ports/UserRepository'
import {
  ADMIN_ROLE,
  type OrphanedGroupDecision,
  type SearchUser,
  type User,
  type UserDeletionPreview,
  type UserPasswordEvent,
} from '@/domain/user/User'
import {
  IncorrectOldPasswordError,
  UserDeletionOutdatedError,
  UserNotFoundError,
} from '@/domain/user/errors'

/**
 * Test-only implementation of UserRepository. Mirrors the fake pattern
 * used by InMemoryPasswordRepository: useIdGenerator / seed /
 * setCurrent / setPassword helpers let a spec lay down deterministic
 * state without going through the write APIs.
 */
export class InMemoryUserRepository implements UserRepository {
  private readonly storage = new Map<string, User>()
  private readonly passwords = new Map<string, string>()
  private readonly passwordEvents = new Map<string, UserPasswordEvent[]>()
  private readonly deletionPreviews = new Map<string, UserDeletionPreview>()
  /** The decisions each deletion carried, for assertions. */
  readonly deletionDecisions = new Map<string, OrphanedGroupDecision[]>()
  private current: User | null = null
  private idGenerator: () => string = randomUuid
  private getCurrentError: Error | null = null

  useIdGenerator(generator: () => string): this {
    this.idGenerator = generator
    return this
  }

  seed(user: User, password = 'seeded-password'): this {
    this.storage.set(user.id, user)
    this.passwords.set(user.id, password)
    return this
  }

  setCurrent(user: User | null): this {
    this.current = user
    if (user) this.storage.set(user.id, user)
    return this
  }

  setPassword(userId: string, password: string): this {
    this.passwords.set(userId, password)
    return this
  }

  /** Force the next getCurrent() call to throw — for testing error paths. */
  failGetCurrentOnce(error: Error): this {
    this.getCurrentError = error
    return this
  }

  async getCurrent(): Promise<User | null> {
    if (this.getCurrentError) {
      const e = this.getCurrentError
      this.getCurrentError = null
      throw e
    }
    return this.current
  }

  async get(userId: string): Promise<SearchUser> {
    const user = this.storage.get(userId)
    if (!user) throw new UserNotFoundError(userId)
    return toSearchUser(user)
  }

  async list(): Promise<User[]> {
    return Array.from(this.storage.values())
  }

  async search(query: string): Promise<SearchUser[]> {
    const needle = query.toLowerCase()
    return Array.from(this.storage.values())
      .filter(
        (u) =>
          u.id.toLowerCase().includes(needle) ||
          u.name.toLowerCase().includes(needle) ||
          u.username.toLowerCase().includes(needle),
      )
      .map(toSearchUser)
  }

  async create(input: CreateUserInput): Promise<string> {
    const id = this.idGenerator()
    const user: User = {
      id,
      username: input.username,
      email: input.email,
      name: input.name,
      roles: [],
      personalGroupId: null,
      isSso: false,
    }
    this.storage.set(id, user)
    this.passwords.set(id, input.password)
    return id
  }

  async update(input: UpdateUserInput): Promise<void> {
    const user = this.storage.get(input.id)
    if (!user) throw new UserNotFoundError(input.id)
    this.storage.set(input.id, {
      ...user,
      username: input.username,
      email: input.email,
      name: input.name,
    })
  }

  async updatePassword(input: UpdateUserPasswordInput): Promise<void> {
    if (!this.current) throw new UserNotFoundError('(no current user)')
    const stored = this.passwords.get(this.current.id)
    if (stored !== input.oldPassword) {
      throw new IncorrectOldPasswordError()
    }
    this.passwords.set(this.current.id, input.newPassword)
  }

  seedDeletionPreview(userId: string, preview: UserDeletionPreview): this {
    this.deletionPreviews.set(userId, preview)
    return this
  }

  async getDeletionPreview(userId: string): Promise<UserDeletionPreview> {
    if (!this.storage.has(userId)) throw new UserNotFoundError(userId)
    return this.deletionPreviews.get(userId) ?? { personalPasswordCount: 0, groups: [] }
  }

  async delete(userId: string, decisions: OrphanedGroupDecision[] = []): Promise<void> {
    if (!this.storage.has(userId)) throw new UserNotFoundError(userId)
    const decided = new Set(decisions.map((decision) => decision.groupId))
    const undecided = (this.deletionPreviews.get(userId)?.groups ?? []).filter(
      (group) => !decided.has(group.id),
    )
    if (undecided.length > 0) {
      throw new UserDeletionOutdatedError(
        `Cannot delete this user: they are the only owner of ${undecided.map((group) => `'${group.name}'`).join(', ')}.`,
      )
    }
    this.deletionDecisions.set(userId, decisions)
    this.storage.delete(userId)
    this.passwords.delete(userId)
  }

  async promoteToAdmin(userId: string): Promise<void> {
    const user = this.storage.get(userId)
    if (!user) throw new UserNotFoundError(userId)
    if (!user.roles.includes(ADMIN_ROLE)) {
      this.storage.set(userId, { ...user, roles: [...user.roles, ADMIN_ROLE] })
    }
  }

  seedPasswordEvents(userId: string, events: UserPasswordEvent[]): this {
    this.passwordEvents.set(userId, events)
    return this
  }

  async listPasswordEvents(
    userId: string,
    filters?: ListUserPasswordEventsFilters,
  ): Promise<UserPasswordEvent[]> {
    const events = this.passwordEvents.get(userId) ?? []
    if (!filters?.eventTypes?.length) return events
    const wanted = new Set(filters.eventTypes)
    return events.filter((event) => wanted.has(event.eventType))
  }
}

function randomUuid(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID()
  }
  return `test-${Math.random().toString(36).slice(2)}`
}

function toSearchUser(user: User): SearchUser {
  return { id: user.id, username: user.username, name: user.name, email: user.email }
}
