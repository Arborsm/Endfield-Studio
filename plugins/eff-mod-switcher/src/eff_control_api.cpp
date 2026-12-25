#include "eff_control_api.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>

#include <algorithm>
#include <system_error>

namespace fs = std::filesystem;

namespace EffControlApi {

Exports Probe() {
  HMODULE eff = GetModuleHandleW(L"eff.dll");
  if (!eff) return {};
  return {true,
          reinterpret_cast<FnSetModControlValue>(GetProcAddress(eff, "EFF_SetModControlValue")),
          reinterpret_cast<FnInvokeModBinding>(GetProcAddress(eff, "EFF_InvokeModBinding"))};
}

bool Available() {
  const auto api = Probe();
  return api.setValue && api.invoke;
}

std::string Sha256Hex(const unsigned char* data, size_t size) {
  BCRYPT_ALG_HANDLE alg = nullptr;
  BCRYPT_HASH_HANDLE hash = nullptr;
  unsigned char digest[32]{};
  if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) {
    return {};
  }
  NTSTATUS status = BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0);
  if (status >= 0 && size) {
    status = BCryptHashData(hash, const_cast<unsigned char*>(data), static_cast<ULONG>(size), 0);
  }
  if (status >= 0) {
    status = BCryptFinishHash(hash, digest, sizeof(digest), 0);
  }
  if (hash) BCryptDestroyHash(hash);
  BCryptCloseAlgorithmProvider(alg, 0);
  if (status < 0) return {};
  static constexpr char kDigits[] = "0123456789ABCDEF";
  std::string out;
  out.reserve(64);
  for (unsigned char b : digest) {
    out.push_back(kDigits[b >> 4]);
    out.push_back(kDigits[b & 15]);
  }
  return out;
}

std::string InstanceIdFromNormalizedPath(const std::string& authorId,
                                         const std::string& normalizedPath) {
  return authorId + "_INSTANCE_" +
         Sha256Hex(reinterpret_cast<const unsigned char*>(normalizedPath.data()),
                   normalizedPath.size());
}

std::string NormalizeCanonicalPath(const fs::path& root) {
  std::error_code ec;
  fs::path p = fs::weakly_canonical(root, ec);
  if (ec) p = fs::absolute(root, ec);
  // EiemFileIo::LowerInvariantUtf8Path lowercases Unicode, not just ASCII.
  std::wstring path = p.wstring();
  std::replace(path.begin(), path.end(), L'\\', L'/');
  const int length = static_cast<int>(path.size());
  const int needed = LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, path.data(), length,
                                   nullptr, 0, nullptr, nullptr, 0);
  if (needed > 0) {
    std::wstring lower(needed, L'\0');
    if (LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, path.data(), length,
                      lower.data(), needed, nullptr, nullptr, 0)) path.swap(lower);
  }
  const auto utf8 = fs::path(path).u8string();
  return {reinterpret_cast<const char*>(utf8.data()), utf8.size()};
}

std::string InstalledInstanceId(const std::string& authorId, const fs::path& root) {
  if (authorId.empty()) return {};
  return InstanceIdFromNormalizedPath(authorId, NormalizeCanonicalPath(root));
}

}  // namespace EffControlApi
