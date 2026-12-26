"""Read a remote file a piece at a time, as if it were a local one."""

import io
from collections.abc import Callable

BLOCK_BYTES = 65_536
# Past this much, fetching the whole file once is the better deal.
MAX_RANGED_BYTES = 8 * 1024 * 1024

# (start, end) -> the bytes from start up to, not including, end; or None if
# the host cannot serve part of a file.
FetchRange = Callable[[int, int], bytes | None]


class RangeUnavailable(Exception):
    """The file cannot be read in pieces; read it whole instead."""


class RangedFile(io.RawIOBase):
    """A read-only, seekable file whose bytes are fetched in blocks on demand."""

    def __init__(self, fetch: FetchRange, size: int):
        super().__init__()
        self._fetch = fetch
        self._size = size
        self._position = 0
        self._blocks: dict[int, bytes] = {}
        self.fetched_bytes = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self._size}
        if whence not in base:
            raise ValueError(f"invalid whence: {whence}")
        position = base[whence] + offset
        if position < 0:
            # What a real file raises, so callers treat the two alike.
            raise OSError("negative seek position")
        self._position = position
        return position

    def read(self, size: int = -1) -> bytes:
        """Up to `size` bytes: fewer only at the end of the file."""
        end = self._size if size is None or size < 0 else self._position + size
        end = min(end, self._size)
        if self._position < end:
            self._load(self._position // BLOCK_BYTES, (end - 1) // BLOCK_BYTES)
        parts = []
        while self._position < end:
            index, offset = divmod(self._position, BLOCK_BYTES)
            part = self._blocks[index][offset : offset + end - self._position]
            parts.append(part)
            self._position += len(part)
        return b"".join(parts)

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def _load(self, first: int, last: int) -> None:
        """Have blocks `first` to `last`, fetching each run of missing ones
        in a single request."""
        index = first
        while index <= last:
            if index in self._blocks:
                index += 1
                continue
            run_end = index
            while run_end < last and run_end + 1 not in self._blocks:
                run_end += 1
            self._fetch_blocks(index, run_end)
            index = run_end + 1

    def _fetch_blocks(self, first: int, last: int) -> None:
        start = first * BLOCK_BYTES
        end = min((last + 1) * BLOCK_BYTES, self._size)
        if self.fetched_bytes + end - start > MAX_RANGED_BYTES:
            raise RangeUnavailable("too much of the file is needed")
        data = self._fetch(start, end)
        if data is None or len(data) != end - start:
            raise RangeUnavailable("the host did not return the bytes asked for")
        self.fetched_bytes += len(data)
        for index in range(first, last + 1):
            offset = (index - first) * BLOCK_BYTES
            self._blocks[index] = data[offset : offset + BLOCK_BYTES]
