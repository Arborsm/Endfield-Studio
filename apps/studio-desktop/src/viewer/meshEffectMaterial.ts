import * as THREE from 'three';

export interface MeshEffectProperties {
  floats: Record<string, number>;
  colors: Record<string, number[]>;
  scales: Record<string, number[]>;
  offsets: Record<string, number[]>;
}

interface LayerTexture {
  texture: THREE.Texture;
  srgb: boolean;
}

type Layer = LayerTexture | null;

// EFF UVs are already in Unity's convention. The loader flips PNGs on upload.
const vertexShader = /* glsl */ `
    #include <common>
    #include <skinning_pars_vertex>
    uniform float cameraOffset;
    #ifdef PROJECTED_MASK
        varying vec4 maskClip;
        varying vec3 maskOrigin;
    #endif
    varying vec2 effectUv;
    varying vec3 worldNormal, worldPosition;
    void main() {
        effectUv = uv;
        #ifdef GLTF_EFFECT_UV
            effectUv.y = 1.0 - effectUv.y;
        #endif
        vec3 objectNormal = normal;
        #include <skinbase_vertex>
        #include <skinnormal_vertex>
        #include <begin_vertex>
        #include <skinning_vertex>
        worldPosition = (modelMatrix * vec4(transformed, 1.0)).xyz;
        worldPosition += normalize(cameraPosition - worldPosition) * (cameraOffset + 0.001);
        worldNormal = normalize(mat3(modelMatrix) * objectNormal);
        gl_Position = projectionMatrix * viewMatrix * vec4(worldPosition, 1.0);
        #ifdef PROJECTED_MASK
            maskClip = gl_Position;
            maskOrigin = modelMatrix[3].xyz;
        #endif
    }
`;

const fragmentShader = /* glsl */ `
    uniform float clock, opacityGain, brightness, blendMode, cutoff;
    uniform vec4 mainTint, layerTint, fresnelTint, fresnel;
    uniform vec4 st[4], rotation[4];
    uniform vec2 speed[4], distortionGain;
    uniform vec3 distortionWeight;
    uniform vec4 decodeSrgb;
    #ifdef PROJECTED_MASK
        uniform vec4 maskProjection;
        varying vec4 maskClip;
        varying vec3 maskOrigin;
        uniform mat4 projectionMatrix;
    #endif
    uniform sampler2D mainMap, maskMap, layerMap, distortionMap;
    varying vec2 effectUv;
    varying vec3 worldNormal, worldPosition;
    vec2 layerUv(int i) {
        vec2 coords = effectUv;
        #ifdef PROJECTED_MASK
            if (i == 1) {
                vec2 ndc = maskClip.xy / maskClip.w;
                vec2 screen = vec2(ndc.x,-ndc.y) - 0.5 * abs(vec2(dFdx(ndc.x),dFdy(ndc.y)));
                screen.y *= projectionMatrix[0][0] / projectionMatrix[1][1];
                screen = mix(screen,(viewMatrix * vec4(worldPosition-maskOrigin,0.)).xy,maskProjection.z);
                float nearPlane = projectionMatrix[3][2] / (projectionMatrix[2][2]-1.);
                float depth = max(-(viewMatrix*vec4(maskOrigin,1.)).z-nearPlane,1.);
                if(maskProjection.x != 0.) screen.y = worldPosition.y;
                coords = screen * mix(1.,depth,maskProjection.y);
            }
        #endif
        vec2 uv = coords + speed[i] * clock - 0.5;
        return (mat2(rotation[i].xy, rotation[i].zw) * uv + 0.5) * st[i].xy + st[i].zw;
    }
    vec4 sampleLayer(sampler2D map, vec2 uv, float srgb) {
        #ifdef GLTF_EFFECT_UV
            uv.y = 1.0 - uv.y;
        #endif
        vec4 s = texture2D(map, uv);
        if (srgb > 0.5) s.rgb = sRGBTransferEOTF(s).rgb;
        return s;
    }
    void main() {
        vec2 d = vec2(0.0);
        #ifdef HAS_DISTORTION
            vec4 distortSample = texture2D(distortionMap, layerUv(3));
            #ifdef DISTORTION_NORMAL
                d = (vec2(distortSample.r * distortSample.a, distortSample.g) * 2.0 - 1.0) * distortionGain.x;
            #else
                d = distortSample.r * distortionGain;
            #endif
        #endif
        vec4 base = sampleLayer(mainMap, layerUv(0) + d * distortionWeight.x, decodeSrgb.x);
        #ifdef MAIN_RED_ALPHA
            base = vec4(1.0, 1.0, 1.0, base.r);
        #endif
        base *= mainTint * vec4(vec3(brightness), opacityGain);
        #ifdef HAS_MASK
            vec4 mask = sampleLayer(maskMap, layerUv(1) + d * distortionWeight.y, decodeSrgb.y);
            #ifdef MASK_RED_ALPHA
                base.a *= mask.r;
            #else
                base *= mask;
            #endif
        #endif
        #ifdef HAS_BLEND
            vec4 b = sampleLayer(layerMap, layerUv(2) + d * distortionWeight.z, decodeSrgb.z);
            base.rgb += b.rgb * layerTint.rgb * clamp((base.a + b.a) * layerTint.a, 0.0, 1.0);
        #endif
        #ifdef HAS_FRESNEL
            vec3 n = normalize(worldNormal) * (gl_FrontFacing ? 1.0 : -1.0);
            float f = pow(clamp(dot(normalize(cameraPosition-worldPosition), n) + fresnel.x, 0.0, 1.0), fresnel.y);
            f = mix(1.0-f, f, fresnel.z);
            base.rgb = mix(base.rgb, fresnelTint.rgb, f * fresnelTint.a);
            base.a = clamp(base.a, 0.0, 1.0) * mix(1.0, f, fresnel.w);
        #endif
        float a = clamp(base.a, 0.0, 1.0);
        if(a < cutoff) discard;
        gl_FragColor = vec4(clamp(base.rgb, 0.0, 1000.0) * a, 1.0);
        #include <colorspace_fragment>
        gl_FragColor.a = a * max(1.0 - blendMode, 0.0);
    }
`;

export function createMeshEffectMaterial(props: MeshEffectProperties, layers: Layer[], gltfUv = false): THREE.ShaderMaterial {
  const f = (name: string, fallback = 0) => props.floats[name] ?? fallback;
  const color = (name: string) => {
    const [r, g, b, a] = props.colors[name] ?? [1, 1, 1, 1];
    const linear = new THREE.Color(r, g, b).convertSRGBToLinear();
    return new THREE.Vector4(linear.r, linear.g, linear.b, a);
  };
  const channels = [
    ['_MainTex', '_MainTexUVSpeed', '_MainTexUVRotateMat'],
    ['_MaskTex', '_MaskTexUVSpeed', '_MaskTexUVRotateMat'],
    ['_BlendTex', '_BlendTexUVSpeed', '_BlendTexUVRotateMat'],
    ['_DisturbTex1', '_DisturbUVSpeed1', '_DisturbUVRotateMat1'],
  ];
  const st = channels.map(([map]) => {
    const [x, y] = props.scales[map] ?? [1, 1];
    const [u, v] = props.offsets[map] ?? [0, 0];
    return new THREE.Vector4(x, y, u, v);
  });
  const speed = channels.map(([, key]) => new THREE.Vector2().fromArray(props.colors[key] ?? [0, 0]));
  const rotation = channels.map(([, , key]) => new THREE.Vector4().fromArray(props.colors[key] ?? [1, 0, 0, 1]));
  const defines: Record<string, number> = {};
  if (gltfUv) {
    defines.GLTF_EFFECT_UV = 1;
  }
  if (f('_MaskScreenSpace')) {
    defines.PROJECTED_MASK = 1;
  }
  for (const [flag, active] of Object.entries({
    MAIN_RED_ALPHA: f('_UseMainTexAsAlpha'),
    MASK_RED_ALPHA: f('_UseMaskTexAsAlpha'),
    HAS_MASK: layers[1] && f('_UseMask'),
    HAS_BLEND: layers[2] && f('_UseBlend'),
    HAS_DISTORTION: layers[3] && f('_UseDisturb'),
    DISTORTION_NORMAL: f('_DisturbTex1Normal'),
    HAS_FRESNEL: f('_UseFresnel'),
  })) {
    if (active) {
      defines[flag] = 1;
    }
  }

  const clock = { value: 0 };
  const material = new THREE.ShaderMaterial({
    defines, vertexShader, fragmentShader, transparent: true, toneMapped: false,
    side: [THREE.DoubleSide, THREE.BackSide, THREE.FrontSide][f('_CullMode', 2)],
    colorWrite: f('_ColorMask', 15) !== 0,
    depthWrite: !!f('_ZWrite'),
    blending: THREE.CustomBlending,
    blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
    blendSrcAlpha: THREE.OneFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
    uniforms: {
      clock, st: { value: st }, speed: { value: speed }, rotation: { value: rotation },
      maskProjection: { value: new THREE.Vector4(f('_MaskWorldY'), f('_MaskDepthScale'), f('_MaskViewSpace'), 0) },
      mainMap: { value: layers[0]?.texture }, maskMap: { value: layers[1]?.texture },
      layerMap: { value: layers[2]?.texture }, distortionMap: { value: layers[3]?.texture },
      decodeSrgb: { value: new THREE.Vector4().fromArray(layers.map(layer => Number(!!layer?.srgb))) },
      mainTint: { value: color('_TintColor') }, layerTint: { value: color('_BlendTint') }, fresnelTint: { value: color('_FresnelColor') },
      opacityGain: { value: f('_TintColorAlpha', 1) }, brightness: { value: f('_TintColorIntensity', 1) },
      blendMode: { value: f('_BlendMode') }, cameraOffset: { value: f('_VertCameraOffset') },
      fresnel: { value: new THREE.Vector4(f('_FresnelBias'), f('_FresnelPower', 1), f('_FresnelFlip'), f('_FresnelAffectOpacity')) },
      distortionGain: { value: new THREE.Vector2(f('_DisturbUIntensity1'), f('_DisturbVIntensity1')) },
      distortionWeight: { value: new THREE.Vector3(f('_MainTexUseDisturb'), f('_MaskTexUseDisturb'), f('_BlendTexUseDisturb')) },
      cutoff: { value: f('_ZWriteWithAlphaTest') ? f('_ZWriteAlphaThreshold', 0.5) : 0 },
    },
  });
  material.onBeforeRender = (_renderer, scene) => {
    clock.value = scene.userData.effectTime ?? performance.now() / 1000;
  };
  material.userData.noCast = true;
  return material;
}
