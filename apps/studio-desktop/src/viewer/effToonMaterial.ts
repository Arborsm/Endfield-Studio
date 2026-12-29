/**
 * EFMI toon shading & outline hull for the viewer, ported from nahida-desktop's
 * GPL-3.0 `internal/ui/shaders/model_viewer.hlsl` (efmiToon / efmiRamp /
 * efmiTones / efmiIrradiance / efmiFinish / efmiOutline / efmiOutlineColor),
 * which reconstructs Endfield's HGRP character shaders.
 * AGPL-3.0 compatible; upstream GPL-3.0 attribution retained.
 */
import * as THREE from 'three';

export type ToonRole = 'cloth' | 'skin' | 'face' | 'brow' | 'hair' | 'hairt' | 'eye' | 'fur';

/** Warfarin's material extras store Unity inspector colors in sRGB; shaders receive linear values. */
export function unityColorChannelToLinear(value: number): number {
  if (value <= 0.04045) {
    return value / 12.92;
  }
  if (value < 1) {
    return Math.pow((value + 0.055) / 1.055, 2.4);
  }
  return Math.pow(value, 2.2);
}

function unityColor4ToLinear(color: [number, number, number, number]): [number, number, number, number] {
  return [
    unityColorChannelToLinear(color[0]),
    unityColorChannelToLinear(color[1]),
    unityColorChannelToLinear(color[2]),
    color[3],
  ];
}

export interface EffLighting {
  yaw: number;
  pitch: number;
  bias: number;
  ambient: number;
  strength: number;
  light: [number, number, number];
  skinLight: [number, number, number];
  shadow: [number, number, number];
  skinShadow: [number, number, number];
  rim: Array<{
    position: [number, number, number];
    range: number;
    color: [number, number, number];
    falloff: number;
    width: number;
    albedo: number;
    direction?: [number, number, number];
    cone?: [number, number];
  }>;
}

export interface EffShadingConfig {
  toonEnabled: boolean;
  outlineEnabled: boolean;
  litOutlines: boolean;
  overlayShadows: boolean;
  outlineWidth: number;
  outlineBrightness: number;
  toneMapping: boolean;
  exposure: number;
  saturationLift: boolean;
  useRamp: boolean;
  useLightMap: boolean;
  useNormalMap: boolean;
  useHairHighlight: boolean;
  eyeThroughHair: boolean;
  useSdf: boolean;
  specularEnabled: boolean;
  specularStrength: number;
  useEmission: boolean;
  emissionStrength: number;
  rimEnabled: boolean;
  rimStrength: number;
  brightness: number;
  shadowBrightness: number;
  softness: number;
  lightArea: number;
  ambient: number;
  strength: number;
  lockLight: boolean;
  lightYaw: number;
  lightPitch: number;
  wireframe: boolean;
  maxTextureSize: number;
}

export const DEFAULT_SHADING_CONFIG: EffShadingConfig = {
  toonEnabled: true,
  outlineEnabled: true,
  litOutlines: true,
  overlayShadows: true,
  outlineWidth: 0.28,
  outlineBrightness: 0.4,
  toneMapping: true,
  exposure: 1.0,
  saturationLift: true,
  useRamp: true,
  useLightMap: true,
  useNormalMap: true,
  useHairHighlight: true,
  eyeThroughHair: true,
  useSdf: true,
  specularEnabled: true,
  specularStrength: 1.0,
  useEmission: true,
  emissionStrength: 1.0,
  rimEnabled: true,
  rimStrength: 0.85,
  brightness: 2.0,
  shadowBrightness: 0.55,
  softness: 0.02,
  lightArea: 0.4,
  ambient: 0.54,
  strength: 1.05,
  lockLight: false,
  lightYaw: -19,
  lightPitch: 32,
  wireframe: false,
  maxTextureSize: 0,
};

/** Default liino lighting fallback from nahida efmi_lighting.json (GPL-3.0). */
export const LIINO_LIGHTING: EffLighting = {
  yaw: -19,
  pitch: 32,
  bias: -0.1,
  ambient: 0.54,
  strength: 1.1,
  light: [1, 1, 1],
  skinLight: [1, 0.8924, 0.8887],
  shadow: [0.8491, 0.8958, 1.1509],
  skinShadow: [1.2604, 0.7396, 0.7396],
  rim: [
    { position: [0.2245, 1.4672, 0.0962], range: 0.1216, color: [13, 12.1394, 9.5693], falloff: -1, width: 0.35, albedo: 1 },
    { position: [0.7032, 1.6823, -0.0555], range: 0.76, color: [12, 10.6884, 8.3256], falloff: -1, width: 0.35, albedo: 0.8, direction: [-0.6477, -0.7187, -0.2529], cone: [111.7754, 104.4048] },
  ],
};

const vertexShader = /* glsl */ `
#include <common>
#include <shadowmap_pars_vertex>
#include <skinning_pars_vertex>
#include <morphtarget_pars_vertex>

attribute vec2 uv1;
attribute vec4 tangent;

varying vec3 vWorldPos;
varying vec3 vNormal;
varying vec3 vViewNormal;
varying vec3 vWorldTangent;
varying float vTangentSign;
varying vec2 vUv;
varying vec2 vUv1;
varying vec3 vMeshOrigin;

void main() {
    vUv = uv;
    vUv1 = uv1;
    #include <skinbase_vertex>
    #include <begin_vertex>
    #include <beginnormal_vertex>
    #include <morphtarget_vertex>
    #include <skinning_vertex>
    #include <skinnormal_vertex>
    vec4 worldPos = modelMatrix * vec4(transformed, 1.0);
    vWorldPos = worldPos.xyz;
    vec3 wNrm = normalize(mat3(modelMatrix) * objectNormal);
    vNormal = wNrm;
    vViewNormal = normalize(mat3(viewMatrix) * wNrm);
    vec4 worldPosition = worldPos;
    vec3 transformedNormal = vViewNormal;
    #include <shadowmap_vertex>
    vec3 objTan = tangent.xyz;
    #ifdef USE_SKINNING
        objTan = (boneMatX * vec4(objTan, 0.0) * skinWeight.x
                + boneMatY * vec4(objTan, 0.0) * skinWeight.y
                + boneMatZ * vec4(objTan, 0.0) * skinWeight.z
                + boneMatW * vec4(objTan, 0.0) * skinWeight.w).xyz;
    #endif
    float tLen = dot(objTan, objTan);
    vec3 worldT = mat3(modelMatrix) * objTan;
    worldT -= wNrm * dot(wNrm, worldT);
    vWorldTangent = tLen > 1e-8 ? worldT * inversesqrt(max(dot(worldT, worldT), 1e-12)) : vec3(0.0);
    vTangentSign = tangent.w;
    vMeshOrigin = (modelMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
    gl_Position = projectionMatrix * viewMatrix * worldPos;
}
`;

// Display transform measured on the character and outline programs of the Ardelia viewer.
const toonDisplayCurve = /* glsl */ `
vec3 toonDisplayTone(vec3 rgb) {
    const vec3 luma = vec3(0.272229, 0.674082, 0.053689);
    const mat3 toAP1 = mat3(
        0.613192, 0.070206, 0.020619,
        0.339512, 0.916336, 0.109568,
        0.047366, 0.013450, 0.869606
    );
    const mat3 toDisplay = mat3(
        1.705052, -0.130257, -0.024003,
        -0.621791, 1.140803, -0.128969,
        -0.083259, -0.010548, 1.152972
    );
    vec3 ap1 = max(toAP1 * rgb, 0.0);
    ap1 *= mix(0.895, 1.0, smoothstep(0.0, 0.3, dot(ap1, luma)));
    ap1 = max(mix(vec3(dot(luma, ap1)), ap1, 1.08), 0.0);
    vec3 film = min(ap1 * (2.785085 * ap1 + 0.107772) /
                    (ap1 * (2.936045 * ap1 + 0.887122) + 0.806889), 1.0);
    vec3 display = toDisplay * mix(vec3(dot(luma, film)), film, 0.93);
    float peak = max(max(display.r, display.g), max(display.b, 1e-5));
    vec3 highlight = clamp(display / peak, 0.0, 1.0);
    return clamp(mix(display, highlight, clamp((dot(luma, ap1) - 0.5) / 1.5, 0.0, 1.0)), 0.0, 1.0);
}
`;

const fragmentShader = /* glsl */ `
#include <common>

#include <packing>
#include <shadowmap_pars_fragment>
uniform bool receiveShadow;
#include <shadowmask_pars_fragment>

uniform sampler2D diffuseMap;
uniform sampler2D rampMap;
uniform sampler2D lightMap;
uniform sampler2D normalMap;
uniform sampler2D furMap;
uniform sampler2D sdfMap;
uniform sampler2D materialMap;
uniform sampler2D highlightMap;
uniform sampler2D emissionMap;
uniform sampler2D shadowLutMap;
uniform float shadowLutSize;
uniform float shadowLutInvertV;
uniform sampler2D specRampMap;
uniform sampler2D lineMap;
uniform sampler2D matcapMap;

uniform float useToon;
uniform float useDiffuse;
uniform float diffuseSrgb;
uniform float useRamp;
uniform float useLightMap;
uniform float useNormalMap;
uniform float useFurMap;
uniform float furMix;
uniform float useHairHighlight;
uniform float useSdf;
uniform float useMaterialMap;
uniform float useHighlightMap;
uniform float useEmission;
uniform float emissionStrength;
uniform vec3 emissionColor;
uniform float emissionBrightness;
uniform vec3 workshopRimColor;
uniform float workshopRimAmount;
uniform float workshopRimPow;
uniform float useShadowLut;
uniform float useSpecRamp;
uniform float useLineMap;
uniform vec4 lineMapST;
uniform float useMatcap;
uniform float alphaTestCutoff;
uniform float roleOpacity;
uniform bool blendDiffuseAlpha;
uniform vec4 baseColor;
uniform float useAvatarCustomize;
uniform vec4 customizeBaseColor;
uniform vec4 customizeBaseTintColor;
uniform vec4 customizeAddTintColor;
uniform vec4 hairBaseTintColor;
uniform vec4 hairAddTintColor;
uniform float bumpScale;
uniform float matShadowBrightness;
uniform float matShadowSaturation;
uniform float matSpecular;
uniform float specRampIridescence;
uniform float matMetallic;
uniform float matSmoothness;
uniform float metallicOverride;
uniform float smoothnessOverride;
#ifdef CLEAR_COAT
uniform sampler2D clearCoatMaskMap;
uniform float useClearCoatMask;
uniform float clearCoatSmoothness;
uniform float clearCoatMetallic;
uniform float clearCoatNormalMode;
uniform vec3 clearCoatColor;
#endif
uniform vec3 sdfRimColor;
#ifdef SILK_STOCKINGS
uniform vec4 stockingColor;
uniform vec3 stockingDryColor;
uniform vec2 stockingRange;
uniform float stockingFalloff;
#endif
uniform vec3 eyeHighlightColor;
uniform vec3 eyeScatteringColor;
uniform vec4 eyeMatcapColor;
uniform float eyeMatcapScale;
#ifdef HAIR_SHINE
uniform mat3 hairHeadBasis;
uniform vec4 hairAnisotropy; // primary shift, secondary shift, intensity, view falloff
uniform vec4 hairSecondary; // linear colour and lobe exponent
uniform float hairDirectionX;
uniform vec4 hairLine; // texture/procedural mix, repetition, shift, intensity
uniform vec2 hairLineShape; // exponent and shadow saturation
#endif
#ifdef SPLIT_HAIR_NORMAL
uniform sampler2D splitNormalMap;
uniform float specBumpScale;
#endif
uniform float useToneMapping;
uniform float exposure;
uniform float useSaturationLift;

uniform float roleFace;
uniform float roleSkin;
uniform float roleHair;
uniform float roleHairt;
uniform float roleEye;

uniform vec3 lightDir;
uniform vec3 lightColor;
uniform vec3 shadowTint;
uniform vec3 skinLightColor;
uniform vec3 skinShadowTint;
uniform float skinLightAmb;

uniform float efmiBrightness;
uniform float efmiShadowBrightness;
uniform float efmiSoftness;
uniform float efmiLightArea;
uniform float efmiSpecular;
uniform float efmiRimStrength;

uniform float rimCount;
uniform vec4 rimPos[3];
uniform vec4 rimColor[3];
uniform vec4 rimDir[3];
uniform vec4 rimCone[3];
uniform vec3 faceForward;
uniform vec3 faceRight;

varying vec3 vWorldPos;
varying vec3 vNormal;
varying vec3 vViewNormal;
varying vec3 vWorldTangent;
varying float vTangentSign;
varying vec2 vUv;
varying vec2 vUv1;
varying vec3 vMeshOrigin;

float efmiLuma(vec3 c) { return dot(c, vec3(0.212673, 0.715152, 0.072175)); }

vec3 srgbToLinear3(vec3 c) {
    vec3 lo = c / 12.92;
    vec3 hi = pow(max((c + 0.055) / 1.055, vec3(0.0)), vec3(2.4));
    return mix(lo, hi, step(vec3(0.04045), c));
}

vec3 linearToSrgb3(vec3 c) {
    vec3 clamped = clamp(c, vec3(0.0), vec3(1.0));
    vec3 lo = clamped * 12.92;
    vec3 hi = 1.055 * pow(max(clamped, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055;
    return mix(lo, hi, step(vec3(0.0031308), clamped));
}

${toonDisplayCurve}

vec3 finishDisplay(vec3 hdrLinear) {
    vec3 outCol = hdrLinear * exposure;
    if (useToneMapping > 0.5) {
        outCol = toonDisplayTone(outCol);
    }
    return linearToSrgb3(outCol);
}

vec3 sampleShadowLut3D(vec3 srgbCol) {
    float n = shadowLutSize;
    vec3 c = clamp(srgbCol, vec3(0.0), vec3(1.0)) * (n - 1.0);
    float b0 = floor(c.b);
    float b1 = min(b0 + 1.0, n - 1.0);
    float bf = c.b - b0;
    float u0 = (b0 * n + c.r + 0.5) / (n * n);
    float u1 = (b1 * n + c.r + 0.5) / (n * n);
    float vCoord = (c.g + 0.5) / n;
    if (shadowLutInvertV > 0.5) vCoord = 1.0 - vCoord;
    vec3 s0 = texture2D(shadowLutMap, vec2(u0, vCoord)).rgb;
    vec3 s1 = texture2D(shadowLutMap, vec2(u1, vCoord)).rgb;
    return srgbToLinear3(mix(s0, s1, bf));
}

vec3 perturbNormalArb(vec3 n, float faceSign, vec3 worldPos, vec2 uv, vec3 mapN) {
    vec3 q0 = dFdx(worldPos);
    vec3 q1 = dFdy(worldPos);
    vec2 st0 = dFdx(uv);
    vec2 st1 = dFdy(uv);
    vec3 q1perp = cross(q1, n);
    vec3 q0perp = cross(n, q0);
    vec3 t = q1perp * st0.x + q0perp * st1.x;
    vec3 b = q1perp * st0.y + q0perp * st1.y;
    float det = max(dot(t, t), dot(b, b));
    float scale = det <= 1e-12 ? 0.0 : inversesqrt(det) * faceSign;
    return normalize(t * (mapN.x * scale) + b * (mapN.y * scale) + n * mapN.z);
}

vec3 mappedNormal(vec2 packedXY, float scale, vec3 normal) {
    vec2 xy = 2.0 * packedXY - 1.0;
    float z = sqrt(max(1.0 - dot(xy, xy), 0.0));
    if (dot(vWorldTangent, vWorldTangent) > 1e-6) {
        vec3 bitangent = cross(normal, vWorldTangent) * vTangentSign;
        return normalize((vWorldTangent * xy.x + bitangent * xy.y) * scale + normal * z);
    }
    // Meshes without authored tangents use the derivative frame of the bottom-up EFF UVs.
    return perturbNormalArb(normal, 1.0, vWorldPos, vUv, vec3(xy.x * scale, -xy.y * scale, z));
}

vec4 efmiRamp(float cosine, float hair) {
    float x = clamp(cosine, -1.0, 1.0);
    float u = x * 0.5 + 0.5;
    if (useRamp > 0.5) {
        return texture2D(rampMap, vec2(clamp(u, 0.002, 0.998), 0.5));
    }
    if (hair > 0.5) {
        float y = clamp((x - 0.25) / 0.75, 0.0, 1.0);
        return vec4(1.0, 1.0, 1.0, y * y * (3.0 - 2.0 * y));
    }
    return vec4(1.0, 1.0, 1.0, smoothstep(0.5 - efmiSoftness - 0.001, 0.5 + efmiSoftness + 0.001, u));
}

vec3 efmiRampTint(vec3 color, vec3 ramp) {
    float chroma = max(ramp.r, max(ramp.g, ramp.b)) - min(ramp.r, min(ramp.g, ramp.b));
    vec3 tinted = color * mix(vec3(1.0), ramp, chroma);
    return tinted * clamp(efmiLuma(color) / max(efmiLuma(tinted), 0.001), 0.0, 1.5);
}

vec3 efmiShadowBase(vec3 albedo) {
    if (useShadowLut > 0.5) return sampleShadowLut3D(linearToSrgb3(albedo));
    vec3 color = albedo * matShadowBrightness;
    return max(mix(vec3(efmiLuma(color)), color, matShadowSaturation), 0.0);
}

vec3 efmiIrradiance(vec3 n, float lit, float skin) {
    vec3 light = skin > 0.5 ? skinLightColor : lightColor;
    vec3 shadowTintC = skin > 0.5 ? skinShadowTint : shadowTint;
    float sky = skin > 0.5 ? 0.725 : clamp(n.y + 0.15, 0.0, 1.0) * 1.5 + 0.5;
    vec3 mainL = light * efmiBrightness;
    return mix(shadowTintC, vec3(1.0), lit) * sky * 0.2877 * light + mix(vec3(efmiLuma(mainL)), mainL, lit);
}

float efmiFaceLighting(vec3 light, vec2 uv, vec3 forward, vec3 right) {
    vec2 local = vec2(dot(light, right), dot(light, forward));
    local /= max(length(local), 0.0001);
    if (useSdf < 0.5) return local.y;
    vec2 mirrored = vec2(local.x < 0.0 ? uv.x : 1.0 - uv.x, uv.y);
    vec2 sdf = texture2D(sdfMap, mirrored).rg;
    float threshold = clamp(0.5 - 0.5 * local.y, 0.001, 0.999);
    float covered = smoothstep(max(2.0 * threshold - 1.0, 0.0), min(2.0 * threshold, 1.0), 0.5 * (sdf.r + sdf.g));
    return 2.0 * covered - 1.0 + max(local.y, 0.0);
}

vec3 efmiFinish(vec3 color, vec3 albedo, vec3 n, vec3 v, vec3 worldPos,
                vec3 rimNormal, float faceRim, float faceMask, float hair, float eye) {
    if (useSaturationLift > 0.5 && (useRamp > 0.5 || hair > 0.5 || eye > 0.5)) {
        float luma = efmiLuma(color);
        float vivid = clamp(luma - 0.5, 0.0, 0.5);
        color = vec3(luma) + (color - vec3(luma)) * (vivid * vivid + 1.0);
    }
    if (eye > 0.5 || efmiRimStrength <= 0.0) return color;
    vec3 cameraBack = -normalize(v);
    float grazing = 1.0 - abs(dot(n, v));

    for (int i = 0; i < 3; i++) {
        if (float(i) >= rimCount) break;
        vec4 position = rimPos[i];
        vec4 light = rimColor[i];
        vec4 direction = rimDir[i];
        vec4 cone = rimCone[i];
        vec3 toLight = position.xyz - worldPos;
        float distanceSquared = max(dot(toLight, toLight), 1e-8);
        toLight *= inversesqrt(distanceSquared);
        float t = distanceSquared * position.w * position.w;
        float attenuation = light.w < 0.0
            ? pow(clamp(1.0 - t * t, 0.0, 1.0), 2.0) / (distanceSquared + 1.0)
            : pow(clamp(1.0 - t, 0.0, 1.0), light.w);
        if (cone.y > 0.0) attenuation *= pow(clamp((dot(toLight, -direction.xyz) - cone.x) * cone.y, 0.0, 1.0), 2.0);
        if (attenuation <= 0.0001) continue;

        vec3 screen = toLight - cameraBack * dot(toLight, cameraBack);
        float lengthSquared = dot(screen, screen);
        float side = lengthSquared > 1e-10 ? clamp(dot(n, screen * inversesqrt(lengthSquared)), 0.0, 1.0) : 0.0;
        float width = direction.w;
        float band = smoothstep(0.8 - 0.6 * width, 0.9 - 0.4 * width, grazing);
        if (roleSkin > 0.5) {
            band = mix(band, faceMask, clamp(10.0 * width - 3.0, 0.0, 1.0)) * faceRim;
        }
        float facing = clamp(dot(rimNormal, toLight) + 1.0, 0.0, 1.0);
        color += attenuation * band * light.rgb * side * facing *
                 mix(vec3(0.5), albedo * 0.96, vec3(cone.z)) * efmiRimStrength;
    }
    return color;
}

#ifdef HAIR_SHINE
float strandLobe(vec3 strand, vec3 halfDirection, float exponent) {
    float cosine = dot(strand, halfDirection);
    return pow(max(sqrt(max(0.0, 1.0 - cosine * cosine)), 1e-4), exponent);
}

vec3 shadeHair(vec3 color, vec3 normal, vec3 view, vec3 light, vec4 mask, vec3 irradiance) {
    vec3 right = normalize(hairHeadBasis[0]);
    vec3 up = normalize(hairHeadBasis[1]);
    vec3 forward = normalize(hairHeadBasis[2]);
    vec3 comb = normalize(right * hairDirectionX + up);
    vec3 strand = cross(normal, cross(normal, comb));
    if (dot(vWorldTangent, vWorldTangent) > 1e-6) {
        strand = cross(normal, mix(cross(normal, comb), -vWorldTangent, mask.r))
               * mix(1.0, -vTangentSign, mask.r);
    }
    vec2 normalXZ = vec2(dot(normal, right), dot(normal, forward));
    vec2 viewXZ = vec2(dot(view, right), dot(view, forward));
    float azimuth = dot(normalXZ, viewXZ) * inversesqrt(max(dot(normalXZ,normalXZ)*dot(viewXZ,viewXZ), 1e-16));
    float facing = pow(clamp(azimuth, 0.0, 1.0), hairAnisotropy.w);
    vec3 projectedView = right*dot(view,right) + up*light.y + forward*dot(view,forward);
    vec3 halfDirection = normalize(normalize(2.0*projectedView + light) + view);
    vec3 primary = normalize(normal*(2.0*hairAnisotropy.x - 1.0) + strand);
    float band = clamp(mask.g * strandLobe(primary,halfDirection,200.0), 0.0, 1.0);
    float rampV = dot(primary,halfDirection)>0.0 ? facing*facing : 0.0;
    vec3 primaryColor = useSpecRamp > 0.5
        ? texture2D(specRampMap,clamp(vec2(band,rampV),0.002,0.998)).rgb : vec3(1.0);
    primaryColor *= band * facing;
    float peak = max(primaryColor.r,max(primaryColor.g,primaryColor.b));
    if (useLineMap > 0.5) {
        float line = texture2D(lineMap, vUv*lineMapST.xy + lineMapST.zw).r;
        float stripes = ceil(max(fract(vUv.x*hairLine.y)-0.5,0.0));
        float lineValue = mix(1.0, mix(stripes,1.0-line,hairLine.x),hairLine.w);
        vec3 lineStrand = normalize(normal*(2.0*hairLine.z-1.0) + strand);
        float value = 1.0 + mask.g*strandLobe(lineStrand,halfDirection,hairLineShape.x)*(mix(lineValue,1.0,peak)-1.0);
        color *= value;
        color = mix(vec3(efmiLuma(color)),color,mix(hairLineShape.y,1.0,value));
    }
    vec3 secondary = normalize(normal*(2.0*hairAnisotropy.y-1.0) + strand);
    vec3 secondaryColor = mask.a * hairSecondary.rgb * strandLobe(secondary,halfDirection,hairSecondary.a) * facing*(1.0-peak);
    return color + irradiance*(primaryColor*(0.2*mask.g*hairAnisotropy.z) + secondaryColor)*efmiSpecular;
}
#endif

void main() {
    float faceSign = gl_FrontFacing ? 1.0 : -1.0;
    vec3 geometryNormal = normalize(vNormal) * faceSign;
    vec3 n = normalize(vNormal);
    vec3 shineNormal = geometryNormal;
    #ifdef SPLIT_HAIR_NORMAL
        if (useNormalMap > 0.5) {
            vec4 split = texture2D(splitNormalMap, vUv);
            shineNormal = mappedNormal(split.ba, specBumpScale, n);
            n = mappedNormal(split.rg, bumpScale, n);
        }
    #endif
    #ifdef SURFACE_NORMAL
        if (useNormalMap > 0.5) {
            vec4 texel = texture2D(normalMap, vUv);
            n = mappedNormal(vec2(texel.r * texel.a, texel.g), bumpScale, n);
        }
    #endif
    n *= faceSign;
    #ifndef SPLIT_HAIR_NORMAL
        shineNormal = n;
    #endif

    vec3 v = normalize(cameraPosition - vWorldPos);
    vec3 l = normalize(lightDir);

    vec4 c = useDiffuse > 0.5 ? texture2D(diffuseMap, vUv) : vec4(1.0);
    if (alphaTestCutoff > 0.0 && c.a < alphaTestCutoff) {
        discard;
    }

    float diffuseAlpha = c.a;
    vec3 albedo = useDiffuse > 0.5 ? (diffuseSrgb > 0.5 ? srgbToLinear3(c.rgb) : c.rgb) : vec3(0.75);
    if (useAvatarCustomize > 0.5) {
        // NPC customization textures are not albedo atlases. R carries the
        // grayscale detail/ambient occlusion; G and B select the base-tint and
        // add-tint regions. Hair uses the same detail texture with hair tint
        // colours instead of region masks.
        vec3 detail = srgbToLinear3(vec3(c.r));
        if (roleHair > 0.5 || roleHairt > 0.5) {
            vec3 hairTint = mix(hairAddTintColor.rgb, hairBaseTintColor.rgb, clamp(c.r * 1.35, 0.0, 1.0));
            albedo = detail * hairTint;
        } else {
            vec3 tint = mix(customizeBaseColor.rgb, customizeBaseTintColor.rgb, clamp(c.g, 0.0, 1.0));
            tint = mix(tint, customizeAddTintColor.rgb, clamp(c.b, 0.0, 1.0));
            albedo = detail * tint;
        }
    }
    albedo *= baseColor.rgb;
    if (useFurMap > 0.5) {
        vec3 furTex = srgbToLinear3(texture2D(furMap, vUv).rgb);
        vec3 furScreen = vec3(1.0) - (vec3(1.0) - albedo) * (vec3(1.0) - furTex);
        albedo = mix(albedo, furScreen, clamp(furMix, 0.0, 1.0));
    }

    if (useToon < 0.5) {
        float halfLambert = dot(n, l) * 0.5 + 0.5;
        vec3 flatLit = albedo * mix(0.45, 1.12, halfLambert);
        gl_FragColor = vec4(finishDisplay(flatLit), roleOpacity);
        return;
    }

    float face = roleFace;
    float skin = roleSkin;
    float hair = roleHair;
    float eye = roleEye;
    vec4 packedMap = useLightMap > 0.5 ? texture2D(lightMap, vUv) : vec4(matMetallic, 1.0, 1.0, matSmoothness);
    if (metallicOverride >= 0.0) packedMap.r = clamp(metallicOverride, 0.0, 1.0);
    if (smoothnessOverride >= 0.0) packedMap.a = clamp(smoothnessOverride, 0.0, 1.0);
    float occlusion = roleEye > 0.5 ? 1.0 : getShadowMask();
    float rangeBias = -efmiLightArea;
    float surfaceCosine = dot(n, l) + rangeBias;
    vec3 cameraBackAxis = vec3(viewMatrix[0][2], viewMatrix[1][2], viewMatrix[2][2]);
    float cameraFacing = efmiRamp(dot(n, cameraBackAxis), hair).a * packedMap.b * occlusion;
    float viewCosine = clamp(dot(n, v), 0.0, 1.0);
    float faceRim = 0.0;
    float faceRimMask = 0.0;
    float maskCoverage = skin > 0.5 ? diffuseAlpha : packedMap.b;
    vec3 litTone = albedo;
    vec2 irisDisk = fract(vUv) * 2.0 - 1.0;
    float irisCoverage = step(dot(irisDisk, irisDisk), 1.0);
    if (eye > 0.5) {
        // The iris atlas stores its scattering mask in A. The separately
        // skinned catchlight vertices occupy the corners outside the iris disc.
        litTone *= mix(eyeHighlightColor, vec3(1.0), irisCoverage)
                 * mix(vec3(1.0), eyeScatteringColor, diffuseAlpha);
    }
    vec3 right = vec3(0.0);
    float edge = 1.0;

    if (face > 0.5) {
        vec3 forward = normalize(faceForward);
        right = normalize(faceRight);
        vec4 mask = useMaterialMap > 0.5 ? texture2D(materialMap, vUv) : vec4(1.0, 0.0, 1.0, 0.0);
        edge = mask.g;
        surfaceCosine = mix(efmiFaceLighting(l, vUv, forward, right), surfaceCosine, edge);
        vec2 cameraHead = vec2(dot(-v, right), dot(-v, forward));
        float facing = cameraHead.y / max(length(cameraHead), 0.0001);
        occlusion = mix(1.0, occlusion, max(mask.b * smoothstep(0.0, 1.0, 1.5 - 2.0 * facing), edge));
        cameraFacing = diffuseAlpha * mix(1.0, occlusion, edge);
        float edgeTint = mask.r * mix(0.7, 0.3, mask.b) * mix(clamp(facing + 0.5, 0.0, 1.0), 1.0, edge);
        litTone *= mix(vec3(1.0), sdfRimColor, clamp(0.85 * (1.0 - viewCosine) * edgeTint, 0.0, 1.0));
        faceRim = smoothstep(0.9, 1.0, abs(facing));
        faceRimMask = mask.a;
    } else if (skin > 0.5) {
        cameraFacing = diffuseAlpha * occlusion;
    }

    vec4 ramp = efmiRamp(surfaceCosine, hair);
    float lit = min(ramp.a, min(maskCoverage, occlusion));

    vec3 shadowBase = efmiShadowBase(albedo);
    #ifdef SILK_STOCKINGS
        // Albedo alpha controls the angle response of the dyed weave.
        float power = 2.0 * clamp(diffuseAlpha * baseColor.a + 1.0 - stockingColor.a, 0.0, 1.0);
        float amount = mix(stockingRange.x, stockingRange.y, min(pow(1.05 - viewCosine, power), 1.0));
        litTone = mix(litTone * stockingDryColor, stockingColor.rgb, amount);
        shadowBase = mix(shadowBase * stockingDryColor, stockingColor.rgb, amount);
        albedo = litTone;
    #endif
    vec3 shadowTone = shadowBase * (0.96 * skinLightAmb * efmiShadowBrightness / 0.55);
    vec3 deepTone = shadowTone * 0.65;
    if (useShadowLut < 0.5) deepTone = mix(vec3(efmiLuma(deepTone)), deepTone, 1.2);
    vec3 surface = mix(deepTone, shadowTone, clamp(ramp.a + cameraFacing, 0.0, 1.0));
    surface = efmiRampTint(mix(surface, litTone * 0.96, lit), ramp.rgb);
    vec3 irradiance = efmiIrradiance(n, lit, skin);
    vec3 toon = surface * irradiance;
    vec3 highlightLight = irradiance * mix(skinLightAmb, 1.0, lit) * (0.5 + 0.5 * lit);

    if (face > 0.5 && useHighlightMap > 0.5) {
        vec2 highlightUV = vUv + vec2(-dot(v, right) * 0.03, 0.0);
        toon += texture2D(highlightMap, highlightUV).rgb * highlightLight;
    }

    if (eye > 0.5) {
        if (useMatcap > 0.5 && irisCoverage > 0.5) {
            vec3 dome = vec3(-irisDisk * eyeMatcapScale, sqrt(max(0.0, 1.0 - dot(irisDisk, irisDisk))));
            vec3 worldN = perturbNormalArb(geometryNormal, faceSign, vWorldPos, vUv, dome);
            vec2 matUv = (mat3(viewMatrix) * worldN).xy * 0.5 + 0.5;
            vec4 sampleColor = texture2D(matcapMap, matUv);
            vec3 reflection = srgbToLinear3(sampleColor.rgb) * eyeMatcapColor.a
                            + sampleColor.a * eyeMatcapColor.rgb;
            toon += reflection * highlightLight;
        }
    } else if (hair > 0.5) {
        #ifdef HAIR_SHINE
            vec4 hairMask = useLightMap > 0.5 ? packedMap : vec4(1.0);
            if (metallicOverride >= 0.0) hairMask.r = clamp(metallicOverride, 0.0, 1.0);
            if (smoothnessOverride >= 0.0) hairMask.a = clamp(smoothnessOverride, 0.0, 1.0);
            if (useHairHighlight > 0.5) toon = shadeHair(toon,shineNormal,v,l,
                hairMask,highlightLight);
        #endif
    } else {
        float roughness = 1.0 - packedMap.a;
        #ifdef SILK_STOCKINGS
            // Preview width independently of specular intensity. Non-positive falloff
            // (all official silk materials ship with _SilkStockingsSpecularFalloff=0)
            // stays neutral instead of collapsing roughness to 0.05.
            if (stockingFalloff > 0.0) {
                roughness *= clamp(stockingFalloff, 0.05, 1.0);
            }
        #endif
        float alpha = max(roughness * roughness, 0.007812);
        float alphaSquared = alpha * alpha;
        vec3 cameraBack = cameraBackAxis;
        vec3 specularHalf = normalize(l + 2.0 * normalize(vec3(cameraBack.x, l.y, cameraBack.z)) + 3.0 * v);
        float halfCosine = dot(n, specularHalf);
        float distribution = halfCosine * halfCosine * (alphaSquared - 1.0) + 1.0;
        distribution *= distribution;
        distribution = distribution != alphaSquared ? alphaSquared / distribution : 1.0;
        vec3 reflectance = mix(vec3(0.04 * packedMap.g * edge), albedo, vec3(packedMap.r));
        float specular = clamp(distribution * 0.5 / (2.0 * viewCosine + alpha + 0.0001) - 0.000061, 0.0, 20.0);
        if (useSpecRamp > 0.5) {
            float u = mix(distribution * (alphaSquared + 0.0001), viewCosine * viewCosine, specRampIridescence);
            reflectance *= srgbToLinear3(texture2D(specRampMap, vec2(u, roughness * (1.0-packedMap.r))).rgb);
        }
        toon += highlightLight * specular * reflectance * efmiSpecular * matSpecular;
    }
    #ifdef CLEAR_COAT
        // Clear coat preview: a second, smoother specular lobe on top of the
        // authored toon response. _ClearCoat is a strict gate upstream, and
        // the mask is optional (official liino cloth relies on an unmasked coat).
        float coatMask = useClearCoatMask > 0.5 ? texture2D(clearCoatMaskMap, vUv).r : 1.0;
        float coatSmooth = clamp(clearCoatSmoothness, 0.0, 1.0);
        float coatAlpha = max((1.0 - coatSmooth) * (1.0 - coatSmooth), 0.0025);
        float coatAlphaSq = coatAlpha * coatAlpha;
        vec3 coatHalf = normalize(l + v);
        vec3 coatNormal = clearCoatNormalMode > 0.5 ? n : geometryNormal;
        float coatView = clamp(dot(coatNormal, v), 0.0, 1.0);
        float coatCos = clamp(dot(coatNormal, coatHalf), 0.0, 1.0);
        float coatDistribution = coatCos * coatCos * (coatAlphaSq - 1.0) + 1.0;
        coatDistribution *= coatDistribution;
        coatDistribution = coatAlphaSq / max(coatDistribution, 1e-8);
        float coatSpecular = min(20.0, coatDistribution * 0.25 / (coatView + coatAlpha + 0.0001));
        float coatFresnel = 0.04 + 0.96 * pow(1.0 - coatView, 5.0);
        vec3 coatTint = clearCoatColor * mix(vec3(1.0), albedo, clamp(clearCoatMetallic, 0.0, 1.0) * 0.5);
        toon += highlightLight * coatSpecular * coatFresnel * coatTint * coatMask * efmiSpecular;
    #endif

    vec3 radial = vWorldPos - vMeshOrigin;
    radial.y = 0.000061;
    toon = efmiFinish(toon, albedo, n, v, vWorldPos,
                      skin > 0.5 ? n : normalize(radial), faceRim, faceRimMask, hair, eye);

    if (useEmission > 0.5) {
        vec3 emissive = srgbToLinear3(texture2D(emissionMap, vUv).rgb);
        toon += emissive * emissionColor * max(emissionBrightness, 0.0) * emissionStrength;
    }
    if (workshopRimAmount > 0.001) {
        float wfFresnel = pow(1.0 - clamp(dot(normalize(n), normalize(v)), 0.0, 1.0), max(workshopRimPow, 0.25));
        toon += workshopRimColor * wfFresnel * workshopRimAmount * 0.35;
    }

    // Opaque EFF albedo alpha carries lighting/iris masks. Passing it to the
    // transparent WebGL canvas lets the page background bleed through the eyes and skin.
    // Transparent hairt uses the authored diffuse alpha directly so non-bangs hair (alpha=1)
    // stays fully opaque while front bangs blend over the stenciled eye/brow cutout.
    float outAlpha = roleOpacity;
    if (blendDiffuseAlpha) {
        outAlpha *= diffuseAlpha;
    }
    gl_FragColor = vec4(finishDisplay(toon), outAlpha);
}
`;

const outlineVertexShader = /* glsl */ `
#include <common>
#include <skinning_pars_vertex>
#include <morphtarget_pars_vertex>

attribute vec3 aOutlineNormal;

uniform sampler2D outlineMaskMap;
uniform float useOutlineMask;
uniform float outlineWidth;
uniform vec2 viewport;
uniform float roleFace;

varying vec2 vUv;
varying vec3 vWorldNormal;
varying vec3 vWorldPos;
varying vec3 vMeshOrigin;

void main() {
    vUv = uv;
    #include <skinbase_vertex>
    #include <begin_vertex>
    vec3 objectNormal = aOutlineNormal;
    #include <morphtarget_vertex>
    #include <skinning_vertex>
    #include <skinnormal_vertex>

    vec4 worldPos = modelMatrix * vec4(transformed, 1.0);
    vWorldPos = worldPos.xyz;
    vWorldNormal = normalize(mat3(modelMatrix) * objectNormal);
    vMeshOrigin = (modelMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;

    vec4 viewPos = viewMatrix * worldPos;
    vec4 clipPos = projectionMatrix * viewPos;

    vec3 viewOutlineN = mat3(viewMatrix) * vWorldNormal;
    vec2 direction = (projectionMatrix * vec4(viewOutlineN, 0.0)).xy;
    float dirSq = dot(direction, direction);
    if (dirSq > 0.000001) {
        vec2 res = max(viewport, vec2(1.0));
        direction *= inversesqrt(dirSq);
        direction.x *= res.y / res.x;
        float halfFov = atan(1.0 / max(abs(projectionMatrix[1][1]), 0.001));
        float w = clipPos.w;
        float maskScale = useOutlineMask > 0.5 ? texture2D(outlineMaskMap, uv).r : 1.0;
        vec2 offset = direction * (0.392699 / max(halfFov, 0.01) * outlineWidth * clamp(w * halfFov * 4.583663, 0.0, 1.0) * 0.005 * maskScale);
        vec2 minimum = min(max(w, 0.0), 1.570796 / max(halfFov, 0.01)) / res;
        offset = mix(sign(offset) * minimum, offset, step(minimum, abs(offset)));
        clipPos.xy += offset;
        if (roleFace > 0.5) {
            vec4 pushed = projectionMatrix * vec4(viewPos.xy, viewPos.z - 0.0236, 1.0);
            clipPos.z = pushed.z * w / max(abs(pushed.w), 0.0001);
        }
    }
    gl_Position = clipPos;
}
`;

const outlineFragmentShader = /* glsl */ `
uniform sampler2D diffuseMap;
uniform sampler2D rampMap;
uniform float useDiffuse;
uniform float diffuseSrgb;
uniform float useRamp;
uniform float roleFace;
uniform float roleSkin;
uniform float roleHair;
uniform float litOutlines;
uniform float outlineBrightness;
uniform float outlineSaturation;
uniform float alphaTestCutoff;
uniform float useToneMapping;
uniform float exposure;

uniform vec3 lightDir;
uniform vec3 lightColor;
uniform vec3 shadowTint;
uniform vec3 skinLightColor;
uniform vec3 skinShadowTint;
uniform float skinLightAmb;
uniform float efmiBrightness;
uniform float efmiShadowBrightness;
uniform float efmiSoftness;
uniform float efmiLightArea;

varying vec2 vUv;
varying vec3 vWorldNormal;
varying vec3 vWorldPos;
varying vec3 vMeshOrigin;

float efmiLuma(vec3 c) { return dot(c, vec3(0.212673, 0.715152, 0.072175)); }

vec3 srgbToLinear3(vec3 c) {
    vec3 lo = c / 12.92;
    vec3 hi = pow(max((c + 0.055) / 1.055, vec3(0.0)), vec3(2.4));
    return mix(lo, hi, step(vec3(0.04045), c));
}

vec3 linearToSrgb3(vec3 c) {
    vec3 clamped = clamp(c, vec3(0.0), vec3(1.0));
    vec3 lo = clamped * 12.92;
    vec3 hi = 1.055 * pow(max(clamped, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055;
    return mix(lo, hi, step(vec3(0.0031308), clamped));
}

${toonDisplayCurve}

void main() {
    vec4 c = useDiffuse > 0.5 ? texture2D(diffuseMap, vUv) : vec4(vec3(0.65), 1.0);
    if (alphaTestCutoff > 0.0 && c.a < alphaTestCutoff) discard;
    vec3 albedo = useDiffuse > 0.5 ? (diffuseSrgb > 0.5 ? srgbToLinear3(c.rgb) : c.rgb) : vec3(0.5);
    albedo *= outlineBrightness;
    if (abs(outlineSaturation - 1.0) > 0.01) {
        float ol = efmiLuma(albedo);
        albedo = max(vec3(0.0), vec3(ol) + outlineSaturation * (albedo - vec3(ol)));
    }

    vec3 n = dot(vWorldNormal, vWorldNormal) > 1e-10 ? normalize(vWorldNormal) : vec3(0.0, 0.0, 1.0);
    vec3 v = normalize(cameraPosition - vWorldPos);
    float cosine = dot(n, normalize(lightDir)) - efmiLightArea;
    float u = clamp(cosine, -1.0, 1.0) * 0.5 + 0.5;
    vec4 ramp = useRamp > 0.5
        ? texture2D(rampMap, vec2(clamp(u, 0.002, 0.998), 0.5))
        : vec4(1.0, 1.0, 1.0, smoothstep(0.5 - efmiSoftness - 0.001, 0.5 + efmiSoftness + 0.001, u));

    float lit = ramp.a;
    float facing = smoothstep(0.25, 1.0, dot(n, -v));
    float deep = clamp(ramp.a + (roleSkin > 0.5 ? 1.0 : facing), 0.0, 1.0);
    vec3 shadowTone = albedo * efmiShadowBrightness * 0.96 * skinLightAmb;
    vec3 deepTone = 0.65 * shadowTone;
    float deepLuma = efmiLuma(deepTone);
    deepTone = vec3(deepLuma) + 1.2 * (deepTone - vec3(deepLuma));

    vec3 surface = mix(mix(deepTone, shadowTone, deep), albedo * 0.96, lit);
    float chroma = max(ramp.r, max(ramp.g, ramp.b)) - min(ramp.r, min(ramp.g, ramp.b));
    vec3 tinted = surface * mix(vec3(1.0), ramp.rgb, chroma);
    surface = tinted * clamp(efmiLuma(surface) / max(efmiLuma(tinted), 0.001), 0.0, 1.5);

    vec3 light = roleSkin > 0.5 ? skinLightColor : lightColor;
    vec3 sTint = roleSkin > 0.5 ? skinShadowTint : shadowTint;
    float sky = roleSkin > 0.5 ? 0.725 : clamp(n.y + 0.15, 0.0, 1.0) * 1.5 + 0.5;
    vec3 mainL = light * efmiBrightness;
    vec3 irradiance = mix(sTint, vec3(1.0), lit) * sky * 0.2877 * light + mix(vec3(efmiLuma(mainL)), mainL, lit);

    vec3 outLinear = mix(albedo, surface * irradiance, litOutlines) * exposure;
    if (useToneMapping > 0.5) outLinear = toonDisplayTone(outLinear);
    gl_FragColor = vec4(linearToSrgb3(outLinear), 1.0);
}
`;

export interface EffToonMaterialOptions {
  diffuse: THREE.Texture | null;
  diffuseSrgb?: boolean;
  ramp: THREE.Texture | null;
  light: THREE.Texture | null;
  normal?: THREE.Texture | null;
  splitNormal?: THREE.Texture | null;
  specBumpScale?: number;
  furMap?: THREE.Texture | null;
  furMix?: number;
  sdf: THREE.Texture | null;
  materialMap?: THREE.Texture | null;
  highlightMap?: THREE.Texture | null;
  outlineMask?: THREE.Texture | null;
  emissionMap?: THREE.Texture | null;
  shadowLut?: THREE.Texture | null;
  shadowLutInvertV?: boolean;
  specRamp?: THREE.Texture | null;
  lineMap?: THREE.Texture | null;
  lineMapScale?: [number, number];
  lineMapOffset?: [number, number];
  matcap?: THREE.Texture | null;
  clearCoat?: boolean;
  clearCoatMask?: THREE.Texture | null;
  clearCoatSmoothness?: number;
  clearCoatMetallic?: number;
  clearCoatNormalMode?: number;
  clearCoatColor?: [number, number, number, number];
  smoothness?: number;
  alphaCutoff?: number;
  transparent?: boolean;
  depthWrite?: boolean;
  zTest?: number;
  preZStencilRef?: number;
  hairStencilRef?: number;
  drawUnderBrow?: boolean;
  queueOffset?: number;
  transparentSortPriority?: number;
  renderQueue?: number;
  side?: THREE.Side;
  noCast?: boolean;
  role: ToonRole;
  lighting: EffLighting;
  baseColor?: [number, number, number, number];
  avatarCustomize?: boolean;
  customizeBaseColor?: [number, number, number, number];
  customizeBaseTintColor?: [number, number, number, number];
  customizeAddTintColor?: [number, number, number, number];
  hairBaseTintColor?: [number, number, number, number];
  hairAddTintColor?: [number, number, number, number];
  useEmission?: boolean;
  emissionColor?: [number, number, number, number];
  emissionBrightness?: number;
  shadowBrightness?: number;
  shadowSaturation?: number;
  bumpScale?: number;
  specular?: number;
  specRampIridescence?: number;
  metallic?: number;
  sdfRimColor?: [number, number, number, number];
  eyeMatcapColor?: [number, number, number, number];
  silkStockings?: boolean;
  stockingMin?: number;
  stockingMax?: number;
  stockingSpecular?: number;
  stockingFalloff?: number;
  stockingColor?: [number, number, number, number];
  stockingDryColor?: [number, number, number, number];
  eyeMatcapScale?: number;
  eyeHighlightColor?: [number, number, number, number];
  eyeScatteringColor?: [number, number, number, number];
  anisotropyIntensity?: number;
  anisotropyValue?: number;
  anisotropyValue2?: number;
  anisotropyEdgeFade?: number;
  anisotropyDirectionX?: number;
  anisotropyRange2?: number;
  anisotropyColor2?: [number, number, number, number];
  lineAmount?: number;
  lineValue?: number;
  lineIntensity?: number;
  lineRange?: number;
  lineSaturation?: number;
  useLineTexture?: boolean;
  enableOutline?: boolean;
  outlineWidthScale?: number;
  outlineBrightnessScale?: number;
  outlineSaturation?: number;
}

export function createEffToonMaterial(opts: EffToonMaterialOptions): THREE.ShaderMaterial {
  const { lighting } = opts;
  const rimPos = [new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4()];
  const rimColor = [new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4()];
  const rimDir = [new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4()];
  const rimCone = [new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4()];
  const count = Math.min(3, lighting.rim.length);
  for (let i = 0; i < count; i++) {
    const r = lighting.rim[i];
    rimPos[i].set(r.position[0], r.position[1], r.position[2], 1 / Math.max(r.range, 0.001));
    rimColor[i].set(r.color[0], r.color[1], r.color[2], r.falloff);
    const dir = r.direction ?? [0, 0, 1];
    rimDir[i].set(dir[0], dir[1], dir[2], r.width);
    const outer = ((r.cone?.[0] ?? 120) * Math.PI) / 360;
    const inner = ((r.cone?.[1] ?? 100) * Math.PI) / 360;
    const cosOuter = Math.cos(outer);
    const cosInner = Math.cos(inner);
    rimCone[i].set(cosOuter, 1 / Math.max(cosInner - cosOuter, 0.001), r.albedo, 0);
  }

  const isTransparent = opts.transparent ?? (opts.role === 'hairt');
  const hasEmission = Boolean(opts.emissionMap) && opts.useEmission !== false;
  const bc = unityColor4ToLinear(opts.baseColor ?? [1, 1, 1, 1]);
  const customBase = unityColor4ToLinear(opts.customizeBaseColor ?? [1, 1, 1, 1]);
  const customBaseTint = unityColor4ToLinear(opts.customizeBaseTintColor ?? [1, 1, 1, 1]);
  const customAddTint = unityColor4ToLinear(opts.customizeAddTintColor ?? [1, 1, 1, 1]);
  const hairBaseTint = unityColor4ToLinear(opts.hairBaseTintColor ?? [1, 1, 1, 1]);
  const hairAddTint = unityColor4ToLinear(opts.hairAddTintColor ?? [1, 1, 1, 1]);
  const ec = unityColor4ToLinear(opts.emissionColor ?? [1, 1, 1, 1]);
  const sdfRim = unityColor4ToLinear(opts.sdfRimColor ?? [0.637, 0.376, 0.296, 1]);
  const eyeHi = opts.eyeHighlightColor ?? [1, 1, 1, 1];
  const eyeSc = opts.eyeScatteringColor ?? [1, 1, 1, 1];
  const lms = opts.lineMapScale ?? [15, 1];
  const lmo = opts.lineMapOffset ?? [0.4, 0];

  const hair = opts.role === 'hair' || opts.role === 'hairt';
  const coatEnabled = opts.clearCoat && !hair && opts.role !== 'eye';
  const secondary = unityColor4ToLinear(opts.anisotropyColor2 ?? [0, 0, 0, 1]);
  const clearCoat = unityColor4ToLinear(opts.clearCoatColor ?? [1, 1, 1, 1]);
  const material = new THREE.ShaderMaterial({
    defines: {
      ...(opts.role === 'cloth' && opts.silkStockings ? { SILK_STOCKINGS: 1 } : {}),
      ...(coatEnabled ? { CLEAR_COAT: 1 } : {}),
      ...(opts.normal ? { SURFACE_NORMAL: 1 } : {}),
      ...(hair ? { HAIR_SHINE: 1 } : {}),
      ...(hair && opts.splitNormal ? { SPLIT_HAIR_NORMAL: 1 } : {}),
    },
    vertexShader,
    fragmentShader,
    side: opts.side ?? THREE.DoubleSide,
    lights: true,
    transparent: isTransparent,
    depthWrite: opts.depthWrite ?? !isTransparent,
    depthFunc: isTransparent && opts.zTest === 2 ? THREE.LessDepth : THREE.LessEqualDepth,
    uniforms: {
      ...THREE.UniformsUtils.clone(THREE.UniformsLib.lights),
      diffuseMap: { value: opts.diffuse },
      rampMap: { value: opts.ramp },
      lightMap: { value: opts.light },
      normalMap: { value: opts.normal ?? null },
      furMap: { value: opts.furMap ?? null },
      sdfMap: { value: opts.sdf },
      materialMap: { value: opts.materialMap ?? null },
      highlightMap: { value: opts.highlightMap ?? null },
      emissionMap: { value: opts.emissionMap ?? null },
      shadowLutMap: { value: opts.shadowLut ?? null },
      shadowLutSize: { value: (opts.shadowLut?.image as { height?: number } | undefined)?.height || 32 },
      shadowLutInvertV: { value: Number(opts.shadowLutInvertV === true) },
      specRampMap: { value: opts.specRamp ?? null },
      lineMap: { value: opts.lineMap ?? null },
      matcapMap: { value: opts.matcap ?? null },
      useToon: { value: 1 },
      useDiffuse: { value: opts.diffuse ? 1 : 0 },
      diffuseSrgb: { value: opts.diffuseSrgb === false ? 0 : 1 },
      useRamp: { value: opts.ramp ? 1 : 0 },
      useLightMap: { value: opts.light ? 1 : 0 },
      useNormalMap: { value: opts.normal || (hair && opts.splitNormal) ? 1 : 0 },
      useFurMap: { value: opts.furMap ? 1 : 0 },
      furMix: { value: opts.furMix ?? 0 },
      useHairHighlight: { value: 1 },
      useSdf: { value: opts.sdf ? 1 : 0 },
      useMaterialMap: { value: opts.materialMap ? 1 : 0 },
      useHighlightMap: { value: opts.highlightMap ? 1 : 0 },
      useEmission: { value: hasEmission ? 1 : 0 },
      emissionStrength: { value: DEFAULT_SHADING_CONFIG.emissionStrength },
      emissionColor: { value: new THREE.Vector3(ec[0], ec[1], ec[2]) },
      emissionBrightness: { value: opts.emissionBrightness ?? 1.0 },
      workshopRimColor: { value: new THREE.Vector3(0.38, 0.65, 0.98) },
      workshopRimAmount: { value: 0 },
      workshopRimPow: { value: 2.2 },
      useShadowLut: { value: opts.shadowLut ? 1 : 0 },
      useSpecRamp: { value: opts.specRamp ? 1 : 0 },
      useLineMap: { value: opts.lineMap ? 1 : 0 },
      lineMapST: { value: new THREE.Vector4(lms[0], lms[1], lmo[0], lmo[1]) },
      useMatcap: { value: opts.matcap ? 1 : 0 },
      alphaTestCutoff: { value: opts.alphaCutoff ?? 0 },
      roleOpacity: { value: !isTransparent ? 1 : bc[3] },
      blendDiffuseAlpha: { value: isTransparent },
      stockingColor: { value: new THREE.Vector4(...unityColor4ToLinear(opts.stockingColor ?? [0, 0, 0, 1])) },
      stockingDryColor: { value: new THREE.Vector3().fromArray(unityColor4ToLinear(opts.stockingDryColor ?? [1, 1, 1, 1])) },
      stockingFalloff: {
        value: opts.stockingFalloff !== undefined && opts.stockingFalloff > 0
          ? opts.stockingFalloff
          : 1.0,
      },
      stockingRange: { value: new THREE.Vector2(opts.stockingMin ?? 0, opts.stockingMax ?? 0.9) },
      baseColor: { value: new THREE.Vector4(bc[0], bc[1], bc[2], bc[3]) },
      useAvatarCustomize: { value: opts.avatarCustomize ? 1 : 0 },
      customizeBaseColor: { value: new THREE.Vector4(...customBase) },
      customizeBaseTintColor: { value: new THREE.Vector4(...customBaseTint) },
      customizeAddTintColor: { value: new THREE.Vector4(...customAddTint) },
      hairBaseTintColor: { value: new THREE.Vector4(...hairBaseTint) },
      hairAddTintColor: { value: new THREE.Vector4(...hairAddTint) },
      bumpScale: { value: opts.bumpScale ?? 1.0 },
      matShadowBrightness: { value: opts.shadowBrightness ?? 1.0 },
      matShadowSaturation: { value: opts.shadowSaturation ?? 1.0 },
      matSpecular: { value: opts.specular ?? 1.0 },
      specRampIridescence: { value: opts.specRampIridescence ?? 0.0 },
      matMetallic: { value: opts.metallic ?? 0.0 },
      matSmoothness: { value: opts.smoothness ?? 0.5 },
      metallicOverride: { value: -1.0 },
      smoothnessOverride: { value: -1.0 },
      ...(coatEnabled ? {
        clearCoatMaskMap: { value: opts.clearCoatMask ?? null },
        useClearCoatMask: { value: opts.clearCoatMask ? 1 : 0 },
        clearCoatSmoothness: { value: opts.clearCoatSmoothness ?? 0.5 },
        clearCoatMetallic: { value: opts.clearCoatMetallic ?? 0.0 },
        clearCoatNormalMode: { value: opts.clearCoatNormalMode ?? 0.0 },
        clearCoatColor: { value: new THREE.Vector3(clearCoat[0], clearCoat[1], clearCoat[2]) },
      } : {}),
      sdfRimColor: { value: new THREE.Vector3(sdfRim[0], sdfRim[1], sdfRim[2]) },
      eyeMatcapColor: { value: new THREE.Vector4(...(opts.eyeMatcapColor ?? [0, 0, 0, 1] as const)) },
      eyeMatcapScale: { value: opts.eyeMatcapScale ?? 1 },
      eyeHighlightColor: { value: new THREE.Vector3(eyeHi[0], eyeHi[1], eyeHi[2]) },
      eyeScatteringColor: { value: new THREE.Vector3(eyeSc[0], eyeSc[1], eyeSc[2]) },
      ...(hair ? {
        splitNormalMap: { value: opts.splitNormal ?? null },
        specBumpScale: { value: opts.specBumpScale ?? 1 },
        hairHeadBasis: { value: new THREE.Matrix3() },
        hairAnisotropy: {
          value: new THREE.Vector4(opts.anisotropyValue ?? 0.5, opts.anisotropyValue2 ?? 0.5,
            opts.anisotropyIntensity ?? 1, opts.anisotropyEdgeFade ?? 1)
        },
        hairSecondary: {
          value: new THREE.Vector4(secondary[0], secondary[1], secondary[2],
            Math.trunc(200 * Math.max(1 - (opts.anisotropyRange2 ?? 0), 0)))
        },
        hairDirectionX: { value: -(opts.anisotropyDirectionX ?? 0) },
        hairLine: {
          value: new THREE.Vector4(opts.useLineTexture === false ? 0 : 1,
            opts.lineAmount ?? 0, opts.lineValue ?? 0.5, opts.lineIntensity ?? 1)
        },
        hairLineShape: { value: new THREE.Vector2(Math.trunc(200 * Math.max(1 - (opts.lineRange ?? 1), 0)), opts.lineSaturation ?? 1) },
      } : {}),
      useToneMapping: { value: DEFAULT_SHADING_CONFIG.toneMapping ? 1 : 0 },
      exposure: { value: DEFAULT_SHADING_CONFIG.exposure },
      useSaturationLift: { value: DEFAULT_SHADING_CONFIG.saturationLift ? 1 : 0 },
      roleFace: { value: opts.role === 'face' ? 1 : 0 },
      roleSkin: { value: opts.role === 'skin' || opts.role === 'face' || opts.role === 'brow' ? 1 : 0 },
      roleHair: { value: opts.role === 'hair' || opts.role === 'hairt' ? 1 : 0 },
      roleHairt: { value: opts.role === 'hairt' ? 1 : 0 },
      roleEye: { value: opts.role === 'eye' ? 1 : 0 },
      lightDir: { value: new THREE.Vector3(0, 1, 0.2).normalize() },
      lightColor: { value: new THREE.Vector3(...lighting.light).multiplyScalar(lighting.strength) },
      shadowTint: { value: new THREE.Vector3(...lighting.shadow) },
      skinLightColor: { value: new THREE.Vector3(...lighting.skinLight).multiplyScalar(lighting.strength) },
      skinShadowTint: { value: new THREE.Vector3(...lighting.skinShadow) },
      skinLightAmb: { value: lighting.ambient },
      efmiBrightness: { value: DEFAULT_SHADING_CONFIG.brightness },
      efmiShadowBrightness: { value: DEFAULT_SHADING_CONFIG.shadowBrightness },
      efmiSoftness: { value: DEFAULT_SHADING_CONFIG.softness },
      efmiLightArea: { value: DEFAULT_SHADING_CONFIG.lightArea - (lighting.bias + 0.4) },
      efmiSpecular: { value: 1 },
      efmiRimStrength: { value: 1 },
      rimCount: { value: count },
      faceForward: { value: new THREE.Vector3(0, 0, 1) },
      faceRight: { value: new THREE.Vector3(1, 0, 0) },
      rimPos: { value: rimPos },
      rimColor: { value: rimColor },
      rimDir: { value: rimDir },
      rimCone: { value: rimCone },
    },
  });
  material.userData.lighting = lighting;
  // Three's shadow depth pass reads the material's map and alphaTest.
  if (opts.diffuse && opts.alphaCutoff && opts.alphaCutoff > 0) {
    Object.assign(material, { map: opts.diffuse, alphaTest: opts.alphaCutoff });
  }
  material.userData.hasRamp = Boolean(opts.ramp);
  material.userData.hasLightMap = Boolean(opts.light);
  material.userData.hasNormalMap = Boolean(opts.normal || (hair && opts.splitNormal));
  material.userData.hasSdf = Boolean(opts.sdf);
  material.userData.hasEmission = hasEmission;
  material.userData.diffuse = opts.diffuse;
  material.userData.diffuseSrgb = opts.diffuseSrgb !== false;
  material.userData.ramp = opts.ramp;
  material.userData.outlineMask = opts.outlineMask ?? null;
  material.userData.alphaCutoff = opts.alphaCutoff ?? 0;
  material.userData.noCast =
    Boolean(opts.noCast) ||
    opts.enableOutline === false ||
    opts.role === 'hairt' ||
    opts.role === 'eye' ||
    opts.role === 'brow';
  material.userData.role = opts.role;
  material.userData.preZStencilRef = opts.preZStencilRef;
  material.userData.hairStencilRef = opts.hairStencilRef;
  material.userData.drawUnderBrow = opts.drawUnderBrow;
  material.userData.queueOffset = opts.queueOffset;
  material.userData.transparentSortPriority = opts.transparentSortPriority;
  material.userData.renderQueue = opts.renderQueue;
  material.userData.zTest = opts.zTest;
  material.userData.outlineWidthScale = opts.outlineWidthScale ?? 1.0;
  material.userData.outlineBrightnessScale = opts.outlineBrightnessScale ?? 1.0;
  material.userData.outlineSaturation = opts.outlineSaturation ?? 1.2;
  return material;
}

const shadowOverlayVertex = /* glsl */ `
#include <common>
#include <skinning_pars_vertex>
#include <morphtarget_pars_vertex>
varying vec2 vUv;
void main() {
    vUv = uv;
    #include <skinbase_vertex>
    #include <begin_vertex>
    #include <morphtarget_vertex>
    #include <skinning_vertex>
    gl_Position = projectionMatrix * modelViewMatrix * vec4(transformed, 1.0);
}
`;

const shadowOverlayFragment = /* glsl */ `
uniform sampler2D maskMap;
uniform float hasMask;
uniform vec3 tintColor;
varying vec2 vUv;
void main() {
    float mask = hasMask > 0.5 ? texture2D(maskMap, vUv).r : 0.35;
    vec3 outRgb = mix(vec3(1.0), clamp(tintColor, vec3(0.1), vec3(1.0)), clamp(mask, 0.0, 1.0));
    gl_FragColor = vec4(outRgb, 1.0);
}
`;

/**
 * Endfield / Warfarin stencil bit layout shared across opaque meshes, hair cutout,
 * hair outlines, and multiplicative face/eye shadow overlays.
 */
export const STENCIL_UNDER_BROW = 1;
export const STENCIL_HAIR = 2;
export const STENCIL_CHAR = 4;
export const STENCIL_EYE = 16;
export const STENCIL_ACTOR = 32;
export const STENCIL_ALL = STENCIL_UNDER_BROW | STENCIL_HAIR | STENCIL_CHAR | STENCIL_EYE | STENCIL_ACTOR;

/**
 * Lightweight multiplicative eye/hair shadow overlay pass (official `_UseGrayAsAlpha=1` mats).
 * Stencil-masked to match Endfield/Warfarin (`_ShadowOverIris` ref, `_DisableDrawUnderHair` mask).
 */
export function createEffShadowOverlayMaterial(opts: {
  mask: THREE.Texture | null;
  baseColor?: [number, number, number, number];
  shadowOverIris?: number;
  disableDrawUnderHair?: boolean;
  enablePreDepthPass?: boolean;
  renderQueue?: number;
}): THREE.ShaderMaterial {
  const bc = opts.baseColor ?? [0.55, 0.52, 0.55, 1];
  const stencilRef = opts.shadowOverIris ?? STENCIL_CHAR;
  const stencilFuncMask = STENCIL_CHAR | STENCIL_EYE | (opts.disableDrawUnderHair ? 0 : STENCIL_HAIR);
  const material = new THREE.ShaderMaterial({
    vertexShader: shadowOverlayVertex,
    fragmentShader: shadowOverlayFragment,
    side: THREE.FrontSide,
    transparent: true,
    premultipliedAlpha: true,
    blending: THREE.MultiplyBlending,
    depthWrite: false,
    depthTest: true,
    polygonOffset: true,
    polygonOffsetFactor: -1,
    polygonOffsetUnits: -1,
    stencilWrite: true,
    stencilFunc: THREE.EqualStencilFunc,
    stencilRef,
    stencilFuncMask,
    stencilWriteMask: 0,
    uniforms: {
      maskMap: { value: opts.mask },
      hasMask: { value: opts.mask ? 1 : 0 },
      tintColor: { value: new THREE.Vector3(bc[0], bc[1], bc[2]) },
    },
  });
  material.userData.noCast = true;
  material.userData.isOverlay = true;
  material.userData.enablePreDepthPass = Boolean(opts.enablePreDepthPass);
  material.userData.renderQueue = opts.renderQueue;
  return material;
}

export function createEffOutlineMaterial(opts: {
  diffuse: THREE.Texture | null;
  diffuseSrgb?: boolean;
  ramp?: THREE.Texture | null;
  outlineMask?: THREE.Texture | null;
  alphaCutoff?: number;
  role?: ToonRole;
  lighting?: EffLighting;
  width?: number;
  brightness?: number;
  widthScale?: number;
  brightnessScale?: number;
  saturation?: number;
}): THREE.ShaderMaterial {
  const lighting = opts.lighting ?? LIINO_LIGHTING;
  const role = opts.role ?? 'cloth';
  const wScale = opts.widthScale ?? 1.0;
  const bScale = opts.brightnessScale ?? 1.0;
  const material = new THREE.ShaderMaterial({
    vertexShader: outlineVertexShader,
    fragmentShader: outlineFragmentShader,
    side: THREE.BackSide,
    depthWrite: true,
    uniforms: {
      diffuseMap: { value: opts.diffuse },
      rampMap: { value: opts.ramp ?? null },
      outlineMaskMap: { value: opts.outlineMask ?? null },
      useDiffuse: { value: opts.diffuse ? 1 : 0 },
      diffuseSrgb: { value: opts.diffuseSrgb === false ? 0 : 1 },
      useRamp: { value: opts.ramp ? 1 : 0 },
      useOutlineMask: { value: opts.outlineMask ? 1 : 0 },
      roleFace: { value: role === 'face' ? 1 : 0 },
      roleSkin: { value: role === 'skin' || role === 'face' ? 1 : 0 },
      roleHair: { value: role === 'hair' ? 1 : 0 },
      outlineWidth: { value: (opts.width ?? DEFAULT_SHADING_CONFIG.outlineWidth) * wScale },
      litOutlines: { value: 1 },
      outlineBrightness: { value: (opts.brightness ?? DEFAULT_SHADING_CONFIG.outlineBrightness) * bScale },
      outlineSaturation: { value: opts.saturation ?? 1.2 },
      useToneMapping: { value: DEFAULT_SHADING_CONFIG.toneMapping ? 1 : 0 },
      exposure: { value: DEFAULT_SHADING_CONFIG.exposure },
      alphaTestCutoff: { value: opts.alphaCutoff ?? 0 },
      viewport: { value: new THREE.Vector2(1280, 720) },
      lightDir: { value: new THREE.Vector3(0, 1, 0.2).normalize() },
      lightColor: { value: new THREE.Vector3(...lighting.light).multiplyScalar(lighting.strength) },
      shadowTint: { value: new THREE.Vector3(...lighting.shadow) },
      skinLightColor: { value: new THREE.Vector3(...lighting.skinLight).multiplyScalar(lighting.strength) },
      skinShadowTint: { value: new THREE.Vector3(...lighting.skinShadow) },
      skinLightAmb: { value: lighting.ambient },
      efmiBrightness: { value: DEFAULT_SHADING_CONFIG.brightness },
      efmiShadowBrightness: { value: DEFAULT_SHADING_CONFIG.shadowBrightness },
      efmiSoftness: { value: DEFAULT_SHADING_CONFIG.softness },
      efmiLightArea: { value: 0 },
    },
  });
  material.userData.isOutline = true;
  material.userData.lighting = lighting;
  material.userData.hasRamp = Boolean(opts.ramp);
  material.userData.outlineWidthScale = wScale;
  material.userData.outlineBrightnessScale = bScale;
  return material;
}

export function applyShadingConfig(material: THREE.Material, config: EffShadingConfig): void {
  const shaderMat = material as THREE.ShaderMaterial;
  if ('wireframe' in material) {
    (material as THREE.MeshStandardMaterial).wireframe = config.wireframe;
  }
  const uniforms = shaderMat.uniforms;
  if (!uniforms) {
    return;
  }

  const lighting = (shaderMat.userData.lighting as EffLighting | undefined) ?? LIINO_LIGHTING;
  if (shaderMat.userData.isOverlay) {
    shaderMat.visible = config.overlayShadows;
  }
  if (shaderMat.userData?.isOutline) {
    if (uniforms.litOutlines) {
      uniforms.litOutlines.value = Number(config.litOutlines);
    }
    const wScale = Number(shaderMat.userData.outlineWidthScale ?? 1.0);
    const bScale = Number(shaderMat.userData.outlineBrightnessScale ?? 1.0);
    if (uniforms.outlineWidth) {
      uniforms.outlineWidth.value = config.outlineWidth * wScale;
    }
    if (uniforms.outlineBrightness) {
      uniforms.outlineBrightness.value = config.outlineBrightness * bScale;
    }
    if (uniforms.useToneMapping) {
      uniforms.useToneMapping.value = config.toneMapping ? 1 : 0;
    }
    if (uniforms.exposure) {
      uniforms.exposure.value = config.exposure;
    }
    if (uniforms.useRamp) {
      uniforms.useRamp.value = config.useRamp && shaderMat.userData.hasRamp ? 1 : 0;
    }
    if (uniforms.efmiBrightness) {
      uniforms.efmiBrightness.value = config.brightness;
    }
    if (uniforms.efmiShadowBrightness) {
      uniforms.efmiShadowBrightness.value = config.shadowBrightness;
    }
    if (uniforms.efmiSoftness) {
      uniforms.efmiSoftness.value = config.softness;
    }
    if (uniforms.efmiLightArea) {
      uniforms.efmiLightArea.value = config.lightArea - 0.4;
    }
    if (uniforms.skinLightAmb) {
      uniforms.skinLightAmb.value = config.ambient;
    }
    if (uniforms.lightColor) {
      uniforms.lightColor.value.set(...lighting.light).multiplyScalar(config.strength);
    }
    if (uniforms.skinLightColor) {
      uniforms.skinLightColor.value.set(...lighting.skinLight).multiplyScalar(config.strength);
    }
    return;
  }

  if (!uniforms.useToon) {
    return;
  }
  uniforms.useToon.value = config.toonEnabled ? 1 : 0;
  uniforms.useToneMapping.value = config.toneMapping ? 1 : 0;
  uniforms.exposure.value = config.exposure;
  uniforms.useSaturationLift.value = config.saturationLift ? 1 : 0;
  uniforms.useRamp.value = config.useRamp && shaderMat.userData.hasRamp ? 1 : 0;
  uniforms.useLightMap.value = config.useLightMap && shaderMat.userData.hasLightMap ? 1 : 0;
  uniforms.useNormalMap.value = config.useNormalMap && shaderMat.userData.hasNormalMap ? 1 : 0;
  uniforms.useHairHighlight.value = config.useHairHighlight ? 1 : 0;
  uniforms.useSdf.value = config.useSdf && shaderMat.userData.hasSdf ? 1 : 0;
  uniforms.useEmission.value = config.useEmission && shaderMat.userData.hasEmission ? 1 : 0;
  uniforms.emissionStrength.value = config.emissionStrength;
  uniforms.efmiSpecular.value = config.specularEnabled ? config.specularStrength : 0;
  uniforms.efmiRimStrength.value = config.rimEnabled ? config.rimStrength : 0;
  uniforms.efmiBrightness.value = config.brightness;
  uniforms.efmiShadowBrightness.value = config.shadowBrightness;
  uniforms.efmiSoftness.value = config.softness;
  uniforms.efmiLightArea.value = config.lightArea - (lighting.bias + 0.4);
  uniforms.skinLightAmb.value = config.ambient;
  uniforms.lightColor.value.set(...lighting.light).multiplyScalar(config.strength);
  uniforms.skinLightColor.value.set(...lighting.skinLight).multiplyScalar(config.strength);
}

const _tmpForward = new THREE.Vector3();

/**
 * Compute world-space key light vector matching nahida's yaw/pitch convention.
 */
export function computeLightDirection(
  camera: THREE.Camera,
  config?: Pick<EffShadingConfig, 'lockLight' | 'lightYaw' | 'lightPitch'>,
  fallbackYaw = -19,
  fallbackPitch = 32,
  out?: THREE.Vector3,
): THREE.Vector3 {
  const degree = Math.PI / 180;
  const yawOffset = (config?.lightYaw ?? fallbackYaw) * degree;
  const pitchBase = (config?.lightPitch ?? fallbackPitch) * degree;
  const result = out ?? new THREE.Vector3();

  if (config?.lockLight) {
    return result.set(
      Math.sin(yawOffset) * Math.cos(pitchBase),
      Math.sin(pitchBase),
      Math.cos(yawOffset) * Math.cos(pitchBase),
    ).normalize();
  }

  camera.getWorldDirection(_tmpForward);
  const yaw = Math.atan2(-_tmpForward.x, _tmpForward.z) + yawOffset;
  const pitch = Math.max(pitchBase, Math.asin(Math.min(Math.max(-_tmpForward.y, -1), 1)));
  return result.set(
    Math.sin(yaw) * Math.cos(pitch),
    Math.sin(pitch),
    -Math.cos(yaw) * Math.cos(pitch),
  ).normalize();
}

/**
 * Per-frame update: sync key light direction + viewport dimensions.
 */
export function updateEffToonFrame(
  material: THREE.Material,
  camera: THREE.Camera,
  config?: Pick<EffShadingConfig, 'lockLight' | 'lightYaw' | 'lightPitch'>,
  viewportWidth = 1280,
  viewportHeight = 720,
  lightDirection?: THREE.Vector3,
): void {
  const uniforms = (material as THREE.ShaderMaterial).uniforms;
  if (!uniforms?.lightDir) {
    return;
  }
  const lighting = material.userData.lighting as EffLighting | undefined;
  const dir = lightDirection ?? computeLightDirection(camera, config, lighting?.yaw ?? -19, lighting?.pitch ?? 32);
  (uniforms.lightDir.value as THREE.Vector3).copy(dir);
  if (uniforms.viewport?.value) {
    (uniforms.viewport.value as THREE.Vector2).set(viewportWidth, viewportHeight);
  }
}

/**
 * Port of nahida's measureEFMIFace: the face forward axis is the mean normal
 * of the center-uv vertices (0.4<u<0.6 within the face band), and the right
 * axis is the offset between the left and right uv-centroid clusters with the
 * forward component removed.
 */
export function measureEfmiFaceAxes(geometry: THREE.BufferGeometry): { forward: THREE.Vector3; right: THREE.Vector3 } | null {
  const pos = geometry.getAttribute('position');
  const nrm = geometry.getAttribute('normal');
  const uv = geometry.getAttribute('uv');
  if (!pos || !nrm || !uv) {
    return null;
  }
  const count = Math.min(pos.count, nrm.count, uv.count);
  let nl = 0;
  let nr = 0;
  const left = new THREE.Vector3();
  const rightSum = new THREE.Vector3();
  const normal = new THREE.Vector3();
  const p = new THREE.Vector3();
  for (let v = 0; v < count; v++) {
    const u = uv.getX(v);
    const y = uv.getY(v);
    if (u < 0.2 || u > 0.8 || y < 0.25 || y > 0.7) {
      continue;
    }
    p.fromBufferAttribute(pos, v);
    if (u < 0.4) {
      left.add(p);
      nl++;
    } else if (u > 0.6) {
      rightSum.add(p);
      nr++;
    } else {
      normal.add(new THREE.Vector3().fromBufferAttribute(nrm, v));
    }
  }
  if (nl === 0 || nr === 0 || normal.lengthSq() === 0) {
    return null;
  }
  const forward = normal.normalize();
  const side = rightSum.multiplyScalar(1 / nr).sub(left.multiplyScalar(1 / nl));
  const right = side.sub(forward.clone().multiplyScalar(side.dot(forward))).normalize();
  if (right.lengthSq() === 0) {
    return null;
  }
  return { forward, right };
}
