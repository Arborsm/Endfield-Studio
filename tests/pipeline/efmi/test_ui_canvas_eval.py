from pathlib import Path
import json
import tempfile
from textwrap import dedent
import unittest

from PIL import Image

from studio.pipeline.blender.export.studio_panel import export_studio_panel
from studio.pipeline.efmi.ui_panel_extract import extract_ui_panel
from tests.pipeline.efmi.test_ui_canvas_shader import _HEADER, _IMAGE, _SWITCH


class FrameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'src'
        self.out = self.root.parent / 'pkg'
        self.root.mkdir()
        self.out.mkdir()
        (self.root / 'draw_2d.hlsl').write_text(_HEADER + _SWITCH + _IMAGE)
        resources = {'MenuBG': 'navy', 'ItemSlot': 'blue', 'ItemSlotHover': 'orange',
                     'MenuItemA': 'green', 'MenuItemB': 'yellow'}
        self.ini = '''
            [Constants]
            global $show_menu = 0
            global persist $cloak_mode = 1
            [Present]
            if $show_menu
                x87 = 600 / res_width
                y87 = 600 / window_height
                z87 = .1
                w87 = .2
                ps-t100 = ResourceMenuBG
                run = CustomShaderImage
                run = CommandListDrawSlot
            endif
            [CustomShaderImage]
            ps = draw_2d.hlsl
            vs = draw_2d.hlsl
            Draw = 4,0
        '''
        for name, color in resources.items():
            Image.new('RGB', (20, 20), color).save(self.root / (name + '.png'))
            self.ini += f'\n[Resource{name}]\nfilename={name}.png\n'
        self.ini += '''
            [CommandListDrawSlot]
            local $size = 100
            $slot = 7
            z87 = z87 + 360 / res_width
            w87 = w87 + 150 / window_height
            x87 = $size / window_width
            y87 = $size / window_height
            if cursor_x > z87 && cursor_x < z87+x87 && cursor_y > w87 && cursor_y < w87+y87
                ps-t100 = ResourceItemSlotHover
            else
                ps-t100 = ResourceItemSlot
            endif
            run = CustomShaderImage
            x87 = x87*.8
            if $slot == 7
                if $cloak_mode == 1
                    ps-t100 = ResourceMenuItemA
                elif $cloak_mode == 2
                    ps-t100 = ResourceMenuItemB
                endif
                run = CustomShaderImage
            endif
            [CommandListClickedSlot]
            if $clickedSlot == 7
                $cloak_mode = $cloak_mode + 1
            endif
        '''
        (self.out / 'mod.ini').write_text('[Constants]\n$cloak_mode=1\n[KeyCape]\n$cloak_mode=0,1,2\n')

    def export(self, text):
        (self.root / 'menu.ini').write_text('\n'.join(line.strip() for line in dedent(text).splitlines()))
        self.report = export_studio_panel(self.out, self.root, [], {}, detected=True)
        return json.loads((self.out / 'studio_panel.json').read_text(encoding='utf-8'))

    def test_true_pixel_bounds_hover_and_per_state_art(self):
        c = self.export(self.ini)['canvas']
        self.assertEqual((c['width'], c['height']), (600, 600))
        self.assertEqual(c['layers'][0]['rect'], [0, 0, 1, 1])
        slot, = c['hotspots']
        self.assertEqual(slot['label'], 'Cloak')
        self.assertEqual(slot['variable'], '$cloak_mode')
        self.assertEqual(slot['rect'][:2], [.6, .25])
        self.assertAlmostEqual(slot['iconRect'][2], 80 / 600)
        self.assertNotEqual(slot['slotImage'], slot['hoverImage'])
        self.assertEqual(slot['icon'], slot['stateIcons']['1']['image'])
        self.assertNotEqual(slot['icon'], slot['stateIcons']['2']['image'])

    def test_outfit_branch_replaces_icons_and_slot_actions(self):
        (self.root / 'model.ini').write_text('namespace=Model\n[Constants]\nglobal persist $master=0\n')
        (self.out / 'mod.ini').write_text(
            '[KeyOutfit]\n$master=0,1\n[KeyCape]\n$cloak_mode=0,1\n[KeyTie]\n$tie=0,1\n')
        text = self.ini.split('[CommandListDrawSlot]')[0] + r'''
            [CommandListDrawSlot]
            if $\Model\master == 0
                run = CommandListOriginal
            else
                run = CommandListAlternate
            endif
            [CommandListOriginal]
            $slot = 100
            x87 = .05
            y87 = .1
            ps-t100 = ResourceMenuItemA
            run = CustomShaderImage
            [CommandListAlternate]
            $slot = 200
            x87 = .05
            y87 = .1
            z87 = z87 + .1
            ps-t100 = ResourceMenuItemB
            run = CustomShaderImage
            [CommandListClickedSlot]
            if $clickedSlot == 100
                $cloak_mode = 1 - $cloak_mode
            elif $clickedSlot == 200
                $tie = 1 - $tie
            endif
        '''
        (self.root / 'menu.ini').write_text('\n'.join(line.strip() for line in text.splitlines()))
        report = export_studio_panel(self.out, self.root, [], {r'$\Model\master': '$master'})
        self.assertEqual(report['layout'], 'original')
        self.assertEqual(report['canvas_variants'], 1)
        self.assertEqual(report['variant_layouts'], [
            {'variable': '$master', 'value': 1, 'hotspots': 1, 'widgets': 0},
        ])
        self.assertEqual(report['canvas_control_count'], 2)
        self.assertEqual(report['flow_only_controls'], ['$master'])
        base = json.loads((self.out / 'studio_panel.json').read_text(encoding='utf-8'))['canvas']
        variant, = base['variants']
        self.assertEqual((variant['variable'], variant['value']), ('$master', 1))
        alt = variant['canvas']
        self.assertNotIn('variants', alt)
        self.assertEqual(alt['layers'], base['layers'])
        original, = base['hotspots']
        alternate, = alt['hotspots']
        self.assertEqual((original['variable'], alternate['variable']), ('$cloak_mode', '$tie'))
        self.assertNotEqual(original['rect'], alternate['rect'])
        self.assertNotEqual(original['icon'], alternate['icon'])

    def test_same_slot_routes_to_a_different_control_on_each_page(self):
        (self.out / 'mod.ini').write_text('[KeyPage]\n$mode=0,1\n[KeyA]\n$a=0,1\n[KeyB]\n$b=0,1\n')
        text = self.ini.split('[CommandListDrawSlot]')[0].replace(
            '[Constants]', '[Constants]\nglobal $mode=0') + '''
            [CommandListDrawSlot]
            $slot = 7
            x87 = .05
            y87 = .1
            ps-t100 = ResourceMenuItemA
            run = CustomShaderImage
            [CommandListClickedSlot]
            if $clickedSlot == 7
                if $mode == 0
                    $a = 1 - $a
                else
                    $b = 1 - $b
                endif
            endif
        '''
        canvas = self.export(text)['canvas']
        self.assertEqual(canvas['hotspots'][0]['variable'], '$a')
        variant, = canvas['variants']
        self.assertEqual(variant['variable'], '$mode')
        self.assertEqual(variant['canvas']['hotspots'][0]['variable'], '$b')

    def test_local_navigation_requires_live_key_before_exporting_a_page(self):
        text = self.ini.replace('[Constants]', '[Constants]\nglobal $page = 0').replace(
            'run = CommandListDrawSlot', '''
            if !$page
                run = CommandListDrawPage0
            else
                run = CommandListDrawPage1
            endif''') + '''
            [CommandListDrawPage0]
            run = CommandListDrawSlot
            [CommandListDrawPage1]
            z87 = z87 + .02
            run = CommandListDrawSlot
        '''
        panel = self.export(text)
        self.assertNotIn('canvas', panel)
        self.assertEqual(self.report['layout'], 'flow')
        self.assertEqual(self.report['page_inputs'], ['$page'])
        self.assertEqual(self.report['canvas_variants'], 0)
        (self.out / 'studio_panel.json').unlink()
        with (self.out / 'mod.ini').open('a') as stream:
            stream.write('[KeyPage]\n$page=0,1\n')
        canvas = self.export(text)['canvas']
        variant, = canvas['variants']
        self.assertEqual((variant['variable'], variant['value']), ('$page', 1))
        self.assertNotEqual(variant['canvas']['hotspots'][0]['rect'], canvas['hotspots'][0]['rect'])

    def test_not_equal_geometry_guard_uses_eff_default_and_remapped_domain(self):
        from studio.core.effkeys import switch_control_id

        name = '$switch_' + switch_control_id(self.root.name, '$style')
        with (self.out / 'mod.ini').open('a') as stream:
            stream.write(f'[KeyStyle]\n{name}=0,1,2\n')
        text = self.ini.replace('[Constants]', '[Constants]\nglobal $style = 1').replace(
            '$slot = 7', '''$slot = 7
            if $style != -1
                z87 = z87 + .02
            endif''')
        (self.root / 'menu.ini').write_text('\n'.join(line.strip() for line in text.splitlines()))
        report = export_studio_panel(self.out, self.root, [{'variable': '$style', 'values': [-1, 0, 1]}], {})
        canvas = json.loads((self.out / 'studio_panel.json').read_text(encoding='utf-8'))['canvas']
        self.assertEqual([v['value'] for v in report['variant_layouts']], [1, 2])
        self.assertAlmostEqual(canvas['hotspots'][0]['rect'][0], .6)
        self.assertTrue(all(v['canvas']['hotspots'][0]['rect'][0] > .6 for v in canvas['variants']))

    def test_timing_evidence_requires_clock_to_reach_a_drawn_panel_input(self):
        ps = '''
            #define CLOCK IniParams[88].x
            #ifdef PIXEL_SHADER
            float4 main(Out input):SV_Target0 {
                return float4(sin(CLOCK), 0, 0, 1);
            }
            #endif
        '''
        (self.root / 'ink.hlsl').write_text(_HEADER + _SWITCH + ps)
        text = self.ini.replace('if $show_menu', '''
            $morph = time
            $elapsed = time - $last
            $last = time
            $menu_open_t = $menu_open_t + $elapsed
            if $menu_open_t > 1
                $menu_open_t = 1
            endif
            if $show_menu''').replace('z87 = .1', '''
                $list_scroll = $list_scroll + $elapsed
                z87 = .1 + $list_scroll + .05 * $menu_open_t
                x88 = time
                run = CustomShaderProcedural''').replace('[Constants]', '''[Constants]
            global $list_scroll=0
            global $last=0
            global $menu_open_t=0''') + '''
            [CustomShaderProcedural]
            vs = ink.hlsl
            ps = ink.hlsl
            draw = 4,0
        '''
        panel = self.export(text)
        self.assertNotIn('timed_shaders', panel)
        self.assertEqual(self.report['timed_shaders'], {'ink.hlsl': ['x88']})
        self.assertIn('$menu_open_t', self.report['layout_transitions'])
        self.assertNotIn('$morph', self.report['layout_transitions'])
        self.assertEqual(self.report['scroll_inputs'], ['$list_scroll'])
        self.assertEqual(self.report['canvas_shaders'], ['draw_2d.hlsl'])
        self.assertEqual(self.report['source_paths'], ['draw_2d.hlsl', 'ink.hlsl'])

    def test_clamped_opening_is_captured_at_source_stop_not_zero_time(self):
        text = self.ini.replace('[Constants]', '''[Constants]
            global $menu_open_t = 0
            global $duration = .32
            global $last = 0''').replace('if $show_menu', '''
            $dt = time - $last
            $menu_open_t = clamp($menu_open_t + $dt, 0, $duration)
            if $show_menu''').replace('600 / res_width', '600 / res_width * $menu_open_t / $duration')
        panel = self.export(text)
        self.assertEqual(panel['canvas']['width'], 600)
        self.assertEqual(self.report['opening_stops'], {'$menu_open_t': .32})

    def test_unrelated_clocks_unused_lanes_and_dead_shader_do_not_imply_animation(self):
        source = _HEADER + _SWITCH + _IMAGE.replace('result = art.', '''
            // float t = IniParams[88].x;
            float opacity = IniParams[88].y;
            result = art.''')
        (self.root / 'draw_2d.hlsl').write_text(source)
        self.export(self.ini.replace('if $show_menu', '''
            $shape_anim = time - $ts
            $ts = time
            $scroll = $scroll + $shape_anim
            x88 = time
            y88 = .5
            if $show_menu''') + '''
            [CommandListUnused]
            z87 = $scroll
            y88 = time
            run = CustomShaderImage
        ''')
        self.assertFalse(self.report['timed_shaders'])
        self.assertFalse(self.report['layout_transitions'])
        self.assertFalse(self.report['scroll_inputs'])

    def test_broken_alternate_does_not_discard_default(self):
        text = self.ini.replace('run = CommandListDrawSlot', '''
            if $master == 0
                run = CommandListDrawSlot
            else
                run = CommandListLoop
            endif''').replace('[Constants]', '[Constants]\nglobal $master=0')
        with (self.out / 'mod.ini').open('a') as ini:
            ini.write('[KeyMode]\n$master=0,1\n')
        base = self.export(text + '\n[CommandListLoop]\nrun = CommandListLoop\n')['canvas']
        self.assertNotIn('variants', base)
        self.assertEqual(base['hotspots'][0]['variable'], '$cloak_mode')

    def test_expanded_frame_uses_authored_time_stop_and_visibility_helper(self):
        text = self.ini.replace('[Constants]', '[Constants]\nglobal $gui_lod0_seen = 0\nglobal $menu_open_t = 0')
        text = text.replace('if $show_menu', '''
            run = CommandListVisible
            if $menu_open_t < .3
                $show_menu = 0
            endif
            if $show_menu''')
        panel = self.export(text + '''
            [CommandListVisible]
            if !$gui_lod0_seen
                $show_menu = 0
            endif
        ''')
        self.assertEqual(panel['canvas']['hotspots'][0]['variable'], '$cloak_mode')

    def test_recursive_menu_discards_partial_frame(self):
        p = self.export(self.ini + '\n[CommandListLoop]\nrun = CommandListLoop\n[Present]\nrun = CommandListLoop\nrun = CustomShaderImage\n')
        self.assertNotIn('canvas', p)
        self.assertEqual(p['tabs'][0]['groups'][0]['items'][0]['variable'], '$cloak_mode')

    def test_no_phantom_target_for_unmapped_action(self):
        p = self.export(self.ini.replace('$cloak_mode', '$dead'))
        self.assertNotIn('canvas', p)

    def test_cursor_dispatch_requires_positive_click_evidence(self):
        program = self.ini.partition('[CommandListDrawSlot]')[0] + '''
            [KeyMouse]
            type = hold
            key = VK_LBUTTON
            $down = 1
            [CommandListDrawSlot]
            z87 = .25
            x87 = .08
            y87 = .1
            ps-t100 = ResourceMenuItemA
            run = CustomShaderImage
            if $down && cursor_x >= z87 && cursor_x <= z87+x87 && cursor_y > w87 && cursor_y < w87+y87
                $cloak_mode = $cloak_mode + 1
            endif
        '''
        c = self.export(program)['canvas']
        self.assertEqual([s['variable'] for s in c['hotspots']], ['$cloak_mode'])

    def test_invalid_extent_is_not_reused_after_unknown_expression(self):
        (self.root / 'menu.ini').write_text('\n'.join(line.strip() for line in self.ini.replace(
            'x87 = $size / window_width', 'x87 = UNKNOWN(1)').splitlines()))
        frame, = extract_ui_panel(self.root).frames
        self.assertEqual([d.path.name for d in frame.draws], ['MenuBG.png'])
