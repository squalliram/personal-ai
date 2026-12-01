from abc import ABC, abstractmethod
from typing import Optional


class StorageBackend(ABC):
    """New interface: every storage backend must implement these methods."""

    @abstractmethod
    def get(self, key: str) -> Optional[bytes]: ...

    @abstractmethod
    def put(self, key: str, value: bytes) -> None: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...


class MemoryBackend(StorageBackend):
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data[key]

    def put(self, key, value):
        self.data[key] = value
