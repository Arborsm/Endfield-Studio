#include "switcher_core.h"

#include <cwchar>
#include <fstream>
#include <system_error>

namespace SwitcherCore {

std::wstring Utf8ToWide(const std::string& s) {
  if (s.empty()) return {};
  int len = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
  if (len <= 0) return {};
  std::wstring out(static_cast<size_t>(len), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), len);
  return out;
}

std::string WideToUtf8(const std::wstring& w) {
  if (w.empty()) return {};
  int len = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0,
                                nullptr, nullptr);
  if (len <= 0) return {};
  std::string out(static_cast<size_t>(len), '\0');
  WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), out.data(), len, nullptr,
                      nullptr);
  return out;
}

bool IsModIniName(const std::wstring& name) { return _wcsicmp(name.c_str(), L"mod.ini") == 0; }

bool IsModIniOffName(const std::wstring& name) {
  return _wcsicmp(name.c_str(), L"mod.ini.off") == 0;
}

bool Manager::RenameWithRetry(const fs::path& src, const fs::path& dst, int attempts,
                              DWORD delayMs) {
  DWORD err = 0;
  for (int i = 0; i < attempts; ++i) {
    if (MoveFileExW(src.c_str(), dst.c_str(), MOVEFILE_REPLACE_EXISTING)) {
      return true;
    }
    err = GetLastError();
    if (err != ERROR_ACCESS_DENIED && err != ERROR_SHARING_VIOLATION &&
        err != ERROR_LOCK_VIOLATION) {
      break;
    }
    Sleep(delayMs);
  }
  Log("RenameWithRetry failed: " + WideToUtf8(src.wstring()) + " -> " + WideToUtf8(dst.wstring()) +
      " err=" + std::to_string(err));
  return false;
}

int Manager::SetInisLiveLocked(const fs::path& folder, bool makeLive, int& failed) {
  failed = 0;
  int switched = 0;
  // Excluded folders are owned by another tool; never rename their ini files.
  if (IsExcludedFolderName(folder.filename().wstring())) return 0;
  // Collect candidates first - mutating during enumeration invalidates iterators.
  std::vector<fs::path> targets;
  std::error_code ec;
  fs::recursive_directory_iterator it(folder, fs::directory_options::skip_permission_denied, ec);
  fs::recursive_directory_iterator end;
  while (!ec && it != end) {
    const fs::path p = it->path();
    if (it->is_directory(ec)) {
      const std::wstring fn = p.filename().wstring();
      if (!fn.empty() && fn[0] == L'.') it.disable_recursion_pending();
    } else if (it->is_regular_file(ec)) {
      const std::wstring fn = p.filename().wstring();
      if (makeLive ? IsModIniOffName(fn) : IsModIniName(fn)) {
        targets.push_back(p);
      }
    }
    it.increment(ec);
  }
  for (const auto& src : targets) {
    fs::path dst = src.parent_path() / (makeLive ? L"mod.ini" : L"mod.ini.off");
    if (RenameWithRetry(src, dst)) {
      ++switched;
    } else {
      ++failed;
    }
  }
  if (switched > 0 || failed > 0) {
    Log(std::string("SetInisLive ") + (makeLive ? "ON " : "OFF ") + WideToUtf8(folder.wstring()) +
        " switched=" + std::to_string(switched) + " failed=" + std::to_string(failed));
  }
  return switched;
}

bool Manager::MoveFolderLocked(const fs::path& src, const fs::path& dst, bool withRetry,
                               fs::path* finalOut) {
  // Excluded folders must stay exactly where their owner put them.
  if (IsExcludedFolderName(src.filename().wstring())) {
    Log("MoveFolderLocked skipped excluded folder: " + WideToUtf8(src.wstring()));
    return false;
  }
  std::error_code ec;
  if (!fs::exists(src, ec)) return false;
  fs::create_directories(dst.parent_path(), ec);

  fs::path finalDst = dst;
  if (fs::exists(dst, ec)) {
    // Avoid clobbering a duplicate folder name: append short numeric suffix.
    for (int n = 2; n < 100; ++n) {
      finalDst = dst.parent_path() / (dst.filename().wstring() + L"_" + std::to_wstring(n));
      if (!fs::exists(finalDst, ec)) break;
    }
  }

  const int attempts = withRetry ? 6 : 2;
  DWORD err = 0;
  for (int i = 0; i < attempts; ++i) {
    if (MoveFileExW(src.c_str(), finalDst.c_str(), MOVEFILE_COPY_ALLOWED)) {
      if (finalOut) *finalOut = finalDst;
      return true;
    }
    err = GetLastError();
    if (err != ERROR_ACCESS_DENIED && err != ERROR_SHARING_VIOLATION &&
        err != ERROR_LOCK_VIOLATION) {
      break;
    }
    Sleep(150);
  }
  Log("MoveFileExW failed: " + WideToUtf8(src.wstring()) + " -> " + WideToUtf8(finalDst.wstring()) +
      " err=" + std::to_string(err));
  return false;
}

void Manager::SetManagedMarkerLocked(const fs::path& folder, bool mark) {
  // Excluded folders must stay byte-identical to what their owner published;
  // our .eff_managed marker is what breaks the owner's cache validation.
  if (IsExcludedFolderName(folder.filename().wstring())) return;
  std::error_code ec;
  fs::path marker = folder / L".eff_managed";
  if (mark) {
    std::ofstream ofs(marker, std::ios::binary | std::ios::trunc);
    if (ofs) ofs << "managed=1\n";
  } else {
    fs::remove(marker, ec);
  }
}

}  // namespace SwitcherCore
