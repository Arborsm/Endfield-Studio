// EFMI TTL: blend every translucent surface of the frame over the scene colour.
//
// t100-t107  colour of the surfaces (RGBA16F: lit colour in RGB, opacity in A), in the
//            order layer 0 front, layer 0 back, layer 1 front, ... layer 3 back
// t108-t115  depth of the same surfaces (D32 read as R32; 0 where nothing was drawn;
//            reversed-Z: larger is nearer)
// t116       scene depth after the forward character pass
// IniParams[180].x  layers in use this frame (1 to 4); the others hold old data
//
// Per pixel the surfaces that exist and are not behind the scene are sorted by depth
// and blended from the farthest to the nearest. The output is the blended colour S
// with T, the part of the scene that still shows through, in alpha; the blend state
// (ONE, SRC_ALPHA) turns that into  scene = S + T * scene.

Texture1D<float4> IniParams : register(t120);

#ifdef VERTEX_SHADER
void main(uint id : SV_VertexID, out float4 position : SV_Position)
{
    float2 p = float2(id == 2 ? 3.0 : -1.0, id == 1 ? 3.0 : -1.0);
    position = float4(p, 0.0, 1.0);
}
#endif

#ifdef PIXEL_SHADER
#define SURFACES 8

Texture2D<float4> SurfaceColor[SURFACES] : register(t100);
Texture2D<float> SurfaceDepth[SURFACES] : register(t108);
Texture2D<float> SceneDepth : register(t116);

float4 main(float4 position : SV_Position) : SV_Target0
{
    int3 p = int3(position.xy, 0);
    float scene = SceneDepth.Load(p);
    uint used = (uint)clamp(IniParams[180].x, 0.0, SURFACES / 2) * 2;

    float depth[SURFACES];
    float4 colour[SURFACES];
    [unroll] for (uint i = 0; i < SURFACES; i++) {
        depth[i] = 0.0;
        colour[i] = 0.0;
        if (i < used) {
            float d = SurfaceDepth[i].Load(p);
            float4 c = SurfaceColor[i].Load(p);
            // present, not behind something opaque, and not fully clear
            if (d > 0.0 && d >= scene && c.a > 0.0) {
                depth[i] = d;
                colour[i] = c;
            }
        }
    }

    // farthest first (smallest depth); empty entries (depth 0, opacity 0) go first
    // and change nothing
    [unroll] for (uint a = 0; a < SURFACES - 1; a++) {
        [unroll] for (uint b = 0; b < SURFACES - 1 - a; b++) {
            if (depth[b] > depth[b + 1]) {
                float d = depth[b]; depth[b] = depth[b + 1]; depth[b + 1] = d;
                float4 c = colour[b]; colour[b] = colour[b + 1]; colour[b + 1] = c;
            }
        }
    }

    float3 blended = 0.0;
    float through = 1.0;
    [unroll] for (uint k = 0; k < SURFACES; k++) {
        float alpha = saturate(colour[k].a);
        blended = alpha * colour[k].rgb + (1.0 - alpha) * blended;
        through *= 1.0 - alpha;
    }
    if (through >= 1.0)
        discard;                         // no translucent surface here
    return float4(blended, through);
}
#endif
