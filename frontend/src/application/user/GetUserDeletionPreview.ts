import type { UserRepository } from '@/application/ports/UserRepository'
import type { UserDeletionPreview } from '@/domain/user/User'

export interface GetUserDeletionPreviewCommand {
  userId: string
}

export class GetUserDeletionPreviewUseCase {
  constructor(private readonly repository: UserRepository) {}

  execute(command: GetUserDeletionPreviewCommand): Promise<UserDeletionPreview> {
    return this.repository.getDeletionPreview(command.userId)
  }
}
