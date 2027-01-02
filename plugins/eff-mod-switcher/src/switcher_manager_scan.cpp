#include "switcher_core.h"

#include <algorithm>
#include <cstdint>
#include <cwchar>
#include <fstream>
#include <mutex>
#include <system_error>

namespace SwitcherCore {

int PreviewNamePriority(const std::wstring& lowerName) {
  if (lowerName == L"preview.jpg" || lowerName == L"preview.jpeg" || lowerName == L"preview.png") {
    return 100;
  }
  if (lowerName == L"1.jpg" || lowerName == L"1.jpeg" || lowerName == L"1.png") {
    return 90;
  }
  if (lowerName == L"cover.jpg" || lowerName == L"cover.png" || lowerName == L"thumb.jpg" ||
      lowerName == L"thumb.png") {
    return 80;
  }
  return 0;
}

void ConsiderIniCandidate(fs::path& best, const fs::path& cand) {
  if (best.empty() || cand.wstring().size() < best.wstring().size() ||
      (cand.wstring().size() == best.wstring().size() && cand.wstring() < best.wstring())) {
    best = cand;
  }
}

namespace {

std::vector<std::wstring>& ScanExclusions() {
  static NoDestructor<std::vector<std::wstring>> list;
  return *list;
}

std::mutex& ScanExclusionsMutex() {
  static NoDestructor<std::mutex> mu;
  return *mu;
}

wchar_t LowerWide(wchar_t c) {
  return (c >= L'A' && c <= L'Z') ? static_cast<wchar_t>(c - L'A' + L'a') : c;
}

// Case-insensitive glob: '*' matches any run, '?' matches one character.
bool GlobMatch(const std::wstring& pattern, const std::wstring& text) {
  size_t p = 0;
  size_t t = 0;
  size_t star = std::wstring::npos;
  size_t mark = 0;
  while (t < text.size()) {
    if (p < pattern.size() &&
        (pattern[p] == L'?' || LowerWide(pattern[p]) == LowerWide(text[t]))) {
      ++p;
      ++t;
    } else if (p < pattern.size() && pattern[p] == L'*') {
      star = p++;
      mark = t;
    } else if (star != std::wstring::npos) {
      p = star + 1;
      t = ++mark;
    } else {
      return false;
    }
  }
  while (p < pattern.size() && pattern[p] == L'*') ++p;
  return p == pattern.size();
}

}  // namespace

void SetScanExclusions(std::vector<std::wstring> names) {
  std::lock_guard<std::mutex> lk(ScanExclusionsMutex());
  auto& list = ScanExclusions();
  list.clear();
  for (auto& name : names) {
    size_t begin = 0;
    while (begin < name.size() && (name[begin] == L' ' || name[begin] == L'\t')) ++begin;
    size_t end = name.size();
    while (end > begin && (name[end - 1] == L' ' || name[end - 1] == L'\t')) --end;
    if (end > begin) list.emplace_back(name, begin, end - begin);
  }
}

bool IsExcludedFolderName(const std::wstring& name) {
  if (name.empty()) return false;
  if (_wcsicmp(name.c_str(), L".textures") == 0) return true;
  std::lock_guard<std::mutex> lk(ScanExclusionsMutex());
  for (const auto& pattern : ScanExclusions()) {
    if (GlobMatch(pattern, name)) return true;
  }
  return false;
}

namespace {

bool IsReparsePointPath(const fs::path& p) {
  DWORD attrs = GetFileAttributesW(p.c_str());
  return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
}

// Match EFF v2.0.41 PR #33: allow only NTFS mount-point directory junctions,
// rejecting symlinks and other reparse points.
bool IsTopLevelNtfsJunction(const fs::path& p) {
  WIN32_FIND_DATAW fd{};
  HANDLE h = FindFirstFileW(p.c_str(), &fd);
  if (h == INVALID_HANDLE_VALUE) return false;
  FindClose(h);
  if ((fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == 0) return false;
  if ((fd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) == 0) return false;
  return fd.dwReserved0 == IO_REPARSE_TAG_MOUNT_POINT;
}

bool ReadAllowModJunctions(const fs::path& pluginDir) {
  std::ifstream ifs(pluginDir / L"eff.ini", std::ios::binary);
  if (!ifs) return false;
  bool inCompat = false;
  std::string line;
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    size_t s = 0;
    while (s < line.size() && (line[s] == ' ' || line[s] == '\t')) ++s;
    std::string trimmed = line.substr(s);
    if (trimmed.empty() || trimmed[0] == ';' || trimmed[0] == '#') continue;
    if (trimmed.front() == '[' && trimmed.back() == ']') {
      std::string sec = trimmed.substr(1, trimmed.size() - 2);
      for (char& c : sec) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
      }
      inCompat = (sec == "compatibility");
      continue;
    }
    if (!inCompat) continue;
    size_t eq = trimmed.find('=');
    if (eq == std::string::npos) continue;
    std::string key = trimmed.substr(0, eq);
    while (!key.empty() && (key.back() == ' ' || key.back() == '\t')) key.pop_back();
    for (char& c : key) {
      if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    if (key != "allow_mod_junctions") continue;
    std::string val = trimmed.substr(eq + 1);
    size_t comment = val.find_first_of(";#");
    if (comment != std::string::npos) val.resize(comment);
    size_t vs = 0;
    while (vs < val.size() && (val[vs] == ' ' || val[vs] == '\t')) ++vs;
    size_t ve = val.size();
    while (ve > vs && (val[ve - 1] == ' ' || val[ve - 1] == '\t')) --ve;
    val = val.substr(vs, ve - vs);
    for (char& c : val) {
      if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return val == "1" || val == "true" || val == "yes" || val == "on";
  }
  return false;
}

}  // namespace

FolderInfo ScanFolderInfo(const fs::path& folder) {
  FolderInfo info;
  uint64_t total = 0;
  int bestPreviewPrio = 0;
  std::error_code ec;
  fs::recursive_directory_iterator it(folder, fs::directory_options::skip_permission_denied, ec);
  fs::recursive_directory_iterator end;
  while (!ec && it != end) {
    const fs::path p = it->path();
    // Never follow nested reparse points inside a Mod resource tree (EFF PR #33).
    if (IsReparsePointPath(p)) {
      if (it->is_directory(ec)) it.disable_recursion_pending();
      it.increment(ec);
      continue;
    }
    if (it->is_directory(ec)) {
      const std::wstring fn = p.filename().wstring();
      if (!fn.empty() && fn[0] == L'.') it.disable_recursion_pending();
    } else if (it->is_regular_file(ec)) {
      total += it->file_size(ec);
      const std::wstring fn = p.filename().wstring();
      if (IsModIniName(fn)) {
        info.hasLive = true;
        ConsiderIniCandidate(info.firstLive, p);
      } else if (IsModIniOffName(fn)) {
        info.hasOff = true;
        ConsiderIniCandidate(info.firstOff, p);
      } else if (p.parent_path() == folder) {
        std::wstring low = fn;
        for (wchar_t& c : low) {
          if (c >= L'A' && c <= L'Z') c = static_cast<wchar_t>(c - L'A' + L'a');
        }
        int prio = PreviewNamePriority(low);
        if (prio > bestPreviewPrio) {
          bestPreviewPrio = prio;
          info.previewPath = p;
        }
      }
    }
    it.increment(ec);
  }
  info.sizeMb = static_cast<double>(total) / (1024.0 * 1024.0);
  return info;
}

const CharacterGroup* Manager::FindGroupLocked(const std::string& key) const {
  for (const auto& g : groups) {
    if (g.charKey == key) return &g;
  }
  return nullptr;
}

void Manager::ScanLocked() {
  std::map<std::string, CharacterGroup> byChar;
  const bool allowModJunctions = ReadAllowModJunctions(modsDir.parent_path());
  auto scanOneRoot = [&](const fs::path& root, bool inMods) {
    std::error_code ec;
    if (!fs::is_directory(root, ec)) return;
    for (const auto& ent : fs::directory_iterator(root, ec)) {
      const bool reparse = IsReparsePointPath(ent.path());
      bool isJunction = false;
      if (reparse) {
        if (!inMods || !allowModJunctions || !IsTopLevelNtfsJunction(ent.path())) continue;
        isJunction = true;
      }
      if (!ent.is_directory(ec)) continue;
      std::wstring fn = ent.path().filename().wstring();
      if (!fn.empty() && fn[0] == L'.') continue;
      if (IsExcludedFolderName(fn)) continue;
      FolderInfo info = ScanFolderInfo(ent.path());
      if (!info.hasLive && !info.hasOff) continue;
      ModEntry m;
      m.folderName = fn;
      m.inMods = inMods;
      m.isJunction = isJunction;
      m.live = info.hasLive;
      m.active = inMods && info.hasLive;
      m.sizeMb = info.sizeMb;
      m.previewPath = info.previewPath;
      const fs::path parseFrom = info.hasLive ? info.firstLive : info.firstOff;
      ParseModIni(parseFrom, ent.path(), fn, m);
      auto& grp = byChar[m.charKey];
      if (grp.charKey.empty()) {
        grp.charKey = m.charKey;
        grp.charDisplay = m.charDisplay;
      }
      if (m.active) grp.activeCount++;
      grp.mods.push_back(std::move(m));
    }
  };

  scanOneRoot(modsDir, true);
  scanOneRoot(libraryDir, false);

  groups.clear();
  for (auto& kv : byChar) {
    auto& g = kv.second;
    std::sort(g.mods.begin(), g.mods.end(), [](const ModEntry& a, const ModEntry& b) {
      if (a.active != b.active) return a.active > b.active;
      return _wcsicmp(a.folderName.c_str(), b.folderName.c_str()) < 0;
    });
    groups.push_back(std::move(g));
  }
  std::sort(groups.begin(), groups.end(), [](const CharacterGroup& a, const CharacterGroup& b) {
    bool aOther = (a.charKey == "other");
    bool bOther = (b.charKey == "other");
    if (aOther != bOther) return !aOther;
    if ((a.activeCount > 0) != (b.activeCount > 0)) {
      return a.activeCount > b.activeCount;
    }
    if (a.mods.size() != b.mods.size()) {
      return a.mods.size() > b.mods.size();
    }
    return a.charDisplay < b.charDisplay;
  });
}

int Manager::EnforceMutexLocked(bool reloadIfActed, const std::string& onlyChar) {
  int totalDisabled = 0;
  int disableFailed = 0;
  bool changed = false;
  for (const auto& grp : groups) {
    if (grp.activeCount <= 1 || grp.charKey == "other" || multiModCharacters.count(grp.charKey) ||
        (!onlyChar.empty() && grp.charKey != onlyChar)) continue;

    // ScanLocked sorts active entries first, in ascending folder order.
    const auto end = grp.mods.begin() + grp.activeCount;
    auto winner = end - 1;
    const auto sel = selectedByChar.find(grp.charKey);
    if (sel != selectedByChar.end()) {
      const auto match = std::find_if(grp.mods.begin(), end, [&](const ModEntry& m) {
        return m.folderName == sel->second;
      });
      if (match != end) winner = match;
    }
    for (auto m = grp.mods.begin(); m != end; ++m) {
      if (m == winner) continue;
      int failed = 0;
      int n = SetInisLiveLocked(modsDir / m->folderName, false, failed);
      if (n > 0) changed = true;
      if (n == 0 || failed > 0) {
        ++disableFailed;
        continue;
      }
      ++totalDisabled;
      SetManagedMarkerLocked(modsDir / m->folderName, false);
      Log("EnforceMutex: char=" + grp.charKey + " disabled conflicting " +
          WideToUtf8(m->folderName) + " (kept " + WideToUtf8(winner->folderName) + ")");
    }
  }

  if (changed) {
    ScanLocked();
    // Best-effort organizational move of everything that is now ini-off.
    ReconcileLibraryPlacementLocked();
    if (reloadIfActed) {
      std::wstring reloadNote;
      TriggerEffReload(reloadNote);
      ScheduleReloadRetriesLocked();
    }
    lastStatus =
        SwitcherI18n::trf("core.mutex.summary", {{L"count", std::to_wstring(totalDisabled)}});
  }
  if (disableFailed) {
    lastStatus += SwitcherI18n::trf("core.select.disable_warning",
                                    {{L"count", std::to_wstring(disableFailed)}});
  }
  return totalDisabled;
}

void Manager::ReconcileLibraryPlacementLocked() {
  std::error_code ec;
  if (!fs::is_directory(modsDir, ec)) return;
  std::vector<std::wstring> strays;
  for (const auto& ent : fs::directory_iterator(modsDir, ec)) {
    if (IsReparsePointPath(ent.path())) continue;  // Never move external NTFS junctions into mod_library.
    if (!ent.is_directory(ec)) continue;
    std::wstring fn = ent.path().filename().wstring();
    if (!fn.empty() && fn[0] == L'.') continue;
    if (IsExcludedFolderName(fn)) continue;
    FolderInfo info = ScanFolderInfo(ent.path());
    if (!info.hasLive && info.hasOff) strays.push_back(fn);
  }
  bool anyMoved = false;
  for (const auto& fn : strays) {
    if (MoveFolderLocked(modsDir / fn, libraryDir / fn, false)) {
      anyMoved = true;
      Log("Reconcile: organized disabled folder into mod_library: " + WideToUtf8(fn));
    }
  }
  if (anyMoved) ScanLocked();
}

void Manager::SaveUiPrefs(int posX, int posY, int width, int height, int opacityPct,
                          int bgAlphaPct, int theme, int uiScale, int fontScale) {
  std::lock_guard<std::mutex> lk(mtx);
  uiPosX = posX;
  uiPosY = posY;
  uiWidth = width;
  uiHeight = height;
  uiOpacityPct = std::clamp(opacityPct, 35, 100);
  uiBgAlphaPct = std::clamp(bgAlphaPct, 20, 100);
  uiTheme = std::clamp(theme, 0, 3);
  uiScalePct = std::clamp(uiScale, 75, 150);
  uiFontScalePct = std::clamp(fontScale, 80, 140);
  SaveStateLocked();
}

void Manager::SaveStateLocked() {
  if (stateFile.empty()) return;
  std::ofstream ofs(stateFile, std::ios::trunc | std::ios::binary);
  if (!ofs.is_open() || !ofs.good()) return;
  ofs << "suspended=" << (globalSuspended ? "1" : "0") << "\r\n";
  ofs << "block_hotkeys_v2=" << (blockModHotkeys ? "1" : "0") << "\r\n";
  if (uiPosX != INT_MIN) ofs << "ui_x=" << uiPosX << "\r\n";
  if (uiPosY != INT_MIN) ofs << "ui_y=" << uiPosY << "\r\n";
  if (uiWidth > 0) ofs << "ui_w=" << uiWidth << "\r\n";
  if (uiHeight > 0) ofs << "ui_h=" << uiHeight << "\r\n";
  ofs << "ui_opacity=" << std::clamp(uiOpacityPct, 35, 100) << "\r\n";
  ofs << "ui_bg_alpha=" << std::clamp(uiBgAlphaPct, 20, 100) << "\r\n";
  ofs << "ui_theme=" << std::clamp(uiTheme, 0, 3) << "\r\n";
  ofs << "ui_scale=" << std::clamp(uiScalePct, 75, 150) << "\r\n";
  ofs << "ui_font_scale=" << std::clamp(uiFontScalePct, 80, 140) << "\r\n";
  for (const auto& key : multiModCharacters) ofs << "multi=" << key << "\r\n";
  for (const auto& fn : suspendedFolders) {
    ofs << "mod=" << WideToUtf8(fn) << "\r\n";
  }
  for (const auto& kv : selectedByChar) {
    ofs << "sel_" << kv.first << "=" << WideToUtf8(kv.second) << "\r\n";
  }
  ofs.flush();
}

void Manager::LoadStateLocked() {
  globalSuspended = false;
  suspendedFolders.clear();
  blockModHotkeys = false;
  multiModCharacters.clear();
  selectedByChar.clear();
  uiPosX = INT_MIN;
  uiPosY = INT_MIN;
  uiWidth = 0;
  uiHeight = 0;
  uiOpacityPct = 96;
  uiBgAlphaPct = 96;
  uiTheme = 0;
  uiScalePct = 100;
  uiFontScalePct = 100;
  std::ifstream ifs(stateFile, std::ios::binary);
  if (!ifs) return;
  auto parseInt = [](const std::string& s, int fallback) -> int {
    try {
      return std::stoi(s);
    } catch (...) {
      return fallback;
    }
  };
  std::string line;
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line == "suspended=1") {
      globalSuspended = true;
    } else if (line == "block_hotkeys_v2=0" || line == "block_hotkeys_v2=1") {
      blockModHotkeys = line.back() == '1';
    } else if (line.rfind("ui_x=", 0) == 0) {
      uiPosX = parseInt(line.substr(5), INT_MIN);
    } else if (line.rfind("ui_y=", 0) == 0) {
      uiPosY = parseInt(line.substr(5), INT_MIN);
    } else if (line.rfind("ui_w=", 0) == 0) {
      uiWidth = parseInt(line.substr(5), 0);
    } else if (line.rfind("ui_h=", 0) == 0) {
      uiHeight = parseInt(line.substr(5), 0);
    } else if (line.rfind("ui_opacity=", 0) == 0) {
      uiOpacityPct = std::clamp(parseInt(line.substr(11), 96), 35, 100);
    } else if (line.rfind("ui_bg_alpha=", 0) == 0) {
      uiBgAlphaPct = std::clamp(parseInt(line.substr(12), 96), 20, 100);
    } else if (line.rfind("ui_theme=", 0) == 0) {
      uiTheme = std::clamp(parseInt(line.substr(9), 0), 0, 3);
    } else if (line.rfind("ui_scale=", 0) == 0) {
      uiScalePct = std::clamp(parseInt(line.substr(9), 100), 75, 150);
    } else if (line.rfind("ui_font_scale=", 0) == 0) {
      uiFontScalePct = std::clamp(parseInt(line.substr(14), 100), 80, 140);
    } else if (line.rfind("multi=", 0) == 0 && line.size() > 6) {
      multiModCharacters.insert(line.substr(6));
    } else if (line.rfind("mod=", 0) == 0) {
      std::wstring fn = Utf8ToWide(line.substr(4));
      if (!fn.empty()) suspendedFolders.push_back(fn);
    } else if (line.rfind("sel_", 0) == 0) {
      size_t eq = line.find('=');
      if (eq != std::string::npos && eq > 4) {
        std::string key = line.substr(4, eq - 4);
        std::wstring fn = Utf8ToWide(line.substr(eq + 1));
        if (!key.empty() && !fn.empty()) selectedByChar[key] = fn;
      }
    }
  }
}

}  // namespace SwitcherCore
