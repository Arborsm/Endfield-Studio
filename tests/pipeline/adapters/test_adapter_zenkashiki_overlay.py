"""``zenkashiki_overlay`` adapter: an additive redraw is named, not made a Part.

The adapter is read-only, so every test asserts the report and that the files
it read are byte-for-byte unchanged afterwards.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from studio.paths import data_root
from studio.pipeline.adapters import AdapterContext, apply_adapters, get_adapter


def _write_mod(root: Path, ini_text: str) -> Path:
    root.mkdir(parents=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'Textures').mkdir()
    (root / 'Textures' / 'base.dds').write_bytes(b'base')
    (root / 'Meshes').mkdir()
    for name in ('ib', 'vb0', 'vb1', 'vb2'):
        (root / 'Meshes' / f'{name}.buf').write_bytes(b'\0' * 64)
    return root


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob('*')) if path.is_file()}


_BUFFERS = (
    '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ib.buf\n\n'
    '[Resource_VB0]\nstride = 40\nfilename = Meshes/vb0.buf\n\n'
    '[Resource_VB1]\nstride = 8\nfilename = Meshes/vb1.buf\n\n'
    '[Resource_VB2]\nstride = 8\nfilename = Meshes/vb2.buf\n\n'
)

_HEAD = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    'global persist $zenkashiki_enable = 1\n'
    'global $zenkashiki_speed = 0.8\n'
    'global $zenkashiki_intensity = 1.6\n'
    'global $draw_tou = 1\n'
    '\n'
)

#: Component 15 of Liino Moonlit (mod.ini:687–692): the ears are drawn once,
#: then, behind a switch of their own, drawn again by the overlay.
_DRAW = (
    '[TextureOverride_EntryPoint_Component15]\n'
    'hash = 0000000f\n'
    'match_index_count = 12\n'
    'handling = skip\n'
    'run = CommandList_Draw_Component15\n'
    '\n'
    '[CommandList_Draw_Component15]\n'
    'ib = Resource_IB\n'
    'vb0 = Resource_VB0\n'
    'vb1 = Resource_VB1\n'
    'vb2 = Resource_VB2\n'
    'ps-t0 = Resource_Base\n'
    'if $draw_tou\n'
    '    drawindexed = 36, 0, 0\n'
    '    if $zenkashiki_enable\n'
    '        run = CustomShader_Zenkashiki_Tou\n'
    '    endif\n'
    'endif\n'
    '\n'
)

#: The overlay itself (mod.ini:706–713).
_OVERLAY = (
    '[CustomShader_Zenkashiki_Tou]\n'
    'blend = ADD SRC_ALPHA ONE\n'
    'cull = none\n'
    'ps = .\\res\\zenkashiki_overlay.hlsl\n'
    'x100 = time\n'
    'x101 = $zenkashiki_speed\n'
    'x102 = $zenkashiki_intensity\n'
    'drawindexed = 36, 0, 0\n'
    '\n'
)

_RESOURCES = '[Resource_Base]\nfilename = Textures/base.dds\n\n' + _BUFFERS

_WITH_OVERLAY = _HEAD + _DRAW + _OVERLAY + _RESOURCES

_NO_OVERLAY = _HEAD + _DRAW + (
    ': the overlay section is shipped commented out\n'
    ';[CustomShader_Zenkashiki_Tou]\n'
    ';blend = ADD SRC_ALPHA ONE\n'
    ';drawindexed = 36, 0, 0\n'
    '\n'
) + _RESOURCES

#: The rows zenkashiki_overlay.hlsl reads (res/zenkashiki_overlay.hlsl:29–33):
#: a clock, a speed and an intensity.  Row 9 is bound by no section.
_HLSL = (
    'Texture1D<float4> IniParams : register(t120);\n'
    'void main(float4 v1 : TEXCOORD0, out float4 o0 : SV_Target0) {\n'
    '    // x100 = time, x101 = speed, x102 = intensity\n'
    '    float t = IniParams[100].x * IniParams[101].x;\n'
    '    o0 = float4(IniParams[102].x, IniParams[9].x, t, 1);\n'
    '}\n'
)


def _apply(mod_root: Path) -> tuple[list[dict], dict[str, bytes]]:
    package = mod_root.parent / 'package'
    official = mod_root.parent / 'official'
    before = _snapshot(mod_root)
    reports = apply_adapters(AdapterContext(
        mod_root=mod_root, package=package, official_package=official,
    ))
    return reports, before


def _overlay(reports: list[dict]) -> dict:
    return next(report for report in reports if report['name'] == 'zenkashiki_overlay')


class ZenkashikiOverlayTests(unittest.TestCase):
    def test_the_adapter_is_registered(self):
        self.assertEqual(get_adapter('zenkashiki_overlay').name, 'zenkashiki_overlay')
        with tempfile.TemporaryDirectory() as td:
            reports, _ = _apply(_write_mod(Path(td) / 'mod', _NO_OVERLAY))
        self.assertIn('zenkashiki_overlay', [r['name'] for r in reports])

    def test_without_an_overlay_the_precondition_fails_and_nothing_is_decided(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _NO_OVERLAY)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        self.assertTrue(report['enabled'])
        self.assertEqual(report['evidence'], {
            'overlay_count': 0, 'shaders': [], 'categories': [], 'overlays': [],
        })
        self.assertEqual(report['preconditions'], {'additive_overlay_present': False})
        self.assertEqual(report['applied'], ['skipped: unmet additive_overlay_present'])
        self.assertEqual(report['downgrade'], [])
        self.assertEqual(report['warnings'], [])

    def test_the_overlay_is_evidence_with_file_lines(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_OVERLAY)
            (mod / 'res').mkdir()
            (mod / 'res' / 'zenkashiki_overlay.hlsl').write_text(_HLSL, encoding='utf-8')
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        evidence = _overlay(reports)['evidence']
        self.assertEqual((evidence['overlay_count'], evidence['categories']), (1, ['overlay_additive']))
        overlay = evidence['overlays'][0]
        self.assertEqual((overlay['file'], overlay['section'], overlay['header_line']),
                         ('mod.ini', 'CustomShader_Zenkashiki_Tou', 27))
        self.assertEqual((overlay['blend_line'], overlay['blend']), (28, 'blend = ADD SRC_ALPHA ONE'))
        self.assertEqual(overlay['draws'], [{'line': 34, 'count': 36, 'first': 0}])
        self.assertEqual(overlay['base_components'], ['C15'])
        self.assertFalse(overlay['planned_as_draw'])
        shader = overlay['shader']
        self.assertEqual((shader['stage'], shader['value'], shader['line'], shader['shipped']),
                         ('ps', '.\\res\\zenkashiki_overlay.hlsl', 30, True))
        self.assertEqual((shader['filename'], shader['category']), ('res/zenkashiki_overlay.hlsl', 'overlay_additive'))
        self.assertEqual(shader['ini_params_reads'], [9, 100, 101, 102])
        # Only the rows the section binds are reported; row 9 is read but unbound.
        self.assertEqual(
            [(p['component'], p['row'], p['line'], p['value'], p['kind'], p['default'])
             for p in overlay['params']],
            [
                ('x', 100, 31, 'time', 'time', None),
                ('x', 101, 32, '$zenkashiki_speed', 'variable', 0.8),
                ('x', 102, 33, '$zenkashiki_intensity', 'variable', 1.6),
            ],
        )
        self.assertEqual(overlay['callers'], [{
            'file': 'mod.ini', 'section': 'CommandList_Draw_Component15', 'line': 23,
            'guards': ['$draw_tou', '$zenkashiki_enable'],
        }])

    def test_the_overlay_is_not_baked_and_adds_no_part(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_OVERLAY)
            (mod / 'res').mkdir()
            (mod / 'res' / 'zenkashiki_overlay.hlsl').write_text(_HLSL, encoding='utf-8')
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        self.assertEqual(report['preconditions'], {'additive_overlay_present': True})
        # It is a second shading of geometry already drawn: no Part is added.
        self.assertEqual(report['added_parts'], [])
        self.assertEqual(report['removed_parts'], [])
        self.assertEqual(report['applied'], [
            'mod.ini:CustomShader_Zenkashiki_Tou:27: additive redraw of 36@0 (ADD SRC_ALPHA ONE) '
            'over the C15 draw of the same range, classified overlay_additive; not baked: the '
            'overlay is left out of the emission of the Part that draws it, no Part added',
        ])
        self.assertEqual(report['downgrade'], [
            'mod.ini:CustomShader_Zenkashiki_Tou:27: x100 = time drive the shader per frame; '
            'a static emission would be one frame of it, so the motion would be lost',
            'mod.ini:CustomShader_Zenkashiki_Tou:27: x101 = $zenkashiki_speed would be frozen at its '
            'default 0.8',
            'mod.ini:CustomShader_Zenkashiki_Tou:27: x102 = $zenkashiki_intensity would be frozen at '
            'its default 1.6',
            'mod.ini:CommandList_Draw_Component15:23: the overlay runs under $draw_tou && '
            '$zenkashiki_enable while the C15 draw does not; an emission baked into that draw '
            'would show in every state, so the states without the overlay would lose it',
        ])
        self.assertEqual(report['warnings'], [])

    def test_a_shader_the_mod_does_not_ship_cannot_be_baked(self):
        # The sample library's copy of the mod ships its INI and meshes only.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_OVERLAY)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        self.assertFalse(report['evidence']['overlays'][0]['shader']['shipped'])
        self.assertEqual(report['evidence']['categories'], [])
        self.assertIn('classified ungraded (shader not shipped); not baked: the overlay is left out',
                      report['applied'][0])
        # Every bound row is reported, since the shader that reads them is gone.
        self.assertEqual([p['row'] for p in report['evidence']['overlays'][0]['params']], [100, 101, 102])
        self.assertEqual(report['warnings'], [
            'mod.ini:CustomShader_Zenkashiki_Tou:27: shader .\\res\\zenkashiki_overlay.hlsl is '
            'not in the mod; its colour cannot be read, so the overlay is not baked',
        ])

    def test_an_overlay_with_nothing_to_sit_on_is_dropped_not_added(self):
        ini = _WITH_OVERLAY.replace(
            '    drawindexed = 36, 0, 0\n    if $zenkashiki_enable\n',
            '    drawindexed = 60, 0, 0\n    if $zenkashiki_enable\n',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        self.assertEqual(report['applied'], [])
        self.assertEqual(report['added_parts'], [])
        # The parser plans the overlay as a draw of its own here; that draw is
        # the overlay, not something it can sit on.
        overlay = report['evidence']['overlays'][0]
        self.assertTrue(overlay['planned_as_draw'])
        self.assertEqual(overlay['base_components'], [])
        self.assertIn(
            'mod.ini:CustomShader_Zenkashiki_Tou:27: additive redraw of 36@0 has no planned draw '
            'of that range to sit on; there is no Part whose emission could hold it, so it is '
            'dropped and no Part is added for it',
            report['downgrade'],
        )

    def test_a_parameter_the_mod_gives_no_default_is_said_so(self):
        ini = _WITH_OVERLAY.replace('global $zenkashiki_speed = 0.8\n', '')
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        param = next(p for p in report['evidence']['overlays'][0]['params'] if p['row'] == 101)
        self.assertEqual((param['kind'], param['default']), ('variable', None))
        # Removing the global moves the overlay section up a line.
        self.assertIn(
            'mod.ini:CustomShader_Zenkashiki_Tou:26: x101 = $zenkashiki_speed has no default '
            'in the mod',
            report['warnings'],
        )
        self.assertIn(
            'mod.ini:CustomShader_Zenkashiki_Tou:26: x101 = $zenkashiki_speed would be frozen at an '
            'unknown value',
            report['downgrade'],
        )

    def test_an_additive_section_no_draw_calls_is_still_evidence(self):
        ini = _WITH_OVERLAY.replace(
            '    if $zenkashiki_enable\n        run = CustomShader_Zenkashiki_Tou\n    endif\n', '',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        overlay = _overlay(reports)['evidence']['overlays'][0]
        self.assertEqual(overlay['callers'], [])
        self.assertFalse(any('runs under' in line for line in _overlay(reports)['downgrade']))

    def test_ordinary_alpha_blending_is_not_an_overlay(self):
        # 15 of the 19 sample packages blend with ADD SRC_ALPHA INV_SRC_ALPHA:
        # that replaces the pixel, it does not add light to what is beneath.
        for blend in ('ADD SRC_ALPHA INV_SRC_ALPHA', 'ADD ONE INV_SRC_ALPHA'):
            with self.subTest(blend=blend), tempfile.TemporaryDirectory() as td:
                mod = _write_mod(Path(td) / 'mod', _WITH_OVERLAY.replace(
                    'blend = ADD SRC_ALPHA ONE', f'blend = {blend}',
                ))
                reports, before = _apply(mod)
                self.assertEqual(_snapshot(mod), before)
            report = _overlay(reports)
            self.assertEqual(report['evidence']['overlay_count'], 0)
            self.assertEqual(report['preconditions'], {'additive_overlay_present': False})

    def test_the_report_is_the_one_apply_adapters_serialises(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_OVERLAY)
            reports, _ = _apply(mod)
            self.assertEqual(json.loads(json.dumps(reports)), reports)
            before = _snapshot(mod)
            reports = apply_adapters(
                AdapterContext(mod_root=mod, package=mod.parent / 'package',
                               official_package=mod.parent / 'official'),
                {'zenkashiki_overlay': False},
            )
            self.assertEqual(_snapshot(mod), before)
        report = _overlay(reports)
        self.assertFalse(report['enabled'])
        self.assertEqual(report['evidence'], {})
        self.assertEqual(report['applied'], [])


class CorpusTests(unittest.TestCase):
    """The sample library, when it is unpacked on this machine."""

    def _root(self) -> Path:
        value = os.environ.get('EFMI_CORPUS_ROOT')
        if not value or not Path(value).is_dir():
            self.skipTest('EFMI_CORPUS_ROOT does not name an existing directory')
        return Path(value)

    def test_only_liino_moonlit_redraws_additively(self):
        from studio.cli import analyze

        root = self._root()
        hit = None
        for package in sorted(root.iterdir()):
            if not package.is_dir():
                continue
            found = analyze.corpus_mod_root(package)
            if found is None:
                continue
            before = _snapshot(found['root'])
            reports, _ = _apply(found['root'])
            self.assertEqual(_snapshot(found['root']), before)
            report = _overlay(reports)
            if report['evidence']['overlay_count']:
                self.assertIsNone(hit, f'two packages with an overlay: {hit} and {package.name}')
                hit = package.name
                self.assertEqual(len(report['evidence']['overlays']), 1)
                overlay = report['evidence']['overlays'][0]
                self.assertEqual(
                    (overlay['file'], overlay['section'], overlay['header_line'],
                     overlay['blend'], overlay['base_components']),
                    ('mod.ini', 'CustomShader_Zenkashiki_Tou', 706, 'blend = ADD SRC_ALPHA ONE', ['C15']),
                )
                self.assertEqual(
                    [(d['count'], d['first']) for d in overlay['draws']], [(2841, 13608)],
                )
                # The sample library's copy of the mod ships no .hlsl.
                self.assertFalse(overlay['shader']['shipped'])
                self.assertEqual(report['added_parts'], [])
                self.assertEqual(report['removed_parts'], [])
                self.assertTrue(any('no Part added' in line for line in report['applied']))
                self.assertEqual(
                    [p['value'] for p in overlay['params']],
                    ['time', '$zenkashiki_speed', '$zenkashiki_intensity'],
                )
        self.assertEqual(hit, 'Liino Moonlit Violet Ver Zenkashiki')

    def test_the_full_mod_ships_the_shader_and_it_grades_additive(self):
        # The unpacked sample ships no shaders; the full input mod does, and
        # there the classifier's overlay_additive verdict is the evidence.
        from studio.cli import analyze

        root = self._root()
        if not analyze.corpus_mod_root(root / 'Liino Moonlit Violet Ver Zenkashiki'):
            self.skipTest('the sample package is not unpacked')
        full = data_root() / 'inputs' / 'efmi-mods' / 'DISABLED Liino Moonlit Violet Ver Zenkashiki'
        if not (full / 'res' / 'zenkashiki_overlay.hlsl').is_file():
            self.skipTest('the full input mod with its shaders is not on this machine')
        before = _snapshot(full)
        reports, _ = _apply(full)
        self.assertEqual(_snapshot(full), before)
        report = _overlay(reports)
        overlay = report['evidence']['overlays'][0]
        shader = overlay['shader']
        self.assertTrue(shader['shipped'])
        self.assertEqual(shader['category'], 'overlay_additive')
        self.assertEqual(shader['ini_params_reads'], [100, 101, 102])
        self.assertEqual(report['evidence']['categories'], ['overlay_additive'])
        self.assertEqual(report['warnings'], [])


if __name__ == '__main__':
    unittest.main()
