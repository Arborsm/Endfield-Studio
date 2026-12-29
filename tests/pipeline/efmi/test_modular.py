from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.compute_diffuse import panel_diffuse_recipes


MODULE = r"""namespace = Outfit
[Constants]
global persist $active = 1
[TextureOverrideClothingA]
hash = 6dc25c11
match_index_count = 12
if DRAW_TYPE == 4 && $active
    CommandList\Menu\Core\DrawCallbackTempHolder = ref CommandListClothingA
    run = CommandList\Menu\Core\SetDrawCallback
endif
[CommandListClothingA]
ib = ResourceIndex
vb0 = ResourcePosition
vb1 = ResourceTexcoord
vb2 = ResourceBlend
ps-t0 = ResourceVirtualDiffuse
drawindexed = 12, 0, 0
[ResourceIndex]
filename = ib.buf
[ResourcePosition]
filename = vb0.buf
[ResourceTexcoord]
filename = vb1.buf
[ResourceBlend]
filename = vb2.buf
[ResourceVirtualDiffuse]
type = Texture2D
"""


class ModularMenuTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'Core').mkdir()
        (self.root / 'Core/menu.ini').write_text(r"""namespace = Menu\Core
[CommandListClick]
$\A\active = 1 - $\A\active
$\B\active = 1 - $\B\active
""")
        for name in ('Modules/A', 'Modules/B', 'Modules/DisabledC', 'Core/merged', 'Presets'):
            folder = self.root / name
            folder.mkdir(parents=True)
            (folder / 'mod.ini').write_text(MODULE.replace('Outfit', folder.name))

    def test_duplicate_draw_names_and_panel_switches(self):
        from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
        self.assertIn(looks_like_efmi_character_mod(self.root),
                      [self.root / 'Modules' / name / 'mod.ini' for name in ('A', 'B')])
        parsed = parse_mod(self.root)
        draws = [d for c in parsed.components.values() for d in c.draws]
        self.assertEqual(len(draws), 2)
        self.assertEqual({parsed.resources[d.resources['ib']].filename for d in draws},
                         {'Modules/A/ib.buf', 'Modules/B/ib.buf'})
        self.assertEqual(len(parsed.key_swaps), 2, parsed.key_swaps)
        self.assertNotEqual(draws[0].conditions, draws[1].conditions)

    def test_standalone_requires_matching_registration(self):
        folder = self.root / 'Modules/A'
        self.assertEqual(len(parse_mod(folder).components[0].draws), 1)
        (folder / 'mod.ini').write_text(MODULE.replace(r'Menu\Core\Set', r'Other\Core\Set'))
        self.assertFalse(parse_mod(folder).components)

    def test_core_component_does_not_suppress_outfits(self):
        (self.root / 'Core/body.ini').write_text("""
[TextureOverride_Component7]
hash = 12345678
match_index_count = 24
[CommandList_Draw_Component7]
drawindexed = 24, 0, 0
""")
        parsed = parse_mod(self.root)
        self.assertEqual(parsed.components[7].draws[0].count, 24)
        self.assertEqual(sorted(d.count for c in parsed.components.values() for d in c.draws),
                         [12, 12, 24])

    def test_virtual_diffuse_follows_only_the_shader_output_register(self):
        folder = self.root / 'Modules/A'
        (folder / 'base.dds').touch()
        (folder / 'layer.dds').touch()
        (folder / 'layers.hlsl').write_text("""
Texture2D<float4> base : register(t0);
Texture2D<float4> layer : register(t1);
RWTexture2D<float4> output : register(u5);
float4 Blend(float4 back, float4 front) {
    float alphaBlend = saturate(front.a);
    float3 rgb = lerp(back.rgb, front.rgb, alphaBlend);
    float a = saturate(alphaBlend + back.a * (1.0 - alphaBlend));
    return float4(rgb,a);
}
void main(uint3 dtid : SV_DispatchThreadID) {
    float4 color = base[dtid.xy];
    color = ProcessLayer(color, layer, tint, dtid.xy, mode);
    output[dtid.xy] = color;
}
""")
        recipe = MODULE + """
[ResourceBase]
filename = base.dds
[ResourceLayer]
filename = layer.dds
[CommandListBake]
cs-t0 = ResourceBase
cs-t1 = ResourceLayer
cs-u5 = ResourceTemp
run = CustomShaderBake
ResourceVirtualDiffuse = copy cs-u5
[CustomShaderBake]
cs = layers.hlsl
dispatch = 1,1,1
"""
        (folder / 'mod.ini').write_text(recipe)
        recipes = panel_diffuse_recipes(parse_mod(folder))
        self.assertEqual(recipes['resourcevirtualdiffuse'][0]['inputs'],
                         [str(folder / 'base.dds'), str(folder / 'layer.dds')])
        (folder / 'mod.ini').write_text(recipe.replace('copy cs-u5', 'copy cs-u4'))
        self.assertEqual(panel_diffuse_recipes(parse_mod(folder)), {})

    def test_parent_relative_filename_is_normalized_inside_package(self):
        shared = self.root / 'Modules/Shared'
        shared.mkdir(parents=True)
        (shared / 'shared.buf').write_bytes(b'\x00' * 16)
        folder = self.root / 'Modules/A'
        (folder / 'mod.ini').write_text(
            MODULE.replace('Outfit', 'A').replace('filename = ib.buf', r'filename = ..\Shared\shared.buf')
        )
        parsed = parse_mod(self.root)
        ib_files = {parsed.resources[d.resources['ib']].normalized_filename
                    for c in parsed.components.values() for d in c.draws}
        self.assertIn('Modules/Shared/shared.buf', ib_files)
        self.assertFalse(any('..' in f for f in ib_files))

    def test_root_core_namespace_callback_links(self):
        folder = self.root / 'Modules/A'
        (folder / 'mod.ini').write_text(
            MODULE.replace('Outfit', 'A').replace(r'Menu\Core', 'Core')
        )
        self.assertEqual(len(parse_mod(folder).components[0].draws), 1)
