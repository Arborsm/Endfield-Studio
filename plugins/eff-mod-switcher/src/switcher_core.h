#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_CORE_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_CORE_H_

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <filesystem>
#include <map>
#include <mutex>
#include <new>
#include <set>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#include "character_table.h"
#include "eff_control_api.h"
#include "eff_hotkey_bridge.h"

namespace fs = std::filesystem;

namespace SwitcherCore {

// Trivially-destructible wrapper for static/global objects so nothing runs C++
// destructors under the Win32 loader lock during DLL_PROCESS_DETACH.
template <typename T>
class NoDestructor {
 public:
  NoDestructor() { new (storage_) T(); }

  template <typename First, typename... Rest,
            typename = std::enable_if_t<!std::is_same_v<std::decay_t<First>, NoDestructor>>>
  explicit NoDestructor(First&& first, Rest&&... rest) {
    new (storage_) T(std::forward<First>(first), std::forward<Rest>(rest)...);
  }

  NoDestructor(const NoDestructor&) = delete;
  NoDestructor& operator=(const NoDestructor&) = delete;
  ~NoDestructor() = default;

  T* get() { return std::launder(reinterpret_cast<T*>(storage_)); }
  const T* get() const { return std::launder(reinterpret_cast<const T*>(storage_)); }
  T& operator*() { return *get(); }
  const T& operator*() const { return *get(); }
  T* operator->() { return get(); }
  const T* operator->() const { return get(); }

 private:
  alignas(T) unsigned char storage_[sizeof(T)];
};

static_assert(std::is_trivially_destructible_v<NoDestructor<std::wstring>>);

// Display name of the configured overlay toggle hotkey (host sets it after INI parsing).
std::wstring& ToggleKeyName();

struct SwitchEntry {
  std::string section;         // Full Key ID; empty for an unbound bool Parameter.
  std::string keyExpr;         // e.g. "CTRL+5"
  std::string type = "cycle";  // ExternalInvoke supports cycle and press, not hold.
  std::string variable;        // e.g. "$switch"
  std::wstring label;          // clean display label
  std::vector<double> values;
  double defaultVal = 0;
  double currentVal = 0;
  bool direct = false;         // Public writable Parameter or legacy shape control.
};

struct SliderEntry {
  std::string variable;  // e.g. "$shape_xxx_yyy"
  std::wstring label;    // [UI*] label overrides the declaration label.
  std::string type = "float";  // float / int
  std::string uiType;           // slider / number
  double minimum = 0.0;         // UI range
  double maximum = 1.0;
  double hardMinimum = 0.0;     // Parameter validation range
  double hardMaximum = 1.0;
  double defaultVal = 0.0;
  double currentVal = 0.0;  // state.ini / shadow / default fallback
};

struct ModEntry {
  std::wstring folderName;   // top-level folder name inside mods/ or mod_library/
  std::wstring displayName;  // clean UI label
  std::string modId;         // [Mod] id=...
  std::string runtimeInstanceId;
  std::string rootUtf8;  // EFF disambiguates copies by installation directory.
  fs::file_time_type stateWriteTime = fs::file_time_type::min();
  std::string charKey;       // e.g. "zhuangfangyi" or "other"
  std::wstring charDisplay;  // e.g. L"庄方宜" or L"其他 / 特效"
  bool inMods = false;       // physically located in plugin/mods (vs mod_library)
  bool isJunction = false;   // top-level NTFS directory junction in plugin/mods (EFF v2.0.41+)
  bool live = false;         // has at least one live mod.ini in its tree
  bool active = false;       // inMods && live (visible to EFF right now)
  bool keySwitchEnabled = true;
  int switchCount = 0;
  double sizeMb = 0.0;
  fs::path iniPath;
  fs::path previewPath;  // optional preview.jpg / preview.png / 1.png
  std::vector<SwitchEntry> switches;
  std::vector<SliderEntry> sliders;
};

struct CharacterGroup {
  std::string charKey;
  std::wstring charDisplay;
  std::vector<ModEntry> mods;
  int activeCount = 0;
};

// One recursive walk collecting everything scan/parse needs about a mod folder.
struct FolderInfo {
  bool hasLive = false;
  bool hasOff = false;
  fs::path firstLive;    // shallowest/lexically-first live mod.ini
  fs::path firstOff;     // same for mod.ini.off
  fs::path previewPath;  // best preview image in folder root
  double sizeMb = 0.0;
};

std::wstring Utf8ToWide(const std::string& s);
std::string WideToUtf8(const std::wstring& w);
bool SafeInvokeReload(bool (*fn)());
bool IsModIniName(const std::wstring& name);
bool IsModIniOffName(const std::wstring& name);
int PreviewNamePriority(const std::wstring& lowerName);
void ConsiderIniCandidate(fs::path& best, const fs::path& cand);
FolderInfo ScanFolderInfo(const fs::path& folder);

// Folder-name exclusion list (case-insensitive globs: '*' and '?'). Populated
// from the `exclude=` lines in eff_mod_switcher.ini; no third-party folder
// names are hard-coded. Excluded folders are never scanned, renamed, moved or
// marked as managed by the switcher.
bool IsExcludedFolderName(const std::wstring& name);
void SetScanExclusions(std::vector<std::wstring> names);

class Manager {
 public:
  fs::path pluginDir;
  fs::path modsDir;
  fs::path libraryDir;
  fs::path stateFile;
  fs::path logFile;

  std::vector<CharacterGroup> groups;
  bool globalSuspended = false;
  bool blockModHotkeys = false;
  std::set<std::string> multiModCharacters;
  std::vector<std::wstring> suspendedFolders;
  // Last explicitly selected mod per character.
  std::map<std::string, std::wstring> selectedByChar;
  // Persistent overlay window appearance & geometry preferences.
  int uiPosX = INT_MIN;
  int uiPosY = INT_MIN;
  int uiWidth = 0;
  int uiHeight = 0;
  int uiOpacityPct = 96;
  int uiBgAlphaPct = 96;
  int uiTheme = 0;  // 0=Dark, 1=Glass, 2=PureBlack, 3=Light
  int uiScalePct = 100;      // 75..150
  int uiFontScalePct = 100;  // 80..140
  std::wstring lastStatus = SwitcherI18n::tr("core.ready");
  ULONGLONG pendingStateSyncTick = 0;
  mutable std::mutex mtx;

  void Init(const fs::path& dir);

  void SaveUiPrefs(int posX, int posY, int width, int height, int opacityPct, int bgAlphaPct,
                   int theme, int uiScale = 100, int fontScale = 100);

  void ToggleBlockModHotkeys();

  explicit Manager(EffControlApi::Exports (*probe)() = EffControlApi::Probe) : probe_(probe) {}

  bool InvokeModSwitch(const std::string& charKey, const std::wstring& folderName, int switchIdx);
  bool SetSliderValue(const std::string& charKey, const std::wstring& folderName, int sliderIdx,
                      double value);
  bool SetControlValue(const std::string& charKey, const std::wstring& folderName,
                       const std::string& variable, double value);
  bool SetColorRgb(const std::string& charKey, const std::wstring& folderName,
                   const std::string& rVar, const std::string& gVar, const std::string& bVar,
                   double r, double g, double b);
  bool ResetControlVariables(const std::string& charKey, const std::wstring& folderName,
                             const std::vector<std::string>& variables);

  // Re-read state.ini for active mods after EFF finishes its 250ms preference flush.
  bool PollSwitchStateSync();

  void Log(const std::string& msg) const;

  void Refresh();

  bool TriggerEffReload(std::wstring& noteOut);

  // ---- Hot-reload retry scheduler -------------------------------------------------
  // EFF reloads are generation-based and asynchronous. When the game still owns a
  // character prefab (e.g. it is open in the inspection screen), the path either
  // defers with automatic retry OR fails permanently after a 30s owner-release
  // timeout with NO automatic retry. AP_ReloadConfig is a cheap idempotent flag
  // set (verified in upstream eiem_resource_entry.cpp), so re-triggering is safe
  // and is the only cure for the permanent-failure case.
  // Call ScheduleReloadRetriesLocked() after every user-facing switch operation;
  // PollReloadScheduler() from the UI thread message loop.

  std::vector<ULONGLONG> pendingReloadTicks;

  void ScheduleReloadRetriesLocked();

  // Parse the tail of eff_log.txt for the most recent DEMAND-F10-SETTLED outcome.
  // Returns empty string when there is no opinion (log missing/unparseable).
  std::wstring ReadReloadFeedback() const;

  // Called from the UI thread loop. Fires due retry triggers and refreshes feedback.
  // Returns true when a reload actually fired (caller may want to re-render).
  bool PollReloadScheduler();

  void ToggleMultiMod(const std::string& charKey);

  // Select exclusively by default; in multi-mod mode toggle just this card.
  bool SelectMod(const std::string& charKey, const std::wstring& folderName);

  // Restore official skin for one character (disable all its active mods).
  bool DisableCharacter(const std::string& charKey);

  // Toggle global temporary disable of ALL active mods.
  bool ToggleGlobalSuspend();

 private:
  EffControlApi::Exports (*probe_)();
  ModEntry* ActiveModLocked(const std::string& charKey, const std::wstring& folderName);
  const CharacterGroup* FindGroupLocked(const std::string& key) const;
  bool DisableModsLocked(const CharacterGroup& group, const ModEntry* only);

  // Rename a file within the same directory with short retry backoff.
  // Transient ERROR_ACCESS_DENIED / SHARING_VIOLATION locks (AV scan, indexer, EFF parse)
  // clear quickly.
  bool RenameWithRetry(const fs::path& src, const fs::path& dst, int attempts = 6,
                       DWORD delayMs = 120);

  // Rename every live mod.ini under folder (recursive, hidden dirs skipped) to mod.ini.off,
  // or the reverse. Returns how many inis were switched; failed counts renames that failed.
  int SetInisLiveLocked(const fs::path& folder, bool makeLive, int& failed);

  bool MoveFolderLocked(const fs::path& src, const fs::path& dst, bool withRetry,
                        fs::path* finalOut = nullptr);

  void SetManagedMarkerLocked(const fs::path& folder, bool mark);

  static bool LoadModStateIni(const fs::path& stateIniPath, ModEntry& out, bool polling);

  static void ParseModIni(const fs::path& iniPath, const fs::path& modRoot,
                          const std::wstring& folderName, ModEntry& out);

  void ScanLocked();

  // Exclusive groups keep the last explicit selection or the greatest active folder name.
  // Returns the number of mods disabled, rescanning after changes.
  int EnforceMutexLocked(bool reloadIfActed, const std::string& onlyChar = {});

  // Move fully-disabled (ini-off) folders still sitting in mods/ out to mod_library/.
  // Single quiet attempt per folder - purely organizational, never affects semantics.
  void ReconcileLibraryPlacementLocked();

  void SaveStateLocked();

  void LoadStateLocked();
};

}  // namespace SwitcherCore

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_CORE_H_
