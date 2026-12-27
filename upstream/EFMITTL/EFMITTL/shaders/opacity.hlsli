// EFMI TTL: the opacity of the current call at a UV, shared by alpha.hlsl and the shadow shaders.
//
// IniParams[180].x  opacity of the call (alpha)
// IniParams[180].y  1 when the call gave a mask texture (bound at t100), else 0
// IniParams[180].z  channel of the mask: 0 R, 1 G, 2 B, 3 A
// IniParams[180].w  1 to invert the mask (white = transparent), else 0
// With a mask the opacity is alpha * mask(uv). The custom shaders cannot set a plain
// sampler, so the mask is read with Load: bilinear, repeating outside 0..1, from the
// mip level that matches its texel rate (ddx/ddy of the UV).

#include "texture_sampling.hlsli"

Texture1D<float4> IniParams : register(t120);
Texture2D<float4> Mask : register(t100);

float4 ttl_mask_bilinear(float2 uv, uint mip)
{
    uint w, h, levels;
    Mask.GetDimensions(mip, w, h, levels);
    uint2 i0, i1;
    float2 f;
    ttl_bilinear_coordinates(uv, uint2(w, h), i0, i1, f);
    float4 m00 = Mask.Load(int3(i0.x, i0.y, mip));
    float4 m10 = Mask.Load(int3(i1.x, i0.y, mip));
    float4 m01 = Mask.Load(int3(i0.x, i1.y, mip));
    float4 m11 = Mask.Load(int3(i1.x, i1.y, mip));
    return lerp(lerp(m00, m10, f.x), lerp(m01, m11, f.x), f.y);
}

float ttl_mask(float2 uv, uint channel, bool invert)
{
    uint w, h, levels;
    Mask.GetDimensions(0, w, h, levels);
    uint mip = ttl_mip_level(uv, uint2(w, h), levels);
    float4 m = ttl_mask_bilinear(uv, mip);
    float v = channel == 0 ? m.r : channel == 1 ? m.g : channel == 2 ? m.b : m.a;
    return invert ? 1.0 - v : v;
}

float ttl_opacity(float2 uv)
{
    float4 p = IniParams[180];
    float alpha = p.x;
    if (p.y > 0.5)
        alpha *= saturate(ttl_mask(uv, (uint)clamp(p.z, 0.0, 3.0), p.w > 0.5));
    return saturate(alpha);
}

// Interleaved gradient noise in 0..1 per pixel, the same pattern the game's own
// dithered shadow shader (d96d41fe) uses.
float ttl_noise(float2 pixel)
{
    return frac(52.982918 * frac(dot(floor(pixel), float2(0.067111, 0.005837))));
}
