"""Decrypt and list Endfield VFS `.blc` logical asset paths."""
from __future__ import annotations

import json
from pathlib import Path
import re
import struct
import sys

_BLC_KEY = bytes.fromhex(
    'E95B317AC4F828569D23A86BF271DCB53E846FA75C924D671DBA8E38F4CA52E1'
)


def rotl(value: int, count: int) -> int:
    return ((value << count) & 0xFFFFFFFF) | (value >> (32 - count))


def qr(state: list[int], a: int, b: int, c: int, d: int) -> None:
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] ^= state[a]
    state[d] = rotl(state[d], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] ^= state[c]
    state[b] = rotl(state[b], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] ^= state[a]
    state[d] = rotl(state[d], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] ^= state[c]
    state[b] = rotl(state[b], 7)


def chacha20_xor(
    data: bytearray, key: bytes, nonce: bytes, counter: int = 1
) -> bytes:
    """Decrypt/encrypt ``data`` in place using ChaCha20 and return bytes."""
    pos = 0
    while pos < len(data):
        st = (
            [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574]
            + list(struct.unpack('<8I', key))
            + [counter]
            + list(struct.unpack('<3I', nonce))
        )
        work = st[:]
        for _ in range(10):
            qr(work, 0, 4, 8, 12)
            qr(work, 1, 5, 9, 13)
            qr(work, 2, 6, 10, 14)
            qr(work, 3, 7, 11, 15)
            qr(work, 0, 5, 10, 15)
            qr(work, 1, 6, 11, 12)
            qr(work, 2, 7, 8, 13)
            qr(work, 3, 4, 9, 14)
        block = struct.pack(
            '<16I', *((work[i] + st[i]) & 0xFFFFFFFF for i in range(16))
        )
        chunk_len = min(64, len(data) - pos)
        for i in range(chunk_len):
            data[pos + i] ^= block[i]
        pos += chunk_len
        counter = (counter + 1) & 0xFFFFFFFF
    return bytes(data)


class _BlcReader:
    """Sequential binary reader for decrypted `.blc` payloads."""

    def __init__(self, buf: bytes) -> None:
        self.buf = buf
        self.offset = 0

    def read(self, count: int) -> bytes:
        chunk = self.buf[self.offset : self.offset + count]
        self.offset += count
        if len(chunk) != count:
            raise EOFError('truncated BLC')
        return chunk

    def u8(self) -> int:
        return self.read(1)[0]

    def u16(self) -> int:
        return struct.unpack('<H', self.read(2))[0]

    def i32(self) -> int:
        return struct.unpack('<i', self.read(4))[0]

    def u32(self) -> int:
        return struct.unpack('<I', self.read(4))[0]

    def i64(self) -> int:
        return struct.unpack('<q', self.read(8))[0]

    def u64(self) -> int:
        return struct.unpack('<Q', self.read(8))[0]

    def ascii(self, count: int) -> str:
        return self.read(count).decode('ascii', 'replace')


def norm(value: str) -> str:
    cleaned = re.sub(r'[^ -~/\\]', '', value).replace('\\', '/')
    match = re.search(r'(Data/|Assets/)[\x20-\x7e]+', cleaned, re.I)
    if match:
        cleaned = match.group(0)
    for prefix in ('Assets/StreamingAssets/', 'Assets/', 'Data/'):
        if cleaned.lower().startswith(prefix.lower()):
            cleaned = cleaned[len(prefix) :]
            break
    return cleaned.strip('/')


def parse_blc(
    path: Path,
) -> tuple[int, list[tuple[str, int, int, bool, str, str]]]:
    """Decrypt and parse a `.blc` manifest into logical path entries."""
    raw = path.read_bytes()
    data = bytearray(raw[12:])
    chacha20_xor(data, _BLC_KEY, raw[:12], 1)
    reader = _BlcReader(bytes(data[:-4]))
    paths: list[tuple[str, int, int, bool, str, str]] = []
    rawver = reader.i32()
    codever = rawver if rawver < 11 else 3
    blockver = reader.i32() if rawver < 11 else rawver
    _ = reader.ascii(reader.u16())
    _blockkey = f'{reader.u64():016X}'
    reader.i32()
    reader.i64()
    reader.u8()
    chunk_count = reader.i32()
    for _ in range(chunk_count):
        reader.read(16)
        reader.read(16)
        reader.i64()
        reader.u8()
        if codever > 3:
            _ = reader.u64() if codever >= 5 else reader.u32()
        file_count = reader.i32()
        for _ in range(file_count):
            raw_lp = reader.ascii(reader.u16())
            logical_path = norm(raw_lp)
            reader.i64()
            reader.read(16)
            md5 = reader.read(16).hex().upper()
            _off = reader.i64()
            length = reader.i64()
            file_type = reader.u8()
            encrypted = reader.u8() != 0
            _iv = reader.i64() if encrypted else 0
            if codever > 3:
                _ = reader.u64() if codever >= 5 else reader.u32()
            if logical_path:
                paths.append(
                    (logical_path, length, file_type, encrypted, md5, str(path))
                )
    return blockver, paths


def main(argv: list[str] | None = None) -> int:
    """Scan game VFS `.blc` files and write logical path inventory JSON."""
    args = sys.argv[1:] if argv is None else argv
    game = Path(
        args[0]
        if args
        else 'E:/Games/GRYPHLINK/games/Arknights Endfield'
    )
    roots = [
        game / 'Endfield_Data/StreamingAssets/VFS',
        game / 'Endfield_Data/Persistent/VFS',
    ]
    all_paths: list[tuple[str, str, int, int, bool, str, str]] = []
    errors: list[tuple[str, str]] = []
    for root in roots:
        if not root.exists():
            continue
        for blc_path in root.rglob('*.blc'):
            try:
                _bv, entries = parse_blc(blc_path)
                all_paths.extend(
                    (root.parent.name,) + item for item in entries
                )
            except (EOFError, OSError, ValueError, struct.error) as exc:
                errors.append((str(blc_path), repr(exc)))
    print('entries', len(all_paths), 'errors', len(errors))
    if errors:
        print('errs', errors[:5])
    hits = [
        (layer, lp, ln, ft, enc, md5)
        for layer, lp, ln, ft, enc, md5, _src in all_paths
        if 'zhuangfy' in lp.lower() or 'zhuangfang' in lp.lower()
    ]
    print('zhuangfy hits', len(hits))
    for hit in sorted(set(hits), key=lambda x: x[1])[:500]:
        print('\t'.join(map(str, hit)))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from studio.paths import data_root
    out = data_root() / 'outputs/reports/vfs-logical-paths.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            [
                {
                    'layer': a,
                    'path': b,
                    'length': c,
                    'type': d,
                    'encrypted': e,
                    'md5': f,
                }
                for a, b, c, d, e, f, *_ in all_paths
            ],
            ensure_ascii=False,
            indent=1,
        ),
        encoding='utf-8',
    )
    print('saved', out)
    return 0


if __name__ == '__main__':
    main()
