from __future__ import annotations

import json
from pathlib import Path

from studio.viewer.package_descriptor import describe_package


def _package(tmp_path: Path, manifest: dict) -> Path:
    pkg = tmp_path / 'pkg'
    pkg.mkdir()
    (pkg / 'mod.ini').write_text('[Mod]\nformat=3\nid=Test-eff\n', encoding='utf-8')
    (pkg / '.eff-studio-export.json').write_text(
        json.dumps(manifest), encoding='utf-8'
    )
    return pkg


def test_descriptor_exposes_manifest_character(tmp_path: Path) -> None:
    pkg = _package(
        tmp_path,
        {
            'character': 'zhuangfangyi_ult',
            'source_package': 'chr_0030_zhuangfy_ult_postmodel.eff',
        },
    )
    model = describe_package(pkg)
    assert model['sourceCharacter'] == 'zhuangfangyi_ult'
    assert model['officialInternal'] == 'chr_0030_zhuangfy_ult'


def test_descriptor_derives_internal_from_source_package(tmp_path: Path) -> None:
    pkg = _package(
        tmp_path,
        {'character': '', 'source_package': 'chr_0030_zhuangfy_ult_postmodel.eff'},
    )
    model = describe_package(pkg)
    assert model['officialInternal'] == 'chr_0030_zhuangfy_ult'
