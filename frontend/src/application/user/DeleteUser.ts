import type { UserRepository } from '@/application/ports/UserRepository'
import type { OrphanedGroupDecision } from '@/domain/user/User'

export interface DeleteUserCommand {
  userId: string
  /** What happens to each group listed by the deletion preview. */
  decisions?: OrphanedGroupDecision[]
}

export class DeleteUserUseCase {
  constructor(private readonly repository: UserRepository) {}

  execute(command: DeleteUserCommand): Promise<void> {
    return this.repository.delete(command.userId, command.decisions ?? [])
  }
}
