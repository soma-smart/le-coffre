import {
  createUserUsersPost,
  deleteUserUsersUserIdDelete,
  getUserDeletionPreviewUsersUserIdDeletionPreviewGet,
  getUserMeUsersMeGet,
  getUserUsersUserIdGet,
  listPasswordEventsByActorAdminUsersUserIdPasswordEventsGet,
  listUsersUsersGet,
  promoteUserToAdminUsersUserIdPromoteAdminPost,
  searchUsersUsersSearchGet,
  updateUserPasswordUsersMePasswordPut,
  updateUserUsersUserIdPut,
} from '@/client/sdk.gen'
import type {
  DeleteUserRequest,
  GetUserMeResponse,
  GetUserResponse,
  ListUserResponse,
  PasswordEventByActorResponseItem,
  SearchUserResponse,
  UserDeletionPreviewResponse,
} from '@/client/types.gen'
import type {
  CreateUserInput,
  ListUserPasswordEventsFilters,
  UpdateUserInput,
  UpdateUserPasswordInput,
  UserRepository,
} from '@/application/ports/UserRepository'
import type {
  OrphanedGroupDecision,
  SearchUser,
  User,
  UserDeletionPreview,
  UserPasswordEvent,
} from '@/domain/user/User'
import {
  IncorrectOldPasswordError,
  TooManyPasswordAttemptsError,
  UserDeletionNeedsDecisionsError,
  UserDomainError,
  UserNotFoundError,
} from '@/domain/user/errors'

/**
 * Backend adapter for UserRepository. The only file outside the other
 * sanctioned @/client importers allowed to touch user SDK calls; maps
 * snake_case DTOs into the camelCase domain User, and HTTP errors into
 * domain errors.
 */
export class BackendUserRepository implements UserRepository {
  async getCurrent(): Promise<User | null> {
    const response = await getUserMeUsersMeGet()
    if (response.response?.status === 401) return null
    this.throwIfError(response.error, response.response?.status)
    return response.data ? meToUser(response.data) : null
  }

  async get(userId: string): Promise<User> {
    const response = await getUserUsersUserIdGet({ path: { user_id: userId } })
    this.throwIfError(response.error, response.response?.status, userId)
    if (!response.data) throw new UserNotFoundError(userId)
    return basicToUser(response.data)
  }

  async list(): Promise<User[]> {
    const response = await listUsersUsersGet()
    this.throwIfError(response.error, response.response?.status)
    return (response.data ?? []).map(listItemToUser)
  }

  async search(query: string): Promise<SearchUser[]> {
    const response = await searchUsersUsersSearchGet({ query: { q: query } })
    this.throwIfError(response.error, response.response?.status)
    return (response.data ?? []).map(searchItemToSearchUser)
  }

  async create(input: CreateUserInput): Promise<string> {
    const response = await createUserUsersPost({
      body: {
        username: input.username,
        email: input.email,
        name: input.name,
        password: input.password,
      },
    })
    this.throwIfError(response.error, response.response?.status)
    if (!response.data) throw new UserDomainError('Empty response from create user')
    return response.data.id
  }

  async update(input: UpdateUserInput): Promise<void> {
    const response = await updateUserUsersUserIdPut({
      path: { user_id: input.id },
      body: {
        username: input.username,
        email: input.email,
        name: input.name,
      },
    })
    this.throwIfError(response.error, response.response?.status, input.id)
  }

  async updatePassword(input: UpdateUserPasswordInput): Promise<void> {
    const response = await updateUserPasswordUsersMePasswordPut({
      body: { old_password: input.oldPassword, new_password: input.newPassword },
    })
    if (response.error && response.response?.status === 429) {
      const retryAfter = parseInt(response.response.headers.get('Retry-After') ?? '', 10)
      throw new TooManyPasswordAttemptsError(Number.isNaN(retryAfter) ? 0 : retryAfter)
    }
    if (response.error) {
      // The backend returns 400 with a specific detail when the supplied
      // current password does not match. Map that to a typed domain error so
      // the UI can show it inline on the form rather than as a generic toast.
      const detail = extractDetail(response.error) ?? ''
      if (
        response.response?.status === 400 &&
        /current password|old password|incorrect/i.test(detail)
      ) {
        throw new IncorrectOldPasswordError()
      }
    }
    this.throwIfError(response.error, response.response?.status)
  }

  async getDeletionPreview(userId: string): Promise<UserDeletionPreview> {
    const response = await getUserDeletionPreviewUsersUserIdDeletionPreviewGet({
      path: { user_id: userId },
    })
    this.throwIfError(response.error, response.response?.status, userId)
    if (!response.data) throw new UserDomainError('Empty deletion preview response')
    return toUserDeletionPreview(response.data)
  }

  async delete(userId: string, decisions: OrphanedGroupDecision[] = []): Promise<void> {
    const response = await deleteUserUsersUserIdDelete({
      path: { user_id: userId },
      body: toDeleteUserRequest(decisions),
    })
    if (response.response?.status === 409) {
      throw new UserDeletionNeedsDecisionsError(
        extractDetail(response.error) ?? 'Some groups need a decision',
      )
    }
    this.throwIfError(response.error, response.response?.status, userId)
  }

  async promoteToAdmin(userId: string): Promise<void> {
    const response = await promoteUserToAdminUsersUserIdPromoteAdminPost({
      path: { user_id: userId },
    })
    this.throwIfError(response.error, response.response?.status, userId)
  }

  async listPasswordEvents(
    userId: string,
    filters?: ListUserPasswordEventsFilters,
  ): Promise<UserPasswordEvent[]> {
    const response = await listPasswordEventsByActorAdminUsersUserIdPasswordEventsGet({
      path: { user_id: userId },
      query: {
        event_type: filters?.eventTypes?.length ? filters.eventTypes : undefined,
        start_date: filters?.startDate,
        end_date: filters?.endDate,
      },
    })
    this.throwIfError(response.error, response.response?.status, userId)
    return (response.data?.events ?? []).map(toUserPasswordEvent)
  }

  private throwIfError(error: unknown, status: number | undefined, userId?: string): void {
    if (!error) return
    if (status === 404 && userId) throw new UserNotFoundError(userId)
    throw new UserDomainError(extractDetail(error) ?? 'User operation failed')
  }
}

function meToUser(dto: GetUserMeResponse): User {
  return {
    id: dto.id,
    username: dto.username,
    email: dto.email,
    name: dto.name,
    roles: dto.roles,
    personalGroupId: dto.personal_group_id ?? null,
    isSso: dto.is_sso,
  }
}

function basicToUser(dto: GetUserResponse): User {
  return {
    id: dto.id,
    username: dto.username,
    email: dto.email,
    name: dto.name,
    roles: dto.roles ?? [],
    personalGroupId: null,
    isSso: false,
  }
}

function searchItemToSearchUser(dto: SearchUserResponse): SearchUser {
  return {
    id: dto.id,
    username: dto.username,
    name: dto.name,
    email: dto.email,
  }
}

function listItemToUser(dto: ListUserResponse): User {
  return {
    id: dto.id,
    username: dto.username,
    email: dto.email,
    name: dto.name,
    roles: dto.roles,
    personalGroupId: null,
    isSso: false,
  }
}

function toUserPasswordEvent(dto: PasswordEventByActorResponseItem): UserPasswordEvent {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(dto.event_data)) {
    out[snakeToCamel(key)] = value
  }
  return {
    eventId: dto.event_id,
    eventType: dto.event_type,
    occurredOn: dto.occurred_on,
    passwordId: dto.password_id,
    actorPrincipalId: dto.actor_principal_id,
    eventData: out,
  }
}

function toUserDeletionPreview(dto: UserDeletionPreviewResponse): UserDeletionPreview {
  return {
    personalPasswordCount: dto.personal_password_count,
    groups: dto.groups.map((group) => ({
      id: group.id,
      name: group.name,
      ownedPasswordCount: group.owned_password_count,
      sharedPasswordCount: group.shared_password_count,
    })),
  }
}

function toDeleteUserRequest(decisions: OrphanedGroupDecision[]): DeleteUserRequest {
  return {
    groups: decisions.map((decision) =>
      decision.action === 'hand_over'
        ? { group_id: decision.groupId, action: 'hand_over', new_owner_id: decision.newOwnerId }
        : { group_id: decision.groupId, action: 'delete' },
    ),
  }
}

function snakeToCamel(key: string): string {
  return key.replace(/_([a-z0-9])/g, (_, ch) => ch.toUpperCase())
}

function extractDetail(error: unknown): string | null {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
  }
  return null
}
