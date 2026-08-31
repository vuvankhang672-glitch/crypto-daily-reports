"""Phase 1 inventory scanner for the immutable indicators corpus.

This scanner records only repository, source snapshot, and file inventory
metadata. It does not classify semantics, inspect algorithms, or modify raw
files. The SQLite database is a registry, not a source-body archive.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


REGISTRY_ROOT = Path(__file__).resolve().parent.parent
CORPUS_ROOT = REGISTRY_ROOT.parent
DATABASE_PATH = REGISTRY_ROOT / "research.db"
HASH_CHUNK_SIZE = 1024 * 1024

LANGUAGE_BY_EXTENSION = {
    ".pine": "pine",
    ".pinescript": "pine",
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".json": "json",
    ".jsonc": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".rst": "markdown",
    ".sql": "sql",
    ".sh": "shell",
    ".bat": "shell",
    ".html": "html",
    ".css": "css",
    ".svg": "binary",
    ".png": "binary",
    ".jpg": "binary",
    ".jpeg": "binary",
    ".gif": "binary",
    ".webp": "binary",
    ".pdf": "binary",
}


@dataclass(frozen=True)
class RepositoryTarget:
    name: str
    kind: str
    path: Path


@dataclass(frozen=True)
class FileRecord:
    relative_path: str
    extension: str
    byte_size: int | None
    content_hash: str | None
    language: str
    source_status: str


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def language_for(path: Path) -> str:
    return LANGUAGE_BY_EXTENSION.get(path.suffix.lower(), "unknown")


def iter_files(root: Path) -> Iterator[Path]:
    """Yield files without following directory symlinks."""
    for current_root, directory_names, file_names in os.walk(root, followlinks=False):
        directory_names[:] = sorted(
            name for name in directory_names
            if not (Path(current_root) / name).is_symlink()
        )
        for name in sorted(file_names):
            path = Path(current_root) / name
            if not path.is_symlink():
                yield path


def hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    byte_size = 0
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_SIZE):
            digest.update(chunk)
            byte_size += len(chunk)
    return byte_size, digest.hexdigest()


def discover_targets() -> list[RepositoryTarget]:
    targets: list[RepositoryTarget] = []
    for collection_name in ("tradingview", "github"):
        collection_path = CORPUS_ROOT / collection_name
        if not collection_path.is_dir():
            print(f"WARN missing corpus directory: {collection_path}", file=sys.stderr)
            continue

        if collection_name == "tradingview":
            targets.append(RepositoryTarget(collection_name, "tradingview", collection_path))
            continue

        for child in sorted(collection_path.iterdir(), key=lambda item: item.name.lower()):
            if child.is_dir() and not child.is_symlink():
                targets.append(RepositoryTarget(child.name, "github", child))

    return targets


def read_inventory(target: RepositoryTarget) -> list[FileRecord]:
    records: list[FileRecord] = []
    for path in iter_files(target.path):
        relative_path = path.relative_to(CORPUS_ROOT).as_posix()
        try:
            byte_size, content_hash = hash_file(path)
            source_status = "present"
        except (OSError, PermissionError) as error:
            print(f"WARN inaccessible: {relative_path}: {error}", file=sys.stderr)
            byte_size = None
            content_hash = None
            source_status = "inaccessible"

        records.append(
            FileRecord(
                relative_path=relative_path,
                extension=path.suffix.lower(),
                byte_size=byte_size,
                content_hash=content_hash,
                language=language_for(path),
                source_status=source_status,
            )
        )
    return records


def create_database(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS repositories (
            repository_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('github', 'tradingview', 'local_collection')),
            root_path TEXT NOT NULL UNIQUE,
            origin_url TEXT,
            license TEXT
        );

        CREATE TABLE IF NOT EXISTS source_snapshots (
            snapshot_id INTEGER PRIMARY KEY,
            repository_id INTEGER NOT NULL REFERENCES repositories(repository_id),
            captured_at TEXT NOT NULL,
            revision TEXT,
            manifest_hash TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('immutable', 'superseded'))
        );

        CREATE TABLE IF NOT EXISTS files (
            file_id INTEGER PRIMARY KEY,
            snapshot_id INTEGER NOT NULL REFERENCES source_snapshots(snapshot_id),
            relative_path TEXT NOT NULL,
            extension TEXT NOT NULL,
            byte_size INTEGER,
            content_hash TEXT,
            language TEXT,
            parse_status TEXT NOT NULL CHECK (
                parse_status IN ('unknown', 'parsed', 'partial', 'failed', 'not_applicable')
            ),
            source_status TEXT NOT NULL CHECK (
                source_status IN ('present', 'deleted', 'inaccessible', 'unsupported')
            ),
            UNIQUE (snapshot_id, relative_path)
        );

        CREATE INDEX IF NOT EXISTS idx_files_content_hash
            ON files(content_hash);
        CREATE INDEX IF NOT EXISTS idx_files_extension
            ON files(extension);
        CREATE INDEX IF NOT EXISTS idx_files_language
            ON files(language);
        """
    )


def manifest_hash(records: list[FileRecord]) -> str:
    digest = hashlib.sha256()
    for record in records:
        line = "\t".join(
            (
                record.relative_path,
                record.extension,
                str(record.byte_size) if record.byte_size is not None else "",
                record.content_hash or "",
                record.language,
                record.source_status,
            )
        )
        digest.update((line + "\n").encode("utf-8"))
    return digest.hexdigest()


def insert_inventory(
    connection: sqlite3.Connection,
    target: RepositoryTarget,
    records: list[FileRecord],
    captured_at: str,
) -> None:
    repository = connection.execute(
        """
        INSERT INTO repositories (name, kind, root_path)
        VALUES (?, ?, ?)
        ON CONFLICT(root_path) DO UPDATE SET name = excluded.name, kind = excluded.kind
        RETURNING repository_id
        """,
        (target.name, target.kind, target.path.as_posix()),
    ).fetchone()
    if repository is None:
        raise RuntimeError(f"Could not register repository: {target.path}")
    repository_id = repository[0]

    connection.execute(
        "UPDATE source_snapshots SET status = 'superseded' WHERE repository_id = ? AND status = 'immutable'",
        (repository_id,),
    )
    snapshot = connection.execute(
        """
        INSERT INTO source_snapshots (repository_id, captured_at, revision, manifest_hash, status)
        VALUES (?, ?, ?, ?, 'immutable')
        RETURNING snapshot_id
        """,
        (repository_id, captured_at, None, manifest_hash(records)),
    ).fetchone()
    if snapshot is None:
        raise RuntimeError(f"Could not create snapshot: {target.path}")
    snapshot_id = snapshot[0]

    connection.executemany(
        """
        INSERT INTO files (
            snapshot_id, relative_path, extension, byte_size, content_hash,
            language, parse_status, source_status
        )
        VALUES (?, ?, ?, ?, ?, ?, 'unknown', ?)
        """,
        [
            (
                snapshot_id,
                record.relative_path,
                record.extension,
                record.byte_size,
                record.content_hash,
                record.language,
                record.source_status,
            )
            for record in records
        ],
    )


def run() -> int:
    REGISTRY_ROOT.mkdir(parents=True, exist_ok=True)
    targets = discover_targets()
    if not targets:
        print(f"ERROR no corpus directories found under {CORPUS_ROOT}", file=sys.stderr)
        return 1

    captured_at = utc_now()
    with sqlite3.connect(DATABASE_PATH) as connection:
        create_database(connection)
        for target in targets:
            records = read_inventory(target)
            insert_inventory(connection, target, records, captured_at)
            present_count = sum(record.source_status == "present" for record in records)
            inaccessible_count = len(records) - present_count
            print(
                f"{target.name}: files={len(records)} "
                f"present={present_count} inaccessible={inaccessible_count}"
            )

    print(f"Database: {DATABASE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
