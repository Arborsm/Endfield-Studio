"""Unit tests for the unified MainColorPass partial evaluator."""
import unittest

from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.pass_eval import (
    MAIN_COLOR_PASS,
    PassPartialEvaluator,
    is_non_main_pass_condition,
)


class PassEvalTests(unittest.TestCase):
    def test_single_source_of_truth_non_main_pass_conditions(self) -> None:
        # Shadow / depth / outline-only / non-LOD0 -> non-main (True)
        for cond in (
            'o0 === null',
            'rt_width == rt_height',
            'od->Format == DXGI_FORMAT_D16_UNORM',
            '$enabled == 1 && od->Format == DXGI_FORMAT_D16_UNORM',
            '$lod_detected == 1',
            '!($mesh_lod == 0)',
            '$slot_pass == 200 || $slot_pass == 201 || $slot_pass == 204 || $slot_pass == 205',
            '$efmi_guard_245997_pass == 203 && $cheongsam_mode == -1 && $swapvar_toggle_breast < 1',
            'vs == 200',
            'vs == 203',
        ):
            self.assertTrue(is_non_main_pass_condition(cond), msg=cond)

        # Main colour pass / symbolic user switches -> active (False)
        for cond in (
            'o0 !== null',
            'rt_width != rt_height',
            '!(od->Format == DXGI_FORMAT_D16_UNORM) && o0->Format == DXGI_FORMAT_R11G11B10_FLOAT',
            'o0->Format == DXGI_FORMAT_R11G11B10_FLOAT',
            '$lod_detected == 0',
            '$slot_pass == 202 || $slot_pass == 203',
            '$slot_pass == 201 || $slot_pass == 202',
            'vs == 202 || vs == 7182601',
            'vs == 12345678',  # custom VS hash, not a pass classifier code
            '$swapkey0 == 0',
            '$pass_idx == 1',  # small counter, not 200..205
        ):
            self.assertFalse(is_non_main_pass_condition(cond), msg=cond)

    def test_pure_resolve_pass_helper_propagates_202_through_copy_and_finite_set_join(
        self,
    ) -> None:
        resolve_pass = IniSection(
            name='CommandListResolvePass',
            lines=[
                '$slot_pass = 0',
                'if vs == 200',
                '    $slot_pass = 200',
                'elif vs == 201',
                '    $slot_pass = 201',
                'elif vs == 202 || vs == 7182601',
                '    $slot_pass = 202',
                'elif vs == 203',
                '    $slot_pass = 203',
                'endif',
            ],
        )
        resolve_guard = IniSection(
            name='CommandList_EFMIGuard_Resolve',
            lines=['$efmi_guard_245997_pass = $slot_pass'],
        )
        sec_map = {s.name: s for s in (resolve_pass, resolve_guard)}

        ev = PassPartialEvaluator(
            pass_ctx=MAIN_COLOR_PASS,
            defaults={'$slot_pass': 0, '$efmi_guard_245997_pass': 0, '$jet_mode_active': 0},
            symbolic_vars={'$cheongsam_mode', '$stockings_mode', '$swapvar_toggle_breast'},
            dynamic_vars={'$slot_pass', '$efmi_guard_245997_pass', '$jet_mode_active'},
        )
        self.assertTrue(ev.exec_pure_state_helper(resolve_pass, sec_map))
        self.assertTrue(ev.exec_pure_state_helper(resolve_guard, sec_map))
        self.assertEqual(ev.eval_value('$slot_pass'), frozenset({202}))
        self.assertEqual(ev.eval_value('$efmi_guard_245997_pass'), frozenset({202}))

        # Pass 202||203 simplifies to unconditionally True (empty residual).
        self.assertEqual(
            ev.simplify_condition('$efmi_guard_245997_pass == 202 || $efmi_guard_245997_pass == 203'),
            (True, ''),
        )
        # Outline-only 203 + user switch evaluates to False (dead branch).
        self.assertEqual(
            ev.simplify_condition(
                '$efmi_guard_245997_pass == 203 && $cheongsam_mode == -1 && $swapvar_toggle_breast < 1'
            ),
            (False, ''),
        )
        # Mixed user switch + (201||202) strips the pass term cleanly, including inside !( ... ).
        self.assertEqual(
            ev.simplify_condition(
                '$stockings_mode == 0 && $cheongsam_mode == -1 && ($slot_pass == 201 || $slot_pass == 202)'
            ),
            (None, '$stockings_mode == 0 && $cheongsam_mode == -1'),
        )
        self.assertEqual(
            ev.simplify_condition(
                '!($stockings_mode == 0 && $cheongsam_mode == -1 && ($slot_pass == 201 || $slot_pass == 202))'
            ),
            (None, '!($stockings_mode == 0 && $cheongsam_mode == -1)'),
        )
        # Transient dynamic flag folds to its declared default 0.
        self.assertEqual(ev.eval_condition('$jet_mode_active == 1'), False)

        # Finite-set abstract join on VELO native texture pass variable:
        # `$velo_pass = 0`; inside symbolic format probe arm `$velo_pass = 202`;
        # after endif `$velo_pass in {0, 202}` -> `== 201` and `== 203` are BOTH False!
        ev.assign_line('$velo_pass = 0')
        ev.push_if('$slot_pass == 201 && ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB')
        self.assertFalse(ev.is_active)
        ev.assign_line('$velo_pass = 201')
        ev.next_elif('$slot_pass == 202 && ps-t14->Format == DXGI_FORMAT_BC7_UNORM_SRGB')
        self.assertTrue(ev.is_active)
        ev.assign_line('$velo_pass = 202')
        ev.next_elif('$slot_pass == 203 && ps-t14->Format == DXGI_FORMAT_BC7_UNORM_SRGB')
        self.assertFalse(ev.is_active)
        ev.assign_line('$velo_pass = 203')
        ev.pop_endif()

        self.assertEqual(ev.eval_value('$velo_pass'), frozenset({0, 202}))
        self.assertEqual(ev.eval_condition('$velo_pass == 201'), False)
        self.assertEqual(ev.eval_condition('$velo_pass == 203'), False)
        self.assertIsNone(ev.eval_condition('$velo_pass == 202'))


if __name__ == '__main__':
    unittest.main()
