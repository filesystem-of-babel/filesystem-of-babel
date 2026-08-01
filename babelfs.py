
from __future__ import annotations

import argparse
import errno
import hashlib
import os
import posixpath
import random
import stat
import struct
import sys
import time
import zlib
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Iterable, Optional, Sequence, Tuple

try:
    from fuse import FUSE, FuseOSError, Operations as FuseOperations
except Exception:  
    FUSE = None  

    class FuseOSError(OSError):  
        def __init__(self, errno_code: int):
            super().__init__(errno_code, os.strerror(errno_code))
            self.errno = errno_code

    class FuseOperations:  
        pass







DEFAULT_SEED = "q7m4v9x2c8p1r5t0b6n3s8d4f1h9k2z"


@dataclass(frozen=True)
class BabelConfig:
    seed: str = DEFAULT_SEED
    cache_entries: int = 256
    path_max: int = 8196
    page_size: int = 4096
    image_side: int = 48

    @property
    def max_path_depth_hint(self) -> int:
        
        return max(1, self.path_max // 4)







@dataclass(frozen=True)
class NamespaceEntry:
    name: str
    kind: str  
    child_index: int







def strip_outer_quotes(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
        return s[1:-1]
    return s


def normalize_search_query(text: str) -> str:
    
    
    return strip_outer_quotes(text).strip()


def normalize_sha256_input(text: str) -> str:
    s = strip_outer_quotes(text).strip()
    low = s.lower()
    if low.startswith("sha256:"):
        s = s[7:]
    elif low.startswith("sha256="):
        s = s[7:]
    s = "".join(s.split()).lower()

    if len(s) != 64:
        raise ValueError("sha256 digest must be exactly 64 hex characters")

    hexdigits = set("0123456789abcdef")
    if any(c not in hexdigits for c in s):
        raise ValueError("sha256 digest must be hexadecimal")
    return s







class BabelGenerator:
    """
    A lazy, deterministic Library of Babel.

    Every directory contains:
      - more directories
      - text files
      - noise image files

    Nothing is materialized until a directory is explored or a file is opened.
    The only hard limit is the filesystem/path-length ceiling.
    """

    DIR_CHILDREN = 224
    TXT_CHILDREN = 16
    PNG_CHILDREN = 16

    DIR_NAME_LEN = 3
    FILE_BASE_LEN = 3

    _name_alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    _text_alphabet = (
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789"
        "    "
        ".,;:!?()[]{}<>/+*=\\|@#$%^&_-~"
        "\n"
    )


    def __init__(self, config: BabelConfig):
        self.config = config
        
        
        
        
        
        self._children_cache: "OrderedDict[Tuple[str, int], Tuple[NamespaceEntry, ...]]" = OrderedDict()
        self._children_cache_max = max(64, config.cache_entries)

    
    
    

    def _coerce_path(self, path: Any) -> str:
        if isinstance(path, bytes):
            path = path.decode("utf-8", errors="surrogateescape")
        if not path:
            return "/"
        return str(path)

    def _normalize_path(self, path: Any) -> str:
        path = self._coerce_path(path)
        norm = posixpath.normpath(path)
        if norm in {".", ""}:
            return "/"
        if not norm.startswith("/"):
            norm = "/" + norm
        return norm

    def _split_parts(self, path: Any) -> list[str]:
        path = self._normalize_path(path)
        if path == "/":
            return []
        return [p for p in path.strip("/").split("/") if p]

    def _join_path(self, parent: str, child: str) -> str:
        parent = self._normalize_path(parent)
        if parent == "/":
            return "/" + child
        return parent.rstrip("/") + "/" + child

    def _path_fits(self, parent: str, name: str) -> bool:
        full = self._join_path(parent, name)
        return len(full) <= self.config.path_max

    
    
    

    def _entry_digest(self, parent_path: str, child_index: int, level: int) -> bytes:
        h = hashlib.blake2b(digest_size=32)
        h.update(self.config.seed.encode("utf-8"))
        h.update(b"\0")
        h.update(parent_path.encode("utf-8", errors="surrogateescape"))
        h.update(b"\0")
        h.update(child_index.to_bytes(2, "big", signed=False))
        h.update(bytes([level & 0xFF]))
        return h.digest()

    def _name_from_digest(self, digest: bytes, length: int) -> str:
        alphabet = self._name_alphabet
        raw = digest + hashlib.blake2b(digest, digest_size=16).digest()
        return "".join(alphabet[raw[i] % len(alphabet)] for i in range(length))

    def _kind_for_child(self, child_index: int) -> str:
        if child_index < self.DIR_CHILDREN:
            return "dir"
        if child_index < self.DIR_CHILDREN + self.TXT_CHILDREN:
            return "txt"
        return "png"

    def _cache_put(self, key: Tuple[str, int], result: Tuple[NamespaceEntry, ...]) -> None:
        self._children_cache[key] = result
        self._children_cache.move_to_end(key)
        while len(self._children_cache) > self._children_cache_max:
            self._children_cache.popitem(last=False)

    def _make_children(self, parent_path: str, level: int) -> Tuple[NamespaceEntry, ...]:
        key = (parent_path, level)
        cached = self._children_cache.get(key)
        if cached is not None:
            self._children_cache.move_to_end(key)
            return cached

        if len(parent_path) > self.config.path_max:
            result: Tuple[NamespaceEntry, ...] = tuple()
            self._cache_put(key, result)
            return result

        used: set[str] = set()
        entries: list[NamespaceEntry] = []

        for child_index in range(256):
            kind = self._kind_for_child(child_index)
            salt = 0

            while True:
                digest = self._entry_digest(parent_path, child_index + (salt << 8), level)
                if kind == "dir":
                    base = self._name_from_digest(digest, self.DIR_NAME_LEN)
                    name = base
                elif kind == "txt":
                    base = self._name_from_digest(digest, self.FILE_BASE_LEN)
                    name = f"{base}.txt"
                else:
                    base = self._name_from_digest(digest, self.FILE_BASE_LEN)
                    name = f"{base}.png"

                if name not in used and self._path_fits(parent_path, name):
                    used.add(name)
                    entries.append(NamespaceEntry(name=name, kind=kind, child_index=child_index))
                    break

                salt += 1
                if salt > 64:
                    break

        result = tuple(entries)
        self._cache_put(key, result)
        return result

    def _children_for_dir(self, dir_path: Any) -> Tuple[NamespaceEntry, ...]:
        dir_path = self._normalize_path(dir_path)
        parts = self._split_parts(dir_path)
        return self._make_children(dir_path, level=len(parts))

    def _reverse_for_dir(self, dir_path: Any) -> Dict[str, NamespaceEntry]:
        dir_path = self._normalize_path(dir_path)
        parts = self._split_parts(dir_path)
        children = self._make_children(dir_path, level=len(parts))
        return {entry.name: entry for entry in children}

    def resolve(self, path: Any) -> tuple[str, Optional[NamespaceEntry]]:
        """
        Returns (kind, entry)
          kind: "root", "dir", "txt", "png", or "missing"
          entry: the matching NamespaceEntry for the final path component
        """
        path = self._normalize_path(path)
        if len(path) > self.config.path_max:
            return "missing", None
        if path == "/":
            return "root", None

        parts = self._split_parts(path)
        parent = "/"

        for i, part in enumerate(parts):
            entries = self._reverse_for_dir(parent)
            entry = entries.get(part)
            if entry is None:
                return "missing", None

            last = i == len(parts) - 1
            expected_kind = self._kind_for_child(entry.child_index)
            if expected_kind != entry.kind:
                return "missing", None

            if last:
                return entry.kind, entry

            if entry.kind != "dir":
                return "missing", None

            parent = self._join_path(parent, part)

        return "missing", None

    
    
    

    def _path_seed(self, path: str, kind: str) -> int:
        h = hashlib.blake2b(digest_size=16)
        h.update(self.config.seed.encode("utf-8"))
        h.update(b"\0")
        h.update(kind.encode("ascii"))
        h.update(b"\0")
        h.update(self._normalize_path(path).encode("utf-8", errors="surrogateescape"))
        return int.from_bytes(h.digest(), "big")

    def _generate_text_bytes(self, path: str) -> bytes:
        rng = random.Random(self._path_seed(path, "txt"))
        out = bytearray()

        while len(out) < self.config.page_size:
            mode = rng.randrange(6)
            if mode == 0:
                chunk = "".join(rng.choice(self._text_alphabet) for _ in range(rng.randint(32, 128)))
            elif mode == 1:
                chunk = "".join(rng.choice(self._text_alphabet) for _ in range(rng.randint(4, 24))) + "\n"
            elif mode == 2:
                chunk = "".join(rng.choice(self._text_alphabet) for _ in range(rng.randint(16, 96)))
            elif mode == 3:
                chunk = "".join(rng.choice(self._text_alphabet) for _ in range(rng.randint(1, 12))) + "\n"
            elif mode == 4:
                alphabet = self._text_alphabet.replace("\n", "")
                chunk = "".join(rng.choice(alphabet) for _ in range(rng.randint(48, 160)))
            else:
                burst = []
                for _ in range(rng.randint(16, 80)):
                    c = rng.choice(self._text_alphabet)
                    if c.isalpha() and rng.random() < 0.5:
                        c = c.swapcase()
                    burst.append(c)
                chunk = "".join(burst)

            out.extend(chunk.encode("ascii", errors="replace"))

        return bytes(out[: self.config.page_size])

    def _png_chunk(self, chunk_type: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + chunk_type
            + data
            + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
        )

    def _generate_png_bytes(self, path: str) -> bytes:
        rng = random.Random(self._path_seed(path, "png"))
        side = self.config.image_side

        signature = b"\x89PNG\r\n\x1a\n"
        ihdr = struct.pack(
            ">IIBBBBB",
            side,
            side,
            8,  
            2,  
            0,  
            0,  
            0,  
        )

        raw = bytearray()
        for _y in range(side):
            raw.append(0)
            for _x in range(side * 3):
                raw.append(rng.randrange(256))

        idat = zlib.compress(bytes(raw), level=9)
        return (
            signature
            + self._png_chunk(b"IHDR", ihdr)
            + self._png_chunk(b"IDAT", idat)
            + self._png_chunk(b"IEND", b"")
        )

    def generate_bytes(self, path: Any, kind: str) -> bytes:
        path = self._normalize_path(path)
        if kind == "txt":
            return self._generate_text_bytes(path)
        if kind == "png":
            return self._generate_png_bytes(path)
        raise ValueError(f"unknown file kind: {kind}")

    def generate_text(self, path: Any) -> str:
        return self.generate_bytes(path, "txt").decode("ascii", errors="replace")







class LRUCache:
    """
    Per-process, bounded cache. Capped at `max_items` entries - once full,
    the least-recently-used entry is evicted on every insert. This is what
    keeps memory flat no matter how much of the (effectively infinite)
    library a process walks.
    """

    def __init__(self, max_items: int):
        self.max_items = max(0, int(max_items))
        self._items: "OrderedDict[Any, Any]" = OrderedDict()

    def get(self, key: Any) -> Any:
        if key not in self._items:
            return None
        self._items.move_to_end(key)
        return self._items[key]

    def put(self, key: Any, value: Any) -> None:
        if self.max_items <= 0:
            return
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def pop(self, key: Any, default=None) -> Any:
        return self._items.pop(key, default)

    def clear(self) -> None:
        self._items.clear()







def _now() -> float:
    return time.time()


class BabelFS(FuseOperations):
    """
    Read-only FUSE filesystem.

    - Directories are created lazily.
    - Each directory contains more directories and files.
    - File contents are generated only on open/read.
    - Cached entries are evicted when no longer referenced.
    - Nothing expands past the configured path length.
    """

    def __init__(self, generator: BabelGenerator):
        self.gen = generator
        self.dir_cache = LRUCache(generator.config.cache_entries)
        self.file_cache = LRUCache(generator.config.cache_entries)
        self.dir_refcount: Dict[str, int] = {}
        self.file_refcount: Dict[str, int] = {}
        self._next_fh = 1
        self._open_dirs: Dict[int, str] = {}
        self._open_files: Dict[int, Tuple[str, str]] = {}

    
    
    

    def _alloc_fh(self) -> int:
        fh = self._next_fh
        self._next_fh += 1
        return fh

    def _inc_ref(self, refs: Dict[str, int], key: str) -> None:
        refs[key] = refs.get(key, 0) + 1

    def _dec_ref(self, refs: Dict[str, int], key: str) -> int:
        if key not in refs:
            return 0
        refs[key] -= 1
        if refs[key] <= 0:
            refs.pop(key, None)
            return 0
        return refs[key]

    def _dir_entries(self, path: Any) -> Optional[Tuple[NamespaceEntry, ...]]:
        path = self.gen._normalize_path(path)
        if len(path) > self.gen.config.path_max:
            return None

        cached = self.dir_cache.get(path)
        if cached is not None:
            return cached

        kind, _ = self.gen.resolve(path)
        if kind not in {"root", "dir"}:
            return None

        entries = self.gen._children_for_dir(path)
        self.dir_cache.put(path, entries)
        return entries

    def _file_bytes(self, path: Any, kind: str) -> bytes:
        path = self.gen._normalize_path(path)
        cached = self.file_cache.get(path)
        if cached is not None:
            return cached

        data = self.gen.generate_bytes(path, kind)
        self.file_cache.put(path, data)
        return data

    def _read_only(self) -> None:
        raise FuseOSError(errno.EROFS)

    def _dir_link_count(self, path: str) -> int:
        entries = self._dir_entries(path)
        if not entries:
            return 2
        return 2 + sum(1 for e in entries if e.kind == "dir")

    def _file_size(self, path: str, kind: str) -> int:
        if kind == "txt":
            return self.gen.config.page_size
        if kind == "png":
            return len(self.gen.generate_bytes(path, kind))
        raise ValueError(f"unknown file kind: {kind}")

    def _resolve_open_file(self, fh: int, path: Any = None) -> Tuple[str, str]:
        if fh in self._open_files:
            return self._open_files[fh]
        if path is not None:
            path = self.gen._normalize_path(path)
            kind, _ = self.gen.resolve(path)
            if kind in {"txt", "png"}:
                return path, kind
        raise FuseOSError(errno.EBADF)

    
    
    

    def init(self, path):
        return None

    def destroy(self, path):
        self.dir_cache.clear()
        self.file_cache.clear()
        self.dir_refcount.clear()
        self.file_refcount.clear()
        self._open_dirs.clear()
        self._open_files.clear()

    def getattr(self, path, fh=None):
        path = self.gen._normalize_path(path)
        now = _now()
        kind, _ = self.gen.resolve(path)

        if kind in {"root", "dir"}:
            return {
                "st_mode": stat.S_IFDIR | 0o555,
                "st_nlink": self._dir_link_count(path),
                "st_size": 0,
                "st_ctime": now,
                "st_mtime": now,
                "st_atime": now,
            }

        if kind in {"txt", "png"}:
            return {
                "st_mode": stat.S_IFREG | 0o444,
                "st_nlink": 1,
                "st_size": self._file_size(path, kind),
                "st_ctime": now,
                "st_mtime": now,
                "st_atime": now,
            }

        raise FuseOSError(errno.ENOENT)

    def readdir(self, path, fh):
        entries = self._dir_entries(path)
        if entries is None:
            raise FuseOSError(errno.ENOTDIR)

        yield "."
        yield ".."
        for entry in entries:
            yield entry.name

    def opendir(self, path):
        path = self.gen._normalize_path(path)
        kind, _ = self.gen.resolve(path)
        if kind == "missing":
            raise FuseOSError(errno.ENOENT)
        if kind in {"txt", "png"}:
            raise FuseOSError(errno.ENOTDIR)

        self._inc_ref(self.dir_refcount, path)
        self._dir_entries(path)

        fh = self._alloc_fh()
        self._open_dirs[fh] = path
        return fh

    def releasedir(self, path, fh):
        path = self.gen._normalize_path(path)
        open_path = self._open_dirs.pop(fh, path)

        if self._dec_ref(self.dir_refcount, open_path) == 0:
            self.dir_cache.pop(open_path, None)
        return 0

    def access(self, path, mode):
        kind, _ = self.gen.resolve(path)
        if kind == "missing":
            raise FuseOSError(errno.ENOENT)
        if mode & os.W_OK:
            raise FuseOSError(errno.EROFS)
        return 0

    def open(self, path, flags):
        if (flags & os.O_ACCMODE) != os.O_RDONLY:
            raise FuseOSError(errno.EROFS)

        path = self.gen._normalize_path(path)
        kind, _ = self.gen.resolve(path)
        if kind not in {"txt", "png"}:
            raise FuseOSError(errno.ENOENT)

        self._inc_ref(self.file_refcount, path)
        data = self._file_bytes(path, kind)
        self.file_cache.put(path, data)

        fh = self._alloc_fh()
        self._open_files[fh] = (path, kind)
        return fh

    def read(self, path, size, offset, fh):
        open_path, kind = self._resolve_open_file(fh, path)
        data = self.file_cache.get(open_path)
        if data is None:
            data = self._file_bytes(open_path, kind)
        return data[offset : offset + size]

    def release(self, path, fh):
        path = self.gen._normalize_path(path)
        open_info = self._open_files.pop(fh, None)
        if open_info is None:
            open_info = (path, self.gen.resolve(path)[0])

        open_path, kind = open_info
        if kind in {"txt", "png"} and self._dec_ref(self.file_refcount, open_path) == 0:
            self.file_cache.pop(open_path, None)
        return 0

    def statfs(self, path):
        blocks = 1 << 30
        files = 1 << 40
        size = self.gen.config.page_size
        return {
            "f_bsize": size,
            "f_frsize": size,
            "f_blocks": blocks,
            "f_bfree": blocks,
            "f_bavail": blocks,
            "f_files": files,
            "f_ffree": files,
            "f_favail": files,
            "f_flag": 0,
            "f_namemax": 255,
        }

    
    def chmod(self, path, mode):
        self._read_only()

    def chown(self, path, uid, gid):
        self._read_only()

    def create(self, path, mode, fi=None):
        self._read_only()

    def mkdir(self, path, mode):
        self._read_only()

    def mknod(self, path, mode, dev):
        self._read_only()

    def rename(self, old, new):
        self._read_only()

    def rmdir(self, path):
        self._read_only()

    def truncate(self, path, length, fh=None):
        self._read_only()

    def unlink(self, path):
        self._read_only()

    def write(self, path, data, offset, fh):
        self._read_only()

    def utimens(self, path, times=None):
        self._read_only()

    def flush(self, path, fh):
        return 0

    def fsync(self, path, datasync, fh):
        return 0

    def fsyncdir(self, path, datasync, fh):
        return 0







def iter_file_paths(generator: BabelGenerator, limit: Optional[int] = None):
    """
    Deterministically walk the lazy universe and yield file paths.

    Files are visited breadth-first by directory, with files in each directory
    checked before pushing deeper subdirectories.
    """
    queue: Deque[str] = deque(["/"])
    scanned = 0

    while queue:
        dir_path = queue.popleft()
        entries = generator._children_for_dir(dir_path)

        for entry in entries:
            child_path = generator._join_path(dir_path, entry.name)
            if entry.kind == "dir":
                queue.append(child_path)
            else:
                yield child_path, entry.kind
                scanned += 1
                if limit is not None and scanned >= limit:
                    return


def search_library(
    generator: BabelGenerator,
    query: str,
    limit: Optional[int] = None,
    progress_every: int = 50_000,
    case_sensitive: bool = True,
) -> int:
    if not query:
        raise ValueError("query must not be empty")

    
    
    max_files = limit
    needle = query.encode("utf-8", errors="ignore")
    needle_lower = query.casefold().encode("utf-8", errors="ignore")

    if max_files is None:
        print(f"[search] scanning the entire library for: {query!r} (this will take a very long time)")
    else:
        print(f"[search] scanning up to {max_files:,} files for: {query!r}")
    start = time.time()

    for scanned, (path, kind) in enumerate(iter_file_paths(generator, limit=max_files), start=1):
        data = generator.generate_bytes(path, kind)
        hay = data if case_sensitive else data.lower()
        q = needle if case_sensitive else needle_lower

        if q in hay:
            pos = hay.find(q)
            elapsed = time.time() - start
            sha256 = hashlib.sha256(data).hexdigest()

            snippet_start = max(0, pos - 60)
            snippet_end = min(len(data), pos + len(q) + 60)
            snippet = data[snippet_start:snippet_end].decode("latin1", errors="replace").replace("\n", "⏎")
            line_no = data[:pos].count(b"\n") + 1
            last_nl = data.rfind(b"\n", 0, pos)
            col_no = pos + 1 if last_nl < 0 else (pos - last_nl)

            print(f"[found] path={path}")
            print(f"[found] kind={kind}")
            print(f"[found] sha256={sha256}")
            print(f"[found] line={line_no} column={col_no} offset={pos}")
            print(f"[found] snippet={snippet}")
            print(f"[found] elapsed={elapsed:.2f}s")
            return scanned

        if progress_every and scanned % progress_every == 0:
            elapsed = time.time() - start
            rate = scanned / elapsed if elapsed > 0 else 0.0
            if max_files is not None:
                remaining = (max_files - scanned) / rate if rate > 0 else float("inf")
                eta = f" | ETA ~ {remaining/60:.1f} min"
                total = f"{max_files:,}"
            else:
                eta = ""
                total = "?"
            print(
                f"[search] {scanned:,}/{total} files | "
                f"{rate:,.0f} files/s{eta}"
            )

    elapsed = time.time() - start
    scanned_total = f"{max_files:,}" if max_files is not None else "the entire library"
    print(f"[search] not found after {scanned_total} files in {elapsed:.2f}s")
    return -1


def sha_search_library(
    generator: BabelGenerator,
    digest_hex: str,
    limit: Optional[int] = None,
    progress_every: int = 50_000,
) -> int:
    target = normalize_sha256_input(digest_hex)
    max_files = limit

    if max_files is None:
        print(f"[sha-search] scanning the entire library for sha256={target} (this will take a very long time)")
    else:
        print(f"[sha-search] scanning up to {max_files:,} files for sha256={target}")
    start = time.time()

    for scanned, (path, kind) in enumerate(iter_file_paths(generator, limit=max_files), start=1):
        data = generator.generate_bytes(path, kind)
        sha256 = hashlib.sha256(data).hexdigest()
        if sha256 == target:
            elapsed = time.time() - start
            print(f"[found] path={path}")
            print(f"[found] kind={kind}")
            print(f"[found] sha256={sha256}")
            print(f"[found] elapsed={elapsed:.2f}s")
            return scanned

        if progress_every and scanned % progress_every == 0:
            elapsed = time.time() - start
            rate = scanned / elapsed if elapsed > 0 else 0.0
            if max_files is not None:
                remaining = (max_files - scanned) / rate if rate > 0 else float("inf")
                eta = f" | ETA ~ {remaining/60:.1f} min"
                total = f"{max_files:,}"
            else:
                eta = ""
                total = "?"
            print(
                f"[sha-search] {scanned:,}/{total} files | "
                f"{rate:,.0f} files/s{eta}"
            )

    elapsed = time.time() - start
    scanned_total = f"{max_files:,}" if max_files is not None else "the entire library"
    print(f"[sha-search] not found after {scanned_total} files in {elapsed:.2f}s")
    return -1







def build_generator(args) -> BabelGenerator:
    if args.page_size < 1:
        raise ValueError("page_size must be >= 1")
    if args.cache_entries < 0:
        raise ValueError("cache_entries must be >= 0")
    if args.image_side < 1:
        raise ValueError("image_side must be >= 1")

    
    
    return BabelGenerator(
        BabelConfig(
            seed=args.seed,
            cache_entries=args.cache_entries,
            page_size=args.page_size,
            image_side=args.image_side,
        )
    )


def cmd_mount(args) -> int:
    if FUSE is None:
        print("[error] fusepy is required to mount this filesystem.", file=sys.stderr)
        print("[error] install it with: pip install fusepy", file=sys.stderr)
        return 2

    generator = build_generator(args)
    fs = BabelFS(generator)
    os.makedirs(args.mountpoint, exist_ok=True)

    print(f"[mount] mounting The Library of Babel at {args.mountpoint}")
    print(f"[mount] seed: {generator.config.seed}")
    print(f"[mount] path max: {generator.config.path_max}")
    print(f"[mount] text page size: {generator.config.page_size}")
    print(f"[mount] image side: {generator.config.image_side}x{generator.config.image_side}")
    print(f"[mount] cache entries: {generator.config.cache_entries}")
    print("[mount] ctrl-c to unmount")

    FUSE(
        fs,
        args.mountpoint,
        foreground=not args.daemon,
        ro=True,
        nothreads=False,
        allow_other=args.allow_other,
    )
    return 0


def cmd_search(args) -> int:
    generator = build_generator(args)
    query = normalize_search_query(args.query)
    found = search_library(
        generator,
        query,
        limit=args.limit,
        progress_every=args.progress_every,
        case_sensitive=not args.ignore_case,
    )
    return 0 if found >= 0 else 1


def cmd_sha_search(args) -> int:
    generator = build_generator(args)
    digest_hex = normalize_sha256_input(args.digest)
    found = sha_search_library(
        generator,
        digest_hex,
        limit=args.limit,
        progress_every=args.progress_every,
    )
    return 0 if found >= 0 else 1


def cmd_sha256(args) -> int:
    generator = build_generator(args)
    path = generator._normalize_path(args.path)
    kind, _ = generator.resolve(path)
    if kind == "missing":
        print(f"[error] path not found: {path}", file=sys.stderr)
        return 1
    if kind in {"root", "dir"}:
        print(f"[error] {path} is a directory", file=sys.stderr)
        return 1

    data = generator.generate_bytes(path, kind)
    digest = hashlib.sha256(data).hexdigest()
    print(f"[sha256] path={path}")
    print(f"[sha256] kind={kind}")
    print(f"[sha256] sha256={digest}")
    return 0


def cmd_show(args) -> int:
    generator = build_generator(args)
    path = generator._normalize_path(args.path)
    kind, _ = generator.resolve(path)
    if kind == "missing":
        print(f"[error] path not found: {path}", file=sys.stderr)
        return 1
    if kind in {"root", "dir"}:
        print(f"[error] {path} is a directory", file=sys.stderr)
        return 1

    data = generator.generate_bytes(path, kind)
    if kind == "txt":
        sys.stdout.write(data.decode("ascii", errors="replace"))
    else:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    return 0


def make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="babelfs.py",
        description="The Library of Babel: a lazy deterministic filesystem of random noise",
    )
    p.add_argument("--seed", default=DEFAULT_SEED, help="master seed for generation")
    p.add_argument("--cache-entries", type=int, default=256, help="starting per-process cache size (uncapped growth)")
    p.add_argument("--page-size", type=int, default=4096, help="size of generated text files")
    p.add_argument("--image-side", type=int, default=48, help="side length for generated PNGs")

    sub = p.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("mount", help="mount the library")
    pm.add_argument("mountpoint", help="directory to mount onto")
    pm.add_argument("--daemon", action="store_true", help="run in background if supported")
    pm.add_argument("--allow-other", action="store_true", help="allow other users to access the mount")
    pm.set_defaults(func=cmd_mount)

    ps = sub.add_parser("search", help="brute-force search the entire library for a string")
    ps.add_argument("query", help="text to search for")
    ps.add_argument("--limit", type=int, default=None, help="max files to scan (default: unlimited - scans all of babel)")
    ps.add_argument("--progress-every", type=int, default=50_000, help="print progress every N files")
    ps.add_argument("--ignore-case", action="store_true", help="case-insensitive search in text files")
    ps.set_defaults(func=cmd_search)

    psha = sub.add_parser("sha-search", help="find a file by SHA256 digest across the entire library")
    psha.add_argument("digest", help="sha256 hex digest (with or without sha256: prefix)")
    psha.add_argument("--limit", type=int, default=None, help="max files to scan (default: unlimited - scans all of babel)")
    psha.add_argument("--progress-every", type=int, default=50_000, help="print progress every N files")
    psha.set_defaults(func=cmd_sha_search)

    ph = sub.add_parser("sha256", aliases=["hash"], help="print SHA256 for one file path")
    ph.add_argument("path", help="file path to hash")
    ph.set_defaults(func=cmd_sha256)

    pv = sub.add_parser("show", help="print one file's generated content")
    pv.add_argument("path", help="file path to display")
    pv.set_defaults(func=cmd_show)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n[exit] interrupted")
        return 130
    except BrokenPipeError:
        return 141
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
