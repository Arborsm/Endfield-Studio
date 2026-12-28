"""The source invariants of ``studio/cli/analyze.py`` on small synthetic mods.

Each mod fixture is a real ``mod.ini`` plus small ``.buf`` files, parsed by the
real parser and decoded by the real decoder, so a check runs the code path a
sample mod runs.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path

import numpy as np

from studio.cli import analyze
from studio.pipeline.blender.export.naming import colour_cell_name
from studio.pipeline.blender.export import naming
from studio.pipeline.blender.export.naming import cutout_variant_name
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import DrawRange
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.parser import parse_mod


def _plane(count: int, z: float, dx: float = 0.0) -> np.ndarray:
    """``count`` distinct non-collinear vertex positions on the plane ``z``."""
    xs = np.arange(count, dtype='<f4')
    # A linear x/y relation would make every consecutive triangle degenerate;
    # the quadratic term gives the fixture real surface area.
    return np.stack([xs + dx, xs * 0.5 + xs * xs * 0.01, np.full(count, z, '<f4')], axis=1)


def _triangle_strip(ids: list[int], second: bool = False) -> list[int]:
    """One triangle per vertex id, with a connectivity pattern no other strip shares."""
    step_a, step_b = (2, 4) if second else (1, 2)
    count = len(ids)
    return [
        vertex
        for index in range(count)
        for vertex in (ids[index], ids[(index + step_a) % count], ids[(index + step_b) % count])
    ]


def _write_mod(root: Path, positions: np.ndarray, index: list[int],
               draws: list[tuple[int, int, str]]) -> Path:
    """Write a mod whose command list issues ``draws`` as ``(count, first, condition)``.

    An empty condition leaves the draw unconditional.
    """
    meshes = root / 'Meshes'
    meshes.mkdir(parents=True)
    rows = np.zeros((len(positions), 10), dtype='<f4')
    rows[:, :3] = positions
    (meshes / 'vb0.buf').write_bytes(rows.tobytes())
    (meshes / 'vb1.buf').write_bytes(np.zeros((len(positions), 2), dtype='<f4').tobytes())
    (meshes / 'ib.buf').write_bytes(np.array(index, dtype='<u2').tobytes())
    body = ''
    for count, first, condition in draws:
        command = f'    drawindexed = {count}, {first}, 0\n'
        body += command if not condition else f'if {condition}\n{command}endif\n'
    (root / 'mod.ini').write_text(
        '[Constants]\n'
        'global $object_guid = 1\n'
        'global persist $coat = 1\n'
        '\n'
        '[TextureOverride_EntryPoint_Component0]\n'
        'hash = 00000001\n'
        'match_index_count = 12\n'
        'handling = skip\n'
        'run = CommandList_Draw_Component0\n'
        '\n'
        '[CommandList_Draw_Component0]\n'
        'ib = ref Resource_IB\n'
        'vb0 = ref Resource_VB0\n'
        'vb2 = ref Resource_VB0\n'
        'vb1 = ref Resource_VB1\n'
        + body +
        '\n'
        '[Resource_IB]\n'
        'format = DXGI_FORMAT_R16_UINT\n'
        'stride = 6\n'
        'filename = Meshes/ib.buf\n'
        '\n'
        '[Resource_VB0]\n'
        'stride = 40\n'
        'filename = Meshes/vb0.buf\n'
        '\n'
        '[Resource_VB1]\n'
        'stride = 8\n'
        'filename = Meshes/vb1.buf\n',
        encoding='utf-8', newline='\n',
    )
    return root


def _write_index_buffer(root: Path, index: list[int]) -> None:
    """Replace the mod's index buffer, leaving its vertex buffers as they are."""
    (root / 'Meshes' / 'ib.buf').write_bytes(np.array(index, dtype='<u2').tobytes())


def _parse(root: Path):
    with contextlib.redirect_stdout(io.StringIO()):
        return parse_mod(root)


class _ModDir(unittest.TestCase):
    """One temporary directory per test, with helpers that write a mod into it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def two_draws(self, first: np.ndarray, second: np.ndarray,
                  conditions: tuple[str, str] = ('', '')) -> object:
        """Write a mod with two draws and return its parse.

        Draw 1 covers the vertices of ``first``, draw 2 those of ``second``.
        Both are stored in the vertex buffer, one after the other.
        """
        positions = np.concatenate([first, second])
        split = len(first)
        index = list(range(split)) + [split + i for i in range(len(second))]
        _write_mod(self.root, positions, index, [
            (split, 0, conditions[0]), (len(second), split, conditions[1]),
        ])
        return _parse(self.root)

    def copied_surface(self, conditions: tuple[str, str] = ('', '')) -> object:
        """Write a mod whose two draws index the same 20 vertices: one surface, drawn twice."""
        surface = _plane(20, 1.0)
        _write_mod(self.root, surface, list(range(20)) * 2, [
            (20, 0, conditions[0]), (20, 20, conditions[1]),
        ])
        return _parse(self.root)


class MissingBufferReasonTests(_ModDir):
    def test_mod_without_a_draw_has_nothing_to_read(self):
        _write_mod(self.root, _plane(4, 1.0), [0, 1, 2, 0, 2, 3], [])
        self.assertEqual(
            analyze.missing_buffer_reason(_parse(self.root), self.root),
            'the mod has no component with a draw',
        )

    def test_buffers_are_found_by_binding_not_by_resource_name(self):
        # The resource names carry no "Component" marker; only the binding does.
        parsed = self.two_draws(_plane(4, 1.0), _plane(4, 2.0))
        self.assertIsNone(analyze.missing_buffer_reason(parsed, self.root))
        self.assertEqual(analyze.draw_z_summary(parsed, self.root)['status'], 'ok')

    def test_absent_file_is_reported_by_name(self):
        parsed = self.two_draws(_plane(4, 1.0), _plane(4, 2.0))
        (self.root / 'Meshes' / 'ib.buf').unlink()
        self.assertEqual(
            analyze.missing_buffer_reason(parsed, self.root),
            '1 declared mesh buffer file(s) are absent, e.g. Meshes/ib.buf',
        )

    def test_unavailable_summary_carries_no_ranges(self):
        parsed = self.two_draws(_plane(4, 1.0), _plane(4, 2.0))
        (self.root / 'Meshes' / 'vb0.buf').unlink()
        summary = analyze.draw_z_summary(parsed, self.root)
        self.assertEqual(summary['status'], 'unavailable')
        self.assertNotIn('ranges', summary)
        self.assertEqual(summary['draw_count'], 2)


class OverlapTests(_ModDir):
    """Invariant 1: no two draws visible together draw the same surface."""

    def test_copied_surface_fails(self):
        result = analyze.check_overlap(self.copied_surface(), self.root)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlapping_pairs'], 1)
        overlap = result['overlaps'][0]
        self.assertEqual(overlap['draws'], ['C0:0:20', 'C0:20:20'])
        self.assertEqual((overlap['shared_vertices'], overlap['fraction_of_smaller']), (20, 1.0))
        self.assertEqual(overlap['z_overlap'], [1.0, 1.0])
        self.assertEqual(overlap['overlapping_states'], 1)
        self.assertEqual((result['state_count'], result['total_state_count']), (1, 1))

    def test_surfaces_at_different_heights_do_not_overlap(self):
        parsed = self.two_draws(_plane(20, 1.0), _plane(20, 1.5))
        result = analyze.check_overlap(parsed, self.root)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['coincident_pairs'], 0)

    def test_fifteen_shared_vertices_without_shared_triangles_stay_below_the_vertex_floor(self):
        surface = _plane(15, 1.0)
        ids = list(range(15))
        first = _triangle_strip(ids)
        second = _triangle_strip(ids, second=True)
        _write_mod(self.root, surface, first + second, [
            (len(first), 0, ''), (len(second), len(first), ''),
        ])
        result = analyze.check_overlap(_parse(self.root), self.root)
        self.assertEqual((result['status'], result['coincident_pairs']), ('ok', 0))

    def test_sixteen_shared_vertices_without_shared_triangles_clear_the_vertex_floor(self):
        surface = _plane(16, 1.0)
        ids = list(range(16))
        first = _triangle_strip(ids)
        second = _triangle_strip(ids, second=True)
        _write_mod(self.root, surface, first + second, [
            (len(first), 0, ''), (len(second), len(first), ''),
        ])
        result = analyze.check_overlap(_parse(self.root), self.root)
        self.assertEqual((result['status'], result['coincident_pairs']), ('ok', 1))
        self.assertEqual(result['shared_vertex_layers'][0]['shared_triangles'], 0)

    def test_one_shared_triangle_is_copy_evidence_below_the_vertex_floor(self):
        # Even a small surface fragment is a copy when both draws reuse the
        # same three corners in connectivity; the vertex floor only limits
        # shared-vertex layering evidence.
        positions = _plane(8, 1.0)
        first = [0, 1, 2, 3, 4, 5]
        second = [0, 2, 1, 4, 6, 7]  # first triangle is the same surface, reversed
        _write_mod(self.root, positions, first + second, [
            (len(first), 0, ''), (len(second), len(first), ''),
        ])
        result = analyze.check_overlap(_parse(self.root), self.root)
        self.assertEqual((result['status'], result['overlapping_pairs']), ('fail', 1))
        self.assertEqual(result['overlaps'][0]['shared_triangles'], 1)

    def _shared_pairs(self, directory: Path, shared: int) -> int:
        """Coincident pairs of two draws on one plane sharing ``shared`` vertices and no more.

        Each draw keeps most of its vertices to itself, so the shared count
        is measured against the whole of the smaller draw.
        """
        small_own = _plane(200 - shared, 1.0, dx=500.0)
        big_own = _plane(400 - shared, 1.0, dx=1000.0)
        positions = np.concatenate([_plane(shared, 1.0), small_own, big_own])
        small_ids = list(range(200))
        big_ids = list(range(shared)) + list(range(200, 400))
        first = _triangle_strip(small_ids)
        second = _triangle_strip(big_ids, second=True)
        index = first + second
        _write_mod(directory, positions, index, [(len(first), 0, ''), (len(second), len(first), '')])
        return analyze.check_overlap(_parse(directory), directory)['coincident_pairs']

    def _fresh(self, name: str) -> Path:
        directory = self.root / name
        directory.mkdir()
        return directory

    def test_shared_vertices_below_a_tenth_of_the_smaller_draw_are_not_a_copy(self):
        # 19 of the 200-vertex draw is 9.5%: above the vertex floor, below the fraction.
        self.assertEqual(self._shared_pairs(self._fresh('below'), 19), 0)

    def test_shared_vertices_reaching_a_tenth_of_the_smaller_draw_are_a_copy(self):
        # 20 of 200 is exactly 10%.
        self.assertEqual(self._shared_pairs(self._fresh('at'), 20), 1)

    def test_overlapping_surfaces_never_shown_together_pass(self):
        parsed = self.copied_surface(('$coat == 0', '$coat == 1'))
        result = analyze.check_overlap(parsed, self.root)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual((result['coincident_pairs'], result['overlapping_pairs']), (1, 0))
        # A copied surface the states keep apart is not a shared-vertex
        # layer either: it does share triangles, just never visibly together.
        self.assertEqual(result['shared_vertex_layers'], [])
        self.assertEqual((result['state_count'], result['total_state_count']), (2, 2))

    def test_overlap_in_one_state_of_two_still_fails(self):
        parsed = self.copied_surface(('$coat == 0', ''))
        result = analyze.check_overlap(parsed, self.root)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlaps'][0]['overlapping_states'], 1)
        self.assertEqual(result['overlaps'][0]['example_states'], ['$coat=0'])

    def _same_range_guard_pair(self) -> object:
        """A copied surface whose two draws share their range and differ only by a guard.

        ``copied_surface`` draws ``0:20`` and ``20:20`` of one index buffer
        whose second half repeats the first, so moving the second draw onto
        ``0:20`` leaves it the same surface.  The guard is the one the
        Sugar Rush source uses: instance ownership and depth-buffer identity.
        """
        parsed = self.copied_surface()
        guard = '$instance_owner == $\\EFMIv1\\merged_skeleton_instance_id && od === ResourceOpaqueDepth'
        lit, fallback = parsed.components[0].draws
        fallback.first = lit.first
        lit.conditions = ['$coat == 1', guard]
        fallback.conditions = ['$coat == 1', '!(' + guard + ')']
        return parsed

    def test_a_same_range_guard_variant_overlap_is_labelled_as_such(self):
        parsed = self._same_range_guard_pair()
        result = analyze.check_overlap(parsed, self.root)
        # The label explains the overlap; it does not turn the failure into a pass.
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlapping_pairs'], 1)
        self.assertEqual(result['overlaps'][0]['cause'], 'same_range_guard_variant')
        self.assertEqual(result['overlaps'][0]['draws'], ['C0:0:20#0', 'C0:0:20#1'])
        self.assertEqual(
            result['overlapping_by_cause'],
            {'same_range_guard_variant': 1, 'shared_index_range': 0, 'disjoint_range_exclusive_branch': 0},
        )

    def test_an_overlap_of_different_ranges_is_an_exclusive_branch_overlap(self):
        # Same surface, different index ranges: two branches that each draw
        # their own geometry over it (the champagne source's shape).
        result = analyze.check_overlap(self.copied_surface(), self.root)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlaps'][0]['cause'], 'disjoint_range_exclusive_branch')
        self.assertEqual(
            result['overlapping_by_cause'],
            {'same_range_guard_variant': 0, 'shared_index_range': 0, 'disjoint_range_exclusive_branch': 1},
        )

    def test_an_overlap_inside_one_index_range_is_a_shared_range_overlap(self):
        # Zhuang Fangyi Shu: the `$cloth` draw's range contains the `$choker`
        # and `$earrings` ranges, each drawn by its own `if`, so the source
        # draws those triangles twice too.
        _write_mod(self.root, _plane(20, 1.0), list(range(20)) * 2, [(40, 0, ''), (20, 20, '')])
        result = analyze.check_overlap(_parse(self.root), self.root)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlaps'][0]['cause'], 'shared_index_range')
        self.assertEqual(
            result['overlapping_by_cause'],
            {'same_range_guard_variant': 0, 'shared_index_range': 1, 'disjoint_range_exclusive_branch': 0},
        )

    def test_cause_counts_cover_every_overlapping_pair(self):
        parsed = self._same_range_guard_pair()
        draws = parsed.components[0].draws
        extra = copy.replace(draws[1], conditions=['$coat == 1'], first=40)
        parsed.components[0].draws = draws + [extra]
        _write_index_buffer(self.root, list(range(20)) * 3)
        result = analyze.check_overlap(parsed, self.root)
        self.assertEqual(result['overlapping_pairs'], 3)
        self.assertEqual(
            result['overlapping_by_cause'],
            {'same_range_guard_variant': 1, 'shared_index_range': 0, 'disjoint_range_exclusive_branch': 2},
        )
        self.assertEqual(sum(result['overlapping_by_cause'].values()), result['overlapping_pairs'])
        self.assertEqual(
            sorted(overlap['cause'] for overlap in result['overlaps']),
            ['disjoint_range_exclusive_branch', 'disjoint_range_exclusive_branch',
             'same_range_guard_variant'],
        )

    def test_an_overlap_the_switches_keep_apart_has_no_cause_count(self):
        # A pair shown in no common state is not an overlap, so it is not
        # counted under any cause either.
        parsed = self.copied_surface(('$coat == 0', '$coat == 1'))
        result = analyze.check_overlap(parsed, self.root)
        self.assertEqual(
            result['overlapping_by_cause'],
            {'same_range_guard_variant': 0, 'shared_index_range': 0, 'disjoint_range_exclusive_branch': 0},
        )

    def test_unreadable_buffers_skip_with_the_reason(self):
        parsed = self.copied_surface()
        (self.root / 'Meshes' / 'ib.buf').unlink()
        self.assertEqual(
            analyze.check_overlap(parsed, self.root),
            {'status': 'skip',
             'reason': 'vertex buffers unavailable: 1 declared mesh buffer file(s) are absent, e.g. Meshes/ib.buf'},
        )

    def test_no_source_skips(self):
        self.assertEqual(analyze.check_overlap(None, self.root), {'status': 'skip', 'reason': 'no efmi source'})


class OverlapGroupingTests(_ModDir):
    """Step 1 of invariant 1: only draws replacing the same official mesh compete."""

    def _two_components(self) -> object:
        """A copied surface, split so that each draw belongs to its own component."""
        parsed = self.copied_surface()
        body = parsed.components[0]
        hair = copy.replace(body)
        hair.component_id = 1
        hair.draws = [body.draws[1]]
        body.draws = body.draws[:1]
        parsed.components[1] = hair
        return parsed

    def test_without_targets_every_pair_is_compared(self):
        result = analyze.check_overlap(self.copied_surface(), self.root)
        self.assertFalse(result['same_replace_grouping'])
        self.assertEqual((result['targets_known'], result['components_with_draws']), (0, 1))
        self.assertEqual(result['status'], 'fail')

    def test_targets_for_every_component_apply_the_grouping(self):
        parsed = self._two_components()
        result = analyze.check_overlap(parsed, self.root, targets={0: 'body', 1: 'hair'})
        self.assertTrue(result['same_replace_grouping'])
        self.assertEqual((result['targets_known'], result['components_with_draws']), (2, 2))
        self.assertEqual((result['coincident_pairs'], result['status']), (0, 'ok'))

    def test_draws_of_the_same_target_still_compete(self):
        parsed = self._two_components()
        result = analyze.check_overlap(parsed, self.root, targets={0: 'body', 1: 'body'})
        self.assertTrue(result['same_replace_grouping'])
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['overlaps'][0]['draws'], ['C0:0:20', 'C1:20:20'])

    def test_a_component_without_a_target_is_compared_with_every_other(self):
        parsed = self._two_components()
        result = analyze.check_overlap(parsed, self.root, targets={1: 'hair'})
        self.assertFalse(result['same_replace_grouping'])
        self.assertEqual(result['targets_known'], 1)
        self.assertEqual(result['status'], 'fail')


class SwitchAlignmentTests(_ModDir):
    """Invariant 2: each switch state shows the same draws in the export as in the plan."""

    def _switched(self) -> object:
        """One component with one draw per value of ``$coat``."""
        surface = _plane(8, 1.0)
        return self.two_draws(surface, surface + [5, 0, 0], ('$coat == 0', '$coat == 1'))

    def _part_ids(self, parsed) -> list[str]:
        """The Part ids the exporter gives the component's draws, in draw order."""
        return [
            'Part' + analyze.draw_object_name(0, draw.mesh_name, draw.conditions)
            for draw in parsed.components[0].draws
        ]

    def _align(self, parsed, expressions: list[str], part_names: list[str] | None = None,
               **options) -> dict:
        """Write an export whose Nth Part has ``expressions[N]`` and compare it."""
        (self.root / 'mod.ini').unlink(missing_ok=True)
        package = self.root / 'package'
        package.mkdir(exist_ok=True)
        part_names = part_names or self._part_ids(parsed)
        text = '[KeySwitch1]\nkey=1\ntype=cycle\n$switch_1=0,1\nlabel=s\n\n'
        for index, (part, expression) in enumerate(zip(part_names, expressions), 1):
            text += f'[{part}]\nmesh=Mesh{index}\nvisible={expression}\nmaterial=Material{index}\n\n'
        (package / 'mod.ini').write_text(text, encoding='utf-8', newline='\n')
        return analyze.check_switch_alignment(parsed, package, **options)

    def _identity_part_ids(self, parsed) -> list[str]:
        """The continuous exporter's canonical Part ids of the fixture draws."""
        identities = analyze.source_draw_identities(parsed)
        return [
            'Part' + identities[(0, draw.first, draw.count)]
            for draw in parsed.components[0].draws
        ]

    def test_aligned_export_passes(self):
        result = self._align(self._switched(), ['($switch_1 == 0)', '($switch_1 == 1)'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual((result['export_state_count'], result['plan_state_count']), (2, 2))
        self.assertEqual((result['compared_draws'], result['mismatches']), (2, []))
        self.assertFalse(result['sampled'])

    def test_draw_shown_in_a_state_where_the_plan_hides_it_fails(self):
        # Both Parts are on in both exported states; the plan shows one each.
        result = self._align(self._switched(), ['1', '1'])
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(sorted(m['side'] for m in result['mismatches']), ['export', 'plan', 'plan'])

    def test_draw_missing_from_the_export_fails(self):
        parsed = self._switched()
        result = self._align(parsed, ['($switch_1 == 0)', '0'])
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(sorted(m['side'] for m in result['mismatches']), ['export', 'plan'])
        missing = analyze.source_draw_identities(parsed)[(0, 8, 8)]
        plan_side = [m for m in result['mismatches'] if m['side'] == 'plan']
        self.assertEqual([m['shown_here_not_there'] for m in plan_side], [[missing]])

    def _stale_reasons(self, parsed, part_names: list[str]) -> list[str]:
        (self.root / 'mod.ini').unlink(missing_ok=True)
        package = self.root / 'package'
        package.mkdir(exist_ok=True)
        text = '[KeySwitch1]\nkey=1\ntype=cycle\n$switch_1=0,1\nlabel=s\n\n'
        for index, part in enumerate(part_names, 1):
            text += f'[{part}]\nmesh=Mesh{index}\nvisible=1\nmaterial=Material{index}\n\n'
        (package / 'mod.ini').write_text(text, encoding='utf-8', newline='\n')
        result = analyze.check_switch_alignment(parsed, package)
        return [item['reason'] for item in result['known_limitations']]

    def test_an_export_whose_no_part_answers_to_a_draw_is_reported_as_stale(self):
        # The old naming rule (``C<cid>_<mesh>``) gives ids the current
        # exporter never would: the export is from an older version, and the
        # warning says the package must be exported again.
        reasons = self._stale_reasons(self._switched(), ['PartC0_Surface', 'PartC0_Surface.001'])
        self.assertEqual(reasons, [analyze.STALE_EXPORT_REASON])
        self.assertIn('older version', reasons[0])

    def test_one_part_answering_to_a_draw_keeps_the_comparison_without_the_stale_note(self):
        # The current id of one draw and an old-style id for the other: the
        # export still speaks the current naming, so only the unknown Part is
        # reported, as a mismatch.
        parsed = self._switched()
        current, stale = self._part_ids(parsed)[0], 'PartC0_Surface'
        self.assertEqual(self._stale_reasons(parsed, [current, stale]), [])
        result = self._align(parsed, ['1', '1'], part_names=[current, stale])
        self.assertEqual(result['unknown_parts'], [stale])
        self.assertEqual(result['status'], 'fail')

    def test_sampled_comparison_says_so(self):
        # The export is held to one state while the plan enumerates two.
        result = self._align(self._switched(), ['($switch_1 == 0)', '($switch_1 == 1)'], max_states=1)
        self.assertTrue(result['sampled'])
        self.assertEqual((result['export_state_count'], result['export_total_state_count']), (1, 2))

    def test_a_mismatch_in_a_sample_is_a_warning_and_in_a_whole_product_a_failure(self):
        # Both Parts are on in both exported states; the plan shows one each.
        # Compared whole that is a defect; compared against a sampled export
        # it is only reported, since the two families are not both whole.
        parsed = self._switched()
        expressions = ['($switch_1 == 0)', '($switch_1 == 1)']
        whole = self._align(parsed, ['1', '1'])
        self.assertEqual((whole['status'], whole['sampled']), ('fail', False))
        self.assertTrue(whole['mismatches'])
        # No switch is mentioned here, so a smaller cap samples nothing and
        # the mismatch stays a failure.
        uncapped = self._align(parsed, ['1', '1'], max_states=1)
        self.assertEqual((uncapped['status'], uncapped['sampled']), ('fail', False))
        self.assertEqual(self._align(parsed, expressions)['status'], 'ok')
        cut = self._align(parsed, expressions, max_states=1)
        self.assertEqual((cut['status'], cut['sampled']), ('warn', True))
        self.assertEqual([m['side'] for m in cut['mismatches']], ['plan'])

    def test_steady_runtime_fold_is_compared_instead_of_excluded(self):
        # ``$jet_mode_active == 0`` is constant in the exporter's steady-state
        # fold, so the draw is not an undecidable runtime gate: it is always on.
        parsed = self.two_draws(
            _plane(8, 1.0), _plane(8, 2.0),
            ('$jet_mode_active == 0', '$coat == 1'),
        )
        parsed.dynamic_variables.add('$jet_mode_active')
        parsed.defaults['$jet_mode_active'] = 0
        result = self._align(parsed, ['1', '($switch_1 == 1)'])
        self.assertEqual((result['status'], result['mismatches']), ('ok', []))
        self.assertEqual(result['excluded_undecided_draws'], [])

    def test_sampled_export_product_keeps_the_default_state(self):
        states, total, truncated = analyze._export_state_product(
            {'$a': [0, 1], '$b': [0, 1], '$c': [0, 1]},
            3,
            {'$a': 1, '$b': 1, '$c': 1},
        )
        self.assertEqual((total, truncated), (8, True))
        self.assertIn({'$a': 1, '$b': 1, '$c': 1}, states)

    def test_sampled_export_product_covers_every_switch_value(self):
        switches = {f'$s{i}': [0, 1] for i in range(20)}
        states, total, truncated = analyze._export_state_product(switches, 4096)
        self.assertEqual((total, truncated, len(states)), (2 ** 20, True, 4096))
        for variable in switches:
            self.assertEqual({state[variable] for state in states}, {0, 1}, variable)
        self.assertEqual(states[0], dict.fromkeys(switches, 0))
        self.assertIn(dict.fromkeys(switches, 1), states)
        self.assertEqual(len({tuple(s.items()) for s in states}), 4096)
        self.assertEqual(states, analyze._export_state_product(switches, 4096)[0])

    def test_sampled_export_product_with_mixed_domains_and_a_tiny_cap(self):
        states, total, truncated = analyze._export_state_product(
            {'$a': [0, 1], '$b': [0, 1, 2], '$c': [0, 1, 2, 3, 4], '$d': [0, 1, 2, 3]},
            5, {'$a': 1, '$b': 2, '$c': 4, '$d': 3},
        )
        self.assertEqual((total, truncated), (120, True))
        self.assertEqual(states[0], {'$a': 1, '$b': 2, '$c': 4, '$d': 3})
        self.assertEqual(states[1], {'$a': 0, '$b': 0, '$c': 0, '$d': 0})
        self.assertEqual({s['$a'] for s in states}, {0, 1})
        self.assertEqual(len({tuple(s.items()) for s in states}), 5)

    def test_continuous_compact_part_ids_pass(self):
        parsed = self._switched()
        result = self._align(
            parsed,
            ['($switch_1 == 0)', '($switch_1 == 1)'],
            part_names=self._identity_part_ids(parsed),
        )
        self.assertEqual((result['status'], result['unknown_parts'], result['mismatches']), ('ok', [], []))

    def test_legacy_sanitized_part_ids_pass(self):
        parsed = self._switched()
        legacy_parts = []
        for draw in parsed.components[0].draws:
            object_name = analyze.draw_object_name(0, draw.mesh_name, draw.conditions)
            canonical, accepted = analyze.part_identity_pair(object_name)
            raw = object_name.removeprefix('Mesh')
            legacy = next(iter(accepted - {canonical, raw}))
            legacy_parts.append('Part' + legacy)
        result = self._align(
            parsed,
            ['($switch_1 == 0)', '($switch_1 == 1)'],
            part_names=legacy_parts,
        )
        self.assertEqual((result['status'], result['unknown_parts'], result['mismatches']), ('ok', [], []))

    def test_unmodified_draw_is_excluded_only_when_export_omits_it(self):
        parsed = self._switched()
        passthrough = {'passthrough_draws': {(0, 0, 8)}, 'official': []}
        omitted = self._align(
            parsed,
            ['($switch_1 == 1)'],
            part_names=[self._identity_part_ids(parsed)[1]],
            efmi=passthrough,
        )
        self.assertEqual(omitted['status'], 'ok')
        self.assertEqual(omitted['omitted_unmodified_draws'], ['C0:0:8'])

        carried = self._align(
            parsed,
            ['($switch_1 == 0)', '($switch_1 == 1)'],
            part_names=self._identity_part_ids(parsed),
            efmi=passthrough,
        )
        self.assertEqual(carried['status'], 'ok')
        self.assertEqual(carried['omitted_unmodified_draws'], [])
        self.assertEqual(carried['compared_draws'], 2)

    def test_no_source_skips(self):
        self.assertEqual(
            analyze.check_switch_alignment(None, self.root),
            {'status': 'skip', 'reason': 'no efmi source'},
        )

    def test_package_without_parts_skips(self):
        package = self.root / 'package'
        package.mkdir()
        (package / 'mod.ini').write_text('[Mod]\nformat=3\n', encoding='utf-8')
        self.assertEqual(
            analyze.check_switch_alignment(self._switched(), package),
            {'status': 'skip', 'reason': 'no Part sections'},
        )


class SurfaceDigestTests(unittest.TestCase):
    """The geometric triangle identity used by passthrough and overlap."""

    def _surface(self) -> np.ndarray:
        return np.array([
            [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0], [1.0, 1.4, 1.0],
        ])

    def test_winding_rotation_and_index_order_do_not_change_the_surface(self):
        pos = self._surface()
        first = analyze.surface_digest(pos, [0, 1, 2, 1, 3, 2])
        second = analyze.surface_digest(pos, [2, 1, 0, 2, 3, 1])
        self.assertTrue(analyze.same_surface(first, second))

    def test_same_coplanar_vertices_with_different_connectivity_are_not_the_surface(self):
        pos = self._surface()
        first = analyze.surface_digest(pos, [0, 1, 2, 1, 3, 2])
        second = analyze.surface_digest(pos, [0, 1, 3, 0, 3, 2])
        self.assertFalse(analyze.same_surface(first, second))

    def test_zero_area_triangles_carry_no_surface(self):
        pos = self._surface()
        degenerate = analyze.surface_digest(pos, [0, 1, 1, 2, 2, 0])
        self.assertEqual(degenerate, frozenset())


class PartIdentityTests(unittest.TestCase):
    """The continuous exporter's compact ids and the legacy forms accepted for old packages."""

    def test_verified_continuous_compact_examples(self):
        self.assertEqual(
            analyze.part_identity_pair('C7_CommandList_Draw_Waist_Skin')[0],
            'C7_CommandList_310df97450',
        )
        self.assertEqual(
            analyze.part_identity_pair('C15_Component15__draw_c15_tou_001')[0],
            'C15_Component1_5808612c89',
        )
        self.assertEqual(
            analyze.part_identity_pair('C0_Component0__coat=0')[0],
            'C0_Component0_2c2c592202',
        )

    def test_legacy_sanitized_and_raw_forms_are_accepted_aliases(self):
        canonical, accepted = analyze.part_identity_pair('C0_Component0__coat=0')
        self.assertEqual(canonical, 'C0_Component0_2c2c592202')
        self.assertIn('C0_Component0__coat_0_2c2c592202af549e', accepted)
        self.assertIn('C0_Component0__coat=0', accepted)

    def test_blender_duplicate_names_are_numbered_before_hashing(self):
        repeated = 'C15_Component15__draw_c15_tou'
        first, second = analyze.blender_unique_names([repeated, repeated])
        self.assertEqual((first, second), (repeated, repeated + '.001'))
        self.assertNotEqual(
            analyze.part_identity_pair(first)[0],
            analyze.part_identity_pair(second)[0],
        )

    def test_material_and_multipass_suffixes_do_not_change_identity(self):
        self.assertEqual(analyze.part_identity_key('PartCloth_mat2'), 'Cloth')
        self.assertEqual(analyze.part_identity_key('PartCloth__mpass2'), 'Cloth')
        self.assertEqual(analyze.part_identity_key('PartCloth__alt3'), 'Cloth')


class ReplaceTargetTests(unittest.TestCase):
    """Replace-section parsing used by overlap grouping and passthrough detection."""

    def test_compact_partc_names_are_decoded(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'mod.ini').write_text(
                '[ReplaceBody]\n'
                'target.asset=S_actor_liino_body_01_lod0\n'
                'parts=PartC12_Component1_b266385b65,PartC7_Component7_3d4c05da4b\n',
                encoding='utf-8',
            )
            targets, part_targets = analyze.replace_targets(package)
        self.assertEqual(targets[12], 'S_actor_liino_body_01_lod0')
        self.assertEqual(targets[7], 'S_actor_liino_body_01_lod0')
        self.assertEqual(
            part_targets['PartC12_Component1_b266385b65'],
            'S_actor_liino_body_01_lod0',
        )


class CrossIBGeometryTests(_ModDir):
    """A draw's own ib/vb0 binding, not its component default, selects its buffers."""

    def test_draw_level_cross_buffer_rebinding_is_decoded(self):
        meshes = self.root / 'Meshes'
        meshes.mkdir()
        positions = np.concatenate([_plane(4, 1.0), _plane(4, 2.0)])
        for name, rows in (('vb0a.buf', positions[:4]), ('vb0b.buf', positions[4:])):
            data = np.zeros((4, 10), dtype='<f4')
            data[:, :3] = rows
            (meshes / name).write_bytes(data.tobytes())
        index = [0, 1, 2, 0, 2, 3]
        (meshes / 'iba.buf').write_bytes(np.array(index, dtype='<u2').tobytes())
        (meshes / 'ibb.buf').write_bytes(np.array(index, dtype='<u2').tobytes())
        (meshes / 'vb1.buf').write_bytes(np.zeros((4, 2), dtype='<f4').tobytes())
        (self.root / 'mod.ini').write_text(
            '[Constants]\nglobal $object_guid = 1\n\n'
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = 00000001\nmatch_index_count = 6\nhandling = skip\n'
            'run = CommandList_Draw_Component0\n\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB_A\nvb0 = ref Resource_VB0_A\nvb1 = ref Resource_VB1\n'
            'drawindexed = 6, 0, 0\n'
            'ib = ref Resource_IB_B\nvb0 = ref Resource_VB0_B\n'
            'drawindexed = 6, 0, 0\n\n'
            '[Resource_IB_A]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/iba.buf\n\n'
            '[Resource_IB_B]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ibb.buf\n\n'
            '[Resource_VB0_A]\nstride = 40\nfilename = Meshes/vb0a.buf\n\n'
            '[Resource_VB0_B]\nstride = 40\nfilename = Meshes/vb0b.buf\n\n'
            '[Resource_VB1]\nstride = 8\nfilename = Meshes/vb1.buf\n',
            encoding='utf-8', newline='\n',
        )
        parsed = _parse(self.root)
        self.assertEqual(len(parsed.components[0].draws), 2)
        geometry, reason = analyze.load_draw_geometry(parsed, self.root)
        self.assertIsNone(reason)
        self.assertEqual(geometry[(0, 0, 6, 0)]['z'], (1.0, 1.0))
        self.assertEqual(geometry[(0, 0, 6, 1)]['z'], (2.0, 2.0))
        first = analyze.decode_draw_buffers(
            self.root, parsed, parsed.components[0], parsed.components[0].draws[0], {}
        )
        second = analyze.decode_draw_buffers(
            self.root, parsed, parsed.components[0], parsed.components[0].draws[1], {}
        )
        self.assertAlmostEqual(float(first['positions'][0][2]), 1.0)
        self.assertAlmostEqual(float(second['positions'][0][2]), 2.0)
        summary = analyze.draw_z_summary(parsed, self.root)
        self.assertEqual(sorted(summary['ranges']), ['C0:0:6#0', 'C0:0:6#1'])


class CoveragePassthroughTests(_ModDir):
    """Only omitted unmodified geometry is covered by the official mesh."""

    def _fixture(self, include_first_part: bool):
        first = _plane(8, 1.0)
        second = _plane(8, 1.0) + [5, 0, 0]
        parsed = self.two_draws(first, second)
        identities = analyze.source_draw_identities(parsed)
        first_id, second_id = identities[(0, 0, 8)], identities[(0, 8, 8)]
        parts = [{'part': 'Part' + second_id}]
        meshes = [{'part': 'Part' + second_id, 'positions': second, 'visible_default': True}]
        if include_first_part:
            parts.insert(0, {'part': 'Part' + first_id})
            meshes.insert(0, {'part': 'Part' + first_id, 'positions': first, 'visible_default': True})
        efmi = {
            'parsed': parsed,
            'pos_bone': {},
            'passthrough_draws': {(0, 0, 8)},
            'draw_position_keys': {
                (0, 0, 8): {tuple(row) for row in analyze.position_keys(first)},
                (0, 8, 8): {tuple(row) for row in analyze.position_keys(second)},
            },
        }
        export = {'parts': parts, 'meshes': meshes}
        return analyze.check_coverage(efmi, export)

    def test_carried_unmodified_draw_is_still_checked(self):
        result = self._fixture(include_first_part=True)
        self.assertEqual(result['passthrough_voxels'], 0)
        self.assertEqual(result['source_voxels'], 16)

    def test_omitted_unmodified_draw_is_covered_by_the_official_mesh(self):
        result = self._fixture(include_first_part=False)
        self.assertEqual(result['passthrough_voxels'], 8)
        self.assertEqual(result['source_voxels'], 8)


class InflationTests(_ModDir):
    """Vertex duplication is judged against the source draw's own UV/normal splits."""

    def _result(self, positions: np.ndarray, source_split: tuple[int, int]) -> dict:
        parsed = self.two_draws(_plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0])
        key = (0, 0, 8)
        part = 'Part' + analyze.source_draw_identities(parsed)[key]
        efmi = {'parsed': parsed, 'draw_splits': {key: source_split}}
        export = {'meshes': [{'part': part, 'positions': positions}]}
        return analyze.check_inflation(export, efmi)

    def test_source_inherent_split_does_not_fail(self):
        positions = np.array([[index % 4, 0, 0] for index in range(8)], dtype=float)
        result = self._result(positions, (8, 4))
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['worst_ratio_delta'], 0.0)

    def test_added_split_fails(self):
        positions = np.array([[index % 2, 0, 0] for index in range(8)], dtype=float)
        result = self._result(positions, (8, 4))
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['inflated_meshes'][0]['ratio_delta'], 2.0)


class UvChannelTests(_ModDir):
    """An exported mesh must keep every UV channel its source draw's VB1 carries."""

    def test_uv0_compares_triangle_corners_across_reindexing(self):
        parsed = self.two_draws(_plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0])
        key = (0, 0, 8)
        part = 'Part' + analyze.source_draw_identities(parsed)[key]
        pos = np.eye(3)
        uv = np.array([[0., 0.], [0., 1.], [1., 1.]])
        corners = analyze._uv_corners(pos, uv, [0, 1, 2])
        efmi = {'parsed': parsed, 'draw_uv_channels': {key: {0: 2}}, 'draw_uv_corners': {key: corners}}
        mesh = dict(part=part, uv_dimensions={0: 2}, positions=pos[::-1], uv0=uv[::-1].copy(), indices=[1, 2, 0])
        export = {'meshes': [mesh]}
        self.assertEqual(analyze.check_uv_channels(export, efmi)['uv0_changed'], 0)
        mesh['uv0'][0, 0] -= .25
        result = analyze.check_uv_channels(export, efmi)
        self.assertEqual(result['status'], 'warn')
        self.assertEqual(result['uv0_comparisons'][0]['max_abs_uv0'], .25)
        mesh['positions'] = pos * 2
        self.assertEqual(analyze.check_uv_channels(export, efmi)['uv0_checked'], 0)

    def _result(self, exported: dict[int, int], source: dict[int, int]) -> dict:
        parsed = self.two_draws(_plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0])
        key = (0, 0, 8)
        part = 'Part' + analyze.source_draw_identities(parsed)[key]
        efmi = {'parsed': parsed, 'draw_uv_channels': {key: source}}
        export = {'meshes': [{'part': part, 'uv_dimensions': exported}]}
        return analyze.check_uv_channels(export, efmi)

    def test_dropped_channel_fails(self):
        # Arcane: a stride-20 VB1 carries UV1 and a 4D UV2; the export had UV0 only.
        result = self._result({0: 2}, {0: 2, 1: 2, 2: 4})
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['missing'][0]['source'], {'UV0': 2, 'UV1': 2, 'UV2': 4})

    def test_kept_channels_pass(self):
        self.assertEqual(self._result({0: 2, 1: 2, 2: 4}, {0: 2, 1: 2, 2: 4})['status'], 'ok')

    def test_official_channel_the_source_lacks_is_not_required(self):
        # champagne C0: the author's stride-8 VB1 has no UV2, so the export need not.
        self.assertEqual(self._result({0: 2}, {0: 2})['status'], 'ok')

    def test_source_float2_is_expected_where_the_official_mesh_reads_it(self):
        # typhoea cloth_01 has a 2D UV2 and no UV1: the second float2 is UV2.
        buffers = {'extra_uvs': {1: np.zeros((3, 2), np.float32)}}
        self.assertEqual(analyze.source_uv_channels(buffers, {0: 2, 2: 2}), {0: 2, 2: 2})
        self.assertEqual(analyze.source_uv_channels(buffers, {0: 2, 1: 2}), {0: 2, 1: 2})


class TextureBindingTests(unittest.TestCase):
    """The textures check reads material bindings and the source's own files, not resource counts."""

    def _check(self, sections: dict, source_file_exists: bool | None = None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'pkg'
            (pkg / 'textures').mkdir(parents=True)
            (pkg / 'textures' / 'a.dds').write_bytes(b'')
            mod = Path(tmp) / 'mod'
            mod.mkdir()
            efmi = {'parsed': None, 'mod_dir': None}
            if source_file_exists is not None:
                if source_file_exists:
                    (mod / 'body_d.dds').write_bytes(b'')
                draw = SimpleNamespace(texture_refs={'Diffuse': 'ResourceBodyD'})
                efmi = {'mod_dir': mod, 'parsed': SimpleNamespace(
                    components={0: SimpleNamespace(texture_refs={}, draws=[draw])},
                    resources={'ResourceBodyD': SimpleNamespace(normalized_filename='body_d.dds')},
                )}
            textures = [
                {'section': name, 'dds': kv['dds'], 'source_asset': ''}
                for name, kv in sections.items() if name.startswith('Texture') and 'dds' in kv
            ]
            export = {'textures': textures, 'ini': {'sections': sections}}
            with mock.patch(
                'studio.pipeline.efmi.texture_heuristics.TextureKindInference.sample_dds_rgb_stats',
                return_value=None,
            ):
                return analyze.check_textures(pkg, export, efmi)

    def test_bound_texture_with_a_file_is_ok_however_many_source_resources(self):
        sections = {
            'TextureA': {'dds': 'textures/a.dds'},
            'MaterialM': {'path': 'materials/m.effres', 'texture._BaseMap': 'TextureA'},
        }
        result = self._check(sections, source_file_exists=True)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual((result['material_texture_bindings'], result['source_missing_textures']), (1, 0))

    def test_binding_to_an_undeclared_texture_fails(self):
        result = self._check({'MaterialM': {'texture._BaseMap': 'TextureGone'}})
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['dangling_bindings'][0]['texture'], 'TextureGone')

    def test_source_package_without_any_texture_file_is_a_note(self):
        # The sample library ships INIs and buffers but no .dds: a fact about
        # the source, said once, not a warning on every package.
        result = self._check({}, source_file_exists=False)
        self.assertEqual(result['status'], 'ok')
        self.assertIn('ships no texture files', result['note'])
        self.assertEqual(result['source_missing_examples'], ['body_d.dds'])

    def test_source_missing_one_of_its_texture_files_warns(self):
        # Arcane-Ink Snow Regalia: the package ships textures but not the
        # one a draw binds.
        with mock.patch.object(Path, 'rglob', return_value=iter([Path('other.dds')])):
            result = self._check({}, source_file_exists=False)
        self.assertEqual(result['status'], 'warn')
        self.assertEqual(result['note'], '')


class OfficialSurfaceSnapTests(unittest.TestCase):
    """A re-encoded official mesh is still the official surface; an edit is not."""

    def _tri(self, z):
        return np.array([[0.0, 0.0, z], [1.0, 0.0, z], [0.0, 1.0, z]])

    def test_noise_across_a_grid_edge_still_matches(self):
        # Si Ink Mist C7: the iris is the official one plus 3e-7 noise, and
        # 28 of 488 triangles fell into the neighbouring 1e-5 cell.
        official = self._tri(0.0000149999)
        author = self._tri(0.0000150002)
        tri = np.arange(3)
        self.assertFalse(analyze.same_surface(
            analyze.surface_digest(author, tri), analyze.surface_digest(official, tri)))
        snapped = analyze.snap_to_reference(author, official)
        self.assertTrue(analyze.same_surface(
            analyze.surface_digest(snapped, tri), analyze.surface_digest(official, tri)))

    def test_a_moved_vertex_is_not_snapped_away(self):
        official = self._tri(0.0)
        author = self._tri(0.0)
        author[2, 2] = 1e-3
        snapped = analyze.snap_to_reference(author, official)
        tri = np.arange(3)
        self.assertFalse(analyze.same_surface(
            analyze.surface_digest(snapped, tri), analyze.surface_digest(official, tri)))


def _dds(dxgi: int) -> bytes:
    header = bytearray(148)
    header[:4] = b'DDS '
    header[84:88] = b'DX10'
    header[128:132] = dxgi.to_bytes(4, 'little')
    return bytes(header)


class TextureDeclarationTests(unittest.TestCase):
    """Texture sections must decode the way the source did and sit in slots of their kind."""

    def _check(self, files: dict[str, int], sections: dict) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'textures').mkdir()
            for name, dxgi in files.items():
                (pkg / 'textures' / name).write_bytes(_dds(dxgi))
            textures = [
                {'section': name, 'dds': kv['dds'], 'source_asset': ''}
                for name, kv in sections.items() if name.startswith('Texture')
            ]
            export = {'textures': textures, 'ini': {'sections': sections}}
            with mock.patch(
                'studio.pipeline.efmi.texture_heuristics.TextureKindInference.sample_dds_rgb_stats',
                return_value=None,
            ):
                return analyze.check_textures(pkg, export, {'parsed': None, 'mod_dir': None})

    def test_srgb_file_declared_linear_fails(self):
        result = self._check({'p.dds': 99}, {
            'TextureP': {'dds': 'textures/p.dds', 'linear': 'true'},
            'MaterialM': {'texture._MetallicGlossMap': 'TextureP'},
        })
        self.assertEqual((result['status'], result['colorspace_mismatch']), ('fail', 1))

    def test_one_texture_as_base_map_and_light_map_of_one_material_fails(self):
        # Kay Sugar Rush hair_02: the diffuse was also bound as _MetallicGlossMap.
        result = self._check({'d.dds': 99}, {
            'TextureD': {'dds': 'textures/d.dds', 'linear': 'false'},
            'MaterialM': {'texture._BaseMap': 'TextureD', 'texture._MetallicGlossMap': 'TextureD'},
        })
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['cross_kind_bindings'][0]['slots'], ['_BaseMap', '_MetallicGlossMap'])

    def test_two_channel_map_in_a_colour_slot_fails(self):
        result = self._check({'n.dds': 83}, {
            'TextureN': {'dds': 'textures/n.dds', 'linear': 'true'},
            'MaterialM': {'texture._BaseMap': 'TextureN'},
        })
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['two_channel_colour_bindings'][0]['slot'], '_BaseMap')

    def test_consistent_material_passes(self):
        result = self._check({'d.dds': 99, 'n.dds': 83, 'p.dds': 98}, {
            'TextureD': {'dds': 'textures/d.dds', 'linear': 'false'},
            'TextureN': {'dds': 'textures/n.dds', 'linear': 'true'},
            'TextureP': {'dds': 'textures/p.dds', 'linear': 'true'},
            'MaterialM': {'texture._BaseMap': 'TextureD', 'texture._BumpMap': 'TextureN',
                          'texture._MetallicGlossMap': 'TextureP'},
        })
        self.assertEqual(result['status'], 'ok')


class NormalReplayTests(unittest.TestCase):
    """Exported normals against a replay of the official-frame transfer."""

    # Two triangles of a quad; every vertex has a unique (position, UV0) key.
    POSITIONS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float64)
    UV0 = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float64)
    INDICES = np.array([0, 1, 2, 0, 2, 3])
    UP = np.tile([0.0, 0.0, 1.0], (4, 1))

    def _check(self, export_normals, export_uv0=None) -> dict:
        official = [{
            'name': 'S_actor_test_body_01_lod0', 'vertices': self.POSITIONS, 'uv0': self.UV0,
            'indices': self.INDICES, 'normals': self.UP, 'tangents': None,
        }]
        export = {'meshes': [{
            'part': 'PartC0_body', 'positions': self.POSITIONS.astype(np.float32),
            'uv0': self.UV0 if export_uv0 is None else export_uv0,
            'indices': self.INDICES, 'normals': np.asarray(export_normals, dtype=np.float64),
        }]}
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(
                '[ReplaceBody]\ntarget.asset=S_actor_test_body_01_lod0\nparts=PartC0_body\n',
                encoding='utf-8',
            )
            return analyze.check_normals(export, {'official': official}, pkg)

    def test_inherited_official_normals_pass(self):
        result = self._check(self.UP)
        self.assertEqual((result['status'], result['matched_vertices']), ('ok', 4))

    def test_an_inherited_normal_that_moved_fails(self):
        normals = self.UP.copy()
        normals[2] = (0.0, 1.0, 0.0)
        result = self._check(normals)
        self.assertEqual((result['status'], result['moved_vertices']), ('fail', 1))

    def test_below_the_transfer_threshold_differences_are_only_counted(self):
        # Three of four UVs edited: 25% exact coverage, the transfer never ran.
        uv0 = self.UV0.copy()
        uv0[1:] += 0.5
        normals = self.UP.copy()
        normals[0] = (0.0, 1.0, 0.0)
        result = self._check(normals, uv0)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual((result['gated_parts'], result['gated_differing_vertices']), (1, 1))


class MergedSkeletonTests(unittest.TestCase):
    """Merged-skeleton VB2 slots are global table indices, not component-local indices."""

    def test_global_slot_table_applies_no_component_offset(self):
        section = IniSection('CommandListInitializeMergedSkeleton', lines=[
            '$component = 0',
            '$Pool_MergedSkeleton_Component_VertexGroupOffsets[$component] = 46',
            '$Pool_MergedSkeleton_Component_VertexGroupCounts[$component] = 2',
        ])
        comp = ComponentDef(component_id=0, match_index_count=6, bone_index_offset=999)
        parsed = SimpleNamespace(
            sections=[section], all_sections=[section], components={0: comp},
            has_merged_skeleton=True,
        )
        official = [{
            'file': 'S_actor_test_body_01_lod0.mesh',
            'name': 'S_actor_test_body_01_lod0',
            'lod': 0,
            'index_count': 6,
            'submeshes': [(0, 0, 6, 0, 0, 4)],
            'bone_paths': ['root', 'hips'],
            'vertices': np.zeros((4, 3)),
            'indices': np.array([0, 1, 2, 0, 2, 3]),
        }]
        with mock.patch.object(analyze, 'read_official_meshes', return_value=official):
            table, warnings = analyze.merged_slot_table(parsed, Path('/unused'), None)
        self.assertEqual(warnings, [])
        self.assertEqual(table, {46: 'root', 47: 'hips'})

    def test_overlapping_merged_slots_are_unresolved_and_reported(self):
        comp0 = ComponentDef(component_id=0, match_index_count=6)
        comp1 = ComponentDef(component_id=1, match_index_count=6)
        parsed = SimpleNamespace(
            sections=[], all_sections=[], components={0: comp0, 1: comp1},
            has_merged_skeleton=True,
        )
        official = [{
            'file': 'S_actor_test_body_01_lod0.mesh',
            'name': 'S_actor_test_body_01_lod0',
            'lod': 0,
            'index_count': 6,
            'submeshes': [],
            'bone_paths': ['root', 'hips'],
            'vertices': np.zeros((4, 3)),
            'indices': np.array([0, 1, 2, 0, 2, 3]),
        }]
        with mock.patch.object(analyze, 'read_official_meshes', return_value=official), \
             mock.patch.object(analyze, 'parse_merged_skeleton_ranges', return_value={0: (46, 2), 1: (47, 2)}):
            table, warnings = analyze.merged_slot_table(parsed, Path('/unused'), None)
        self.assertEqual(table, {46: 'root', 48: 'hips'})
        self.assertTrue(any('slot 47' in warning for warning in warnings))


class IdenticalTwinTests(_ModDir):
    """A draw the export carries no Part for is shown by a same-surface twin only in the same states."""

    def _align(self, conditions: tuple[str, str], visible: str, runtime: str | None = None) -> tuple[dict, dict]:
        """Two draws of one surface; the export carries only the first draw's Part."""
        _write_mod(self.root, _plane(20, 1.0), list(range(18)) * 2, [
            (18, 0, conditions[0]), (18, 18, conditions[1]),
        ])
        parsed = _parse(self.root)
        if runtime:
            parsed.dynamic_variables.add(runtime)
        efmi = analyze.load_efmi_side(self.root, None, analyze._load_eiem_format())
        efmi['parsed'] = parsed
        identities = analyze.source_draw_identities(parsed)
        package = self.root / 'package'
        package.mkdir()
        (package / 'mod.ini').write_text(
            '[KeySwitch1]\nkey=1\ntype=cycle\n$switch_1=0,1\nlabel=s\n\n'
            f'[Part{identities[(0, 0, 18)]}]\nmesh=Mesh1\nvisible={visible}\nmaterial=Material1\n\n',
            encoding='utf-8', newline='\n',
        )
        return analyze.check_switch_alignment(parsed, package, efmi=efmi), identities

    def test_twin_collapsed_into_one_part_still_matches(self):
        # champagne C0:196182:83172: two draws of one surface and one
        # visibility come out as one Part after deduplication.
        result, _ = self._align(('$coat == 1', '$coat == 1'), '($switch_1 == 1)')
        self.assertEqual((result['status'], result['mismatches']), ('ok', []))
        self.assertEqual(result['shown_by_identical_twin'], ['C0:18:18'])

    def test_twin_shown_in_other_states_is_not_a_stand_in(self):
        # One Part on in every state cannot stand for two draws the source
        # shows in different states: the lost variant is a mismatch.
        result, identities = self._align(('$coat == 0', '$coat == 1'), '1')
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['shown_by_identical_twin'], [])
        lost = identities[(0, 18, 18)]
        self.assertIn([lost], [m['shown_here_not_there'] for m in result['mismatches'] if m['side'] == 'plan'])

    def test_twin_left_out_of_the_comparison_leaves_the_draw_its_own_name(self):
        # The exported twin is runtime-gated, so it is no evidence for the
        # other draw: that draw keeps its own id and is missing.
        result, identities = self._align(('$rt == 1', '$coat == 1'), '1', runtime='$rt')
        self.assertEqual(result['excluded_undecided_draws'], ['C0:0:18'])
        self.assertEqual(result['shown_by_identical_twin'], [])
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(
            [m['shown_here_not_there'] for m in result['mismatches'] if m['side'] == 'plan'],
            [[identities[(0, 18, 18)]]],
        )


class PartCopyResolutionTests(_ModDir):
    """Parts named after exporter copies of a draw, including copy names several draws share."""

    #: Two conditions whose 49-character draw object names first differ at
    #: character 48: their colour-cell copies (``name[:46] + '__cvar1'``)
    #: are named alike, their material-pass copies are not.
    LONG = '$shared_switch_prefix_abc'

    def _parsed(self):
        return self.two_draws(
            _plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0],
            (f'{self.LONG} == 0 && $coat == 0', f'{self.LONG} == 0 && $coat == 1'),
        )

    def _names(self, parsed) -> list[str]:
        draws = parsed.components[0].draws
        return analyze.blender_unique_names([
            analyze.draw_object_name(0, d.mesh_name, d.conditions) for d in draws
        ])

    def _copy_part(self, name: str) -> str:
        return 'Part' + analyze.part_identity_pair(name)[0]

    def test_material_pass_copy_of_a_long_name_resolves_to_its_draw(self):
        # estella C4: the `__mpass1` copy of a draw is compacted to a digest id.
        parsed = self._parsed()
        name = self._names(parsed)[1]
        part = self._copy_part((name[:60 - len('__mpass1')] + '__mpass1')[:60])
        keys = analyze.resolve_part_keys([part], parsed)
        self.assertEqual(keys[part], analyze.source_draw_identities(parsed)[(0, 8, 8)])

    def test_cutout_variants_resolve_through_the_object_they_were_cut_from(self):
        # 庄方宜墨韵 C4: a draw and its disjunction box share their first 46
        # characters; each is cut into variants named after it (variant 0
        # keeps the name), so the variants stay apart and show the one draw.
        parsed = self.two_draws(
            _plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0],
            (f'{self.LONG}{self.LONG} == 0 || {self.LONG}{self.LONG} == 2', '$coat == 1'),
        )
        long_name, short_name = self._names(parsed)
        box = long_name[:60 - len('__alt1')] + '__alt1'
        identities = analyze.source_draw_identities(parsed)
        first, second = identities[(0, 0, 8)], identities[(0, 8, 8)]
        parts = {
            self._copy_part(long_name): first,
            self._copy_part(box): first,
            self._copy_part(cutout_variant_name(long_name, 1)): first,
            self._copy_part(cutout_variant_name(box, 1)): first,
            self._copy_part(short_name): second,
            self._copy_part(cutout_variant_name(short_name, 2)): second,
        }
        self.assertEqual(len(parts), 6)
        keys = analyze.resolve_part_keys(list(parts), parsed)
        self.assertEqual({part: keys[part] for part in parts}, parts)

    def test_copy_name_two_draws_give_is_not_guessed(self):
        parsed = self._parsed()
        first, second = self._names(parsed)
        self.assertEqual(first[:46], second[:46])
        part = self._copy_part(first[:46] + '__cvar1')
        identities = analyze.source_draw_identities(parsed)
        found = analyze.resolve_part_candidates([part], parsed)
        self.assertEqual(found[part], frozenset({identities[(0, 0, 8)], identities[(0, 8, 8)]}))
        # Unresolved, it keeps its own id and is no source draw's.
        self.assertNotIn(analyze.resolve_part_keys([part], parsed)[part], set(identities.values()))

    def test_shared_mesh_tells_the_copy_apart(self):
        # Si-Dragon C5: the copy shares its mesh with the second draw's own Part.
        parsed = self._parsed()
        first, second = self._names(parsed)
        copy, own = self._copy_part(first[:46] + '__cvar1'), self._copy_part(second)
        keys = analyze.resolve_part_keys([copy, own], parsed, {copy: 'MeshB', own: 'MeshB'})
        self.assertEqual(keys[copy], analyze.source_draw_identities(parsed)[(0, 8, 8)])

    def test_renamed_repeat_of_a_shared_copy_name_resolves_by_its_mesh(self):
        # Endministrator Chromium C0: both draws name a copy `name[:46] +
        # '__cvar1'`, so Blender stores the second as `....001`; it shares
        # its mesh with the first draw's own Part.
        parsed = self._parsed()
        first, _second = self._names(parsed)
        copy, own = self._copy_part(first[:46] + '__cvar1.001'), self._copy_part(first)
        identities = analyze.source_draw_identities(parsed)
        self.assertEqual(
            analyze.resolve_part_candidates([copy], parsed)[copy],
            frozenset({identities[(0, 0, 8)], identities[(0, 8, 8)]}),
        )
        keys = analyze.resolve_part_keys([copy, own], parsed, {copy: 'MeshA', own: 'MeshA'})
        self.assertEqual(keys[copy], identities[(0, 0, 8)])

    #: 庄方宜墨韵 M19 (``outputs/exports/m19-zhuang-fangyi-ink-cheongsam``):
    #: the exporter of the time named cutout variant N of an object
    #: ``f'{name[:46]}__cut{N}'[:60]``, so two sources sharing 46 characters
    #: cut variants of the same name and Blender renamed the later source's
    #: ``.001``.  The M20 conversion report
    #: (``work/archive/milestones/m20/m20-zfy-ink-d/reports/*-conversion-report.json``,
    #: ``cutout_variants``) names the sources; these are the Part ids of the
    #: M19 export the renamed variants hold.
    M19_MOYUN_RENAMED_CUTS = {
        'C0_Component0__draw_component_0_0f9e1087_peish__cut1.001': 'C0_Component0_a9289c6066',
        'C0_Component0__draw_component_0_0f9e1087_peish__cut2.001': 'C0_Component0_7d9507413c',
        'C0_Component0__draw_component_0_0f9e1087_peish__cut3.001': 'C0_Component0_43156895c8',
        'C0_Component0__draw_component_0_0f9e1087_peish__cut4.001': 'C0_Component0_055a9af138',
        'C0_Component0__draw_component_0_0f9e1087_peish__cut5.001': 'C0_Component0_7b615ca6f9',
        'C4_Component4__!(stockings_mode=0&&cheongsam_m__cut1.001': 'C4_Component4_353ff7080c',
        'C4_Component4__!(stockings_mode=0&&cheongsam_m__cut2.001': 'C4_Component4_82dcf77438',
    }

    def test_m19_cutout_names_give_the_exported_part_ids(self):
        sources = (
            ('C0_Component0__draw_component_0_0f9e1087_peishi1', 'C0_Component0__draw_component_0_0f9e1087_peishi_s'),
            ('C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&swap',
             'C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&__alt1'),
        )
        renamed = {}
        for first, second in sources:
            for index in range(1, 6 if first.startswith('C0') else 3):
                name = f'{first[:46]}__cut{index}'[:60]
                self.assertEqual(name, f'{second[:46]}__cut{index}'[:60])
                renamed[name + '.001'] = analyze.part_identity_pair(name + '.001')[0]
        self.assertEqual(renamed, self.M19_MOYUN_RENAMED_CUTS)

    def test_renamed_repeat_of_a_shared_cutout_name_resolves_to_its_sources(self):
        # 庄方宜墨韵 M19: two draws sharing 46 characters were each cut into
        # variants `name[:46] + '__cut1'`; the second source's is `....001`.
        parsed = self._parsed()
        first, second = self._names(parsed)
        self.assertEqual(first[:46], second[:46])
        cut = f'{first[:46]}__cut1'[:60]
        parts = [self._copy_part(first), self._copy_part(second), self._copy_part(cut),
                 self._copy_part(cut + '.001')]
        identities = analyze.source_draw_identities(parsed)
        both = frozenset({identities[(0, 0, 8)], identities[(0, 8, 8)]})
        found, legacy = analyze.resolve_part_naming(parts, parsed)
        self.assertEqual(found[parts[2]], both)
        self.assertEqual(found[parts[3]], both)
        self.assertEqual(sorted(legacy), sorted(parts[2:]))

    def _colour_cell_package(self, copy_name) -> tuple[object, Path]:
        """Write an export of two ``$coat`` draws whose second is split into two colour cells.

        The draw names are 53 characters: the current rule keeps them whole
        before ``__cvar1``, the rule before M21 cut them to 46.
        """
        conditions = tuple(' && '.join([f'$coat == {value}'] * 5) for value in (0, 1))
        parsed = self.two_draws(_plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0], conditions)
        first, second = self._names(parsed)
        self.assertEqual((len(first), len(second)), (53, 53))
        package = self.root / 'package'
        package.mkdir()
        rows = (
            (self._copy_part(first), 'MeshA', '($switch_1 == 0)'),
            (self._copy_part(second), 'MeshB', '(($switch_1 == 1) && ($switch_2 == 0))'),
            (self._copy_part(copy_name(second, 1)), 'MeshC', '(($switch_1 == 1) && ($switch_2 == 1))'),
        )
        text = (
            '[KeySwitch1]\nkey=1\ntype=cycle\n$switch_1=0,1\nlabel=coat\n\n'
            '[KeySwitch2]\nkey=2\ntype=cycle\n$switch_2=0,1\nlabel=cell\n\n'
        )
        for index, (part, mesh, visible) in enumerate(rows, 1):
            text += f'[{part}]\nmesh={mesh}\nvisible={visible}\nmaterial=Material{index}\n\n'
        (package / 'mod.ini').write_text(text, encoding='utf-8', newline='\n')
        return parsed, package

    def test_legacy_colour_cell_names_are_read_and_flagged(self):
        # A package exported before M21 names its colour cell `name[:46] +
        # '__cvar1'`; the analyzer reads it by the old rule and says so.
        parsed, package = self._colour_cell_package(lambda name, i: f'{name[:46]}__cvar{i}')
        result = analyze.check_switch_alignment(parsed, package)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['mismatches'], [])
        naming_info = analyze.export_naming(parsed, package)
        self.assertEqual(naming_info['naming'], 'legacy')
        self.assertEqual(len(naming_info['legacy_parts']), 1)

    def test_current_colour_cell_names_need_no_legacy_rule(self):
        parsed, package = self._colour_cell_package(colour_cell_name)
        self.assertEqual(analyze.check_switch_alignment(parsed, package)['status'], 'ok')
        self.assertEqual(analyze.export_naming(parsed, package)['naming'], 'current')
        sections = analyze.parse_export_ini(package / 'mod.ini')['sections']
        parts = [name for name in sections if name.startswith('Part')]
        current, _ = analyze.resolve_part_naming(parts, parsed, legacy=False)
        either, legacy_parts = analyze.resolve_part_naming(parts, parsed)
        self.assertEqual((current, legacy_parts), (either, []))

    def test_a_copy_name_one_draw_gives_has_no_renamed_repeat(self):
        parsed = self._parsed()
        name = self._names(parsed)[1]
        part = self._copy_part((name[:60 - len('__mpass1')] + '__mpass1')[:60] + '.001')
        self.assertEqual(analyze.resolve_part_candidates([part], parsed)[part], frozenset())

    def _source_ratios(self, splits: dict) -> list:
        parsed = self._parsed()
        part = self._copy_part(self._names(parsed)[0][:46] + '__cvar1')
        positions = np.array([[index % 4, 0, 0] for index in range(8)], dtype=float)
        export = {
            'meshes': [{'part': part, 'positions': positions}],
            'parts': [{'part': part, 'mesh_ref': 'MeshA'}],
        }
        result = analyze.check_inflation(export, {'parsed': parsed, 'draw_splits': splits})
        return [row['source_ratio'] for row in result['split_meshes'] + result['inflated_meshes']]

    def test_ambiguous_copy_is_judged_when_every_candidate_has_one_split(self):
        self.assertEqual(self._source_ratios({(0, 0, 8): (8, 4), (0, 8, 8): (8, 4)}), [2.0])

    def test_ambiguous_copy_is_not_judged_against_a_guess(self):
        # Si-Dragon C5: one candidate splits 1.532, the shown one 1.635.
        self.assertEqual(self._source_ratios({(0, 0, 8): (8, 4), (0, 8, 8): (8, 8)}), [None])


class ParserConsistencyTests(unittest.TestCase):
    """The entry a component must adopt names the lowest official LOD of the export's source."""

    SI_DRAGON = (
        '[TextureOverride_EntryPoint_Component5]\nhash = 6dc25c11\nmatch_index_count = 88650\n'
        '$\\EFMIv1\\component_id = 5\n$lod_level = 0\n\n'
        '[TextureOverride_EntryPoint_Component5_LOD1]\nhash = a1f99b7e\nmatch_index_count = 46884\n'
        '$\\EFMIv1\\component_id = 5\n$lod_level = 1\n\n'
        '[TextureOverride_SiBossVariant_Component5_LOD0]\nhash = d5f4a533\nmatch_index_count = 88683\n'
        '$\\EFMIv1\\component_id = 5\n$lod_level = 0\n\n'
    )
    CHAMPAGNE = (
        # Compiled INI: both entries assign the component and their LOD
        # through an opaque variable, so the INI alone ranks them equal.
        '[TextureOverride001]\nhash = 4d2f186e\nmatch_index_count = 22911\n'
        'if $v098 && DRAW_TYPE == 4\n    $\\EFMIv1\\component_id = 0\n    $v093 = 0\nendif\n\n'
        '[TextureOverride002]\nhash = 67e2932c\nmatch_index_count = 9603\n'
        'if $v098 && DRAW_TYPE == 4\n    $\\EFMIv1\\component_id = 0\n    $v093 = 1\nendif\n\n'
    )

    def _check(self, ini: str, cid: int, adopted: int, official: list[tuple[int, int]]) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'mod.ini').write_text(ini, encoding='utf-8')
            efmi = {
                'comp_info': {cid: {'match_index_count': adopted}},
                'official': [{'lod': lod, 'index_count': count, 'submeshes': []} for lod, count in official],
            }
            return analyze.check_parser_consistency(Path(tmp), efmi)

    def test_other_form_entry_is_no_candidate(self):
        result = self._check(self.SI_DRAGON, 5, 88650, [(0, 88650), (1, 46884)])
        self.assertEqual(result['status'], 'ok')
        row = result['multi_entry_components'][0]
        self.assertEqual((row['primary_count'], row['primary_official_lod']), (88650, 0))
        self.assertEqual(
            row['other_source_entries'],
            [{'section': 'TextureOverride_SiBossVariant_Component5_LOD0', 'match_index_count': 88683}],
        )

    def test_adopting_the_other_form_still_fails(self):
        self.assertEqual(self._check(self.SI_DRAGON, 5, 88683, [(0, 88650), (1, 46884)])['status'], 'fail')

    def test_adopting_the_reduced_lod_entry_fails(self):
        # What HEAD's parser adopted for champagne C0 (the LOD1 hash).
        self.assertEqual(self._check(self.CHAMPAGNE, 0, 9603, [(0, 22911), (1, 9603)])['status'], 'fail')
        self.assertEqual(self._check(self.CHAMPAGNE, 0, 22911, [(0, 22911), (1, 9603)])['status'], 'ok')


class PositionKeyTests(unittest.TestCase):
    """Source and export positions share axes; no side is mirrored independently."""

    def test_position_keys_preserve_the_x_sign(self):
        keys = analyze.position_keys(np.array([[1.0, 2.0, 3.0], [-1.0, 2.0, 3.0]]))
        self.assertEqual(tuple(keys[0]), (1000, 2000, 3000))
        self.assertEqual(tuple(keys[1]), (-1000, 2000, 3000))


class MaterialEditsTests(unittest.TestCase):
    """Invariant 3: every ``.mat`` edit key uses a kind the runtime accepts."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.pkg = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative: str, payload: bytes) -> None:
        path = self.pkg / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    def test_package_without_materials_skips(self):
        self.assertEqual(
            analyze.check_material_edits(self.pkg),
            {'status': 'skip', 'reason': 'no material resources in the package'},
        )

    def test_accepted_kinds_pass(self):
        self._write('materials/M.effres', b'format=EFFMAT\nname=M\nfloat._Cutoff = 0.5\n')
        self.assertEqual(
            analyze.check_material_edits(self.pkg),
            {'status': 'ok', 'materials_scanned': 1, 'bad_keys': []},
        )

    def test_unknown_kind_is_reported_with_its_file(self):
        self._write('materials/M.effres', b'format=EFFMAT\nvec7._Cutoff = 1\n')
        result = analyze.check_material_edits(self.pkg)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['bad_keys'], [{'file': 'materials/M.effres', 'keys': ['vec7._Cutoff']}])

    def test_mat_file_outside_materials_is_scanned(self):
        self._write('x.mat', b'format=EFFMAT\nshininess._X = 2\n')
        self.assertEqual(analyze.check_material_edits(self.pkg)['materials_scanned'], 1)

    def test_format3_envelope_is_read(self):
        # Header (magic, version, kind, metadata size, payload size, 32-byte
        # digest), then the metadata, then the payload, as the exporter writes it.
        payload = b'format=EFFMAT\nvec7._Cutoff = 1\n'
        metadata = b'EFF_AUTHOR_MATERIAL_EDITS/1'
        header = struct.pack('<16sIIQQ32s', b'EFF_AUTHOR_FILE3', 3, 2, len(metadata),
                             len(payload), bytes(32))
        self._write('materials/M.effres', header + metadata + payload)
        result = analyze.check_material_edits(self.pkg)
        self.assertEqual(result['bad_keys'], [{'file': 'materials/M.effres', 'keys': ['vec7._Cutoff']}])

    def test_comments_and_blank_lines_are_ignored(self):
        self._write('materials/M.effres', b'format=EFFMAT\n; float._A = 1\n\n')
        self.assertEqual(analyze.check_material_edits(self.pkg)['status'], 'ok')


class SnapshotTests(unittest.TestCase):
    """The stored sample-library snapshots: their shape, and their match to the library."""

    @classmethod
    def setUpClass(cls):
        cls.paths = sorted(analyze.SNAPSHOT_DIR.glob('*.json'))
        if not cls.paths:
            raise unittest.SkipTest('no stored snapshots')
        cls.documents = [json.loads(path.read_text(encoding='utf-8')) for path in cls.paths]

    def test_every_stored_snapshot_matches_the_sample_library(self):
        root = analyze.corpus_root()
        if root is None:
            self.skipTest(f'{analyze.CORPUS_ROOT_ENV} does not name an existing directory')
        self.assertEqual(analyze.compare_snapshots(root), [])

    def test_stored_snapshots_are_well_formed(self):
        for path, document in zip(self.paths, self.documents):
            with self.subTest(snapshot=path.name):
                self.assertEqual(document['format'], analyze.SNAPSHOT_FORMAT)
                summary = document['z_summary']
                if summary['status'] == 'ok':
                    self.assertEqual(len(summary['ranges']), summary['draw_count'])
                else:
                    self.assertNotIn('ranges', summary)
                self.assertLessEqual(len(document['states']), analyze.SNAPSHOT_MAX_STATES)
                self.assertEqual(document['states_truncated'],
                                 document['draw_plan']['state_count'] > analyze.SNAPSHOT_MAX_STATES)

    def test_every_registered_adapter_is_reported_by_every_snapshot(self):
        from studio.pipeline.adapters import adapter_names, load_adapters
        load_adapters()
        registered = adapter_names()
        # Historical corpus snapshots were frozen before newer adapters
        # (``effect_diagnostics``, ``cs_material_controls``, ``profile_supplement``)
        # were added; keep verifying every historical cohort in exact sorted
        # order until snapshots are refreshed.
        historical = [
            name for name in registered
            if name not in {'cs_material_controls', 'effect_diagnostics', 'profile_supplement'}
        ]
        without_cs = [
            name for name in registered
            if name not in {'cs_material_controls', 'profile_supplement'}
        ]
        without_supplement = [name for name in registered if name != 'profile_supplement']
        for path, document in zip(self.paths, self.documents):
            with self.subTest(snapshot=path.name):
                names = [a['name'] for a in document['adapters']]
                self.assertIn(names, (historical, without_cs, without_supplement, registered))

    def test_every_stored_snapshot_holds_a_mod_with_draws(self):
        """A snapshot with no draw guards nothing: nothing in it can change.

        The one exception is a sample that is not an EFMI source at all.
        ``Mod_xaihi-eff_2`` is an exported EFF Format 3 package (its ``mod.ini``
        starts with ``[Mod]`` / ``format=3``), so the EFMI parser finds no
        component in it. It is kept in the library until it is replaced by the
        mod's source; any other draw-less snapshot is a sample that went
        wrong, and must fail here rather than pass every comparison.
        """
        drawless = [
            document['package']
            for document in self.documents if document['z_summary']['draw_count'] == 0
        ]
        self.assertEqual(drawless, ['Mod_xaihi-eff_2'])


class TextureSnapshotTests(unittest.TestCase):
    """The stored texture-semantics snapshots: their shape, and their match to the library."""

    @classmethod
    def setUpClass(cls):
        cls.paths = sorted(analyze.TEXTURE_SNAPSHOT_DIR.glob('*.json'))
        if not cls.paths:
            raise unittest.SkipTest('no stored texture snapshots')
        cls.documents = [json.loads(path.read_text(encoding='utf-8')) for path in cls.paths]

    def test_every_stored_texture_snapshot_matches_the_sample_library(self):
        root = analyze.corpus_root()
        if root is None:
            self.skipTest(f'{analyze.CORPUS_ROOT_ENV} does not name an existing directory')
        self.assertEqual(analyze.compare_texture_snapshots(root), [])

    def test_stored_texture_snapshots_are_well_formed(self):
        for path, document in zip(self.paths, self.documents):
            with self.subTest(snapshot=path.name):
                self.assertEqual(document['format'], analyze.TEXTURE_SNAPSHOT_FORMAT)
                self.assertEqual(document['draw_count'], len(document['draws']))
                self.assertEqual(document['texture_ref_count'],
                                 sum(len(draw['texture_refs']) for draw in document['draws']))
                self.assertEqual(document['cutout_ref_count'],
                                 sum(len(draw['cutout_refs']) for draw in document['draws']))
                self.assertEqual(document['ttl_draw_count'],
                                 sum(1 for draw in document['draws'] if draw['ttl']))
                labels = [draw['draw'] for draw in document['draws']]
                self.assertEqual(len(labels), len(set(labels)), 'draw labels are unique')
        # Same packages, same file stems, as the DrawPlan snapshots.
        self.assertEqual(
            [path.stem for path in self.paths],
            [path.stem for path in sorted(analyze.SNAPSHOT_DIR.glob('*.json'))],
        )

    def test_every_stored_texture_snapshot_holds_a_mod_with_draws(self):
        """The texture snapshots' side of ``SnapshotTests``' draw-less check."""
        drawless = [
            document['package']
            for document in self.documents if document['draw_count'] == 0
        ]
        self.assertEqual(drawless, ['Mod_xaihi-eff_2'])

    def test_build_texture_snapshot_does_not_depend_on_key_order(self):
        """The parser's dicts follow INI order; the snapshot must not."""
        draw = DrawRange(0, 6, 0, [], 'Component0', None, texture_refs={'Mask': 'M', 'Diffuse': 'D'})
        parsed = SimpleNamespace(
            ini_path=Path('mod.ini'),
            components={0: ComponentDef(
                component_id=0, draws=[draw], texture_refs={'Mask': 'C', 'Diffuse': 'C'},
            )},
        )
        draw.texture_refs = {'Diffuse': 'D', 'Mask': 'M'}
        reordered = SimpleNamespace(ini_path=Path('mod.ini'), components={
            0: ComponentDef(component_id=0, draws=[draw], texture_refs={'Diffuse': 'C', 'Mask': 'C'}),
        })
        self.assertEqual(
            analyze.build_texture_snapshot(parsed, 'p'),
            analyze.build_texture_snapshot(reordered, 'p'),
        )

    def test_ttl_fields_are_written_only_when_set(self):
        plain = ComponentDef(component_id=0, draws=[DrawRange(0, 6, 0, [], 'Component0', None)])
        fading = ComponentDef(component_id=0, draws=[
            DrawRange(
                0, 6, 0, [], 'Component0', None,
                ttl=True, ttl_source='library', ttl_alpha=0.5, ttl_mask_channel=1,
            ),
        ])
        rows = lambda component: analyze.build_texture_snapshot(
            SimpleNamespace(ini_path=Path('mod.ini'), components={0: component}), 'p',
        )['draws'][0]
        self.assertEqual(
            [key for key in rows(plain) if key.startswith('ttl')], ['ttl'],
        )
        self.assertEqual(
            {key: value for key, value in rows(fading).items() if key.startswith('ttl')},
            {'ttl': True, 'ttl_alpha': 0.5, 'ttl_mask_channel': 1, 'ttl_source': 'library'},
        )
        borrowed = ComponentDef(component_id=0, draws=[
            DrawRange(0, 6, 0, [], 'Component0', None, ttl=True, ttl_source='borrowed'),
        ])
        self.assertEqual(
            {key: value for key, value in rows(borrowed).items() if key.startswith('ttl')},
            {'ttl': True, 'ttl_source': 'borrowed'},
        )
        # A TTL draw nobody gave a source to is not the library's by default.
        unsourced = ComponentDef(component_id=0, draws=[
            DrawRange(0, 6, 0, [], 'Component0', None, ttl=True),
        ])
        self.assertEqual(
            {key: value for key, value in rows(unsourced).items() if key.startswith('ttl')},
            {'ttl': True, 'ttl_source': 'unknown'},
        )


class ExportSideTests(unittest.TestCase):
    def test_parameter_defaults_drive_visible_default_and_negative_values(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            (package / 'mod.ini').write_text(
                '[PartHidden]\n'
                'mesh=MeshHidden\n'
                'visible=($switch_x == 0)\n'
                '\n'
                '[PartShown]\n'
                'mesh=MeshShown\n'
                'visible=($switch_x == -1)\n'
                '\n'
                '[MeshHidden]\npath=meshes/hidden.effres\n'
                '[MeshShown]\npath=meshes/shown.effres\n'
                '\n'
                '[Parameter_switch_x]\n'
                'variable=$switch_x\n'
                'type=int\n'
                'default=-1\n'
                'min=-1\n'
                'max=1\n'
                'persist=true\n',
                encoding='utf-8',
            )

            export = analyze.load_export_side(package, None)

            self.assertEqual(export['persist'], {'$switch_x': -1})
            by_part = {part['part']: part for part in export['parts']}
            self.assertIs(by_part['PartHidden']['visible_default'], False)
            self.assertIs(by_part['PartShown']['visible_default'], True)


class LegacyCopyKindNamesTests(PartCopyResolutionTests):
    """Copy names of the exporters before M21 that only a long draw name tells apart."""

    def _long_parsed(self):
        # A draw object name of 62 characters: its material-pass and diffuse
        # copies are cut by the rules before M21 and digested by the current one.
        switch = self.LONG
        parsed = self.two_draws(
            _plane(8, 1.0), _plane(8, 1.0) + [5, 0, 0],
            (f'{switch} == 0 && {switch} == 0 && $coat == 0', f'{switch} == 0 && {switch} == 0 && $coat == 1'),
        )
        return parsed, self._names(parsed)[1]

    def _assert_legacy(self, parsed, legacy, rule):
        self.assertNotEqual(analyze.part_identity_pair(legacy)[0], analyze.part_identity_pair(
            rule(parsed[1], 1))[0])
        part = 'Part' + analyze.part_identity_pair(legacy)[0]
        found, legacy_parts = analyze.resolve_part_naming([part], parsed[0])
        identities = analyze.source_draw_identities(parsed[0])
        # The two draws of the fixture share the characters the old rule kept,
        # so the cut name may show either; what must not happen is an empty
        # answer (the Part known by no rule) or a current-rule name.
        self.assertTrue({identities[(0, 0, 8)], identities[(0, 8, 8)]} & found[part])
        self.assertTrue(found[part])
        self.assertIn(part, legacy_parts)

    def test_a_legacy_material_pass_name_of_a_long_draw_is_read(self):
        # Before M21: ``(name[:60 - len(suffix)] + suffix)[:60]``.
        parsed = self._long_parsed()
        name = parsed[1]
        self.assertGreater(len(name), 60)
        self._assert_legacy(parsed, (name[:60 - len('__mpass1')] + '__mpass1')[:60], naming.material_pass_name)

    def test_a_legacy_diffuse_state_name_of_a_long_draw_is_read(self):
        # Before M21: ``name[:48] + '__diffuse_N'``.
        parsed = self._long_parsed()
        self._assert_legacy(parsed, f'{parsed[1][:48]}__diffuse_1', naming.diffuse_variant_name)
