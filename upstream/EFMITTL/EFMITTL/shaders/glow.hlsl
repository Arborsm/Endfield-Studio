// IniParams[182]: hue turns, saturation shift, value shift, HDR brightness.
// IniParams[183].x: blend mode. SV_Target0.a controls how much of the lit
// destination remains. The RGB write mask protects the layer's opacity.
#include "texture_sampling.hlsli"

Texture2D<float4> GlowMap : register(t100);
Texture1D<float4> IniParams : register(t120);

float4 glow_texel(uint2 coordinate, uint mip)
{
    float4 texel = GlowMap.Load(int3(coordinate, mip));
    float weight = saturate(texel.a);
    return float4(max(texel.rgb, 0.0) * weight, weight);
}

float4 sample_glow(float2 uv)
{
    uint w, h, levels;
    GlowMap.GetDimensions(0, w, h, levels);
    uint mip = ttl_mip_level(uv, uint2(w, h), levels);
    GlowMap.GetDimensions(mip, w, h, levels);

    uint2 i0, i1;
    float2 weight;
    ttl_bilinear_coordinates(uv, uint2(w, h), i0, i1, weight);
    float4 top = lerp(glow_texel(i0, mip), glow_texel(uint2(i1.x, i0.y), mip), weight.x);
    float4 bottom = lerp(glow_texel(uint2(i0.x, i1.y), mip), glow_texel(i1, mip), weight.x);
    return lerp(top, bottom, weight.y);
}

float3 shift_hsv(float3 rgb, float3 shift)
{
    float value = max(rgb.r, max(rgb.g, rgb.b));
    float chroma = value - min(rgb.r, min(rgb.g, rgb.b));
    float hue = 0.0;
    if (chroma > 1e-6) {
        if (value == rgb.r)
            hue = (rgb.g - rgb.b) / chroma;
        else if (value == rgb.g)
            hue = 2.0 + (rgb.b - rgb.r) / chroma;
        else
            hue = 4.0 + (rgb.r - rgb.g) / chroma;
        hue /= 6.0;
    }

    float saturation = value > 1e-6 ? chroma / value : 0.0;
    saturation = max(saturation + shift.y, 0.0);
    value = saturate(value + shift.z);
    float3 phase = frac(hue + shift.x + float3(0.0, 2.0 / 3.0, 1.0 / 3.0));
    float3 hue_colour = saturate(abs(phase * 6.0 - 3.0) - 1.0);
    return max(lerp(1.0, hue_colour, saturation) * value, 0.0);
}

float4 main(float4 position : SV_Position, float2 uv : TEXCOORD0) : SV_Target0
{
    float4 glow = sample_glow(uv);
    if (glow.a <= 0.0)
        discard;

    float4 settings = IniParams[182];
    if (any(settings.xyz != 0.0))
        glow.rgb = shift_hsv(glow.rgb / glow.a, settings.xyz) * glow.a;

    float mode = IniParams[183].x;
    float blend_alpha = mode == 1.0 ? 0.0 : (mode == 2.0 ? 1.0 : glow.a);
    return float4(glow.rgb * settings.w, blend_alpha);
}
