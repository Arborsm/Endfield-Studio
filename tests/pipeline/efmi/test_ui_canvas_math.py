"""Scalar math used to reconstruct EFMI panel draws."""
from __future__ import annotations

import math
import unittest

from studio.pipeline.efmi.ui_canvas_math import evaluate


class CanvasMathTests(unittest.TestCase):
    def test_arc_interpolation_uses_current_frame_values(self):
        env = {'$spArcAX': -1, '$sparcbx': -0.900969, '$spArcT': 0.5}
        expr = '$spArcAX + ($spArcBX - $spArcAX) * $spArcT'
        self.assertAlmostEqual(evaluate(expr, env), -0.9504845)
        env['$spArcT'] = 1
        self.assertAlmostEqual(evaluate(expr, env), -0.900969)
        self.assertEqual(evaluate('($sp_arc_scroll + .5) // 1', {'$sp_arc_scroll': 5.7}), 6)

    def test_grid_and_register_math(self):
        env = {'$button_number': 7, '$cols': 4, 'X87': .05, 'res_width': 1920, 'res_height': 1080}
        self.assertAlmostEqual(evaluate('(($Button_number - 1) % $cols) * x87', env), .1)
        self.assertAlmostEqual(evaluate(
            ' (($button_number - 1) // $cols) * x87 * RES_WIDTH / res_height ', env,
        ), .05 * 16 / 9)
        self.assertEqual(evaluate('2 + 6 / 3 * 4 - -1.5e+1', env), 25)
        self.assertEqual(evaluate('10 - 2 - 3', env), 5)

    def test_namespaces_do_not_alias_locals(self):
        env = {r'$\ChenMain\SwapKey9': 0, '$swapkey9': 1, r'$\Mods\Kay.ini\SwapKey9': 2}
        self.assertEqual(evaluate(r'$\chenmain\swapkey9 == 0 && $SwapKey9', env), 1)
        self.assertEqual(evaluate(r'$\MODS\kay.ini\swapkey9 - $swapkey9', env), 1)
        self.assertIsNone(evaluate(r'$\other\swapkey9', env))
        self.assertIsNone(evaluate('swapkey9', env))

    def test_boolean_precedence_and_lazy_operands(self):
        self.assertEqual(evaluate('!FaLsE || $missing && 1 / 0', {}), 1)
        self.assertEqual(evaluate('0 && sqrt(-1) || false', {}), 0)
        self.assertEqual(evaluate('!2 + +1 == 1 && 2 >= 1 && 2 != 3', {}), 1)
        self.assertEqual(evaluate('(3 > 1 || FALSE) && 2 < 1', {}), 0)
        self.assertEqual(evaluate('1 <= 2 && -8', {}), 1)
        self.assertIsNone(evaluate('true && $missing', {}))
        self.assertIsNone(evaluate('$missing || true', {}))

    def test_scalar_functions(self):
        self.assertEqual(evaluate('clamp(Abs(-3.1), floor(2.9), ceil(.1) + 2)', {}), 3)
        self.assertEqual(evaluate('min(9, max(2, 4), round(2.8))', {}), 3)
        self.assertAlmostEqual(evaluate('sqrt(4) * sin($a) + cos(0)', {'$a': math.pi / 2}), 3)

    def test_invalid_math_and_unsupported_syntax_are_unresolved(self):
        for expr in (
            '', ' ', '1 +', '1 @ 2', '2 3', '1)', '((2)', '1; ignored',
            '1=2', '2**3', '2 & 1', '$v[0]', 'x87.__class__', '__import__("os")',
            'mystery(0)', 'abs(1,2)', 'min()', 'clamp(1, 2)', 'cos(1,)',
            '1 / 0', '2 // 0', '3 % 0', 'sqrt(-1)', '1e999', '1e308 * 1e308 < 0',
            'max(0, $nan)', '!$inf', '$v + 2',
        ):
            with self.subTest(expr=expr):
                self.assertIsNone(evaluate(expr, {'$nan': math.nan, '$inf': math.inf, 'x87': 1}))

    def test_limits_reject_excessive_input_without_recursion_errors(self):
        for expr in ('(' * 90 + '1' + ')' * 90, '!' * 80 + '0', '1+' * 400 + '1', ' ' * 10000 + '1'):
            with self.subTest(length=len(expr)):
                self.assertIsNone(evaluate(expr, {}))
