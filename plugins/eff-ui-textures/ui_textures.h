#pragma once
#include <fstream>

namespace Entry::UiTextures {
namespace U = UnityApi;
using U::Ref;

struct Api {
  Ref imageType;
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
    Require(image && texture && bytes && il2cpp_array_new && il2cpp_object_new, "UI classes unavailable");
    imageType = U::Type(image);
    all = method(unity("Resources"), "FindObjectsOfTypeAll", {"System.Type"}, "UnityEngine.Object[]", true);
    sprite = method(image, "get_sprite", {}, "UnityEngine.Sprite", false);
    activeSprite = method(image, "get_overrideSprite", {}, "UnityEngine.Sprite", false);
    setOverride = method(image, "set_overrideSprite", {"UnityEngine.Sprite"}, "System.Void", false);
    rect = method(unity("Sprite"), "get_rect", {}, "UnityEngine.Rect", false);
    create = method(unity("Sprite"), "Create", {"UnityEngine.Texture2D","UnityEngine.Rect","UnityEngine.Vector2"}, "UnityEngine.Sprite", true);
    ctor = method(texture, ".ctor", {"System.Int32","System.Int32"}, "System.Void", false);
    load = method(unity("ImageConversion"), "LoadImage", {"UnityEngine.Texture2D","System.Byte[]","System.Boolean"}, "System.Boolean", true);
    width = method(unity("Texture"), "get_width", {}, "System.Int32", false);
    height = method(unity("Texture"), "get_height", {}, "System.Int32", false);
  }
};

struct Rect { float x, y, w, h; };
struct Picture {
  Ref texture, sprite;
  int w = 0, h = 0;
  ~Picture() {
    if (U::managedAlive.load()) {
      U::DestroyObject(sprite.Get());
      U::DestroyObject(texture.Get());
    }
  }
  void Load(const Api& api, const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    const auto size = static_cast<std::streamoff>(input.tellg());
    Require(size >= 33 && size <= 32*1024*1024, "bad PNG size");
    auto data = Ref::Make(il2cpp_array_new(api.bytes, size_t(size)), false);
    Require(data.Get(), "PNG allocation failed");
    auto p = static_cast<unsigned char*>(data.Get()) + 32; // EFF x64 managed array layout
    input.seekg(0);
    Require(bool(input.read(reinterpret_cast<char*>(p), size)), "PNG read failed");
    Require(!memcmp(p, "\x89PNG\r\n\x1a\n\0\0\0\rIHDR", 16), "bad PNG header");
    auto dimension = [](unsigned char* b) {
      Require(!b[0] && !b[1] && b[2] <= 32, "PNG too large");
      return b[2]*256 + b[3];
    };
    w = dimension(p+16);
    h = dimension(p+20);
    Require(w && h && w <= 8192 && h <= 8192 && w*h <= 16777216, "invalid PNG dimensions");
    texture = Ref::Make(il2cpp_object_new(api.texture), false);
    Require(texture.Get(), "Texture2D allocation failed");
    int two = 2;
    void* init[] = {&two, &two};
    U::Call(api.ctor, texture.Get(), init);
    bool discard = true;
    void* decode[] = {texture.Get(), data.Get(), &discard};
    Require(U::Scalar<bool>(api.load, nullptr, decode) &&
            U::Scalar<int>(api.width, texture.Get()) == w &&
            U::Scalar<int>(api.height, texture.Get()) == h, "PNG decode failed");
    Rect bounds{0,0,float(w),float(h)};
    float center[] = {0.5f,0.5f};
    void* args[] = {texture.Get(), &bounds, center};
    sprite = Ref::Make(U::Call(api.create, nullptr, args), false);
    Require(U::Alive(sprite.Get()), "Sprite.Create failed");
  }
};

struct Binding { Ref image, original; std::shared_ptr<Picture> picture; };
inline std::vector<Binding> bindings;

inline void Restore(const Api& api, bool staleOnly = false) {
  for (size_t i = bindings.size(); i-- > 0;) {
    auto& b = bindings[i];
    auto image = b.image.Get();
    if (U::Alive(image) && U::Call(api.activeSprite,image) == b.picture->sprite.Get()) {
      if (staleOnly && U::Call(api.sprite,image) == b.original.Get()) continue;
      void* clear[] = {nullptr};
      U::Call(api.setOverride,image,clear);
    }
    if (i != bindings.size()-1) b = std::move(bindings.back());
    bindings.pop_back();
  }
}

inline void Apply(const Api& api, const std::filesystem::path& folder) {
  std::map<std::string,std::filesystem::path> rules;
  for (auto& file : std::filesystem::directory_iterator(folder))
    if (file.is_regular_file() && file.path().extension() == L".png")
      rules.emplace(file.path().stem().u8string(), file.path());
  if (rules.empty()) return;
  void* args[] = {api.imageType.Get()};
  auto array = Ref::Make(U::Call(api.all,nullptr,args),false);
  std::map<std::string,std::shared_ptr<Picture>> cache;
  for (auto image : U::ReferenceArray(array.Get())) {
    if (!U::Alive(image)) continue;
    auto original = U::Call(api.sprite,image);
    if (!U::Alive(original) || U::Call(api.activeSprite,image) != original) continue;
    auto name = U::Name(original);
    auto rule = rules.find(name);
    if (rule == rules.end()) continue;
    auto& pic = cache[name];
    if (!pic) {
      pic = std::make_shared<Picture>();
      pic->Load(api,rule->second);
    }
    auto rect = U::Scalar<Rect>(api.rect,original);
    if (rect.w != float(pic->w) || rect.h != float(pic->h)) {
      Log("[UI-TEX] size mismatch %s expected %.0fx%.0f",name.c_str(),rect.w,rect.h);
      continue;
    }
    bindings.push_back({Ref::Make(image,false),Ref::Make(original,false),pic});
    void* replacement[] = {pic->sprite.Get()};
    U::Call(api.setOverride,image,replacement);
    Log("[UI-TEX] applied %s",name.c_str());
  }
}

} // namespace Entry::UiTextures
