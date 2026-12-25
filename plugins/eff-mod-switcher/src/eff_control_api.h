#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_CONTROL_API_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_CONTROL_API_H_

#include <cstddef>
#include <filesystem>
#include <string>

// Official EFF control API client (v2.0.19+).
//
// v2.0.19 absorbed the targeted-control PR into the unified animation runtime:
// eff.dll exports EFF_InvokeModBinding / EFF_SetModControlValue, both draining
// through the upstream thread-safe panel queue with declaration and range
// validation. They are callable from any thread — no hooks, no capture, no
// ABI layout assumptions. Older eff.dll builds without these exports are not
// supported by this plugin revision.
namespace EffControlApi {

using FnSetModControlValue = bool (*)(const char*, const char*, double, const char*);
using FnInvokeModBinding = bool (*)(const char*, const char*, const char*);

// Resolve once per gesture/update, not at plugin startup: eff.dll may load later.
// A loaded but incompatible DLL must never be mistaken for standalone preview.
struct Exports {
  bool loaded = false;
  FnSetModControlValue setValue = nullptr;
  FnInvokeModBinding invoke = nullptr;
};
Exports Probe();
bool Available();

// ---- Instance id algorithm (must match upstream InstalledInstanceId) ----
std::string Sha256Hex(const unsigned char* data, size_t size);
std::string InstanceIdFromNormalizedPath(const std::string& authorId,
                                         const std::string& normalizedPath);
std::string NormalizeCanonicalPath(const std::filesystem::path& root);
std::string InstalledInstanceId(const std::string& authorId, const std::filesystem::path& root);

}  // namespace EffControlApi

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_CONTROL_API_H_
