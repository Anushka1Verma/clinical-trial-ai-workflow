"""File storage. Local disk for now; an S3/MinIO class with the same methods can replace it."""

import hashlib
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from concord.config import get_settings
from concord.contracts import ArtifactKind, FileKind

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def make_key(self, workflow_id: int, kind: FileKind | ArtifactKind, filename: str) -> str:
        """A new, unique storage key: workflows/<id>/<kind>/<random>_<safe filename>."""
        safe = _SAFE.sub("_", Path(filename).name)[:120] or "file"
        return f"workflows/{workflow_id}/{kind.value}/{uuid.uuid4().hex}_{safe}"

    def path(self, key: str) -> Path:
        """Absolute path of a storage key; refuses keys that would escape the storage root."""
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root):
            raise ValueError("storage key escapes the storage root")
        return p

    def save(self, key: str, stream: BinaryIO) -> tuple[int, str]:
        """Write the stream to storage. Returns (size in bytes, sha256 hex)."""
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        digest, size = hashlib.sha256(), 0
        with target.open("wb") as out:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                out.write(chunk)
        return size, digest.hexdigest()

    def delete(self, key: str) -> None:
        """Delete a stored file (no error if it is already gone)."""
        self.path(key).unlink(missing_ok=True)


def get_storage() -> LocalStorage:
    """The configured file storage (local disk under `storage_dir`)."""
    return LocalStorage(get_settings().storage_dir)
