"""ShiftTrack login credentials of one account, passed explicitly to the API/browser clients."""
from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class AccountCredentials:
    id: uuid.UUID
    username: str
    password: str = ""

    def __repr__(self) -> str:  # never print the password
        return f"AccountCredentials(id={self.id}, username={self.username!r})"

    @property
    def configured(self) -> bool:
        return bool(self.username and self.password)
