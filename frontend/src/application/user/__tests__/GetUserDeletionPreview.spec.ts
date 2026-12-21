import { describe, expect, it } from 'vitest'
import { GetUserDeletionPreviewUseCase } from '@/application/user/GetUserDeletionPreview'
import { InMemoryUserRepository } from '@/infrastructure/in_memory/InMemoryUserRepository'
import { UserNotFoundError } from '@/domain/user/errors'

describe('GetUserDeletionPreviewUseCase', () => {
  it('returns what deleting the user removes', async () => {
    const preview = {
      personalPasswordCount: 2,
      groups: [{ id: 'g1', name: 'Payroll', ownedPasswordCount: 3, sharedPasswordCount: 1 }],
    }
    const repo = new InMemoryUserRepository()
      .seed({
        id: 'u1',
        username: 'alice',
        email: 'alice@example.com',
        name: 'Alice',
        roles: [],
        personalGroupId: null,
        isSso: false,
      })
      .seedDeletionPreview('u1', preview)

    expect(await new GetUserDeletionPreviewUseCase(repo).execute({ userId: 'u1' })).toEqual(preview)
  })

  it('propagates UserNotFoundError for unknown id', async () => {
    await expect(
      new GetUserDeletionPreviewUseCase(new InMemoryUserRepository()).execute({
        userId: 'missing',
      }),
    ).rejects.toBeInstanceOf(UserNotFoundError)
  })
})
