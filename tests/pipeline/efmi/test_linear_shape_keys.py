from __future__ import annotations

from studio.pipeline.efmi.component_scan import _direct_rabbitfx_texture_only
from studio.pipeline.efmi.deformers import scan_linear_shape_keys, scan_shape_controls
from studio.pipeline.efmi.model import IniSection, ResourceDef


def _shape_sections() -> list[IniSection]:
    return [
        IniSection(
            'CustomShaderComputeShapes',
            lines=[
                'x88 = $Pregnant',
                'cs-t50 = copy Resource_Component0_VB0.B',
                'cs-t51 = copy Resource_Component0_VB0.preg',
                'cs = ./res/Shapes.hlsl',
                'cs-u5 = copy Resource_Component0_VB0.B',
                'Dispatch = 40000, 1, 1',
                '',
                'x88 = $Boobsize',
                'cs-t50 = copy Resource_Component0_VB0.B',
                'cs-t51 = copy Resource_Component0_VB0.boobs',
                'Dispatch = 40000, 1, 1',
                '',
                'x88 = $Pregnant',
                'cs-t50 = copy Resource_Component4_VB0.B',
                'cs-t51 = copy Resource_Component4_VB0.preg',
                'Dispatch = 40000, 1, 1',
            ],
        )
    ]


def _shape_resources() -> dict[str, ResourceDef]:
    return {
        name: ResourceDef(name, filename=filename)
        for name, filename in {
            'Resource_Component0_VB0.B': 'Meshes/Component0_VB0.buf',
            'Resource_Component0_VB0.preg': 'Meshes/Component0_VB0_preg.buf',
            'Resource_Component0_VB0.boobs': 'Meshes/Component0_VB0_boobs.buf',
            'Resource_Component4_VB0.B': 'Meshes/Component4_VB0.buf',
            'Resource_Component4_VB0.preg': 'Meshes/Component4_VB0_preg.buf',
        }.items()
    }


def test_simple_shapes_shader_emits_each_linear_pass() -> None:
    keys = scan_linear_shape_keys(_shape_sections(), _shape_resources())
    assert [(key.component, key.part, key.variable) for key in keys] == [
        (0, 'preg', 'Pregnant'),
        (0, 'boobs', 'Boobsize'),
        (4, 'preg', 'Pregnant'),
    ]


def test_simple_shapes_controls_keep_all_variables() -> None:
    controls = scan_shape_controls(
        _shape_sections(),
        defaults={'$Boobsize': 0.5, '$Pregnant': 0},
    )
    assert set(controls) == {'$Pregnant', '$Boobsize'}
    assert controls['$Boobsize'].default_value == 0.5


def test_rabbitfx_texture_only_callback_keeps_vanilla_geometry() -> None:
    entry = IniSection(
        'TextureOverride_Component1',
        lines=['hash = 6af95e58', 'run = CommandList_Draw_Component1'],
    )
    callback = IniSection(
        'CommandList_Draw_Component1',
        lines=[
            'run = CommandList\\EFMIv1\\OverrideTextures',
            'Resource\\RabbitFX\\Diffuse = ref Resource_HairDiffuse.0',
            'run = CommandList\\RabbitFx\\SetTextures',
        ],
    )
    assert _direct_rabbitfx_texture_only(
        entry, {'CommandList_Draw_Component1': callback}
    )
