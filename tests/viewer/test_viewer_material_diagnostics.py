"""Viewer material feature diagnostics: gates, provenance, and Liino semantics."""
import json
import unittest
from pathlib import Path

from studio.viewer.package_descriptor import extract_material_props

REPO = Path(__file__).resolve().parents[2]
LIINO = REPO / 'data/inputs/eff-character-sources/chr_0035_liino_postmodel.eff/materials'


def _baseline(*, floats: dict[str, float], textures: dict[str, bool], colors=None) -> str:
    doc = {
        'format': 'EFF_MATERIAL_IMPORT/1',
        'value': {
            'm_ValidKeywords': [],
            'm_SavedProperties': {
                'm_Floats': [{'first': k, 'second': v} for k, v in floats.items()],
                'm_Colors': [
                    {'first': k, 'second': {'r': c[0], 'g': c[1], 'b': c[2], 'a': c[3]}}
                    for k, c in (colors or {}).items()
                ],
                'm_TexEnvs': [
                    {
                        'first': slot,
                        'second': {
                            'm_Texture': {'m_FileID': 1 if present else 0, 'm_PathID': 1 if present else 0},
                        },
                    }
                    for slot, present in textures.items()
                ],
            },
        },
    }
    return ';EFF_MATERIAL_IMPORT=' + json.dumps(doc)


class MaterialFeatureDiagnosticsTest(unittest.TestCase):
    def test_baseline_gates_are_source_and_text_overrides_are_custom(self):
        payload = (
            'format=EFFMAT\n'
            + _baseline(
                floats={
                    '_ClearCoat': 1,
                    '_ClearCoatSmoothness': 0.4,
                    '_EmissionMap': 0,
                    '_UseEmission': 0,
                    '_SpecRampIridescentMode': 1,
                    '_UseSpecRampMap': 1,
                },
                textures={'_SpecRampMap': True, '_EmissionMap': True},
            )
        )
        props = extract_material_props({'Cloth': payload})['Cloth']
        features = {f['id']: f for f in props['featureDiagnostics']}
        self.assertEqual(features['clearCoat']['state'], 'enabled')
        self.assertEqual(features['clearCoat']['origin'], 'source')
        self.assertEqual(features['iridescent']['state'], 'enabled')
        self.assertEqual(features['iridescent']['origin'], 'source')
        self.assertEqual(features['specRamp']['state'], 'enabled')
        self.assertEqual(features['emission']['state'], 'disabled')
        self.assertEqual(features['emission']['origin'], 'source')

        overridden = payload + '\nfloat._ClearCoat=0\n'
        props = extract_material_props({'Cloth': overridden})['Cloth']
        coat = {f['id']: f for f in props['featureDiagnostics']}['clearCoat']
        self.assertEqual(coat['state'], 'disabled')
        self.assertEqual(coat['origin'], 'custom')

    def test_explicit_off_is_never_re_enabled_by_a_texture_reference(self):
        payload = '\n'.join([
            'format=EFFMAT',
            'float._UseEmission=0',
            'texture._EmissionMap=TextureGlow',
            'float._UseSpecRampMap=0',
            'texture._SpecRampMap=TextureRamp',
            'float._SpecRampIridescentMode=0',
            'float._ClearCoat=0',
            'texture._ClearCoatMask=TextureCoat',
            'float._UseMatcap=0',
            'texture._MatcapTex=TextureCap',
            'float._SilkStockings=0',
        ])
        props = extract_material_props({'Cloth': payload})['Cloth']
        self.assertFalse(props['useEmission'])
        self.assertFalse(props['useSpecRamp'])
        self.assertFalse(props['clearCoat'])
        self.assertFalse(props['useMatcap'])
        self.assertFalse(props['silkStockings'])
        features = {f['id']: f for f in props['featureDiagnostics']}
        for feature_id in ('emission', 'specRamp', 'clearCoat', 'matcap', 'silkStockings'):
            self.assertEqual(features[feature_id]['state'], 'disabled', feature_id)
        self.assertEqual(features['iridescent']['state'], 'disabled')

    def test_explicit_ini_gates_override_donor_without_relabelling_unchanged_coat(self):
        payload = _baseline(floats={'_UseSpecRampMap': 1, '_SpecRampIridescentMode': 1, '_ClearCoat': 1},
                            textures={'_SpecRampMap': True})
        props = extract_material_props({'A': payload}, material_sections={
            'A': {'float._UseSpecRampMap': '0', 'float._ClearCoat': '1.0'},
        })['A']
        self.assertFalse(props['useSpecRamp'])
        states = {row['id']: (row['state'], row['origin']) for row in props['featureDiagnostics']}
        self.assertEqual(states['clearCoat'], ('enabled', 'source'))
        self.assertEqual(states['iridescent'], ('disabled', 'custom'))
        self.assertEqual(states['specRamp'], ('disabled', 'custom'))

    def test_sparse_edit_without_baseline_and_keyword_only_emission(self):
        payload = 'overrides=true\nfloat._ClearCoat=0\nkeyword._EMISSION=1\ntexture._EmissionMap=TextureA'
        props = extract_material_props({'A': payload})['A']
        features = {row['id']: row for row in props['featureDiagnostics']}
        self.assertEqual(features['clearCoat']['origin'], 'custom')
        self.assertEqual(features['emission']['state'], 'unknown')

    def test_gate_absent_is_unknown_not_enabled(self):
        props = extract_material_props({'Body': 'format=EFFMAT\nfloat._Specular=0.4'})['Body']
        features = {f['id']: f for f in props['featureDiagnostics']}
        for feature_id in ('clearCoat', 'silkStockings', 'matcap', 'emission', 'iridescent'):
            self.assertEqual(features[feature_id]['state'], 'unknown', feature_id)

    def test_metallic_gloss_switch_keeps_scalar_metallic_and_smoothness(self):
        props = extract_material_props({
            'Fabric': 'format=EFFMAT\n'
                      'float._UseMetallicGlossMap=0\n'
                      'float._Metallic=0.7\n'
                      'float._Smoothness=0.25\n'
                      'float._Specular=0.3\n',
        })['Fabric']
        self.assertFalse(props['useMetallicGloss'])
        self.assertEqual((props['metallic'], props['smoothness'], props['specular']), (0.7, 0.25, 0.3))


@unittest.skipUnless(LIINO.is_dir(), 'Liino official character source not available')
class LiinoMaterialSemanticsTest(unittest.TestCase):
    def _props(self, name: str) -> dict:
        return extract_material_props({name: (LIINO / f'{name}.mat').read_text(encoding='utf-8')})[name]

    def _features(self, name: str) -> dict:
        return {f['id']: f for f in self._props(name)['featureDiagnostics']}

    def test_cloth_04_varnish_iridescence_and_coloured_specular_ramp_are_on(self):
        props = self._props('M_actor_liino_cloth_04')
        features = {f['id']: f for f in props['featureDiagnostics']}
        self.assertTrue(props['clearCoat'])
        self.assertEqual(features['clearCoat']['state'], 'enabled')
        self.assertAlmostEqual(features['clearCoat']['values']['smoothness'], 0.384)
        self.assertEqual(features['iridescent']['state'], 'enabled')
        self.assertEqual(features['specRamp']['state'], 'enabled')
        self.assertEqual(features['emission']['state'], 'disabled')
        self.assertEqual(features['silkStockings']['state'], 'disabled')

    def test_face_emission_stays_off_despite_white_emission_texture(self):
        features = self._features('M_actor_liino_face_01')
        self.assertEqual(features['emission']['state'], 'disabled')
        self.assertEqual(features['emission']['values']['map'], 'Texturecommon_deco_white_7')

    def test_body_has_no_clearcoat_or_matcap_gate(self):
        features = self._features('M_actor_liino_body_01')
        self.assertEqual(features['clearCoat']['state'], 'unknown')
        self.assertEqual(features['matcap']['state'], 'unknown')
        self.assertEqual(features['emission']['state'], 'disabled')

    def test_iris_matcap_is_on_and_skill_emission_is_on(self):
        iris = self._features('M_actor_liino_iris_01')
        self.assertEqual(iris['matcap']['state'], 'enabled')
        self.assertEqual(iris['emission']['state'], 'disabled')

        skill = self._features('M_actor_liino_skill_01')
        self.assertEqual(skill['emission']['state'], 'enabled')
        self.assertEqual(skill['emission']['values']['brightness'], 20.0)
        self.assertEqual(skill['clearCoat']['state'], 'enabled')
        self.assertEqual(skill['iridescent']['state'], 'enabled')


if __name__ == '__main__':
    unittest.main()
