import { describe, expect, it, vi } from 'vitest'
import { BackendUserRepository } from '@/infrastructure/backend/BackendUserRepository'
import { IncorrectOldPasswordError, TooManyPasswordAttemptsError } from '@/domain/user/errors'

const { updatePassword } = vi.hoisted(() => ({ updatePassword: vi.fn() }))
vi.mock('@/client/sdk.gen', () => ({ updateUserPasswordUsersMePasswordPut: updatePassword }))

describe('BackendUserRepository.updatePassword', () => {
  it('reports too many attempts at the current password with the wait the server asked for', async () => {
    updatePassword.mockResolvedValue({
      error: { detail: 'Too many attempts' },
      response: { status: 429, headers: new Headers({ 'Retry-After': '42' }) },
    })

    const attempt = new BackendUserRepository().updatePassword({
      oldPassword: 'a',
      newPassword: 'b',
    })

    await expect(attempt).rejects.toBeInstanceOf(TooManyPasswordAttemptsError)
    await expect(attempt).rejects.toMatchObject({ retryAfterSeconds: 42 })
  })

  it('reports a wrong current password as such', async () => {
    updatePassword.mockResolvedValue({
      error: { detail: 'Invalid old password' },
      response: { status: 400, headers: new Headers() },
    })

    await expect(
      new BackendUserRepository().updatePassword({ oldPassword: 'a', newPassword: 'b' }),
    ).rejects.toBeInstanceOf(IncorrectOldPasswordError)
  })
})
