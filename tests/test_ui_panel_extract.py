"""Panel artwork must follow actual rendering and click semantics, not filenames."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from studio.pipeline.efmi.ui_panel_extract import extract_ui_panel


class PanelExtractionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'mod'
        self.root.mkdir()

    def file(self, name: str, body: str = '') -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(body), encoding='utf-8-sig')
        return path

    def test_slot_dispatch_follows_click_not_number_or_order(self):
        coat = self.file('art/Coat.dds')
        shoe = self.file('art/shoe.png')
        self.file('art/frame.png')
        self.file('buttons.ini', r'''
            [CommandListSlotItemImage]
            if $slot == 3
                ps-t100 = ResourceMenuItem.71
            elif $slot == 6
                ps-t100 = ref ResourceMenuItem.3
            endif
            ps-t100 = ResourceItemSlot
            [CommandListClickedSlot]
            if $clickedSlot == 6
                $Style = $style + 1
                if $style > 2
                    $STYLE = -1
                endif
            elif $clickedSlot == 3
                run = CommandListPair
            endif
            $flash = 1
            [CommandListPair]
            if $left == 0 || $right == 0
                $left = 1
                $right = 1
            else
                $left = 0
                $right = 0
            endif
            [ResourceMenuItem.71]
            filename = .\ART\coat.dds
            [ResourceMenuItem.3]
            filename = art/shoe.png
            [ResourceItemSlot]
            filename = art/frame.png
        ''')
        self.assertEqual(extract_ui_panel(self.root).icons, {
            ('$left', None): coat, ('$right', None): coat, ('$style', None): shoe,
        })

    def test_nested_panel_relative_art_and_namespaced_controls(self):
        bg = self.file('res/background.png')
        icon = self.file('res/hat.jpg')
        self.file('res_ini/costume_panel.INI', r'''
            namespace = panel
            [CommandListPanel]
            ps-t100 = ResourcePanelBG
            [CommandListDrawOutfit]
            $slot = 83
            $button_value = 0
            ps-t100 = ResourceIconHat
            run = CommandListButton
            [CommandListClickedSlot]
            if $clicked_slot == 83
                $\Main\SwapKey5 = 1 - $\Main\SwapKey5
            endif
            [ResourcePanelBG]
            filename = ..\res\Background.png ; case differs on disk
            [ResourceIconHat]
            filename = ..\res\hat.jpg
        ''')
        assets = extract_ui_panel(self.root)
        self.assertTrue(assets.detected)
        self.assertEqual(assets.background, bg)
        self.assertEqual(assets.icons, {(r'$\main\swapkey5', None): icon})

    def test_click_and_icon_tables_can_share_an_explicit_namespace(self):
        hat = self.file('k/hat.png')
        a = self.file('k/a.png')
        b = self.file('k/b.png')
        self.file('k/images.ini', '''
            namespace = Wardrobe
            [CommandListSetButtonIcon]
            if $button_number == 1
                ps-t100 = ResourceButton_item_hat
            else if $Button_Number == 2
                ps-t100 = ResourceButton_item_a
            else if $Button_Number == 3
                ps-t100 = ResourceButton_item_b
            endif
            [ResourceButton_item_hat]
            filename = hat.png
            [ResourceButton_item_a]
            filename = a.png
            [ResourceButton_item_b]
            filename = b.png
        ''')
        self.file('controls.ini', '''
            namespace = wardrobe
            [CommandListSetButtonCondition]
            if $button_number == 1
                if $Hat < 2
                    $hat = $hat + 1
                else
                    $hat = 0
                endif
            else if $button_number == 2
                $coat = -1
            else if $button_number == 3
                $coat = 4
            endif
        ''')
        self.assertEqual(extract_ui_panel(self.root).icons, {
            ('$hat', None): hat, ('$coat', -1): a, ('$coat', 4): b,
        })

    def test_dial_index_alias_and_rendered_state(self):
        background = self.file('res/dial.dds')
        icon = self.file('res/11.dds')
        self.file('costume.ini', '''
            [CommandListRing]
            ps-t100 = ResourceGuiDial
            $ui_image_index = $ui_button_index
            run = CommandListSetImage
            run = CommandListDrawButtonState
            [CommandListSetImage]
            if $ui_image_index == 6
                ps-t100 = ResourceSymbol11
            endif
            [CommandListDrawButtonState]
            if $ui_button_index == 6
                $uiButtonState = $Ribbon
                $uiButtonStates = 3
            endif
            [ResourceGuiDial]
            filename = res/dial.dds
            [ResourceSymbol11]
            filename = res/11.dds
        ''')
        panel = extract_ui_panel(self.root)
        self.assertEqual(panel.background, background)
        self.assertEqual(panel.icons, {('$ribbon', None): icon})

    def test_value_guards_do_not_leak_to_other_arms_or_ui_state(self):
        on = self.file('visible.png')
        off = self.file('hidden.png')
        self.file('mod.ini', '''
            [CommandListSlotItemImage]
            if $slot == 2
                if $style == 1
                    ps-t100 = ResourceMenuItem.On
                else
                    ps-t100 = ResourceMenuItem.Off
                endif
            endif
            [CommandListClickedSlot]
            if $clickedSlot == 2
                if $style == 0
                    $style = 1
                    $timer = 0
                else
                    $style = 0
                endif
            endif
            [Present]
            if $variant == -1
                ps-t100 = ResourceMenuItem.On
            elif $variant == 2
                ps-t100 = ResourceMenuItem.Off
            endif
            ps-t100 = ResourceMenuItem.On
            ; if $fake == 9
            ; ps-t100 = ResourceMenuItem.On
            [ResourceMenuItem.On]
            filename = visible.png
            [ResourceMenuItem.Off]
            filename = hidden.png
        ''')
        self.assertEqual(extract_ui_panel(self.root).icons, {
            ('$style', 1): on, ('$style', 0): off, ('$variant', -1): on, ('$variant', 2): off,
        })

    def test_slider_and_active_button_page_ignore_obsolete_icons(self):
        icon = self.file('right.dds')
        slider = self.file('weight.dds')
        self.file('old.dds')
        self.file('mod.ini', '''
            [Constants]
            global $button_page_count = 1
            [CommandListDraw]
            if $menu_page == 0
                run = CommandListPageA
            elif $menu_page == 1
                run = CommandListPageB
            endif
            [CommandListPageA]
            if $slot == 1
                ps-t100 = ResourceMenuItem.18
            endif
            [CommandListPageB]
            if $slot == 1
                ps-t100 = ResourceMenuItem.1
            endif
            [CommandListApplyClickedSlot]
            if $clickedSlot == 1
                $cloak = 1 - $cloak
            endif
            [CommandListShapeSlider]
            ps-t100 = ResourceMenuItem.77
            if $holdShape == 0
                $hovering = 17
            endif
            if $holdShape == 17
                $weight = ($cursor - $left) / $width
            endif
            [ResourceMenuItem.1]
            filename = old.dds
            [ResourceMenuItem.18]
            filename = right.dds
            [ResourceMenuItem.77]
            filename = weight.dds
        ''')
        self.assertEqual(extract_ui_panel(self.root).icons, {
            ('$cloak', None): icon, ('$weight', None): slider,
        })

    def test_overlay_canvas_not_a_button_atlas(self):
        for resource, folder in [('ImageOutfit2', 'k/1.ini'), ('ImageToRender', 'LN/draw_image.ini')]:
            with self.subTest(resource=resource):
                image = self.file(str(Path(folder).parent / 'menu.png'))
                self.file(str(Path(folder).parent / 'collapsed.png'))
                self.file(folder, f'''
                    [Resource{resource}]
                    filename = menu.png
                    [ResourcePanelIcon]
                    filename = collapsed.png
                    [Present]
                    if $help == 1
                        ps-t100 = Resource{resource}
                        if $minimized == 1
                            ps-t101 = ResourcePanelIcon
                        endif
                        run = CustomShaderDraw
                    endif
                    [CommandListClick]
                    ; Close button: uv.x [0.894 .. 0.948], uv.y [0.016 .. 0.068]
                    if $localX > $x * 0.894
                        $help = 0
                    endif
                ''')
                panel = extract_ui_panel(image.parent)
                self.assertEqual(panel.background, image)
                self.assertEqual(panel.icons, {})
                self.assertEqual(panel.uv, {})

    def test_click_to_hlsl_atlas_uses_rendered_index_not_button_number(self):
        atlas = self.file('ui/art.png')
        self.file('mod.ini', '''
            [CommandListClick]
            if $hover == 0
                $a = 1 - $a
            elif $hover == 1
                $b = 1 - $b
            endif
            [ResourceThumbnails]
            filename = ui/art.png
            [CustomShaderMenu]
            ps = ui/icons.hlsl
            ps-t100 = ResourceThumbnails
            z65 = $hover
            draw = 4,0
        ''')
        shader = '''
            Texture2D<float4> art : register(t100);
            float4 sampleIcon(int id, float2 uv) {
                uint w, h; art.GetDimensions(w, h);
                float2 cell = float2(w * .25, h * .5);
                float2 pos = float2(id % 4, id / 4) * cell + uv * cell;
                return art.Load(int3(pos, 0));
            }
            void drawIcon(inout float4 color, int slot, float2 uv, bool selected) {
                color = sampleIcon(slot, uv);
            }
            void main() {
                bool hover = (int)round(IniParams[65].z) == item;
                static const int remap[2] = { 6, 0 };
                drawIcon(color, remap[item], uv, hover);
            }
        '''
        self.file('ui/icons.hlsl', shader)
        panel = extract_ui_panel(self.root)
        self.assertEqual(panel.icons, {('$a', None): atlas, ('$b', None): atlas})
        self.assertEqual(panel.uv, {
            ('$a', None): (.5, .5, .75, 1.), ('$b', None): (0., 0., .25, .5),
        })
        for change in (shader.replace('6, 0', '8, 0'), shader.replace('65', '66'),
                       shader.replace('id / 4', 'id / 2'), shader.replace('slot, uv', '0, uv')):
            self.file('ui/icons.hlsl', change)
            self.assertEqual(extract_ui_panel(self.root).icons, {})

    def test_ambiguous_and_unrelated_textures_are_not_guesses(self):
        self.file('material.dds')
        self.file('art.png')
        self.file('mod.ini', '''
            [ResourceSlotBackup]
            filename = material.dds
            [ResourceMenuBG]
            filename = art.png
            [CommandListDrawComponent]
            if $coat == 1
                ps-t70 = ResourceSlotBackup
            endif
        ''')
        self.assertFalse(extract_ui_panel(self.root).detected)
        self.file('other.ini', '''
            [ResourceIconA]
            filename = material.dds
            [ResourceIconB]
            filename = art.png
            [CommandListDrawIcon]
            if $slot == 1
                ps-t100 = ResourceIconA
                ps-t100 = ResourceIconB
            endif
            [CommandListClickedSlot]
            if $clickedSlot == 1
                $coat = 1 - $coat
            endif
        ''')
        self.assertEqual(extract_ui_panel(self.root).icons, {})

    def test_absolute_traversal_and_drive_paths_rejected(self):
        outside = self.file('../external.png')
        inside = self.file('inside.png')
        for value in (outside, inside, '../external.png', '..\\external.png', r'Z:\bad.png',
                      r'\\server\share\bad.png', 'inside.png:stream.png', '../mod/inside.png'):
            with self.subTest(value=value):
                self.file('panel.ini', f'''
                    [ResourceMenuBG]
                    filename = {value}
                    [Present]
                    ps-t100 = ResourceMenuBG
                ''')
                self.assertIsNone(extract_ui_panel(self.root).background)

    def test_symlinked_resource_parent_and_ini_are_not_read(self):
        target = self.file('../external/art.png')
        ini = self.file('../outside.ini', '''
            [Present]
            if $bogus == 1
                ps-t100 = ResourceIconBad
            endif
            [ResourceIconBad]
            filename = internal.png
        ''')
        self.file('internal.png')
        try:
            (self.root / 'folder').symlink_to(target.parent, target_is_directory=True)
            (self.root / 'file.png').symlink_to(target)
            (self.root / 'bad.ini').symlink_to(ini)
        except OSError as e:
            self.skipTest(f'Symlinks unavailable: {e}')
        self.file('panel.ini', '''
            [Present]
            ps-t100 = ResourceMenuBG
            if $hat == 1
                ps-t100 = ResourceIconHat
            endif
            [ResourceMenuBG]
            filename = folder/art.png
            [ResourceIconHat]
            filename = file.png
        ''')
        assets = extract_ui_panel(self.root)
        self.assertIsNone(assets.background)
        self.assertEqual(assets.icons, {})
