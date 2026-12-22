import type { ExtensionGateway } from '@/application/ports/ExtensionGateway'

export interface ApprovePairingCommand {
  userCode: string
  /** Needed when the request comes from another address than the user's. */
  confirmOtherAddress: boolean
}

export class ApprovePairingUseCase {
  constructor(private readonly gateway: ExtensionGateway) {}

  execute(command: ApprovePairingCommand): Promise<void> {
    return this.gateway.approvePairing(command.userCode, command.confirmOtherAddress)
  }
}
