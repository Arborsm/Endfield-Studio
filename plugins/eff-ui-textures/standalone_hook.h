#pragma once
#include <windows.h>
#include "MinHook.h"
#include "il2cpp_api.h"
#include "unity.h"

#include <atomic>
#include <cstring>
#include <string>
#include <thread>

void Log(const char* fmt, ...);
extern "C" __declspec(dllexport) void EFF_UI_FrameV1() noexcept;
extern "C" __declspec(dllexport) void EFF_UI_SceneChangeV1();

namespace Entry::StandaloneHook {

namespace {

using FnInstanceVoid = void (*)(void* self, const void* methodInfo);
using FnGetActiveSceneInjected = void (*)(int* outSceneHandle);
using FnSceneBoolIcall = bool (*)(int sceneHandle);

std::atomic<bool> g_started{false};
std::atomic<bool> g_stopping{false};
std::atomic<bool> g_hooked{false};
std::atomic<bool> g_inHook{false};
std::atomic<DWORD> g_mainTid{0};

void* g_hookAddr = nullptr;
FnInstanceVoid g_origInstance = nullptr;
FnGetActiveSceneInjected g_getActiveScene = nullptr;
FnSceneBoolIcall g_sceneIsLoaded = nullptr;
std::string g_hookName;

struct MethodInfoHead {
  void* methodPointer;
};

void ResolveSceneHelpers() noexcept {
  if (!il2cpp_resolve_icall) return;
  if (!g_getActiveScene) {
    g_getActiveScene = reinterpret_cast<FnGetActiveSceneInjected>(
        il2cpp_resolve_icall("UnityEngine.SceneManagement.SceneManager::GetActiveScene_Injected(UnityEngine.SceneManagement.Scene&)"));
  }
  if (!g_sceneIsLoaded) {
    g_sceneIsLoaded = reinterpret_cast<FnSceneBoolIcall>(
        il2cpp_resolve_icall("UnityEngine.SceneManagement.Scene::GetIsLoadedInternal(System.Int32)"));
  }
}

bool CheckMainThread() noexcept {
  const DWORD cur = GetCurrentThreadId();
  const DWORD cached = g_mainTid.load(std::memory_order_relaxed);
  if (cached != 0) return cur == cached;
  try {
    if (!UnityApi::mainThread) {
      auto domain = il2cpp_domain_get ? il2cpp_domain_get() : nullptr;
      if (!domain) return false;
      size_t count = 0;
      auto assemblies = il2cpp_domain_get_assemblies(domain, &count);
      if (!assemblies || !count) return false;
      auto obj = FindClass("UnityEngine", "Object", assemblies, count);
      if (!obj) return false;
      UnityApi::mainThread = UnityApi::Method(obj, "CurrentThreadIsMainThread", {}, "System.Boolean", true);
    }
    if (UnityApi::mainThread && UnityApi::Scalar<bool>(UnityApi::mainThread)) {
      g_mainTid.store(cur, std::memory_order_relaxed);
      return true;
    }
  } catch (...) {
  }
  return false;
}

void OnMainThreadTick() noexcept {
  if (g_stopping.load(std::memory_order_relaxed) || !UnityApi::managedAlive.load(std::memory_order_relaxed)) return;
  if (g_inHook.exchange(true, std::memory_order_acquire)) return;
  try {
    const ULONGLONG now = GetTickCount64();
    static ULONGLONG lastCheck = 0;
    if (now - lastCheck >= 33) {
      lastCheck = now;
      if (CheckMainThread()) {
        ResolveSceneHelpers();
        bool loading = false;
        static int lastSceneHandle = 0;
        static bool wasLoading = false;
        if (g_getActiveScene) {
          int handle = 0;
          g_getActiveScene(&handle);
          const bool loaded = (handle != 0) && (!g_sceneIsLoaded || g_sceneIsLoaded(handle));
          if (!loaded) {
            loading = true;
            if (!wasLoading) {
              wasLoading = true;
              EFF_UI_SceneChangeV1();
            }
          } else {
            if (wasLoading || (lastSceneHandle != 0 && lastSceneHandle != handle)) {
              EFF_UI_SceneChangeV1();
            }
            wasLoading = false;
            lastSceneHandle = handle;
          }
        }
        if (!loading) {
          EFF_UI_FrameV1();
        }
      }
    }
  } catch (...) {
  }
  g_inHook.store(false, std::memory_order_release);
}

void DetourInstance(void* self, const void* methodInfo) {
  if (g_origInstance) g_origInstance(self, methodInfo);
  OnMainThreadTick();
}

void* FindZeroArgVoidInstanceMethod(void** assemblies, size_t count, const char* ns, const char* clsName,
                                    const char* methodName) noexcept {
  try {
    auto klass = FindClass(ns, clsName, assemblies, count);
    if (!klass) return nullptr;
    void* method = UnityApi::Method(klass, methodName, {}, "System.Void", false);
    if (!method) return nullptr;
    return reinterpret_cast<MethodInfoHead*>(method)->methodPointer;
  } catch (...) {
    return nullptr;
  }
}

bool TryInstallHook(void** assemblies, size_t count) noexcept {
  // Ordered candidates chosen strictly to avoid methods hooked by EFF
  // (EFF hooks Beyond.TailGameLoop.LateUpdate and UnityEngine.Canvas.Send*WillRenderCanvases).
  struct Candidate {
    const char* ns;
    const char* cls;
    const char* method;
    const char* label;
  };
  static constexpr Candidate kCandidates[] = {
      {"UnityEngine.EventSystems", "EventSystem", "Update", "EventSystem.Update"},
      {"UnityEngine.UI", "CanvasUpdateRegistry", "PerformUpdate", "CanvasUpdateRegistry.PerformUpdate"},
      {"Beyond", "TailGameLoop", "Update", "Beyond.TailGameLoop.Update"},
  };
  for (const auto& c : kCandidates) {
    void* addr = FindZeroArgVoidInstanceMethod(assemblies, count, c.ns, c.cls, c.method);
    if (!addr) continue;
    MH_STATUS st = MH_CreateHook(addr, reinterpret_cast<void*>(&DetourInstance),
                                 reinterpret_cast<void**>(&g_origInstance));
    if (st != MH_OK) {
      Log("[UI-TEX-HOOK] MH_CreateHook failed for %s (status=%d)", c.label, int(st));
      continue;
    }
    st = MH_EnableHook(addr);
    if (st != MH_OK) {
      MH_RemoveHook(addr);
      g_origInstance = nullptr;
      Log("[UI-TEX-HOOK] MH_EnableHook failed for %s (status=%d)", c.label, int(st));
      continue;
    }
    g_hookAddr = addr;
    g_hookName = c.label;
    g_hooked.store(true, std::memory_order_release);
    Log("[UI-TEX-HOOK] installed standalone main-thread hook: %s (%p)", c.label, addr);
    return true;
  }
  return false;
}

void InitWorker() noexcept {
  // Wait for GameAssembly.dll and IL2CPP domain + assemblies to initialize.
  const MH_STATUS initSt = MH_Initialize();
  if (initSt != MH_OK && initSt != MH_ERROR_ALREADY_INITIALIZED) {
    Log("[UI-TEX-HOOK] MH_Initialize failed (status=%d)", int(initSt));
    return;
  }
  for (int attempt = 0; attempt < 600 && !g_stopping.load(std::memory_order_relaxed); ++attempt) {
    if (GetModuleHandleW(L"GameAssembly.dll") && Resolve() && il2cpp_domain_get && il2cpp_domain_get_assemblies &&
        il2cpp_class_get_methods && il2cpp_method_get_name && il2cpp_method_get_param_count &&
        il2cpp_method_get_flags && il2cpp_method_get_return_type && il2cpp_type_get_name && il2cpp_free) {
      void* domain = il2cpp_domain_get();
      if (domain) {
        size_t count = 0;
        void** assemblies = il2cpp_domain_get_assemblies(domain, &count);
        if (assemblies && count > 10) {
          if (TryInstallHook(assemblies, count)) {
            return;
          }
        }
      }
    }
    Sleep(250);
  }
  if (!g_stopping.load(std::memory_order_relaxed)) {
    Log("[UI-TEX-HOOK] timed out waiting for Unity main-thread hook candidate");
  }
}

DWORD WINAPI InitWorkerProc(LPVOID) noexcept {
  InitWorker();
  return 0;
}

}  // namespace

inline void Start() {
  if (g_started.exchange(true)) return;
  g_stopping.store(false);
  HANDLE th = CreateThread(nullptr, 0, InitWorkerProc, nullptr, 0, nullptr);
  if (th) {
    CloseHandle(th);
  } else {
    g_started.store(false);
    Log("[UI-TEX-HOOK] CreateThread failed (err=%lu)", GetLastError());
  }
}

inline void Stop() noexcept {
  g_stopping.store(true, std::memory_order_release);
  if (g_hooked.exchange(false) && g_hookAddr) {
    MH_DisableHook(g_hookAddr);
    MH_RemoveHook(g_hookAddr);
    g_hookAddr = nullptr;
  }
}

inline const char* ActiveHookName() noexcept {
  return g_hooked.load(std::memory_order_acquire) ? g_hookName.c_str() : "";
}

}  // namespace Entry::StandaloneHook
