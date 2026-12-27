// EFMI TTL: shadow of a translucent part that follows its opacity, for the game's plain
// shadow vertex shader f11c7e1dbf876a69 (its pixel shader d7bb9dd5 writes nothing).
//
// The input matches that vertex shader's outputs register for register: TEXCOORD0 (the
// UV, with the material's tiling) in v0 ... SV_Position in v6. A shadow-map texel is
// kept with a probability equal to the opacity there (dithered like the game's own
// fading shadows), so a transparent area casts no shadow and a half-transparent one
// about half; the game's shadow filtering softens the pattern.

#include "opacity.hlsli"

struct ShadowA
{
    float2 uv : TEXCOORD0;
    float3 t1 : TEXCOORD1;
    float3 t2 : TEXCOORD2;
    float3 t3 : TEXCOORD3;
    float3 t4 : TEXCOORD4;
    nointerpolation uint instance : TEXCOORD5;
    float4 position : SV_Position;
};

void main(ShadowA i)
{
    if (ttl_opacity(i.uv) <= ttl_noise(i.position.xy))
        discard;
}
