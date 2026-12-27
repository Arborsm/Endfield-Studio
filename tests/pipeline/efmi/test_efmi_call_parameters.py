"""Call-site parameters: a helper's guard on a value its caller assigned.

Shaped on Si-Dragon in Jade Silk (``Si-StockingsFresnel.ini:84-111``, call
sites ``Si-NSFW.ini:384/543``): the shared ``CommandList\\NS\\Draw`` is run
from several call sites, each assigning ``$\\NS\\draw_count`` right before
the ``run``; the helper compares that value (``if $draw_count == 816``) to
pick a shader.  The comparison is decided per call site, from the value the
call site itself assigned, never from the declared default or a sibling arm.
"""
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.parser import parse_mod

_HEAD = """\
[Constants]
global $object_guid = 222
global $mod_enabled = 1
global persist $Socks = 0

[KeySocks]
key = VK_F8
type = cycle
$Socks = 0,1,2

[TextureOverride_EntryPoint_Component0]
hash = f00dcafe
match_index_count = 40000
if $mod_enabled && DRAW_TYPE == 4
    $\\EFMIv1\\component_id = 0
    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0
endif

[Resource_Component0_IB]
filename = meshes/c0_ib.buf
[Resource_Component0_VB0]
stride = 16
filename = meshes/c0_vb0.buf

[CommandList_Draw_Component0]
ib = ref Resource_Component0_IB
vb0 = ref Resource_Component0_VB0
"""

#: Two call sites, as in Si-NSFW.ini:381-388 / 540-547.
_CALL_SITES = """\
if $Socks == 2
    $\\NS\\draw_count = 816
    $\\NS\\draw_start = 100
    run = CommandList\\NS\\Draw
endif
if $Socks == 0
    $\\NS\\draw_count = 900
    $\\NS\\draw_start = 2000
    run = CommandList\\NS\\Draw
endif
"""

#: The call site assigns in an arm and runs the helper after ``endif``.  The
#: arm is the one taken at default state, so the trace still carries 816 after
#: the branch (the default-arm approximation); that value is not proven for
#: the ``$Socks != 0`` paths.
_CLOSED_ARM = """\
if $Socks == 0
    $\\NS\\draw_count = 816
endif
run = CommandList\\NS\\Pick
"""

_PICK_HELPER = """\
namespace = NS

[Constants]
global $draw_count = 0

[CommandListPick]
if $draw_count == 816
    drawindexed = 600, 0, 0
else
    drawindexed = 900, 600, 0
endif
"""

#: Si-StockingsFresnel.ini:80-111, format guards kept verbatim.
_HELPER = """\
namespace = NS

[Constants]
global $draw_count = 0
global $draw_start = 0

[CommandListDraw]
if x198 == 233934 && o0->Format == DXGI_FORMAT_R11G11B10_FLOAT && o2 === null
    if ps-t17->Format == DXGI_FORMAT_BC7_UNORM_SRGB && ps-t3->Format == DXGI_FORMAT_R16_UNORM
        if $draw_count == 816
            run = CustomShaderC2
        else
            run = CustomShaderForward
        endif
    elif ps-t20->Format == DXGI_FORMAT_BC7_UNORM_SRGB && ps-t3->Format == DXGI_FORMAT_R16_UNORM
        run = CustomShaderTransparent
    else
        drawindexed = $draw_count, $draw_start, 0
    endif
else
    drawindexed = $draw_count, $draw_start, 0
endif

[CustomShaderForward]
ps = forward.hlsl
drawindexed = $draw_count, $draw_start, 0

[CustomShaderC2]
ps = c2.hlsl
drawindexed = $draw_count, $draw_start, 0

[CustomShaderTransparent]
ps = transparent.hlsl
drawindexed = $draw_count, $draw_start, 0
"""

#: Kay Sugar Rush, Kay_Toes_MixedTransparency.ini:261-270: a proven local is
#: reassigned inside a pass arm, so after ``endif`` its value is unknown.
_TOES_CALL = """\
run = CommandList\\NS\\DrawToes
"""

_TOES_HELPER = """\
namespace = NS

[CommandListDrawToes]
local $toe_outline = 0
if ps->cb_size(0) == 45 && ps->cb_size(1) == 141
    if o0->Format == DXGI_FORMAT_R11G11B10_FLOAT
        $toe_outline = 1
    endif
endif
if $toe_outline == 0
    drawindexed = 600, 3000, 0
endif
"""


def _parse(body: str, helper: str):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'main.ini').write_text(_HEAD + body, encoding='utf-8')
        (root / 'helper.ini').write_text(helper, encoding='utf-8')
        return parse_mod(root, 'main.ini')


def _draws(parsed):
    return sorted(
        (d.first, d.count, d.mesh_name, list(d.conditions))
        for d in parsed.components[0].draws
    )


class CallSiteParameterTests(unittest.TestCase):
    def test_each_call_site_decides_the_guard_at_its_own_value(self):
        parsed = _parse(_CALL_SITES, _HELPER)
        # 816 takes the C2 arm, 900 the Forward arm; the default 0 decides
        # nothing.  The guard itself is gone: it is decided, not a switch.
        self.assertEqual(_draws(parsed), [
            (100, 816, 'CustomShaderC2', ['$Socks == 2']),
            (2000, 900, 'CustomShaderForward', ['$Socks == 0']),
        ])
        # The Transparent branch and the plain fallback draw the same range
        # under the same conditions; they are merged by the shader-variant
        # pass, which reports each merge, never dropped silently.
        collapsed = sorted(
            (row['first'], row['kept'], row['dropped'])
            for row in parsed.shader_variants['collapsed']
        )
        self.assertEqual(collapsed, [
            (100, 'CustomShaderC2', 'CommandListDraw'),
            (100, 'CustomShaderC2', 'CustomShaderTransparent'),
            (2000, 'CustomShaderForward', 'CommandListDraw'),
            (2000, 'CustomShaderForward', 'CustomShaderTransparent'),
        ])

    def test_an_assignment_in_a_closed_arm_does_not_decide_the_guard(self):
        parsed = _parse(_CLOSED_ARM, _PICK_HELPER)
        # The run sits after the arm's ``endif``: on the ``$Socks != 0``
        # paths nothing assigned ``$draw_count``, so both arms survive with
        # the guard undecided.
        self.assertEqual(
            [(d.first, d.count, list(d.conditions)) for d in parsed.components[0].draws],
            [(0, 600, ['$draw_count == 816']), (600, 900, ['!($draw_count == 816)'])],
        )

    def test_the_same_assignment_on_the_path_decides_it(self):
        parsed = _parse(_CLOSED_ARM.replace('endif\nrun', 'run').replace(
            'Pick\n', 'Pick\nendif\n'), _PICK_HELPER)
        self.assertEqual(
            [(d.first, d.count, list(d.conditions)) for d in parsed.components[0].draws],
            [(0, 600, ['$Socks == 0'])],
        )

    def test_a_value_reassigned_inside_an_arm_is_unknown_after_it(self):
        parsed = _parse(_TOES_CALL, _TOES_HELPER)
        self.assertEqual(
            [list(d.conditions) for d in parsed.components[0].draws],
            [['$toe_outline == 0']],
        )


if __name__ == '__main__':
    unittest.main()
