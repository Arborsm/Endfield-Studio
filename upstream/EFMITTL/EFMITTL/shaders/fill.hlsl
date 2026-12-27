// EFMI TTL: fill a target with 1 (the neutral screen-space mask: lit, not occluded).

#ifdef VERTEX_SHADER
void main(uint id : SV_VertexID, out float4 position : SV_Position)
{
    float2 p = float2(id == 2 ? 3.0 : -1.0, id == 1 ? 3.0 : -1.0);
    position = float4(p, 0.0, 1.0);
}
#endif

#ifdef PIXEL_SHADER
float4 main(float4 position : SV_Position) : SV_Target0
{
    return 1.0;
}
#endif
