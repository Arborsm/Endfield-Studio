from __future__ import annotations

from pathlib import Path

import pytest

from studio.pipeline.efmi.switch_collapse import collapse_switch_variable
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini

INI = """[Mod]
id=Test-eff

[KeySwitch1]
key=F1
type=cycle
$switch_16=0,1,2
label=T

[Constants]
persist $switch_16=1

[Replace1]
target.asset=S_actor_test_body
parts=PartT1,PartT2,PartStatic

[PartT1]
mesh=Mesh1
visible=(($switch_16 == 1) && ($switch == 0))
material=Material1

[PartT2]
mesh=Mesh2
visible=(($switch_16 == 2) && ($switch == 0))
material=Material2

[PartStatic]
mesh=Mesh1
visible=1
material=Material1

[PartExtra]
mesh=Mesh1
visible=(($switch_16 == 0) && ($switch == 2))
material=Material1

[Mesh1]
path=meshes/Mesh1.effmesh
skeleton=Skeleton1

[Mesh2]
path=meshes/Mesh2.effmesh
skeleton=Skeleton1

[Material1]
path=materials/Material1.effres
texture._BaseMap=TextureA

[Material2]
path=materials/Material2.effres
texture._BaseMap=TextureB

[TextureA]
path=textures/A.dds

[TextureB]
path=textures/B.dds
"""


def _make_package(root: Path) -> Path:
    (root / 'meshes').mkdir(parents=True)
    (root / 'materials').mkdir()
    (root / 'textures').mkdir()
    (root / 'mod.ini').write_text(INI, encoding='utf-8')
    (root / 'state.ini').write_text('[Values]\n$switch_16=1\n$switch=0\n', encoding='utf-8')
    for name in ('Mesh1', 'Mesh2'):
        (root / 'meshes' / f'{name}.effmesh').write_bytes(b'not an envelope')
    for name in ('Material1', 'Material2'):
        (root / 'materials' / f'{name}.effres').write_bytes(b'not an envelope')
    for name in ('A', 'B'):
        (root / 'textures' / f'{name}.dds').write_bytes(b'dds')
    return root


def test_collapse_fixes_switch_and_prunes_unreachable_resources(tmp_path: Path) -> None:
    package = _make_package(tmp_path / 'pkg')
    reports = collapse_switch_variable(package, 'T', 1)
    assert reports and reports[0]['removed_parts'] == 2
    _, sections, _ = _read_ini(package / 'mod.ini')
    by_name = {section.name: section for section in sections}
    assert 'PartT1' in by_name and 'PartT2' not in by_name
    assert 'PartExtra' not in by_name
    assert _kv(by_name['PartT1'], 'visible') == '($switch == 0)'
    assert '$$' not in _kv(by_name['PartT1'], 'visible')
    assert _kv(by_name['PartStatic'], 'visible') == '1'
    assert not any(section.name.startswith('KeySwitch') for section in sections)
    assert all('switch_16' not in line for line in by_name['Constants'].lines)
    assert 'Mesh2' not in by_name and 'Material2' not in by_name
    assert 'TextureB' not in by_name and 'TextureA' in by_name
    assert not (package / 'meshes' / 'Mesh2.effmesh').exists()
    assert not (package / 'textures' / 'B.dds').exists()
    assert '$switch_16' not in (package / 'state.ini').read_text(encoding='utf-8')
    replace = by_name['Replace1']
    assert _kv(replace, 'parts') == 'PartT1,PartStatic'


def test_collapse_drops_extra_parts_by_glob(tmp_path: Path) -> None:
    package = _make_package(tmp_path / 'pkg')
    reports = collapse_switch_variable(
        package, 'T', 1, drop_parts=('PartStatic',)
    )
    assert reports and reports[0]['removed_parts'] == 3
    _, sections, _ = _read_ini(package / 'mod.ini')
    parts = [section.name for section in sections if section.name.startswith('Part')]
    assert parts == ['PartT1']


def test_collapse_skips_unknown_switch(tmp_path: Path) -> None:
    package = _make_package(tmp_path / 'pkg')
    before = (package / 'mod.ini').read_text(encoding='utf-8')
    assert collapse_switch_variable(package, 'missing', 1) == []
    assert (package / 'mod.ini').read_text(encoding='utf-8') == before


def test_collapse_rejects_value_outside_switch_domain(tmp_path: Path) -> None:
    package = _make_package(tmp_path / 'pkg')
    before = (package / 'mod.ini').read_text(encoding='utf-8')
    with pytest.raises(ValueError):
        collapse_switch_variable(package, 'T', 3)
    assert (package / 'mod.ini').read_text(encoding='utf-8') == before


def test_collapse_supports_disabled_mod_ini(tmp_path: Path) -> None:
    package = _make_package(tmp_path / 'pkg')
    (package / 'mod.ini').rename(package / 'mod.ini.off')
    reports = collapse_switch_variable(package, 'T', 1)
    assert reports and reports[0]['remaining_parts'] == 2
    assert (package / 'mod.ini.off').is_file()
    assert not (package / 'mod.ini').exists()
    _, sections, _ = _read_ini(package / 'mod.ini.off')
    assert not any(section.name.startswith('KeySwitch') for section in sections)
