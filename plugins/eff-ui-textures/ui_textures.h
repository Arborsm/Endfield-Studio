#pragma once
#include "prefetch.h"

namespace Entry::UiTextures {
namespace U = UnityApi;
using U::Ref;

struct Api {
  Ref imageType, rawType;
  void *rawTexture, *setTexture, *uv, *visible, *transform, *parent, *textureOf, *border, *pivot, *ppu,
      *extended = nullptr;
  void *screenW = nullptr, *screenH = nullptr, *corners = nullptr, *vec3 = nullptr;
  void *canvas = nullptr, *rootCanvas = nullptr, *renderMode = nullptr, *worldCamera = nullptr,
       *project = nullptr, *renderer = nullptr, *culled = nullptr, *inheritedAlpha = nullptr,
       *alpha = nullptr, *color = nullptr, *depth = nullptr;
  void *all, *sprite, *activeSprite, *setOverride, *rect, *create;
  void *texture, *bytes, *ctor, *load, *width, *height;

  Api() {
    size_t count = 0;
    auto assemblies = il2cpp_domain_get_assemblies(il2cpp_domain_get(), &count);
    auto unity = [&](const char* name) { return U::Class("UnityEngine", name, assemblies, count); };
    auto method = U::Method;
    auto image = U::Class("UnityEngine.UI", "Image", assemblies, count);
    texture = unity("Texture2D");
    bytes = U::Class("System", "Byte", assemblies, count);
    Require(il2cpp_object_get_class && image && texture && bytes && il2cpp_array_new && il2cpp_object_new,
            "UI classes unavailable");
    imageType = U::Type(image);
    auto raw = U::Class("UnityEngine.UI", "RawImage", assemblies, count);
    rawType = U::Type(raw);
    rawTexture = method(raw, "get_texture", {}, "UnityEngine.Texture", false);
    setTexture = method(raw, "set_texture", {"UnityEngine.Texture"}, "System.Void", false);
    uv = method(raw, "get_uvRect", {}, "UnityEngine.Rect", false);
    visible = method(unity("Behaviour"), "get_isActiveAndEnabled", {}, "System.Boolean", false);
    transform = method(unity("Component"), "get_transform", {}, "UnityEngine.Transform", false);
    parent = method(unity("Transform"), "get_parent", {}, "UnityEngine.Transform", false);
    auto sp = unity("Sprite");
    textureOf = method(sp, "get_texture", {}, "UnityEngine.Texture2D", false);
    border = method(sp, "get_border", {}, "UnityEngine.Vector4", false);
    pivot = method(sp, "get_pivot", {}, "UnityEngine.Vector2", false);
    ppu = method(sp, "get_pixelsPerUnit", {}, "System.Single", false);
    try {
      extended = method(sp, "Create",
                        {"UnityEngine.Texture2D", "UnityEngine.Rect", "UnityEngine.Vector2", "System.Single",
                         "System.UInt32", "UnityEngine.SpriteMeshType", "UnityEngine.Vector4"},
                        "UnityEngine.Sprite", true);
    } catch (const std::exception&) {
      Log("Sprite.Create extended overload missing");
    }
    try {
      screenW = method(unity("Screen"), "get_width", {}, "System.Int32", true);
      screenH = method(unity("Screen"), "get_height", {}, "System.Int32", true);
      vec3 = unity("Vector3");
      corners =
          method(unity("RectTransform"), "GetWorldCorners", {"UnityEngine.Vector3[]"}, "System.Void", false);
    } catch (const std::exception&) {
      Log("mouse picking unavailable");
    }
    auto graphic = U::Class("UnityEngine.UI", "Graphic", assemblies, count);
    auto optional = [&](void* klass, const char* name, const char* result) -> void* {
      try {
        return method(klass, name, {}, result, false);
      } catch (const std::exception&) {
        Log("optional UI visibility method missing: %s", name);
        return nullptr;
      }
    };
    color = optional(graphic, "get_color", "UnityEngine.Color");
    renderer = optional(graphic, "get_canvasRenderer", "UnityEngine.CanvasRenderer");
    canvas = optional(graphic, "get_canvas", "UnityEngine.Canvas");
    if (renderer) {
      auto cr = unity("CanvasRenderer");
      culled = optional(cr, "get_cull", "System.Boolean");
      inheritedAlpha = optional(cr, "GetInheritedAlpha", "System.Single");
      alpha = optional(cr, "GetAlpha", "System.Single");
      depth = optional(cr, "get_absoluteDepth", "System.Int32");
    }
    if (canvas) {
      auto cv = unity("Canvas");
      rootCanvas = optional(cv, "get_rootCanvas", "UnityEngine.Canvas");
      renderMode = optional(cv, "get_renderMode", "UnityEngine.RenderMode");
      worldCamera = optional(cv, "get_worldCamera", "UnityEngine.Camera");
      try {
        project = method(unity("Camera"), "WorldToScreenPoint", {"UnityEngine.Vector3"},
                         "UnityEngine.Vector3", false);
      } catch (const std::exception&) {
        Log("camera-space projection unavailable");
      }
    }
    all = method(unity("Resources"), "FindObjectsOfTypeAll", {"System.Type"}, "UnityEngine.Object[]", true);
    sprite = method(image, "get_sprite", {}, "UnityEngine.Sprite", false);
    activeSprite = method(image, "get_overrideSprite", {}, "UnityEngine.Sprite", false);
    setOverride = method(image, "set_overrideSprite", {"UnityEngine.Sprite"}, "System.Void", false);
    rect = method(unity("Sprite"), "get_rect", {}, "UnityEngine.Rect", false);
    create = method(unity("Sprite"), "Create",
                    {"UnityEngine.Texture2D", "UnityEngine.Rect", "UnityEngine.Vector2"},
                    "UnityEngine.Sprite", true);
    ctor = method(texture, ".ctor", {"System.Int32", "System.Int32"}, "System.Void", false);
    load = method(unity("ImageConversion"), "LoadImage",
                  {"UnityEngine.Texture2D", "System.Byte[]", "System.Boolean"}, "System.Boolean", true);
    width = method(unity("Texture"), "get_width", {}, "System.Int32", false);
    height = method(unity("Texture"), "get_height", {}, "System.Int32", false);
  }
};

struct Point {
  float x, y;
};
struct Rect {
  float x, y, w, h;
};
struct Picture {
  Ref texture, sprite;
  int w = 0, h = 0;
  ~Picture() {
    if (U::managedAlive.load()) {
      U::DestroyObject(sprite.Get());
      U::DestroyObject(texture.Get());
    }
  }
  void Load(const Api& api, const Bytes& input, void* original, bool raw, int expectedWidth,
            int expectedHeight) {
    const auto size = input.size();
    Require(size >= 33, "short PNG");
    auto p = input.data();
    Require(!memcmp(p, "\x89PNG\r\n\x1a\n\0\0\0\rIHDR", 16), "bad PNG header");
    auto dimension = [](const unsigned char* b) {
      Require(!b[0] && !b[1] && b[2] <= 32, "PNG too large");
      return b[2] * 256 + b[3];
    };
    w = dimension(p + 16);
    h = dimension(p + 20);
    Require(w && h && w <= 8192 && h <= 8192 && w * h <= 16777216, "invalid PNG dimensions");
    Require(w == expectedWidth && h == expectedHeight, "size mismatch");
    auto data = Ref::Make(il2cpp_array_new(api.bytes, size_t(size)), false);
    Require(data.Get(), "PNG allocation failed");
    auto dest = static_cast<unsigned char*>(data.Get()) + 32;  // EFF x64 managed array layout
    memcpy(dest, input.data(), size);
    texture = Ref::Make(il2cpp_object_new(api.texture), false);
    Require(texture.Get(), "Texture2D allocation failed");
    int two = 2;
    void* init[] = {&two, &two};
    U::Call(api.ctor, texture.Get(), init);
    bool discard = true;
    void* decode[] = {texture.Get(), data.Get(), &discard};
    Require(U::Scalar<bool>(api.load, nullptr, decode) && U::Scalar<int>(api.width, texture.Get()) == w &&
                U::Scalar<int>(api.height, texture.Get()) == h,
            "PNG decode failed");
    if (raw) return;
    Rect bounds{0, 0, float(w), float(h)};
    auto center = U::Scalar<Point>(api.pivot, original);
    center.x /= w;
    center.y /= h;
    auto edge = U::Scalar<Rect>(api.border, original);
    auto density = U::Scalar<float>(api.ppu, original);
    Require(edge.x + edge.w <= w && edge.y + edge.h <= h, "invalid nine-slice border");
    unsigned extrude = 0;
    int mesh = 0;
    Require(api.extended || (density == 100 && !edge.x && !edge.y && !edge.w && !edge.h),
            "cannot preserve sprite geometry");
    void* args[] = {texture.Get(), &bounds, &center, &density, &extrude, &mesh, &edge};
    sprite = Ref::Make(U::Call(api.extended ? api.extended : api.create, nullptr, args), false);
    Require(U::Alive(sprite.Get()), "Sprite.Create failed");
  }
};

}  // namespace Entry::UiTextures
