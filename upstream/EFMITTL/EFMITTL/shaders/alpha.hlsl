// EFMI TTL: write the calling part's opacity into a layer's colour target (A only;
// translucency.ini draws this with mask[0] = 8).
//
// Runs as the pixel shader of a second draw of the part, on the game's own vertex
// shader of the lit pass (its outputs o0 = SV_Position, o1.xy = TEXCOORD0, the UV the
// game samples the part's diffuse texture with), with the depth test EQUAL against the
// layer depth the first draw wrote: the opacity lands only where this part is the
// nearest surface of the set. The opacity itself: opacity.hlsli.

#include "opacity.hlsli"

float4 main(float4 position : SV_Position, float2 uv : TEXCOORD0) : SV_Target0
{
    return ttl_opacity(uv).xxxx;
}
