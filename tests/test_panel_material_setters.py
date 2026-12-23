"""Unit tests for toggle-panel material texture setter tracing."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.pipeline.efmi.parser import parse_mod


class PanelMaterialTests(unittest.TestCase):
    def test_direct_alias_sampler_preserves_two_color_axes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text("""
[Constants]
global persist $Hair = 0
global persist $Cloth = 0
[KeyHair]
type = cycle
key = H
$Hair = 0,1
[KeyCloth]
type = cycle
key = C
$Cloth = 0,1
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 12
[CommandList_Draw_Component0]
ResourceLocalDiffuse = ref ResourceBase
if $hair == 1 && $cloth == 1
ResourceLocalDiffuse = ref ResourceTint
endif
run = CommandListBind
drawindexed = 12, 0, 0
[CommandListBind]
if ResourceLocalDiffuse !== null
ps-t17 = ResourceLocalDiffuse
endif
[ResourceBase]
filename = base.dds
[ResourceTint]
filename = tint.dds
""")
            draws = parse_mod(root).components[0].draws
        from studio.pipeline.efmi.visibility import default_condition_visible
        for hair in (0, 1):
            for cloth in (0, 1):
                state = {'$Hair': hair, '$Cloth': cloth, '$hair': hair, '$cloth': cloth}
                visible = [d.texture_refs.get('Diffuse') for d in draws
                           if default_condition_visible(d.conditions, state)]
                self.assertEqual(visible, ['ResourceTint' if hair and cloth else 'ResourceBase'])

    def test_static_instance_fold_respects_index_range_and_base_vertex(self):
        from studio.pipeline.efmi.raw_crossib import static_instance_lines

        lines = ['if $batch', 'drawindexedinstanced = 42, INSTANCE_COUNT, 6, 0, FIRST_INSTANCE',
                 'else', 'drawindexedinstanced = 42, 1, 6, 0, $first + $i', 'endif']
        self.assertEqual([s for s in static_instance_lines(lines) if s], [lines[1]])
        for different in ('48, 1, 6, 0', '42, 1, 9, 0', '42, 1, 6, 2'):
            changed = [*lines[:3], f'drawindexedinstanced = {different}, $first', lines[4]]
            self.assertEqual(static_instance_lines(changed), changed)

    def test_delegated_material_survives_draws_and_merges_conditional_replacement(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[Constants]
global persist $style = 0
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 24
[CommandList_Draw_Component0]
run = CommandListBase
if $style
run = CommandListAlt
drawindexed = 6,0,0
else
drawindexed = 6,6,0
endif
drawindexed = 6,12,0
drawindexed = 6,18,0
[CommandListBase]
run = CommandList\KatFXMatcap\Clear
ResourceD = ref ResourceBase
run = CommandListApply
[CommandListAlt]
run = CommandList\KatFXMatcap\Clear
ResourceD = ref ResourceAlt
run = CommandListApply
[CommandListApply]
ps-t0 = ResourceD
[ResourceBase]
filename = base.dds
[ResourceAlt]
filename = alt.dds
""")
            draws = parse_mod(root).components[0].draws
        by_offset = {}
        for draw in draws:
            by_offset.setdefault(draw.first, []).append((draw.conditions, draw.texture_refs['Diffuse']))
        self.assertEqual([r for _, r in by_offset[0]], ['ResourceAlt'])
        self.assertEqual([r for _, r in by_offset[6]], ['ResourceBase'])
        expected = [(['($style)'], 'ResourceAlt'), (['!($style)'], 'ResourceBase')]
        self.assertEqual(by_offset[12], expected)
        self.assertEqual(by_offset[18], expected)

    def test_menu_button_preserves_keyboard_cycle_and_both_vertex_buffers(self):
        from studio.pipeline.efmi.key_swaps import collect_key_swaps
        from studio.pipeline.efmi.model import IniSection, ResourceDef
        from studio.pipeline.efmi.raw_crossib import buffer_choice_blocks

        button = IniSection('KeyMenu', {'type': 'cycle', '$shoe': '3', 'key': 'VK_LBUTTON'})
        keyboard = IniSection('KeyShoes', {'type': 'cycle', '$shoe': '1,3', 'key': '8'})
        resources = {name: ResourceDef(name, name + '.buf') for name in ('ResourceA', 'ResourceB')}
        lines = ['if $shoe == 3', 'vb0 = ref ResourceB', 'else', 'vb0 = ref ResourceA', 'endif']
        for order in ([button, keyboard], [keyboard, button]):
            switches = collect_key_swaps(order)
            self.assertEqual(switches['$shoe']['key'], '8')
            self.assertEqual(buffer_choice_blocks(lines, resources, switches, {'$shoe': 1})[4],
                             ('$shoe', {1: {'vb0': 'ResourceA'}, 3: {'vb0': 'ResourceB'}}))

    def test_present_derives_default_from_flip_and_modulo_panel_states(self):
        from studio.pipeline.efmi.model import IniSection
        from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases

        sections = [
            IniSection('Constants', lines=['global persist $outfit = 1', 'global persist $style = 1',
                                           'global $body = 0']),
            IniSection('CommandListClick', lines=['$outfit = 1 - $outfit',
                                                  '$style = $style + 1', '$style = $style % 3']),
            IniSection('Present', lines=['if $outfit == 1 && $style == 1', '$body = 1',
                                         'else', '$body = 0', 'endif']),
        ]
        defaults, aliases = collect_defaults_and_toggle_aliases({}, sections)
        self.assertEqual(defaults['$body'], 1)
        self.assertEqual(aliases['$body'], ['joint', [['$outfit', [1], [0, 1]], ['$style', [1], [0, 1, 2]]]])

    def test_click_wrap_and_file_backed_material_replacement(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'mod.ini').write_text(r"""
namespace = Actor
[Constants]
global persist $style = 2
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 24
[CommandList_Draw_Component0]
run = CommandListSetup
drawindexed = 12, 0, 0
run = CommandList\KatFXMatcap\Clear
drawindexed = 12, 12, 0
[CommandListSetup]
run = CommandList\KatFXMatcap\Clear
if $style
Resource\KatFXMatcap\Diffuse = ref ResourceSkin
run = CommandList\KatFXMatcap\Set
endif
[ResourceSkin]
filename = skin.dds
""")
            (path / 'button.ini').write_text(r"""
namespace = Panel
[CommandListClick]
$\Actor\style = $\Actor\style + 1
if $\Actor\style > 2
$\Actor\style = 0
endif
""")
            parsed = parse_mod(path)
        draws = parsed.components[0].draws
        self.assertEqual([(d.first, d.conditions, d.texture_refs) for d in draws], [
            (0, ['$style'], {'Diffuse': 'ResourceSkin'}),
            (0, ['!($style)'], {}),
            (12, [], {}),
        ])
        self.assertEqual(parsed.defaults['$style'], 2)
        self.assertEqual(parsed.key_swaps['$style']['values'], [0, 1, 2])

    def test_guarded_override_consumes_draw_local_alias(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'mod.ini').write_text(r"""
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 24
[TextureOverrideSkin]
hash = 1234abcd
if $active
this = ref ResourceSelectedDiffuse
endif
[CommandList_Draw_Component0]
$active = 1
ResourceSelectedDiffuse = ref ResourceA
run = CommandList\EFMIv1\OverrideTextures
drawindexed = 12, 0, 0
run = CommandListRestore
drawindexed = 12, 12, 0
[ResourceA]
filename=a.dds
""")
            draws = parse_mod(path).components[0].draws
        self.assertEqual([d.texture_refs for d in draws], [{'Diffuse': 'ResourceA'}, {}])

    def test_committed_alias_keeps_diffuse_and_normal_in_same_state(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'mod.ini').write_text(r"""
[Constants]
global persist $Style = 0
[KeyStyle]
key=K
type=cycle
$Style=0,1
[TextureOverride_Component0]
hash=abcd1234
match_index_count=24
[CommandList_Draw_Component0]
if $style == 0
ResourcePendingDiffuse=ref ResourceA
ResourcePendingNormalMap=ref ResourceN
elif $style == 1
ResourcePendingDiffuse=ref ResourceB
ResourcePendingNormalMap=ref ResourceM
endif
run=CommandListCommit
drawindexed=12,0,0
[CommandListCommit]
ResourceActiveD=reference ResourcePendingDiffuse
ResourceActiveN=reference ResourcePendingNormalMap
ResourcePendingDiffuse=null
ResourcePendingNormalMap=null
run=CommandListApply
[CommandListApply]
ps-t17=ResourceActiveD
ps-t19=ResourceActiveN
[ResourceA]
filename=a.dds
[ResourceB]
filename=b.dds
[ResourceN]
filename=n.dds
[ResourceM]
filename=m.dds
""")
            draws = parse_mod(path).components[0].draws
        self.assertEqual([(d.conditions, d.texture_refs) for d in draws],
                         [(['$Style == 0'], {'Diffuse': 'ResourceA', 'NormalMap': 'ResourceN'}),
                          (['$Style == 1'], {'Diffuse': 'ResourceB', 'NormalMap': 'ResourceM'})])

    def test_direct_sampler_samples_before_clearing_and_ignores_pass_guards(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[Constants]
global persist $Color = 0
[KeyColor]
key = K
type = cycle
$Color = 0,1
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 12
[CommandList_Draw_Component0]
if $lod_level == 0
if $Color == 0
ResourceModDiffuse = ref ResourceA
elif $Color == 1
ResourceModDiffuse = ref ResourceB
endif
ResourceModNormalMap = ref ResourceN
run = CommandListSetAndClear
drawindexed = 12, 0, 0
endif
[CommandListSetAndClear]
ps-t18 = ResourceModDiffuse
ps-t20 = ResourceModNormalMap
ResourceModDiffuse = null
ResourceModNormalMap = null
[ResourceA]
filename = a.dds
[ResourceB]
filename = b.dds
[ResourceN]
filename = n.dds
""")
            draws = parse_mod(root).components[0].draws
        self.assertEqual([(d.conditions, d.texture_refs) for d in draws], [
            (['$Color == 0'], {'Diffuse': 'ResourceA', 'NormalMap': 'ResourceN'}),
            (['$Color == 1'], {'Diffuse': 'ResourceB', 'NormalMap': 'ResourceN'}),
        ])

    def test_direct_sampler_short_role_aliases_and_backup_reset(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 24
[CommandList_Draw_Component0]
ResourceCurrentD = ref ResourceSkin
ResourceCurrentN = ref ResourceSkinN
run = CommandListSkinSlots
drawindexed = 12, 0, 0
if $pass == 1 || $pass == 3
ResourceCurrentD = ref ResourceNeck
ResourceCurrentN = ref ResourceBackup15
else
ResourceCurrentD = ref ResourceNeck
ResourceCurrentN = ref ResourceBackup1
endif
run = CommandListSkinSlots
drawindexed = 12, 12, 0
[CommandListSkinSlots]
ps-t14 = ref ResourceCurrentD
ps-t15 = ref ResourceCurrentN
[ResourceSkin]
filename = skin.dds
[ResourceSkinN]
filename = skin_n.dds
[ResourceNeck]
filename = neck.dds
[ResourceBackup15]
[ResourceBackup1]
""")
            draws = parse_mod(root).components[0].draws
        self.assertEqual([d.texture_refs for d in draws], [
            {'Diffuse': 'ResourceSkin', 'NormalMap': 'ResourceSkinN'},
            {'Diffuse': 'ResourceNeck'},
        ])

    def test_component_id_texture_override_helper_and_color_variants(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[Constants]
global persist $s6 = 0
[KeyColor]
key = 6
type = cycle
$s6 = 0,1
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 12
[CommandList_Draw_Component0]
drawindexed = 12, 0, 0
[TextureOverrideMS_11111111]
hash = 11111111
if $object_detected && $mod_enabled
if $\EFMIv1\component_id == 0
run = CommandListMaterial_abc-D
endif
endif
[TextureOverrideMS_22222222]
hash = 22222222
if $\EFMIv1\component_id == 0
run = CommandListMaterial_abc-N
endif
[CommandListMaterial_abc-D]
if $s6 == 0
this = Resource-abc-DiffuseMap
elif $s6 == 1
this = Resource-abc-DiffuseMapa
endif
[CommandListMaterial_abc-N]
this = Resource-abc-NormalMap
[Resource-abc-DiffuseMap]
filename = d0.dds
[Resource-abc-DiffuseMapa]
filename = d1.dds
[Resource-abc-NormalMap]
filename = n0.dds
""")
            parsed = parse_mod(root)
        draws = parsed.components[0].draws
        self.assertEqual([(d.conditions, d.texture_refs) for d in draws], [
            (['$s6 == 0'], {'NormalMap': 'Resource-abc-NormalMap', 'Diffuse': 'Resource-abc-DiffuseMap'}),
            (['$s6 == 1'], {'NormalMap': 'Resource-abc-NormalMap', 'Diffuse': 'Resource-abc-DiffuseMapa'}),
        ])

    def test_numbered_texture_override_keeps_higher_lod0_index_count(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[TextureOverride372]
hash = 77ea19b6
match_index_count = 15198
post run = CommandListD372
[TextureOverride373]
hash = cee64620
match_index_count = 6954
post run = CommandListD373
[CommandListD372]
$\EFMIv1\component_id = 0
CommandList450 = ref CommandList002
run = CommandList001
[CommandListD373]
$\EFMIv1\component_id = 0
CommandList450 = ref CommandList002
run = CommandList001
[CommandList001]
run = CommandList450
[CommandList002]
drawindexed = 12, 0, 0
""")
            parsed = parse_mod(root)
        self.assertEqual(parsed.components[0].hash, '77ea19b6')
        self.assertEqual(parsed.components[0].match_index_count, 15198)

    def test_self_contained_sampler_setter_survives_non_texture_helpers_and_resets(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'menu.ini').write_text(r"""
namespace = Menu
[Constants]
global persist $color = 0
[CommandListClick]
$color = $color + 1
if $color > 1
$color = 0
endif
""")
            (root / 'mod.ini').write_text(r"""
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 24
[CommandList_Draw_Component0]
run = CommandListRestoreBindings
run = CommandListBind_M00
run = CommandListPoseHelper
drawindexed = 12, 0, 0
run = CommandListRestoreBindings
drawindexed = 12, 12, 0
[CommandListPoseHelper]
$pose_flag = 1
[CommandListRestoreBindings]
ps-t70 = ref ResourceSavedT70
[CommandListBind_M00]
if $\Menu\color == 0
ResourceCurrentD = ref ResourceA
ResourceCurrentN = ref ResourceNA
else
ResourceCurrentD = ref ResourceB
ResourceCurrentN = ref ResourceNB
endif
ps-t70 = ref ResourceCurrentD
ps-t72 = ref ResourceCurrentN
[ResourceSavedT70]
[ResourceA]
filename = a.dds
[ResourceB]
filename = b.dds
[ResourceNA]
filename = na.dds
[ResourceNB]
filename = nb.dds
""")
            draws = parse_mod(root).components[0].draws
        # Panel-cycle domains now surface as real namespaced switches, so the
        # draw conditions keep the canonical `$\Menu\color` variable name.
        self.assertEqual([(d.first, d.conditions, d.texture_refs) for d in draws], [
            (0, ['$\Menu\color == 0'], {'Diffuse': 'ResourceA', 'NormalMap': 'ResourceNA'}),
            (0, ['$\Menu\color == 1'], {'Diffuse': 'ResourceB', 'NormalMap': 'ResourceNB'}),
            (12, [], {}),
        ])

    def test_pass_render_guard_is_not_exported_as_user_switch(self):
        from studio.pipeline.blender.export.conditions import simple_swapkey_condition
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': '!($pass == 1)'}, {}))
        self.assertEqual(
            simple_swapkey_condition({'efmi_conditions': '$pass == 1 && $outfit == 2'}, {}),
            ('$outfit', 2),
        )

    def test_namespaced_self_contained_setter_inlines_chooser_helper(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'materials.ini').write_text(r"""
namespace = MatNS
[ResourceCurrentD]
[ResourceBaseD]
filename = base.dds
[ResourceAltD]
filename = alt.dds
[CommandListChoose]
if $color == 0
ResourceCurrentD = ref ResourceBaseD
else if $color == 1
ResourceCurrentD = ref ResourceAltD
endif
""")
            (root / 'mod.ini').write_text(r"""
[Constants]
global persist $color = 0
[KeyColor]
key = C
type = cycle
$color = 0,1
[TextureOverride_Component0]
hash = abcdef12
match_index_count = 12
[CommandList_Draw_Component0]
run = CommandListBind_Cloth
drawindexed = 12, 0, 0
[CommandListBind_Cloth]
Resource\MatNS\CurrentD = ref Resource\MatNS\BaseD
run = CommandList\MatNS\Choose
ps-t70 = ref Resource\MatNS\CurrentD
""")
            draws = parse_mod(root).components[0].draws
        self.assertEqual([(d.conditions, d.texture_refs) for d in draws], [
            (['$color == 0'], {'Diffuse': 'ResourceBaseD'}),
            (['$color == 1'], {'Diffuse': 'ResourceAltD'}),
        ])

    def test_draw_section_scope_variable_dispatches_texture_overrides(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[Constants]
global $texture_scope = 0
[TextureOverride_EntryPoint_LOD0.aaaaaaaa_12_0]
hash = aaaaaaaa
match_index_count = 12
$\EFMIv1\component_id = 0
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_LOD0.aaaaaaaa_12_0
[TextureOverride_EntryPoint_LOD0.bbbbbbbb_24_0]
hash = bbbbbbbb
match_index_count = 24
$\EFMIv1\component_id = 1
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_LOD0.bbbbbbbb_24_0
[CommandList_Draw_LOD0.aaaaaaaa_12_0]
$texture_scope = 1
drawindexed = 12, 0, 0
$texture_scope = 0
[CommandList_Draw_LOD0.bbbbbbbb_24_0]
$texture_scope = 2
drawindexed = 24, 0, 0
$texture_scope = 0
[Resource_Texture_11111111]
filename = Textures/aaaaaaaa-12-0-DiffuseMap.dds
[TextureOverride_11111111]
hash = 11111111
if $texture_scope == 1
    this = Resource_Texture_11111111
endif
[Resource_Texture_22222222]
filename = Textures/bbbbbbbb-24-0-DiffuseMap.dds
[TextureOverride_22222222]
hash = 22222222
if $texture_scope == 2
    this = Resource_Texture_22222222
endif
""")
            parsed = parse_mod(root)
        self.assertEqual(parsed.components[0].texture_refs, {'Diffuse': 'Resource_Texture_11111111'})
        self.assertEqual(parsed.components[1].texture_refs, {'Diffuse': 'Resource_Texture_22222222'})
        self.assertEqual(parsed.components[0].draws[0].conditions, [])
        self.assertEqual(parsed.components[1].draws[0].conditions, [])

    def test_detection_only_and_rabbitfx_overrides_stay_passthrough(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[TextureOverride_Component0]
hash = 11111111
match_index_count = 12
$object_detected = 1
[TextureOverride_Component1]
hash = 22222222
match_index_count = 24
$object_detected = 1
run = CommandList\EFMIv1\OverrideTextures
Resource\RabbitFX\Diffuse = ResourceFaceD
run = CommandList\RabbitFX\SetTextures
[TextureOverride_Component2]
hash = 33333333
match_index_count = 36
handling = skip
[ResourceFaceD]
filename = face.dds
""")
            parsed = parse_mod(root)
        self.assertTrue(parsed.components[0].texture_only_passthrough)
        self.assertTrue(parsed.components[1].texture_only_passthrough)
        self.assertFalse(parsed.components[2].texture_only_passthrough)

    def test_raw_crossib_init_alias_and_conditional_skip_vanilla_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[Constants]
global persist $gui03_ears = 1
global persist $swapkey3 = 0
global $color_initialized = 0
[KeyEars]
key = E
type = cycle
$gui03_ears = 0,1
[Resource-11111111-0-DiffuseMap]
filename = Texture/1.dds
[ResourceColorAtlasActive]
[Resource-pifeng]
filename = Texture/cape-DiffuseMap.dds
[ResourceColorCapeActive]
[CommandListColorInitialize]
if $color_initialized == 0
    ResourceColorAtlasActive = ref Resource-11111111-0-DiffuseMap
    ResourceColorCapeActive = ref Resource-pifeng
    $color_initialized = 1
endif
[TextureOverride_11111111_12_0]
hash = 11111111
match_index_count = 12
handling = skip
run = CommandListColorInitialize
ps-t14 = ResourceColorAtlasActive
drawindexedinstanced = 12,INSTANCE_COUNT,0,0,FIRST_INSTANCE
[TextureOverrideGUI03_C1_LOD0]
hash = 22222222
match_index_count = 24
if $gui03_ears == 0
handling = skip
run = CommandListGUI03_C1_LOD0
endif
[CommandListGUI03_C1_LOD0]
drawindexedinstanced = 24,INSTANCE_COUNT,0,0,FIRST_INSTANCE
[TextureOverride_Cape]
hash = 33333333
match_index_count = 36
if $swapkey3 == 0
    handling = skip
else
    ps-t16 = ResourceColorCapeActive
endif
""")
            parsed = parse_mod(root)
        by_hash = {c.hash: c for c in parsed.components.values()}
        self.assertEqual(by_hash['11111111'].draws[0].texture_refs.get('Diffuse'), 'Resource-11111111-0-DiffuseMap')
        self.assertEqual(by_hash['22222222'].vanilla_fallback_conditions, ['!($gui03_ears == 0)'])
        self.assertEqual(by_hash['33333333'].vanilla_fallback_conditions, ['!($swapkey3 == 0)'])
        self.assertEqual(by_hash['33333333'].texture_refs.get('Diffuse'), 'Resource-pifeng')

    def test_direct_high_slot_texture_helper_supplies_draw_materials(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[TextureOverride_EntryPoint_Component0]
hash = abcdef12
match_index_count = 12
$\EFMIv1\component_id = 0
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component0
[CommandList_Draw_Component0]
run = CommandListSaveRabbitSlots
run = CommandListBindRabbitBody
drawindexed = 12, 0, 0
run = CommandListRestoreRabbitSlots
[CommandListSaveRabbitSlots]
ResourceSavedRabbitT70 = ref ps-t70
ResourceSavedRabbitT72 = ref ps-t72
[CommandListRestoreRabbitSlots]
ps-t70 = ref ResourceSavedRabbitT70
ps-t72 = ref ResourceSavedRabbitT72
[CommandListBindRabbitBody]
ps-t70 = ref ResourceTexture_ps-t13_Body_D
ps-t71 = null
ps-t72 = ref ResourceBodyNormal
[ResourceTexture_ps-t13_Body_D]
filename = Body_D.dds
[ResourceBodyNormal]
filename = Body_N.dds
""")
            draws = parse_mod(root).components[0].draws
        self.assertEqual(len(draws), 1)
        self.assertEqual(draws[0].texture_refs, {
            'Diffuse': 'ResourceTexture_ps-t13_Body_D',
            'NormalMap': 'ResourceBodyNormal',
        })

    def test_primary_lod0_entrypoint_wins_over_sibling_lod1_ini(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(r"""
[TextureOverride_EntryPoint_LOD0.aaaaaaaa_12_0]
hash = aaaaaaaa
match_index_count = 12
$\EFMIv1\component_id = 0
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_LOD0.aaaaaaaa_12_0
[CommandList_Draw_LOD0.aaaaaaaa_12_0]
drawindexed = 12, 0, 0
""")
            (root / 'LOD1.ini').write_text(r"""
[TextureOverride_EntryPoint_LOD1.bbbbbbbb_12_0]
hash = bbbbbbbb
match_index_count = 12
$\EFMIv1\component_id = 0
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_LOD1.bbbbbbbb_12_0
[CommandList_Draw_LOD1.bbbbbbbb_12_0]
drawindexed = 12, 0, 0
""")
            comp = parse_mod(root).components[0]
        self.assertEqual(comp.hash, 'aaaaaaaa')
        self.assertEqual(len(comp.draws), 1)
        self.assertEqual(comp.draws[0].mesh_name, 'Component0')

    def test_viewer_hides_replaced_skill_and_vfx_parts_by_default(self):
        from studio.server.methods.viewer import describe_package
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(r"""
[Mod]
id = skill-test
format = 3
[Mesh_PartBody]
path = meshes/body.effres
[Mesh_PartJet]
path = meshes/jet.effres
[PartBody]
mesh = Mesh_PartBody
[PartJet]
mesh = Mesh_PartJet
visible = ($switch_1 == 0)
[ReplaceBody]
target.asset = S_actor_liino_body_01_lod0
parts = PartBody
[ReplaceSkill]
target.asset = S_actor_liino_skill_01_lod0
parts = PartJet
""")
            desc = describe_package(pkg)
        self.assertNotIn('defaultVisible', desc['parts']['Body'])
        self.assertIs(desc['parts']['Jet']['defaultVisible'], False)

    def test_viewer_keeps_weapon_only_replacement_visible(self):
        from studio.server.methods.viewer import describe_package
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(r"""
[Mod]
id = weapon-only-test
format = 3
[Mesh_PartWeapon]
path = meshes/weapon.effres
[PartWeapon]
mesh = Mesh_PartWeapon
visible = 1
[ReplaceWeapon]
target.asset = S_wpn_pistol_0008_01_lod0
parts = PartWeapon
""")
            desc = describe_package(pkg)
        self.assertNotIn('defaultVisible', desc['parts']['Weapon'])

    def test_viewer_hides_weapon_when_character_parts_are_present(self):
        from studio.server.methods.viewer import describe_package
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(r"""
[Mod]
id = mixed-weapon-test
format = 3
[Mesh_PartBody]
path = meshes/body.effres
[Mesh_PartWeapon]
path = meshes/weapon.effres
[PartBody]
mesh = Mesh_PartBody
[PartWeapon]
mesh = Mesh_PartWeapon
[ReplaceBody]
target.asset = S_actor_liino_body_01_lod0
parts = PartBody
[ReplaceWeapon]
target.asset = S_wpn_sword_0003_01_lod0
parts = PartWeapon
""")
            desc = describe_package(pkg)
        self.assertNotIn('defaultVisible', desc['parts']['Body'])
        self.assertIs(desc['parts']['Weapon']['defaultVisible'], False)
