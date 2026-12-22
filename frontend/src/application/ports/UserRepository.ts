import type {
  OrphanedGroupDecision,
  SearchUser,
  User,
  UserDeletionPreview,
  UserPasswordEvent,
} from '@/domain/user/User'

export interface CreateUserInput {
  username: string
  email: string
  name: string
  password: string
}

export interface UpdateUserInput {
  id: string
  username: string
  email: string
  name: string
}

export interface UpdateUserPasswordInput {
  oldPassword: string
  newPassword: string
}

export interface ListUserPasswordEventsFilters {
  eventTypes?: string[]
  startDate?: string
  endDate?: string
}

/**
 * Everything the user use cases need from the outside world. The
 * production implementation wraps @/client; tests use
 * InMemoryUserRepository.
 */
export interface UserRepository {
  /** null when no authenticated user is available (e.g. 401 after logout). */
  getCurrent(): Promise<User | null>
  /** Anyone may look a user up: the result is a search result, without roles. */
  get(userId: string): Promise<SearchUser>
  list(): Promise<User[]>
  /** `query` is expected to be at least 3 characters; matches id/name/username. */
  search(query: string): Promise<SearchUser[]>
  create(input: CreateUserInput): Promise<string>
  update(input: UpdateUserInput): Promise<void>
  updatePassword(input: UpdateUserPasswordInput): Promise<void>
  getDeletionPreview(userId: string): Promise<UserDeletionPreview>
  /** One decision per group of the preview, or UserDeletionOutdatedError. */
  delete(userId: string, decisions?: OrphanedGroupDecision[]): Promise<void>
  promoteToAdmin(userId: string): Promise<void>
  listPasswordEvents(
    userId: string,
    filters?: ListUserPasswordEventsFilters,
  ): Promise<UserPasswordEvent[]>
}
