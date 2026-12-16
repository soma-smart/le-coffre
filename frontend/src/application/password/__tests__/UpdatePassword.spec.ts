import { describe, expect, it, vi } from 'vitest'
import { UpdatePasswordUseCase } from '@/application/password/UpdatePassword'
import { InMemoryPasswordRepository } from '@/infrastructure/in_memory/InMemoryPasswordRepository'
import { ROOT_FOLDER } from '@/domain/password/Password'
import {
  PasswordNameRequiredError,
  PasswordNotFoundError,
  PasswordUrlInvalidError,
} from '@/domain/password/errors'

describe('UpdatePasswordUseCase', () => {
  it('updates name, secret and folder together', async () => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'x', groupId: 'g' })

    await new UpdatePasswordUseCase(repo).execute({
      id: 'pwd-1',
      name: 'New',
      password: 'new-secret',
      folder: 'Work',
    })

    const [stored] = await repo.list()
    expect(stored.name).toBe('New')
    expect(stored.folder).toBe('Work')
    expect(await repo.getDecryptedValue('pwd-1')).toBe('new-secret')
  })

  it.each([
    [null, ROOT_FOLDER],
    ['', ROOT_FOLDER],
    ['   ', ROOT_FOLDER],
    ['  Perso ', 'Perso'],
  ])('stores the folder %j as %j', async (folder, expected) => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'x', groupId: 'g', folder: 'Work' })

    await new UpdatePasswordUseCase(repo).execute({ id: 'pwd-1', name: 'Old', folder })

    const [stored] = await repo.list()
    expect(stored.folder).toBe(expected)
  })

  it('asks the repository to keep one-time links only when told to', async () => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'x', groupId: 'g' })
    const update = vi.spyOn(repo, 'update')
    const useCase = new UpdatePasswordUseCase(repo)

    await useCase.execute({ id: 'pwd-1', name: 'Old', password: 'y' })
    await useCase.execute({ id: 'pwd-1', name: 'Old', password: 'z', keepOneTimeLinks: true })

    expect(update.mock.calls[0][0].keepOneTimeLinks).toBe(false)
    expect(update.mock.calls[1][0].keepOneTimeLinks).toBe(true)
  })

  it('keeps the existing secret when no password is supplied', async () => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'original', groupId: 'g' })

    await new UpdatePasswordUseCase(repo).execute({ id: 'pwd-1', name: 'Renamed' })

    expect(await repo.getDecryptedValue('pwd-1')).toBe('original')
  })

  it('trims and rejects a blank name', async () => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'x', groupId: 'g' })

    await expect(
      new UpdatePasswordUseCase(repo).execute({ id: 'pwd-1', name: '   ' }),
    ).rejects.toBeInstanceOf(PasswordNameRequiredError)
  })

  it('propagates PasswordNotFoundError for an unknown id', async () => {
    await expect(
      new UpdatePasswordUseCase(new InMemoryPasswordRepository()).execute({
        id: 'missing',
        name: 'X',
      }),
    ).rejects.toBeInstanceOf(PasswordNotFoundError)
  })

  it('rejects a url that does not start with http(s)://', async () => {
    const repo = new InMemoryPasswordRepository().useIdGenerator(() => 'pwd-1')
    await repo.create({ name: 'Old', password: 'x', groupId: 'g' })

    await expect(
      new UpdatePasswordUseCase(repo).execute({ id: 'pwd-1', name: 'Old', url: 'ftp://x' }),
    ).rejects.toBeInstanceOf(PasswordUrlInvalidError)
  })
})
