"""``efmittl_translucency`` adapter: TTL calls are named, not rewritten.

The adapter is read-only, so every test asserts the report and that the files
it read are byte-for-byte unchanged afterwards.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.adapters import AdapterContext, apply_adapters, get_adapter
from studio.pipeline.adapters.efmittl_translucency import _apply as apply_ttl_adapter
from studio.pipeline.adapters.efmittl_translucency import analyse_alpha
from studio.pipeline.adapters.efmittl_translucency import decide_efmittl_opacity
from studio.pipeline.adapters.efmittl_translucency import decide_efmittl_translucency
from studio.pipeline.efmi.material_decisions import decode_material_decision
from studio.pipeline.efmi.material_decisions import serialize_material_decision


def _write_mod(root: Path, ini_text: str) -> Path:
    root.mkdir(parents=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'Textures').mkdir()
    (root / 'Textures' / 'mask.dds').write_bytes(b'mask')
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

#: Arcane's spelling (Arcane.ini:2308–2486): the bodysuit's own
#: ``[TextureOverride_<hash>]`` hands the part to the library, the opacity
#: variable is stepped by a menu slider, the mask channel is picked per branch,
#: and alpha is a formula in that variable.
_WITH_TTL = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    'global persist $gauze_op = 0.8\n'
    'global persist $swapkey9 = 0\n'
    '\n'
    '[KeyGauze]\n'
    'type = cycle\n'
    '$gauze_op = 0,0.1,0.5,1\n'
    '\n'
    '[TextureOverride_LOD0.38faea2c_71907_0]\n'
    'hash = 38faea2c\n'
    'match_first_index = 0\n'
    'match_index_count = 36\n'
    'handling = skip\n'
    'ib = Resource_IB\n'
    'vb0 = Resource_VB0\n'
    'vb1 = Resource_VB1\n'
    'vb2 = Resource_VB2\n'
    'ps-t0 = Resource_Base\n'
    'if $gauze_op < 1 && $swapkey9 < 2\n'
    'Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
    'if o0 === null || $gauze_op < 0.05\n'
    '$\\EFMITTL\\mask_channel = 1\n'
    'else\n'
    '$\\EFMITTL\\mask_channel = 0\n'
    '$\\EFMITTL\\alpha = $gauze_op * 10.2\n'
    'endif\n'
    '$\\EFMITTL\\count = 36\n'
    '$\\EFMITTL\\first = 0\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    'endif\n'
    '\n'
    '[Resource_Base]\n'
    'filename = Textures/mask.dds\n'
    '\n'
    '[Resource_Mask]\n'
    'filename = Textures/mask.dds\n'
    '\n' + _BUFFERS
)

#: Typhoeus's spelling (Typhoeus.ini:3753–3770): a literal alpha staged in a
#: helper command list the override runs, which calls the library directly,
#: with an opaque draw in the other branch of the same switch.
_WITH_LITERAL = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    'global $stocking_opacity = 0.7\n'
    '\n'
    '[TextureOverride_LOD0.a4bb34f9_94791_0]\n'
    'hash = a4bb34f9\n'
    'match_first_index = 0\n'
    'match_index_count = 36\n'
    'handling = skip\n'
    'ib = Resource_IB\n'
    'vb0 = Resource_VB0\n'
    'vb1 = Resource_VB1\n'
    'vb2 = Resource_VB2\n'
    'ps-t0 = Resource_Base\n'
    'run = CommandListStockingSilkDraw\n'
    '\n'
    '[CommandListStockingSilkDraw]\n'
    'if $stocking_opacity < 1\n'
    '$\\EFMITTL\\alpha = 0.5\n'
    '$\\EFMITTL\\count = 36\n'
    '$\\EFMITTL\\first = 0\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    'else\n'
    'drawindexed = 36, 0, 0\n'
    'endif\n'
    '\n'
    '[Resource_Base]\n'
    'filename = Textures/mask.dds\n'
    '\n' + _BUFFERS
)

#: The same call wrapped in the mod's own pixel shader
#: (Typhoeus.ini:3722–3728, reached from :3763–3768).
_WITH_WRAPPER = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    '\n'
    '[TextureOverride_LOD0.a4bb34f9_94791_0]\n'
    'hash = a4bb34f9\n'
    'match_first_index = 0\n'
    'match_index_count = 36\n'
    'handling = skip\n'
    'ib = Resource_IB\n'
    'vb0 = Resource_VB0\n'
    'vb1 = Resource_VB1\n'
    'vb2 = Resource_VB2\n'
    'ps-t0 = Resource_Base\n'
    '$\\EFMITTL\\count = 36\n'
    '$\\EFMITTL\\first = 0\n'
    'run = CustomShaderStockingTTL\n'
    '\n'
    '[CustomShaderStockingTTL]\n'
    'ps = res\\stocking.hlsl\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    '\n'
    '[Resource_Base]\n'
    'filename = Textures/mask.dds\n'
    '\n' + _BUFFERS
)

#: The library's part of a mixed mod: one call to it, ``36`` indices at ``0``
#: with a literal alpha (Typhoeus's spelling).
_TTL_CALL = (
    '[CommandListStockingSilkDraw]\n'
    'if $stocking_opacity < 1\n'
    '$\\EFMITTL\\alpha = 0.5\n'
    '$\\EFMITTL\\count = 36\n'
    '$\\EFMITTL\\first = 0\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    'endif\n'
    '\n'
)

#: Ardelia's mixed-transparency helper (Ardelia_MixedTransparency.ini:50–78,
#: 130–131, reached from the component's draw list at :294–300): it binds a
#: coverage mask onto the high slot ``ps-t118`` and submits a plain draw,
#: which the parser plans as a TTL draw.  Nothing here names the library.
_MIXED_HELPER = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    'global $enabled = 1\n'
    'global $route_active = 0\n'
    'global $draw_count = 0\n'
    'global $draw_start = 0\n'
    'global $draw_base = 0\n'
    'global persist $stocking_opacity = 0\n'
    '\n'
    '[KeyOp]\n'
    'type = cycle\n'
    '$stocking_opacity = 0,1\n'
    '\n'
    '[Present]\n'
    'post $collected = 0\n'
    '\n'
    '[ResourceMask]\n'
    'filename = Textures/mask.dds\n'
    '\n'
    '[ResourceSavedMask]\n'
    '\n'
    '[CommandList\\ArdeliaMixed\\Bind]\n'
    'ResourceSavedMask = ref ps-t118\n'
    '$\\ArdeliaMixed\\route_active = 1\n'
    'if $enabled == 1\n'
    '    ps-t118 = ResourceMask\n'
    'endif\n'
    '\n'
    '[CommandList\\ArdeliaMixed\\Restore]\n'
    'if $\\ArdeliaMixed\\route_active == 1\n'
    '    ps-t118 = ref ResourceSavedMask\n'
    '    ResourceSavedMask = null\n'
    '    $\\ArdeliaMixed\\route_active = 0\n'
    'endif\n'
    '\n'
    '[CommandList\\ArdeliaMixed\\Draw]\n'
    'run = CommandList\\ArdeliaMixed\\Submit\n'
    '\n'
    '[CommandList\\ArdeliaMixed\\Submit]\n'
    'drawindexed = $\\ArdeliaMixed\\draw_count, $\\ArdeliaMixed\\draw_start, $\\ArdeliaMixed\\draw_base\n'
    '\n'
    '[Resource_Base]\n'
    'filename = Textures/mask.dds\n'
    '\n'
)


def _component(cid: int, body: str) -> str:
    """One draw command list that runs ``body`` after binding the buffers."""
    return (
        f'[CommandList_Draw_Component{cid}]\n'
        'ib = ref Resource_IB\n'
        'vb0 = ref Resource_VB0\n'
        'vb1 = ref Resource_VB1\n'
        'vb2 = ref Resource_VB2\n'
        'ps-t0 = Resource_Base\n'
        + body + '\n\n'
    )


#: ``count``/``first`` of the plain draw the mixed helper submits.
_MASK_DRAW = (
    'if $enabled == 1\n'
    '    run = CommandList\\ArdeliaMixed\\Bind\n'
    '    $\\ArdeliaMixed\\draw_count = {count}\n'
    '    $\\ArdeliaMixed\\draw_start = {first}\n'
    '    $\\ArdeliaMixed\\draw_base = 0\n'
    '    run = CommandList\\ArdeliaMixed\\Draw\n'
    '    run = CommandList\\ArdeliaMixed\\Restore\n'
    'endif\n'
)
_TTL_DRAW = 'run = CommandListStockingSilkDraw\n'


def _mixed_mod(mask: tuple[int, int] | None = None, calls_library: bool = False) -> str:
    """A mod with the mixed helper's draw (``mask``) and/or the library call.

    The helper's draw and the library call share one component when both are
    asked for, so that they are planned side by side.
    """
    body = _MASK_DRAW.format(count=mask[0], first=mask[1]) if mask else ''
    if calls_library:
        body += _TTL_DRAW
    return _MIXED_HELPER + (_TTL_CALL if calls_library else '') + _component(0, body)


_NO_TTL = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    '\n'
    '; the bodysuit needs EFMITTL to go translucent\n'
    ';run = CommandList\\EFMITTL\\Draw\n'
    '\n'
    '[TextureOverride_EntryPoint_Component0]\n'
    'hash = 00000001\n'
    'match_index_count = 12\n'
    'handling = skip\n'
    'run = CommandList_Draw\n'
    '\n'
    '[CommandList_Draw]\n'
    'ib = ref Resource_IB\n'
    'vb0 = ref Resource_VB0\n'
    'vb1 = ref Resource_VB1\n'
    'vb2 = ref Resource_VB0\n'
    'ps-t0 = Resource_Base\n'
    'drawindexed = 36, 0, 0\n'
    '\n'
    '[Resource_Base]\n'
    'filename = Textures/mask.dds\n'
    '\n' + _BUFFERS
)


def _apply(mod_root: Path) -> tuple[list[dict], dict[str, bytes]]:
    package = mod_root.parent / 'package'
    official = mod_root.parent / 'official'
    before = _snapshot(mod_root)
    reports = apply_adapters(AdapterContext(
        mod_root=mod_root, package=package, official_package=official,
    ))
    return reports, before


def _ttl(reports: list[dict]) -> dict:
    return next(report for report in reports if report['name'] == 'efmittl_translucency')


class EfmiTtlTranslucencyTests(unittest.TestCase):
    def test_the_adapter_is_registered(self):
        self.assertEqual(get_adapter('efmittl_translucency').name, 'efmittl_translucency')
        with tempfile.TemporaryDirectory() as td:
            reports, _ = _apply(_write_mod(Path(td) / 'mod', _NO_TTL))
        self.assertIn('efmittl_translucency', [r['name'] for r in reports])

    def test_without_a_call_the_precondition_fails_and_nothing_is_decided(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _NO_TTL)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertTrue(report['enabled'])
        self.assertEqual(report['evidence']['call_count'], 0)
        self.assertEqual(report['evidence']['settings'], [])
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': False})
        self.assertEqual(report['applied'], ['skipped: unmet efmittl_draw_present'])
        self.assertEqual(report['downgrade'], [])
        self.assertEqual(report['warnings'], [])

    def test_the_library_interface_is_evidence_with_file_lines(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_TTL)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        evidence = _ttl(reports)['evidence']
        self.assertEqual(evidence['call_count'], 1)
        self.assertEqual(evidence['draw_count'], 1)
        self.assertEqual(evidence['components'], [0])
        self.assertEqual(
            [(s['line'], s['name'], s['value']) for s in evidence['settings']],
            [
                (21, 'Mask', 'Resource_Mask'),
                (23, 'mask_channel', '1'),
                (25, 'mask_channel', '0'),
                (26, 'alpha', '$gauze_op * 10.2'),
                (28, 'count', '36'),
                (29, 'first', '0'),
            ],
        )
        call = evidence['calls'][0]
        self.assertEqual((call['file'], call['section'], call['line']), ('mod.ini', 'TextureOverride_LOD0.38faea2c_71907_0', 30))
        self.assertEqual(call['shader_stages'], {})
        draw = evidence['draws'][0]
        self.assertEqual((draw['count'], draw['first'], draw['mask_channel']), (36, 0, 0))
        self.assertEqual(draw['mask_file'], 'Textures/mask.dds')
        self.assertEqual(draw['conditions'], ['$gauze_op < 1 && $swapkey9 < 2'])

    def test_an_opacity_key_keeps_its_steps_and_the_slider_between_them_is_lost(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_TTL)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': True})
        self.assertEqual(report['added_parts'], [])
        self.assertEqual(report['removed_parts'], [])
        analysis = report['evidence']['draws'][0]['alpha_analysis']
        self.assertEqual(analysis['kind'], 'cycle')
        self.assertEqual(analysis['variables'], ['$gauze_op'])
        self.assertEqual(analysis['default'], 0.8)
        self.assertEqual([(l['value'], round(l['alpha'], 4)) for l in analysis['levels']],
                         [(0.0, 0.0), (0.1, 1.02), (0.5, 5.1), (1.0, 10.2)])
        self.assertEqual(report['applied'], [
            'mod.ini:TextureOverride_LOD0.38faea2c_71907_0:26: C0 36@0: alpha = $gauze_op * 10.2 over mask R follows '
            'the $gauze_op cycle (4 steps, alpha 0–10.2); kept as one baked diffuse per switch state',
        ])
        # One channel is baked; the branch that chose G is lost.
        self.assertIn(
            'mod.ini:TextureOverride_LOD0.38faea2c_71907_0:23,25: mask_channel set to 1 and 0 in switch branches; '
            'one channel is baked (the parser plans 0), the other branches are lost',
            report['downgrade'],
        )
        self.assertTrue(any(line.startswith('CommandList\\EFMITTL\\Draw: the library captures')
                            for line in report['downgrade']))
        self.assertEqual(report['warnings'], [])

    def test_without_colour_switches_no_diffuse_per_switch_state_is_promised(self):
        # ``--no-switches`` / ``--no-colors``: the exporter then bakes one
        # diffuse, so an opacity key must not be reported as one per state.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_TTL)
            evidence = _ttl(_apply(mod)[0])['evidence']
        stepped = decide_efmittl_translucency(evidence)[0]
        single = decide_efmittl_translucency(evidence, stepped_allowed=False)[0]
        self.assertEqual(len(stepped), 1)
        self.assertTrue(stepped[0].endswith(
            '); kept as one baked diffuse per switch state'
        ))
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0], stepped[0].replace(
            'kept as one baked diffuse per switch state',
            'one baked diffuse at the default alpha, the other steps are lost',
        ))

    def test_the_report_follows_whether_the_export_may_step(self):
        # The exporter hands ``stepped_allowed`` over through ``extras``; the
        # default (nothing handed over) is the stepped report.
        with tempfile.TemporaryDirectory() as td:
            evidence = _ttl(_apply(_write_mod(Path(td) / 'mod', _WITH_TTL))[0])['evidence']
        context = AdapterContext(
            mod_root=None, package=None, official_package=None,
            extras={'evidence': evidence},
        )
        context.extras['stepped_allowed'] = False
        self.assertTrue(apply_ttl_adapter(context)[0][0].endswith(
            'one baked diffuse at the default alpha, the other steps are lost'
        ))
        context.extras['stepped_allowed'] = True
        self.assertTrue(apply_ttl_adapter(context)[0][0].endswith(
            'kept as one baked diffuse per switch state'
        ))
        context.extras.pop('stepped_allowed')
        self.assertTrue(apply_ttl_adapter(context)[0][0].endswith(
            'kept as one baked diffuse per switch state'
        ))

    def test_a_formula_writer_between_the_key_steps_is_a_downgrade(self):
        ini = _WITH_TTL.replace(
            '[KeyGauze]\n',
            '[CommandListSlider]\n'
            '$gauze_op = 0.1 + $watch * 0.9\n'
            '$gauze_op = 0.5\n'
            '\n'
            '[KeyGauze]\n',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        writers = _ttl(reports)['evidence']['draws'][0]['alpha_analysis']['continuous_writers']
        # The plain ``$gauze_op = 0.5`` is a value and is not a formula writer.
        self.assertEqual([(w['line'], w['value']) for w in writers], [(7, '0.1 + $watch * 0.9')])
        self.assertIn(
            'mod.ini:CommandListSlider:7: $gauze_op is also set by a formula '
            '(0.1 + $watch * 0.9); its values between the 4 key steps degrade to the nearest step',
            _ttl(reports)['downgrade'],
        )

    def test_a_literal_alpha_is_one_static_opacity(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_LITERAL)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        evidence = report['evidence']
        # One planned TTL draw; the opaque ``else`` branch is a plain draw.
        self.assertEqual((evidence['call_count'], evidence['draw_count']), (1, 1))
        self.assertEqual(evidence['alpha_kinds'], ['literal'])
        analysis = evidence['draws'][0]['alpha_analysis']
        self.assertEqual((analysis['kind'], analysis['value'], analysis['variables']), ('literal', 0.5, []))
        self.assertEqual(report['applied'], [
            'mod.ini:CommandListStockingSilkDraw:19: C0 36@0: static alpha 0.5 over the whole '
            'part kept, baked into the diffuse',
        ])
        self.assertEqual(report['warnings'], [])
        self.assertFalse(any('own shader' in line for line in report['downgrade']))

    def test_a_call_wrapped_in_the_mods_own_shader_is_a_downgrade(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_WRAPPER)
            (mod / 'res').mkdir()
            (mod / 'res' / 'stocking.hlsl').write_text('// shader\n', encoding='utf-8')
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        call = report['evidence']['calls'][0]
        self.assertEqual(
            (call['section'], call['line'], call['shader_stages']),
            ('CustomShaderStockingTTL', 20, {'ps': 'res\\stocking.hlsl'}),
        )
        # The parser plans no TTL draw for a call that goes through a wrapper,
        # so there is no opacity to keep: that is reported, not guessed.
        self.assertEqual(report['evidence']['draw_count'], 0)
        self.assertEqual(report['applied'], [])
        self.assertIn(
            'mod.ini:CustomShaderStockingTTL:20: CommandList\\EFMITTL\\Draw runs under the '
            "mod's own shader (ps = res\\stocking.hlsl); EFF has no such shader, so the draw "
            "keeps the official material's shading",
            report['downgrade'],
        )

    def test_an_alpha_nothing_enumerates_is_one_bake_at_its_default(self):
        ini = _WITH_TTL.replace('$\\EFMITTL\\alpha = $gauze_op * 10.2\n', '$\\EFMITTL\\alpha = $menu_x / 10\n')
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertEqual(report['evidence']['draws'][0]['alpha_analysis']['kind'], 'runtime')
        # ``$menu_x`` has no default, so the library's own default of 1 stands.
        self.assertIn(
            'mod.ini:TextureOverride_LOD0.38faea2c_71907_0:26: C0 36@0: alpha = $menu_x / 10 depends on $menu_x, which '
            'have no enumerated values and no default; baked at the library default 1',
            report['downgrade'],
        )
        self.assertEqual(report['applied'], [])

    def test_a_mask_without_a_file_is_a_warning(self):
        ini = _WITH_TTL.replace('[Resource_Mask]\nfilename = Textures/mask.dds\n', '[Resource_Mask]\n')
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertEqual(report['warnings'], [
            'C0 36@0: mask Resource_Mask is not defined by a [Resource] section '
            'or names one without a filename',
        ])
        self.assertTrue(report['applied'])

    def test_a_call_without_count_and_first_draws_nothing(self):
        ini = _WITH_TTL.replace('$\\EFMITTL\\count = 36\n', '').replace('$\\EFMITTL\\first = 0\n', '')
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertEqual(report['evidence']['draw_count'], 0)
        self.assertEqual(report['applied'], [])
        self.assertIn(
            'mod.ini:TextureOverride_LOD0.38faea2c_71907_0:28: CommandList\\EFMITTL\\Draw is invoked by 1 sections but '
            'the parser planned no TTL draw ($\\EFMITTL\\count / first are not set before the '
            'call); nothing is drawn',
            report['downgrade'],
        )

    # --- TTL draws the library did not produce ------------------------------

    def test_a_mask_the_parser_lends_the_ttl_path_to_is_not_the_library(self):
        # Only the mixed helper is in the mod, so nothing is the library's
        # work and the adapter has nothing to decide.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _mixed_mod(mask=(36, 36)) + _BUFFERS)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        evidence = report['evidence']
        self.assertEqual(evidence['call_count'], 0)
        self.assertEqual(evidence['draws'], [])
        self.assertEqual(evidence['borrowed_draw_count'], 1)
        self.assertEqual(
            [(d['component_id'], d['count'], d['first'], d['mask_channel']) for d in evidence['borrowed']],
            [(0, 36, 36, 0)],
        )
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': False})
        self.assertEqual(report['applied'], ['skipped: unmet efmittl_draw_present'])
        self.assertEqual(report['downgrade'], [])

    def test_the_borrowed_draw_line_names_the_slot_class_not_two_slots(self):
        # The parser lends its TTL path to a mask on any high pixel-shader
        # slot (``ps-t1xx`` but ``ps-t116``), so the report names the class of
        # slot: a helper on a third slot gets the same line.
        expected = (
            'C0 36@36: a planned TTL draw with no CommandList\\EFMITTL\\Draw call; the parser '
            'lent its TTL-opacity path to a mask binding on a high pixel-shader slot '
            '(ps-t1xx), which is not the library and is reported by the cutout path instead'
        )
        for slot in ('ps-t118', 'ps-t113'):
            with self.subTest(slot=slot), tempfile.TemporaryDirectory() as td:
                ini = _mixed_mod(mask=(36, 36), calls_library=True).replace('ps-t118', slot) + _BUFFERS
                mod = _write_mod(Path(td) / 'mod', ini)
                reports, before = _apply(mod)
                self.assertEqual(_snapshot(mod), before)
            report = _ttl(reports)
            self.assertEqual(report['evidence']['borrowed_draw_count'], 1)
            self.assertEqual(
                [line for line in report['downgrade'] if 'planned TTL draw' in line], [expected],
            )

    def test_only_the_library_call_is_planned_as_its_draw(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _mixed_mod(calls_library=True) + _BUFFERS)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        evidence = report['evidence']
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': True})
        self.assertEqual(
            [(d['count'], d['first'], d['alpha']) for d in evidence['draws']],
            [(36, 0, 0.5)],
        )
        self.assertEqual(evidence['borrowed'], [])
        self.assertEqual(report['applied'], [
            'mod.ini:CommandListStockingSilkDraw:47: C0 36@0: static alpha 0.5 over the whole '
            'part kept, baked into the diffuse',
        ])

    def test_the_commented_ttl_form_is_of_undetermined_origin_and_is_not_decided(self):
        # The legacy ``; EFMI TTL: drawindexed`` comment names no library call.
        # The parser plans a TTL draw for it but cannot tell what produced it,
        # so the adapter decides nothing for it.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(
                Path(td) / 'mod',
                _NO_TTL + _component(0, '; EFMI TTL: drawindexed = 36,0,0\n') + _BUFFERS,
            )
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        evidence = report['evidence']
        self.assertEqual(evidence['call_count'], 0)
        self.assertEqual((evidence['draws'], evidence['borrowed']), ([], []))
        self.assertEqual(evidence['unknown_draw_count'], 1)
        self.assertEqual(
            [(d['count'], d['first']) for d in evidence['unknown']], [(36, 0)],
        )
        self.assertEqual(report['applied'], ['skipped: unmet efmittl_draw_present'])
        self.assertEqual(report['downgrade'], [])

    def test_a_mask_draw_next_to_a_library_call_stays_the_mask_s(self):
        # The parser marks each TTL draw with what made it one, so a mod that
        # calls the library and also has a mixed-transparency mask keeps the
        # mask's draw apart from the library's, range or no shared range.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _mixed_mod(mask=(36, 36), calls_library=True) + _BUFFERS)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        evidence = report['evidence']
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': True})
        self.assertEqual(
            [(d['count'], d['first'], d['alpha']) for d in evidence['draws']],
            [(36, 0, 0.5)],
        )
        self.assertEqual(
            [(d['count'], d['first'], d['alpha'], d['mask_channel']) for d in evidence['borrowed']],
            [(36, 36, None, 0)],
        )
        # The mask's draw is not reported as a library draw.
        self.assertNotIn('C0 36@36: no alpha staged', report['downgrade'])
        self.assertTrue(any('C0 36@36: a planned TTL draw with no CommandList\\EFMITTL\\Draw call'
                            in line for line in report['downgrade']))
        self.assertEqual(report['applied'], [
            'mod.ini:CommandListStockingSilkDraw:47: C0 36@0: static alpha 0.5 over the whole '
            'part kept, baked into the diffuse',
        ])

    def test_a_mask_draw_on_the_librarys_own_range_stays_apart(self):
        # Same range for the helper's draw and the library's: the two then
        # differ only in ``mask_channel`` (0 against unset), which the report
        # has to order without comparing ``0`` with ``None``.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _mixed_mod(mask=(36, 0), calls_library=True) + _BUFFERS)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
        self.assertEqual(report['preconditions'], {'efmittl_draw_present': True})
        self.assertEqual(
            [(d['alpha'], d['mask_channel']) for d in report['evidence']['draws']],
            [(0.5, None)],
        )
        self.assertEqual(
            [(d['alpha'], d['mask_channel']) for d in report['evidence']['borrowed']],
            [(None, 0)],
        )
        self.assertEqual(report['applied'], [
            'mod.ini:CommandListStockingSilkDraw:47: C0 36@0: static alpha 0.5 over the whole '
            'part kept, baked into the diffuse',
        ])

    def test_analyse_alpha_grades_the_three_kinds_of_value(self):
        parsed = type('Parsed', (), {})()
        parsed.defaults = {'$a': 0.8, '$b': 3}
        parsed.float_key_swaps = {'$a': (0.0, 1.0)}
        parsed.all_sections = parsed.sections = []
        parsed.root = Path('.')
        self.assertEqual(analyse_alpha(None, None, parsed), {'kind': 'unset', 'value': None, 'variables': []})
        self.assertEqual(analyse_alpha(None, 0.5, parsed), {'kind': 'literal', 'value': 0.5, 'variables': []})
        self.assertEqual(analyse_alpha('0.7', None, parsed)['value'], 0.7)
        self.assertEqual(analyse_alpha('1 / 3', None, parsed)['kind'], 'literal')
        cycle = analyse_alpha('$a / 0.4', None, parsed)
        self.assertEqual([(l['value'], l['alpha']) for l in cycle['levels']], [(0.0, 0.0), (1.0, 2.5)])
        runtime = analyse_alpha('$b * $a', None, parsed)
        self.assertEqual((runtime['kind'], runtime['variables']), ('runtime', ['$a', '$b']))
        self.assertAlmostEqual(runtime['value'], 2.4)

    def test_the_report_is_the_one_apply_adapters_serialises(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_TTL)
            reports, _ = _apply(mod)
            self.assertEqual(json.loads(json.dumps(reports)), reports)
            before = _snapshot(mod)
            reports = apply_adapters(
                AdapterContext(mod_root=mod, package=mod.parent / 'package',
                               official_package=mod.parent / 'official'),
                {'efmittl_translucency': False},
            )
            self.assertEqual(_snapshot(mod), before)
        report = _ttl(reports)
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

    def test_the_two_packages_that_call_the_library_are_recognised(self):
        from studio.cli import analyze

        root = self._root()
        # Arcane: 0.1 steps through a menu slider; Typhoeus: Nya Tech: a 5-step
        # key and a slider, both LODs sharing one index range.
        expected = {
            'DISABLED_Arcane：Libertas & Gui_Animation_llx4': (2, 1, '$gauze_op', 11, '$gauze_op * 10.2'),
            'Typhoeus：Nya Tech & GUI_Animation_llx4': (3, 2, '$stocking_opacity', 5, '$stocking_opacity / 0.3'),
        }
        for name, (calls, draws, variable, steps, expr) in expected.items():
            with self.subTest(package=name):
                found = analyze.corpus_mod_root(root / name)
                self.assertIsNotNone(found)
                before = _snapshot(found['root'])
                reports, _ = _apply(found['root'])
                report = _ttl(reports)
                evidence = report['evidence']
                self.assertEqual(evidence['call_count'], calls)
                self.assertEqual(evidence['draw_count'], draws)
                self.assertEqual(evidence['alpha_kinds'], ['cycle'])
                analysis = evidence['draws'][0]['alpha_analysis']
                self.assertEqual((analysis['variables'], len(analysis['levels'])), ([variable], steps))
                self.assertEqual(evidence['draws'][0]['alpha_expr'], expr)
                self.assertTrue(any('kept as one baked diffuse per switch state' in line
                                    for line in report['applied']))
                self.assertEqual(report['warnings'], [])
                self.assertEqual(_snapshot(found['root']), before)

    def test_a_package_that_only_mentions_the_library_in_a_comment_is_left_alone(self):
        from studio.cli import analyze

        root = self._root()
        # 梨诺-维尔莫拉 says "No EFMITTL" in a comment (mod.ini:7) and calls nothing.
        quiet = analyze.corpus_mod_root(root / '梨诺-维尔莫拉')
        if quiet is not None:
            reports, _ = _apply(quiet['root'])
            report = _ttl(reports)
            self.assertEqual(report['evidence']['call_count'], 0)
            self.assertEqual(report['preconditions'], {'efmittl_draw_present': False})


if __name__ == '__main__':
    unittest.main()
