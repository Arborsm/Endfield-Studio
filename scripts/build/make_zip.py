"""Create cross-platform ZIP archives with POSIX forward-slash entry names.

Windows PowerShell 5.1's ``Compress-Archive`` writes backslashes (``\\``) into
ZIP entry paths, violating ZIP APPNOTE 4.4.17.1 and breaking non-Windows or
strict unpackers.  This helper always writes ``/`` separators and verifies the
resulting archive has no backslash entry names.

Usage:
    python scripts/build/make_zip.py <source_file_or_dir> <dest_zip>
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import zipfile


def create_posix_zip(source: Path, dest: Path, *, compress_level: int = 6) -> int:
    """Package ``source`` (file or directory contents) into ``dest`` with ``/`` paths.

    Returns the number of file entries written.
    """
    src = Path(source).resolve()
    dst = Path(dest).resolve()
    if not src.exists():
        raise FileNotFoundError(f'Source path does not exist: {src}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()

    count = 0
    with zipfile.ZipFile(
        dst,
        mode='w',
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=compress_level,
    ) as zf:
        if src.is_file():
            arcname = src.name.replace('\\', '/')
            zf.write(src, arcname=arcname)
            count = 1
        else:
            for item in sorted(src.rglob('*')):
                if item.is_dir():
                    continue
                rel = item.relative_to(src).as_posix()
                if '\\' in rel:
                    raise ValueError(f'Backslash in ZIP entry name: {rel!r}')
                zf.write(item, arcname=rel)
                count += 1

    with zipfile.ZipFile(dst, mode='r') as zf:
        bad = [name for name in zf.namelist() if '\\' in name]
        if bad:
            raise RuntimeError(f'ZIP archive contains backslash entries: {bad[:5]}')
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Create a POSIX-slash ZIP archive from a file or directory.'
    )
    parser.add_argument('source', type=Path, help='Source file or directory to archive')
    parser.add_argument('dest', type=Path, help='Destination .zip file path')
    parser.add_argument('--level', type=int, default=6, help='DEFLATE compression level (0-9)')
    args = parser.parse_args(argv)
    n = create_posix_zip(args.source, args.dest, compress_level=args.level)
    print(f'ZIP_CREATED {args.dest} ({n} files)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
