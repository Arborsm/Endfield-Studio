// EFMI TTL: shadow of a translucent part that follows its opacity, for the game's fading
// shadow vertex shader bbc56f5c4a535c8e (pixel shader d96d41fee770af9e).
//
// The input matches that vertex shader's outputs register for register: SV_Position in
// v0, TEXCOORD0 (the UV) in v1 ... the instance index in v6. First the game's own fade
// test of d96d41fe is kept (worked out from its disassembly: per-instance fade values in
// ps-cb0[instance * 16 + 4], the same noise), then a texel is kept with a probability
// equal to the part's opacity there.

#include "opacity.hlsli"

cbuffer GameInstances : register(b0)
{
    float4 instance_data[4085];
};

struct ShadowB
{
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
    float3 t1 : TEXCOORD1;
    float3 t2 : TEXCOORD2;
    float3 t3 : TEXCOORD3;
    float3 t4 : TEXCOORD4;
    nointerpolation uint instance : TEXCOORD5;
};

void main(ShadowB i)
{
    float n = ttl_noise(i.position.xy);
    float4 fade = instance_data[(i.instance << 4) + 4];
    float a = fade.x - (fade.x >= 0.0 ? n : -n);
    float b = 1.0 - n - max(fade.z, fade.y);
    if (min(b, a) < 0.0)
        discard;
    if (ttl_opacity(i.uv) <= n)
        discard;
}
