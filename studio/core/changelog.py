"""Read and extract versioned sections from the repository CHANGELOG.md."""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ChangelogSection:
    version: str
    date: str
    body: str


def normalize_version(raw: str) -> str:
    value = str(raw or '').strip()
    if value.startswith('[') and value.endswith(']'):
        value = value[1:-1].strip()
    if value.lower().startswith('v') and len(value) > 1 and value[1].isdigit():
        value = value[1:]
    return value.strip()


def parse_version_tuple(raw: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r'\d+', normalize_version(raw))]
    return tuple(nums) if nums else (0,)


def is_version_newer(candidate: str, baseline: str) -> bool:
    ct = parse_version_tuple(candidate)
    bt = parse_version_tuple(baseline)
    n = max(len(ct), len(bt))
    return ct + (0,) * (n - len(ct)) > bt + (0,) * (n - len(bt))


_is_version_newer = is_version_newer


def parse_changelog(text: str) -> list[ChangelogSection]:
    sections: list[ChangelogSection] = []
    current_version = ''
    current_date = ''
    current_lines: list[str] | None = None

    def flush() -> None:
        nonlocal current_lines
        if current_lines is not None and current_version:
            body = '\n'.join(current_lines).strip()
            sections.append(ChangelogSection(current_version, current_date, body))
        current_lines = None

    for line in str(text or '').splitlines():
        m = re.match(r'^##(?!#)\s+(.+?)\s*$', line)
        if m:
            flush()
            title = m.group(1).strip()
            version_part, sep, date_part = title.partition(' - ')
            current_version = version_part.strip().strip('[]')
            current_date = date_part.strip() if sep else ''
            current_lines = []
        elif current_lines is not None:
            current_lines.append(line)
    flush()
    return sections


def load_changelog_text(root: Path) -> str:
    return (Path(root) / 'CHANGELOG.md').read_text(encoding='utf-8-sig')


def extract_version_notes(text: str, version: str) -> str:
    target = normalize_version(version).lower()
    for section in parse_changelog(text):
        if normalize_version(section.version).lower() == target:
            return section.body.strip()
    return ''


def extract_upgrade_notes(text: str, current_version: str, previous_version: str = '') -> str:
    sections = [s for s in parse_changelog(text) if normalize_version(s.version).lower() not in {'unreleased', '未发布'}]
    if not sections:
        return ''

    cur_norm = normalize_version(current_version)
    prev_norm = normalize_version(previous_version)
    chosen: list[ChangelogSection] = []
    if prev_norm and prev_norm != cur_norm:
        chosen = [
            s for s in sections
            if _is_version_newer(normalize_version(s.version), prev_norm)
            and not _is_version_newer(normalize_version(s.version), cur_norm)
        ]
        chosen.sort(key=lambda s: parse_version_tuple(s.version), reverse=True)

    if not chosen:
        chosen = [s for s in sections if normalize_version(s.version) == cur_norm]
    if not chosen:
        return ''

    rendered: list[str] = []
    for section in chosen:
        heading = f"## [{section.version}]" + (f" - {section.date}" if section.date else '')
        rendered.append((heading + '\n\n' + section.body).strip())
    return '\n\n'.join(rendered).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Extract a version section from CHANGELOG.md')
    parser.add_argument('version', help='version to extract, with or without leading v')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[2]), help='repository root containing CHANGELOG.md')
    parser.add_argument('--output', default='', help='write extracted notes to this file instead of stdout')
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        text = load_changelog_text(root)
    except (OSError, ValueError) as exc:
        print(f'ERROR: failed to read CHANGELOG.md: {exc}', file=sys.stderr)
        return 1
    notes = extract_version_notes(text, args.version)
    if not notes:
        print(f'ERROR: CHANGELOG.md has no section for version {args.version}', file=sys.stderr)
        return 2

    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(notes + '\n', encoding='utf-8')
    else:
        print(notes)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
