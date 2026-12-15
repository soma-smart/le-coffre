from typing import Optional
from uuid import UUID

from identity_access_management_context.application.gateways import UserRepository
from identity_access_management_context.domain.entities import User
from identity_access_management_context.domain.exceptions import (
    UserAlreadyExistsError,
    UserNotFoundError,
)
from shared_kernel.domain.value_objects.constants import ADMIN_ROLE


class FakeUserRepository(UserRepository):
    def __init__(self):
        self.storage: dict[UUID, User] = {}

    def get_by_id(self, user_id: UUID) -> Optional[User]:
        return self.storage.get(user_id)

    def get_by_ids(self, user_ids: list[UUID]) -> list[User]:
        return [self.storage[user_id] for user_id in user_ids if user_id in self.storage]

    def get_by_email(self, email: str) -> Optional[User]:
        for user in self.storage.values():
            if user.email == email:
                return user
        return None

    def list_all(self) -> list[User]:
        return list(self.storage.values())

    def search(self, query: str) -> list[User]:
        needle = query.lower()
        return [
            user
            for user in self.storage.values()
            if needle in str(user.id).lower() or needle in user.name.lower() or needle in user.username.lower()
        ]

    def count(self) -> int:
        return len(self.storage)

    def save(self, user: User) -> None:
        # As the unique indexes do: a username, or an email, held by another user.
        if any(u.username == user.username or u.email == user.email for u in self.storage.values()):
            raise UserAlreadyExistsError(user.username)
        self.storage[user.id] = user

    def delete(self, user_id: UUID) -> None:
        if user_id not in self.storage:
            raise UserNotFoundError(user_id)
        del self.storage[user_id]

    def update(self, user: User) -> None:
        if user.id not in self.storage:
            raise UserNotFoundError(user.id)
        self.storage[user.id] = user

    def get_admin(self) -> Optional[User]:
        for user in self.storage.values():
            if ADMIN_ROLE in user.roles:
                return user

        return None
