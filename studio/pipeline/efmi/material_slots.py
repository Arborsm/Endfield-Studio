"""Texture names shared by supplement validation, Blender export and trial audits."""

TEXTURE_SLOTS = {
    'Diffuse': ('_BaseMap', '_MainTex'),
    'Emissive': ('_EmissionMap', '_EmissiveTex', '_EmissionTex'),
    'NormalMap': ('_BumpMap', '_SplitNormalMap', '_NormalMap'),
    'SplitNormalMap': ('_SplitNormalMap', '_BumpMap'),
    'LightMap': ('_MetallicGlossMap',),
    'HighLightMap': ('_HighlightMap', '_LineMap', '_SpecRampMap'),
    'SpecRamp': ('_SpecRampMap',),
    'DiffRamp': ('_DiffRampMap',),
    'OutlineMask': ('_OutlineMask',),
    'HairBrowMask': ('_HairBrowMask',),
    'DissolveMap': ('_DissolveTex',),
    'EmotionMap': ('_EmotionMap',),
    'SDFMask': ('_SDFMask',),
    'ShadowLut': ('_ShadowLutTex',),
}
for alias, kind in {
    'GlowMap': 'Emissive', 'Highlight': 'HighLightMap', 'Ramp': 'DiffRamp',
    'DiscardMap': 'HairBrowMask', 'DissolveTex': 'DissolveMap', 'MRO': 'LightMap',
}.items():
    TEXTURE_SLOTS[alias] = TEXTURE_SLOTS[kind]

EXPLICIT_SLOTS = frozenset(slot for slots in TEXTURE_SLOTS.values() for slot in slots)


def texture_slots(kind: str) -> tuple[str, ...]:
    """Explicit shader slots are exact; semantic kinds allow template-specific fallbacks."""
    return (kind,) if kind in EXPLICIT_SLOTS else TEXTURE_SLOTS.get(kind, ())
