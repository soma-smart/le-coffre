from dataclasses import dataclass


@dataclass(frozen=True)
class GroupPasswordCounts:
    owned: int
    shared: int
