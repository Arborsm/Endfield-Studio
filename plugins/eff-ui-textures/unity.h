#pragma once
#include "il2cpp_api.h"
#include <atomic>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace Entry {
inline void Require(bool ok, const char* reason) {
  if (!ok) throw std::runtime_error(reason);
}

namespace UnityApi {
inline std::atomic<bool> managedAlive{true};
struct Ref {
  std::shared_ptr<uint32_t> handle;
  void* Get() const {
    return handle && managedAlive ? il2cpp_gchandle_get_target(*handle) : nullptr;
  }
  static Ref Make(void* obj, bool weak) {
    if (!obj) return {};
    Require(!weak, "only strong handles supported");
    auto id = il2cpp_gchandle_new(obj,false);
    Require(id != 0, "GC handle failed");
    return {std::shared_ptr<uint32_t>(new uint32_t(id), [](uint32_t* value) {
      if (managedAlive) il2cpp_gchandle_free(*value);
      delete value;
    })};
  }
};

inline void* Class(const char* ns, const char* name, void** assemblies, size_t count) {
  if (auto klass = FindClass(ns,name,assemblies,count)) return klass;
  throw std::runtime_error(std::string("class absent: ") + name);
}
inline Ref Type(void* klass) {
  auto type = Ref::Make(il2cpp_type_get_object(il2cpp_class_get_type(klass)),false);
  Require(type.Get(), "type object absent");
  return type;
}
inline bool Matches(void* type, const char* expected) {
  auto name = il2cpp_type_get_name(type);
  if (!name) return false;
  bool same = strcmp(name,expected)==0;
  il2cpp_free(const_cast<char*>(name));
  return same;
}
inline void* Method(void* klass, const char* name, std::initializer_list<const char*> args,
                    const char* result, bool isStatic) {
  void* iter = nullptr;
  while (auto m = il2cpp_class_get_methods(klass,&iter)) {
    if (strcmp(il2cpp_method_get_name(m),name) || il2cpp_method_get_param_count(m)!=args.size()) continue;
    uint32_t flags = 0;
    if (bool(il2cpp_method_get_flags(m,&flags)&16)!=isStatic ||
        !Matches(il2cpp_method_get_return_type(m),result)) continue;
    uint32_t index = 0;
    bool match = true;
    for (auto arg : args) if (!Matches(il2cpp_method_get_param(m,index++),arg)) { match=false; break; }
    if (match) return m;
  }
  throw std::runtime_error(std::string("method absent: ") + name);
}
inline void* Call(void* m, void* self=nullptr, void** args=nullptr) {
  void* error = nullptr;
  auto value = il2cpp_runtime_invoke(m,self,args,&error);
  if (error) throw std::runtime_error(std::string("managed call failed: ") + il2cpp_method_get_name(m));
  return value;
}
template<class T> T Scalar(void* m,void* self=nullptr,void** args=nullptr) {
  auto boxed = Call(m,self,args);
  Require(boxed,"missing scalar");
  T value{};
  memcpy(&value,il2cpp_object_unbox(boxed),sizeof(T));
  return value;
}
inline void *alive, *getName, *destroy, *mainThread;
inline void Bind() {
  Require(Resolve() && il2cpp_domain_get_assemblies && il2cpp_assembly_get_image &&
          il2cpp_image_get_class_count && il2cpp_image_get_class && il2cpp_class_get_name &&
          il2cpp_class_get_namespace && il2cpp_class_get_type && il2cpp_type_get_object &&
          il2cpp_type_get_name && il2cpp_free && il2cpp_method_get_param_count &&
          il2cpp_method_get_flags && il2cpp_method_get_return_type && il2cpp_method_get_param &&
          il2cpp_runtime_invoke && il2cpp_object_unbox && il2cpp_gchandle_new &&
          il2cpp_gchandle_get_target && il2cpp_gchandle_free,
          "IL2CPP API unavailable");
  auto domain = il2cpp_domain_get();
  Require(domain,"Unity not initialized");
  size_t count = 0;
  auto assemblies = il2cpp_domain_get_assemblies(domain,&count);
  Require(assemblies,"no assemblies");
  auto obj = Class("UnityEngine","Object",assemblies,count);
  mainThread = Method(obj,"CurrentThreadIsMainThread",{},"System.Boolean",true);
  Require(Scalar<bool>(mainThread),"window is not on Unity main thread");
  alive = Method(obj,"op_Implicit",{"UnityEngine.Object"},"System.Boolean",true);
  getName = Method(obj,"get_name",{},"System.String",false);
  destroy = Method(obj,"Destroy",{"UnityEngine.Object"},"System.Void",true);
}
inline bool Alive(void* obj) { return obj && Scalar<bool>(alive,nullptr,&obj); }
inline std::string Name(void* obj) {
  char text[4096]{};
  return ReadStrUtf8(Call(getName,obj),text,sizeof(text))>0 ? text : "";
}
inline void DestroyObject(void* obj) noexcept {
  try { if (Alive(obj)) Call(destroy,nullptr,&obj); }
  catch (...) { Log("Destroy failed"); }
}
inline std::vector<void*> ReferenceArray(void* array) {
  static_assert(sizeof(void*)==8);
  Require(array,"missing Image array");
  size_t length = 0;
  memcpy(&length,static_cast<char*>(array)+24,sizeof(length));
  Require(length < 1000000,"bad Image array length");
  auto items = static_cast<void**>(array)+4;
  return std::vector<void*>(items,items+length);
}
} // namespace UnityApi
} // namespace Entry
