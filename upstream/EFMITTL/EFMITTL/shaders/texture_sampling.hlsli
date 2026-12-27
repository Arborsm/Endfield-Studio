// Repeat UVs and choose one mip from the rate of change in texels per pixel.
uint ttl_mip_level(float2 uv, uint2 size, uint levels)
{
    float2 dx = ddx(uv) * float2(size);
    float2 dy = ddy(uv) * float2(size);
    float rho = max(dot(dx, dx), dot(dy, dy));
    return (uint)clamp(floor(0.5 * log2(max(rho, 1.0))), 0.0, float(max(levels, 1u) - 1));
}

void ttl_bilinear_coordinates(float2 uv, uint2 size, out uint2 i0, out uint2 i1, out float2 weight)
{
    size = max(size, uint2(1, 1));
    float2 texel = frac(uv) * float2(size) - 0.5;
    int2 base = int2(floor(texel));
    weight = texel - float2(base);
    i0 = uint2(base + int2(size)) % size;
    i1 = uint2(base + 1 + int2(size)) % size;
}
