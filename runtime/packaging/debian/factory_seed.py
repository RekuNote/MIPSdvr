"""Validate factory-only runtime seeds; never copy a working device's state."""
from contextlib import closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile

SCHEMA = (
    'CREATE TABLE pages (number INTEGER PRIMARY KEY,data BLOB NOT NULL)',
    'CREATE TABLE metadata (name TEXT PRIMARY KEY,value TEXT NOT NULL)',
)
DIRECTORIES = {'firmware': 'source-only', 'runtime': 'empty',
               'sessions': 'empty', 'disk-views': 'empty'}


def regular(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, 'is_junction', lambda: False)():
            raise ValueError('Factory seed paths must not be links')
    if not path.is_file():
        raise ValueError('A regular factory seed file is required')
    return path


def sha(path):
    with regular(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_empty_overlay(path):
    """Read-only, including unused-page checks so deleted owner data cannot ship."""
    path = regular(path)
    if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
        raise ValueError('Factory overlay must not have SQLite sidecars')
    if path.stat().st_size != 16384:
        raise ValueError('Factory overlay must be a fresh empty database')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as database:
        database.execute('PRAGMA query_only=ON')
        expected = {'pages': 'table', 'metadata': 'table',
                    'sqlite_autoindex_metadata_1': 'index'}
        rows = database.execute('SELECT name,type,rootpage FROM sqlite_schema').fetchall()
        columns = {
            'pages': [(0, 'number', 'INTEGER', 0, None, 1), (1, 'data', 'BLOB', 1, None, 0)],
            'metadata': [(0, 'name', 'TEXT', 0, None, 1), (1, 'value', 'TEXT', 1, None, 0)],
        }
        if {name: kind for name, kind, root in rows} != expected or any(
                database.execute('PRAGMA table_info('+name+')').fetchall() != wanted
                for name, wanted in columns.items()):
            raise ValueError('Unexpected factory overlay schema')
        if (database.execute('SELECT count(*) FROM pages').fetchone()[0] or
                database.execute('SELECT count(*) FROM metadata').fetchone()[0]):
            raise ValueError('Factory overlay contains device data')
        if any(database.execute('PRAGMA ' + name).fetchone()[0] != value
               for name, value in (('page_size', 4096), ('page_count', 4), ('freelist_count', 0))):
            raise ValueError('Factory overlay contains extra storage pages')
        roots = [root for name, sql, root in rows]
    with path.open('rb') as stream:
        for root in roots:
            stream.seek((root - 1) * 4096)
            page = stream.read(4096)
            if (len(page) != 4096 or page[0] not in (10, 13) or
                    struct.unpack('>HHH', page[1:7]) != (0, 0, 4096) or
                    page[7] or any(page[8:])):
                raise ValueError('Factory overlay contains residual device data')
    return {'pages': 0, 'metadata': 0, 'sha256': sha(path)}


def create_empty_overlay(path):
    """Create once, or validate an existing empty factory artifact without writing it."""
    path = Path(path).absolute()
    if path.exists() or path.is_symlink():
        return validate_empty_overlay(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for parent in (path.parent, *path.parent.parents):
        if parent.is_symlink() or getattr(parent, 'is_junction', lambda: False)():
            raise ValueError('Factory seed paths must not be links')
    descriptor, name = tempfile.mkstemp(prefix='.factory-overlay-', dir=path.parent)
    os.close(descriptor)
    temporary = Path(name)
    try:
        with closing(sqlite3.connect(temporary)) as database:
            database.execute('PRAGMA page_size=4096')
            for statement in SCHEMA:
                database.execute(statement)
            database.commit()
        temporary.chmod(0o644)
        validate_empty_overlay(temporary)
        # Same-directory hardlink publishes atomically and never overwrites a
        # concurrently-created target, including a personal working overlay.
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return validate_empty_overlay(path)


def validate_factory_seed(directory, manifest=None):
    """Bind an independently inspected firmware-only image to its exact bytes."""
    directory = Path(directory)
    manifest = regular(manifest or directory / 'factory-clean.json')
    if manifest.stat().st_size > 65536:
        raise ValueError('Factory seed manifest is too large')
    value = json.loads(manifest.read_text(encoding='utf-8'))
    if (not isinstance(value, dict) or
            not {'schema', 'kind', 'runtime', 'storage', 'directories'} <= set(value) or
            set(value) - {'schema', 'kind', 'runtime', 'storage', 'directories', 'live_runtime'} or
            value.get('schema') != 1 or value.get('kind') != 'mipsdvr-factory-seed' or
            value.get('directories') != DIRECTORIES):
        raise ValueError('Factory seed inspection provenance is missing')
    overlay = value.get('storage', {})
    if (not isinstance(overlay, dict) or set(overlay) != {'file', 'sha256', 'pages', 'metadata'} or
            overlay.get('file') != 'storage/premiere-overlay.sqlite3' or
            overlay.get('pages') != 0 or overlay.get('metadata') != 0):
        raise ValueError('Factory overlay provenance is not empty')
    empty = validate_empty_overlay(directory / overlay['file'])
    if overlay.get('sha256') != empty['sha256']:
        raise ValueError('Factory overlay differs from the inspected seed')
    names = [('runtime', 'runtime.ext4.gz')]
    if ('live_runtime' in value or (directory / 'live-runtime.ext4.gz').exists() or
            (directory / 'live-runtime.ext4.gz').is_symlink()):
        names.append(('live_runtime', 'live-runtime.ext4.gz'))
    runtime = value.get('runtime', {})
    for key, name in names:
        row = value.get(key, {})
        source_size = row.get('source_bytes')
        if (not isinstance(row, dict) or set(row) != {'file', 'sha256', 'source_sha256', 'source_bytes'} or
                row.get('file') != name or type(source_size) is not int or
                not 4096 <= source_size <= 64 * 1024 ** 3 or
                row.get('source_sha256') != runtime.get('source_sha256') or
                source_size != runtime.get('source_bytes')):
            raise ValueError('Factory runtime provenance is invalid')
        path = regular(directory / name)
        if sha(path) != row.get('sha256'):
            raise ValueError('Factory runtime compressed checksum differs')
        digest = hashlib.sha256()
        length = 0
        with gzip.open(path, 'rb') as stream:
            while block := stream.read(4 * 1024 * 1024):
                length += len(block)
                if length > source_size:
                    raise ValueError('Factory runtime expands beyond its declared size')
                digest.update(block)
        if length != source_size or digest.hexdigest() != row.get('source_sha256'):
            raise ValueError('Factory runtime expanded checksum differs')
    return {'passed': True, 'factory_only': True, 'runtime_files': len(names),
            'overlay_pages': 0, 'overlay_metadata': 0}
