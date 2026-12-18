import { describe, expect, it } from 'vitest'
import { DeleteUserUseCase } from '@/application/user/DeleteUser'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import { UserDeletionNeedsDecisionsError, UserNotFoundError } from '@/domain/user/errors'

const leaver = {
  id: 'u1',
  username: 'alice',
  email: 'alice@example.com',
  name: 'Alice',
  roles: [],
  personalGroupId: null,
  isSso: false,
}

const payroll = { id: 'g1', name: 'Payroll', ownedPasswordCount: 3, sharedPasswordCount: 0 }

describe('DeleteUserUseCase', () => {
  it('removes the stored user', async () => {
    const repo = new InMemoryUserRepository().seed({
      id: 'u1',
      username: 'alice',
      email: 'alice@example.com',
      name: 'Alice',
      roles: [],
      personalGroupId: null,
      isSso: false,
    })

    await new DeleteUserUseCase(repo).execute({ userId: 'u1' })

    expect(await repo.list()).toEqual([])
  })

  it('propagates UserNotFoundError for unknown id', async () => {
    await expect(
      new DeleteUserUseCase(new InMemoryUserRepository()).execute({ userId: 'missing' }),
    ).rejects.toBeInstanceOf(UserNotFoundError)
  })

  it('passes the decision taken for each orphaned group', async () => {
    const repo = new InMemoryUserRepository()
      .seed(leaver)
      .seedDeletionPreview('u1', { personalPasswordCount: 0, groups: [payroll] })

    await new DeleteUserUseCase(repo).execute({
      userId: 'u1',
      decisions: [{ groupId: 'g1', action: 'hand_over', newOwnerId: 'u2' }],
    })

    expect(repo.deletionDecisions.get('u1')).toEqual([
      { groupId: 'g1', action: 'hand_over', newOwnerId: 'u2' },
    ])
  })

  it('refuses while an orphaned group has no decision', async () => {
    const repo = new InMemoryUserRepository()
      .seed(leaver)
      .seedDeletionPreview('u1', { personalPasswordCount: 0, groups: [payroll] })

    await expect(new DeleteUserUseCase(repo).execute({ userId: 'u1' })).rejects.toBeInstanceOf(
      UserDeletionNeedsDecisionsError,
    )
    expect(await repo.list()).toHaveLength(1)
  })
})
