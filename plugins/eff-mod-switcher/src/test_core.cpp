// Offline regression harness for eff_mod_switcher core semantics.
// Drives SwitcherCore::Manager directly against a sandboxed plugin dir.
#define NOMINMAX
#include <windows.h>

#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string>

#include "switcher_core.h"
#include "switcher_panel.h"

namespace fs = std::filesystem;

static int g_pass = 0, g_fail = 0;

#define CHECK(cond, msg)                \
  do {                                  \
    if (cond) {                         \
      ++g_pass;                         \
      std::printf("  PASS  %s\n", msg); \
    } else {                            \
      ++g_fail;                         \
      std::printf("  FAIL  %s\n", msg); \
    }                                   \
  } while (0)

static void WriteFile(const fs::path& p, const std::string& content) {
  std::error_code ec;
  fs::create_directories(p.parent_path(), ec);
  std::ofstream ofs(p, std::ios::binary | std::ios::trunc);
  ofs << content;
}

static std::string MakeModIni(const char* tokenPath) {
  std::string s;
  s += "[Mod]\nname=test\n";
  s += "[TextureOverride_Test]\ntarget.path=assets/beyond/dynamicassets/gameplay/actors/";
  s += tokenPath;
  s += "/mesh.fbx\n";
  return s;
}

static void MakeMod(const fs::path& pluginDir, const wchar_t* root, const std::wstring& folder,
                    const char* tokenPath, bool liveIni) {
  fs::path dir = pluginDir / root / folder;
  WriteFile(dir / (liveIni ? L"mod.ini" : L"mod.ini.off"), MakeModIni(tokenPath));
  WriteFile(dir / L"texture1.dds", std::string(4096, 'x'));
  WriteFile(dir / L"mesh.buf", std::string(2048, 'y'));
}

static bool Exists(const fs::path& p) {
  std::error_code ec;
  return fs::exists(p, ec);
}

#include "test_panel.h"

namespace {

// Use the real exported signatures, including UTF-8 root disambiguation. EFF
// only reports enqueue success, so exercise failures in the middle of a batch.
struct AbiCall {
  std::string id, name, root;
  double value;
};
std::vector<AbiCall> calls;
std::string rejected;
size_t rejectAt = 0;

bool Record(const char* id, const char* name, double value, const char* root) {
  calls.push_back({id, name, root ? root : "", value});
  return name != rejected && calls.size() != rejectAt;
}

bool RecordBinding(const char* id, const char* name, const char* root) {
  return Record(id, name, 0, root);
}

EffControlApi::Exports TestExports() { return {true, Record, RecordBinding}; }

void RunMultiModTests(const fs::path& plugin) {
  std::printf("== Per-character multi-mod selection ==\n");
  MakeMod(plugin, L"mods", L"base", "actor_zhuangfy_body", true);
  MakeMod(plugin, L"mod_library", L"addon", "actor_zhuangfy_body", false);
  MakeMod(plugin, L"mods", L"chen1", "actor_chen_body", true);
  MakeMod(plugin, L"mod_library", L"chen2", "actor_chen_body", false);
  const auto live = [&](const wchar_t* folder) {
    return Exists(plugin / L"mods" / folder / L"mod.ini");
  };
  SwitcherCore::Manager mgr;
  mgr.Init(plugin);
  mgr.ToggleMultiMod("zhuangfangyi");
  CHECK(mgr.SelectMod("zhuangfangyi", L"addon") && live(L"base") && live(L"addon"),
        "adding a mod keeps the previous one live");
  CHECK(mgr.SelectMod("chen", L"chen2") && !live(L"chen1") && live(L"chen2"),
        "other characters still switch exclusively");
  SwitcherCore::Manager restarted;
  restarted.Init(plugin);
  restarted.Refresh();
  CHECK(live(L"base") && live(L"addon"), "multi-mod survives restart and refresh");
  CHECK(restarted.SelectMod("zhuangfangyi", L"base") && !live(L"base") && live(L"addon"),
        "clicking an active card disables only that mod");
  CHECK(restarted.SelectMod("zhuangfangyi", L"base") && restarted.ToggleGlobalSuspend() &&
            !live(L"base") && !live(L"addon") && restarted.ToggleGlobalSuspend() &&
            live(L"base") && live(L"addon"), "suspend and restore preserve both mods");
  CHECK(restarted.DisableCharacter("zhuangfangyi") && !live(L"base") && !live(L"addon") &&
            live(L"chen2"), "restore official skin disables only this character's mods");
  restarted.SelectMod("zhuangfangyi", L"base");
  restarted.SelectMod("zhuangfangyi", L"addon");
  restarted.ToggleMultiMod("zhuangfangyi");
  CHECK(!live(L"base") && live(L"addon"), "switching off immediately keeps the last selection");
  restarted.Refresh();
  CHECK(restarted.SelectMod("zhuangfangyi", L"base") && live(L"base") && !live(L"addon"),
        "exclusive mode persists after refresh");
  restarted.ToggleMultiMod("zhuangfangyi");
  restarted.SelectMod("zhuangfangyi", L"addon");
  restarted.ToggleGlobalSuspend();
  restarted.ToggleMultiMod("zhuangfangyi");
  CHECK(restarted.ToggleGlobalSuspend() && !live(L"base") && live(L"addon") && live(L"chen2"),
        "switching off during suspend restores only the last selection for that character");
}

void RunControlTests(const fs::path& plugin) {
  std::printf("== Typed parameters, direct writes and cycle fallback ==\n");
  const std::wstring folder = L"test_调色";
  const auto root = plugin / L"mods" / folder / L"Nested";
  const auto state = root / L"state.ini";
  WriteFile(root / L"mod.ini",
      "\xef\xbb\xbf[Mod]\r\nid = control_demo\r\nscript_version=3\r\n"
      "[UIRed]\nlabel = 红色\nvariable = $r\n"
      "[KeyStyle]\ntype=cycle\nkey=CTRL+1\n$style = 0, 0.5, 1, 2\n"
      "[KeyLegacy]\nkey=2\ntype=cycle\n$legacy=2,1,0\n"
      "[KeyBare]\nkey=3\ntype=cycle\n$bare=0,1\n"
      "[KeyHold]\nkey=4\ntype=hold\n$r=2\nspeed=1\n"
      "[ParameterStyle]\nvariable=$style\ndefault=0.5\npublic=true\nlabel=Base\n"
      "[UIStyle]\nvariable=$style\nlabel=Style\n"
      "[ParameterLegacy]\nvariable=$legacy\ntype=int\ndefault=1\nmin=0\nmax=2\n"
      "[ParameterRed]\nvariable=$r\npublic=1\ntype=float\nmin=0\nmax=2\nlabel=Red\n"
      "[ParameterGreen]\nvariable=$g\npublic=true\nmin=0\nmax=2\ndefault=1\n"
      "[ParameterBlue]\nvariable=$b\npublic=true\nmin=0\nmax=2\ndefault=0.75\n"
      "[ParameterIndex]\nvariable=$index\npublic=true\ntype=int\nmin=-10\nmax=10\n"
      "ui.min=-2\nui.max=5\nui.type=number\ndefault=7\n"
      "[ParameterVisible]\nvariable=$flag\npublic=true\ntype=bool\ndefault=true\n"
      "[UIVisible]\nlabel=Visible\nvariable=$flag\ntype=checkbox\n"
      "[ParameterSecret]\nvariable=$secret\npublic=false\ndefault=1\n"
      "[ParameterDerived]\nvariable=$derived\npublic=true\nvalue=$r * 0.5\n"
      "[ShapeControl1]\nvariable=$shape\nlabel=Shape\nmin=-1\nmax=1\n"
      "[Constants]\npersist $r = 1.25\npersist $bare=0\n$shape=-0.5\n");
  WriteFile(state, "\xef\xbb\xbf; EFF Mod ID: control_demo\r\n [Values] \r\n"
                   " $style = 1\r\n$r=1.75\n$flag=0\n$legacy=999\n$index=1.5\n"
                   "$shape=nan\n$b=1oops\n$g=3\n[Stage]\n$r=0\n");
  SwitcherCore::Manager mgr(TestExports);
  mgr.Init(plugin);
  if (mgr.groups.empty() || mgr.groups.front().mods.empty()) {
    CHECK(false, "scanned nested control package");
    return;
  }
  const auto& m = mgr.groups.front().mods.front();
  const auto& key = m.charKey;
  const auto& sw = m.switches;
  const auto& sl = m.sliders;
  CHECK(sw.size() == 4 && sl.size() == 5,
        "expose writable parameters and Key cycles without duplicate, private or derived sliders");
  if (sw.size() != 4 || sl.size() != 5) return;
  CHECK(sw[0].section == "KeyStyle" && sw[0].label == L"Style" && sw[0].defaultVal == 0.5 &&
        sw[0].currentVal == 1, "late Parameter and UI supply fractional Key default and label");
  CHECK(sw[1].defaultVal == 1 && sw[1].currentVal == 1 && sw[2].currentVal == 0,
        "private Parameter supplies Key default; invalid saved cycle ignored");
  CHECK(sw[3].section.empty() && sw[3].label == L"Visible" && sw[3].defaultVal == 1 &&
        sw[3].currentVal == 0, "unbound public bool uses a directly writable toggle");
  CHECK(sl[0].label == L"红色" && sl[0].defaultVal == 1.25 && sl[0].currentVal == 1.75,
        "UI may precede Parameter; late Constants default and tagged state override");
  CHECK(sl[3].type == "int" && sl[3].uiType == "number" && sl[3].minimum == -2 &&
        sl[3].maximum == 5 && sl[3].currentVal == 7, "UI range does not truncate hard-range defaults");
  CHECK(sl[4].currentVal == -0.5 && sl[1].currentVal == 1 && sl[2].currentVal == 0.75,
        "ignore nonfinite, out-of-range and partially parsed saved values");
  CHECK(mgr.SetControlValue(key, folder, "$style", 0.5) && calls.size() == 1 &&
        calls[0].name == "$style" && calls[0].value == 0.5 && calls[0].id == m.runtimeInstanceId &&
        calls[0].root == SwitcherCore::WideToUtf8(root.wstring()) && sw[0].currentVal == 0.5,
        "non-adjacent choice uses one targeted EFF_SetModControlValue");
  calls.clear();
  CHECK(mgr.SetColorRgb(key, folder, "$r", "$g", "$b", 0.25, 1.5, 2) && calls.size() == 3 &&
        calls[0].name == "$r" && calls[0].value == 0.25 && calls[1].name == "$g" &&
        calls[1].value == 1.5 && calls[2].name == "$b" && calls[2].value == 2 &&
        sl[0].currentVal == 0.25 && sl[1].currentVal == 1.5 && sl[2].currentVal == 2,
        "all three RGB channels reach the ABI and update the live controls");
  calls.clear();
  CHECK(!mgr.SetColorRgb(key, folder, "$r", "$missing", "$b", 0, 0, 0) &&
        !mgr.ResetControlVariables(key, folder, {"$g", "$secret"}) &&
        !mgr.SetControlValue(key, folder, "$style", 0.25) &&
        !mgr.SetControlValue(key, folder, "$r", std::numeric_limits<double>::infinity()) &&
        calls.empty(), "bad RGB/reset names, cycle domains and nonfinite inputs never enqueue");
  rejected = "$g";
  CHECK(!mgr.SetColorRgb(key, folder, "$r", "$g", "$b", 1, 0, 0) && calls.size() == 2 &&
        sl[0].currentVal == 1 && sl[1].currentVal == 1.5 && sl[2].currentVal == 2,
        "mid-RGB failure retains only accepted channel changes");
  calls.clear();
  rejected = "$style";
  CHECK(mgr.SetControlValue(key, folder, "$style", 2) && calls.size() == 3 &&
        calls[0].name == "$style" && calls[1].name == "KeyStyle" && calls[2].name == "KeyStyle" &&
        sw[0].currentVal == 2, "rejected direct write falls back to exact Key cycle distance");
  calls.clear();
  rejected.clear();
  rejectAt = 2;
  CHECK(!mgr.SetControlValue(key, folder, "$legacy", 2) && calls.size() == 2 &&
        calls[0].name == "KeyLegacy" && sw[1].currentVal == 0,
        "private Key uses Invoke only; rejected step does not advance the shadow");
  rejectAt = 0;
  calls.clear();
  CHECK(mgr.SetSliderValue(key, folder, 3, 1.7) && sl[3].currentVal == 2 &&
        mgr.SetControlValue(key, folder, "$index", -9) && sl[3].currentVal == -2 &&
        mgr.InvokeModSwitch(key, folder, 3) && sw[3].currentVal == 1 && calls.size() == 3 &&
        calls[2].name == "$flag", "slider and toggle callbacks honor integer and bool semantics");
  CHECK(mgr.ResetControlVariables(key, folder, {"$style", "$index", "$r", "$g", "$b"}) &&
        sw[0].currentVal == 0.5 && sl[3].currentVal == 7 && sl[0].currentVal == 1.25 &&
        sl[1].currentVal == 1 && sl[2].currentVal == 0.75,
        "reset restores declared defaults including values outside the UI range");
  mgr.pendingStateSyncTick = 0;
  CHECK(!mgr.PollSwitchStateSync() && sl[0].currentVal == 1.25,
        "unchanged pre-flush state cannot roll back a submitted value");
  WriteFile(root / L"studio_panel.json", "{\"version\":1}");
  const auto changed = fs::last_write_time(state) + std::chrono::seconds(5);
  WriteFile(state, "[Values]\n$r=0.625\n$index=9\n$legacy=2\n[Settings]\nkey_switch_enabled=0\n");
  fs::last_write_time(state, changed);
  mgr.pendingStateSyncTick = 0;
  CHECK(mgr.PollSwitchStateSync() && sl[0].currentVal == 0.625 && sl[3].currentVal == 9 &&
        sw[1].currentVal == 2, "later state flush synchronizes controls across hard ranges");
  std::map<std::string, double> snapshot;
  const auto mirror = root / L"studio_preferences.json";
  CHECK(SwitcherCore::ReadPanelPreferences(mirror, m.modId, snapshot) && snapshot.at("$r") == 0.625,
        "confirmed runtime flush mirrors control values, not queued writes");
  CHECK(!SwitcherCore::ReadPanelPreferences(mirror, "other", snapshot), "reject foreign preference mirror");
  calls.clear();
  CHECK(!mgr.SetControlValue(key, folder, "$bare", 1) && calls.empty() &&
        mgr.SetControlValue(key, folder, "$style", 2) && calls.size() == 1,
        "disabled key bindings stay disabled while a public direct write still works");
  WriteFile(state, "; EFF Mod ID: other\n[Values]\n$r=0.125\n");
  fs::last_write_time(state, changed + std::chrono::seconds(5));
  mgr.pendingStateSyncTick = 0;
  CHECK(!mgr.PollSwitchStateSync() && sl[0].currentVal == 0.625,
        "ignore persisted state tagged for another installed Mod");

  fs::remove(state);
  SwitcherCore::Manager restored(TestExports);
  restored.Init(plugin);
  CHECK(restored.groups.front().mods.front().sliders[0].currentVal == 0.625,
        "reload snapshot only when state.ini is absent");
  const auto solo = plugin / L"mods" / L"slider_only";
  WriteFile(solo / L"mod.ini", "[Mod]\nid=slider_only\n[ParameterGain]\nvariable=$gain\n"
                               "public=true\ndefault=2\n");
  SwitcherCore::Manager slidersOnly(TestExports);
  slidersOnly.Init(plugin);
  CHECK(slidersOnly.SetControlValue("other", L"slider_only", "$gain", 1.25),
        "public float without explicit bounds accepts values up to its default");
  WriteFile(solo / L"state.ini", "[Values]\n$gain=0.375\n");
  slidersOnly.pendingStateSyncTick = 0;
  CHECK(slidersOnly.PollSwitchStateSync(), "slider-only package participates in state readback");
  bool updated = false;
  for (const auto& group : slidersOnly.groups) {
    for (const auto& entry : group.mods) {
      if (entry.modId == "slider_only" && !entry.sliders.empty())
        updated = entry.sliders.front().currentVal == 0.375;
    }
  }
  CHECK(updated, "slider-only package reads full fractional precision");
}

void RunExclusionTests(const fs::path& plugin) {
  std::printf("== Scan exclusion list (config-driven, no hard-coded folders) ==\n");
  SwitcherCore::SetScanExclusions({});
  CHECK(SwitcherCore::IsExcludedFolderName(L".Textures"), "reserved texture packages");
  CHECK(!SwitcherCore::IsExcludedFolderName(L"ExternalTool-Live"),
        "no hard-coded third-party exclusions by default");
  SwitcherCore::SetScanExclusions({L" ExternalTool-Live ", L".ExternalTool-Live*", L"Tool ?"});
  CHECK(SwitcherCore::IsExcludedFolderName(L"externaltool-live"),
        "exclusion matches case-insensitively");
  CHECK(SwitcherCore::IsExcludedFolderName(L".ExternalTool-Live.previous"),
        "exclusion glob '*' matches suffix");
  CHECK(SwitcherCore::IsExcludedFolderName(L"tool 1"),
        "exclusion glob '?' matches one character");
  CHECK(!SwitcherCore::IsExcludedFolderName(L"tool 12"),
        "exclusion glob '?' does not match two characters");
  CHECK(!SwitcherCore::IsExcludedFolderName(L"OtherMod"),
        "non-matching folder stays scanned");
  SwitcherCore::SetScanExclusions({L" ExternalTool-Live ", L".ExternalTool-Live*", L"Tool*"});

  MakeMod(plugin, L"mods", L"GoodMod", "actor_chen_body", true);
  MakeMod(plugin, L"mods", L"ExternalTool-Live", "actor_chen_body", true);
  MakeMod(plugin, L"mods", L"ToolPack", "actor_chen_body", true);
  MakeMod(plugin, L"mod_library", L"ToolLib", "actor_chen_body", false);
  SwitcherCore::Manager mgr;
  mgr.Init(plugin);
  int modsFound = 0;
  for (const auto& g : mgr.groups) modsFound += static_cast<int>(g.mods.size());
  CHECK(modsFound == 1, "excluded folders are skipped by the scanner");
  CHECK(Exists(plugin / L"mods" / L"ExternalTool-Live" / L"mod.ini"),
        "excluded folder keeps its live mod.ini");
  CHECK(!Exists(plugin / L"mods" / L"ExternalTool-Live" / L".eff_managed"),
        "excluded folder never receives .eff_managed");

  bool suspOn = mgr.ToggleGlobalSuspend();
  CHECK(suspOn, "global suspend ignores excluded folders and suspends managed ones");
  CHECK(Exists(plugin / L"mods" / L"ExternalTool-Live" / L"mod.ini"),
        "global suspend does not rename excluded mod.ini");
  CHECK(Exists(plugin / L"mods" / L"ExternalTool-Live"),
        "excluded folder stays in mods/");
  CHECK(Exists(plugin / L"mods" / L"GoodMod" / L"mod.ini.off") ||
            Exists(plugin / L"mod_library" / L"GoodMod" / L"mod.ini.off"),
        "managed mod is suspended");
  CHECK(!mgr.SelectMod("other", L"ExternalTool-Live"),
        "excluded folder cannot be selected");
  bool suspOff = mgr.ToggleGlobalSuspend();
  CHECK(suspOff, "global suspend restores managed mods");
  SwitcherCore::SetScanExclusions({});
  CHECK(!SwitcherCore::IsExcludedFolderName(L"ExternalTool-Live"),
        "clearing the exclusion list restores scanning");
}

}  // namespace

int wmain() {
  fs::path sandbox = fs::temp_directory_path() / L"eff_switcher_test";
  std::error_code ec;
  fs::remove_all(sandbox, ec);
  fs::path pluginDir = sandbox / L"plugin";

  // --- Initial state: TWO zhuangfangyi mods active at once (conflict), one chen mod active,
  //     plus one pre-disabled zhuangfangyi mod sitting in the library.
  MakeMod(pluginDir, L"mods", L"zhuang_aaa", "actor_zhuangfy_body", true);
  MakeMod(pluginDir, L"mods", L"zhuang_bbb", "actor_zhuangfy_body", true);
  MakeMod(pluginDir, L"mods", L"chen_ccc", "actor_chen_body", true);
  MakeMod(pluginDir, L"mod_library", L"zhuang_zzz", "actor_zhuangfy_body", false);

  std::printf("== Init with conflict: mutex enforcement ==\n");
  SwitcherCore::Manager mgr;
  mgr.Init(pluginDir);

  int zhuangActive = 0, chenActive = 0;
  for (const auto& g : mgr.groups) {
    if (g.charKey == "zhuangfangyi") zhuangActive = g.activeCount;
    if (g.charKey == "chen") chenActive = g.activeCount;
  }
  CHECK(zhuangActive == 1, "zhuangfangyi has exactly one active mod after init enforcement");
  CHECK(chenActive == 1, "chen mod stays active (untouched by zhuang enforcement)");

  // The loser's ini should be renamed off, and (no locks here) organized into mod_library.
  bool loserInLibrary = Exists(pluginDir / L"mod_library" / L"zhuang_aaa" / L"mod.ini.off") ||
                        Exists(pluginDir / L"mod_library" / L"zhuang_bbb" / L"mod.ini.off");
  CHECK(loserInLibrary, "losing conflict mod ini-off and organized into mod_library");

  std::printf("== SelectMod: switch to the losing mod ==\n");
  std::wstring loserFolder;
  for (const auto& ent : fs::directory_iterator(pluginDir / L"mod_library")) {
    std::wstring fn = ent.path().filename().wstring();
    if (fn.rfind(L"zhuang_", 0) == 0 && fn != L"zhuang_zzz") loserFolder = fn;
  }
  CHECK(!loserFolder.empty(), "identified loser folder in library");
  bool selOk = mgr.SelectMod("zhuangfangyi", loserFolder);
  CHECK(selOk, "SelectMod returns true");
  CHECK(Exists(pluginDir / L"mods" / loserFolder / L"mod.ini"), "selected mod live ini in mods/");
  // Previous winner must now be disabled.
  int stillActive = 0;
  for (const auto& g : mgr.groups)
    if (g.charKey == "zhuangfangyi") stillActive = g.activeCount;
  CHECK(stillActive == 1, "still exactly one active zhuangfangyi mod after switch");

  std::printf("== DisableCharacter: restore original skin ==\n");
  mgr.DisableCharacter("zhuangfangyi");
  int activeAfterDisable = -1;
  for (const auto& g : mgr.groups)
    if (g.charKey == "zhuangfangyi") activeAfterDisable = g.activeCount;
  CHECK(activeAfterDisable == 0, "zero active zhuangfangyi mods after DisableCharacter");
  CHECK(!Exists(pluginDir / L"mods" / loserFolder), "disabled folder moved out of mods/");

  std::printf("== Global suspend + restore ==\n");
  mgr.SelectMod("zhuangfangyi", L"zhuang_zzz");
  CHECK(Exists(pluginDir / L"mods" / L"zhuang_zzz" / L"mod.ini"),
        "zhuang_zzz re-activated from library");
  bool suspOn = mgr.ToggleGlobalSuspend();
  CHECK(suspOn, "global suspend ON returns true");
  CHECK(!Exists(pluginDir / L"mods" / L"chen_ccc" / L"mod.ini"),
        "chen live ini gone after suspend");
  int activeSuspended = 0;
  for (const auto& g : mgr.groups) activeSuspended += g.activeCount;
  CHECK(activeSuspended == 0, "zero active mods globally while suspended");
  bool suspOff = mgr.ToggleGlobalSuspend();
  CHECK(suspOff, "global suspend OFF returns true");
  CHECK(Exists(pluginDir / L"mods" / L"chen_ccc" / L"mod.ini"), "chen mod.ini restored live");
  CHECK(Exists(pluginDir / L"mods" / L"zhuang_zzz" / L"mod.ini"),
        "zhuang_zzz mod.ini restored live");

  std::printf("== Locked-asset test: game holding texture open must NOT block disable ==\n");
  // Simulate the game streaming the texture: open WITHOUT FILE_SHARE_DELETE.
  fs::path texPath = pluginDir / L"mods" / L"zhuang_zzz" / L"texture1.dds";
  HANDLE hLock = CreateFileW(texPath.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
  CHECK(hLock != INVALID_HANDLE_VALUE,
        "acquired no-delete-share lock on texture (simulating game)");

  // First verify the old move-based approach really would fail here:
  fs::path probeSrc = pluginDir / L"mods" / L"zhuang_zzz";
  fs::path probeDst = pluginDir / L"mod_library" / L"probe_move_test";
  BOOL moveOk = MoveFileExW(probeSrc.c_str(), probeDst.c_str(), MOVEFILE_COPY_ALLOWED);
  DWORD moveErr = moveOk ? 0 : GetLastError();
  if (moveOk) {
    // move it back to keep testing
    MoveFileExW(probeDst.c_str(), probeSrc.c_str(), MOVEFILE_COPY_ALLOWED);
  }
  std::printf("  info: directory move while asset locked -> %s (err=%lu)\n",
              moveOk ? "SUCCEEDED on this system" : "failed as expected", moveErr);

  bool disOk = mgr.DisableCharacter("zhuangfangyi");
  CHECK(disOk, "DisableCharacter succeeds despite locked asset files");
  CHECK(Exists(pluginDir / L"mods" / L"zhuang_zzz" / L"mod.ini.off") ||
            Exists(pluginDir / L"mod_library" / L"zhuang_zzz" / L"mod.ini.off"),
        "mod.ini renamed off even though assets are locked (THE fix)");
  int activeLocked = -1;
  for (const auto& g : mgr.groups)
    if (g.charKey == "zhuangfangyi") activeLocked = g.activeCount;
  CHECK(activeLocked == 0, "mod reports inactive regardless of asset locks");
  CloseHandle(hLock);

  std::printf("== Re-enable after lock release ==\n");
  bool reOk = mgr.SelectMod("zhuangfangyi", L"zhuang_zzz");
  CHECK(reOk, "SelectMod re-enable after lock release");
  CHECK(Exists(pluginDir / L"mods" / L"zhuang_zzz" / L"mod.ini"), "mod.ini live again");

  std::printf("== State persistence ==\n");
  {
    mgr.SaveUiPrefs(120, 80, 1240, 820, 88, 72, 1, 125, 115);
    std::ifstream ifs(pluginDir / L"eff_mod_switcher_state.ini", std::ios::binary);
    std::string state((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
    CHECK(state.find("sel_zhuangfangyi=") != std::string::npos,
          "selection persisted in state file");
    CHECK(state.find("ui_scale=125") != std::string::npos,
          "ui_scale persisted in state file");
    CHECK(state.find("ui_font_scale=115") != std::string::npos,
          "ui_font_scale persisted in state file");

    SwitcherCore::Manager mgrPrefs;
    mgrPrefs.Init(pluginDir);
    CHECK(mgrPrefs.uiScalePct == 125 && mgrPrefs.uiFontScalePct == 115 &&
              mgrPrefs.uiOpacityPct == 88 && mgrPrefs.uiBgAlphaPct == 72 && mgrPrefs.uiTheme == 1,
          "UI scale and font size preferences round-trip cleanly");

    mgrPrefs.SaveUiPrefs(10, 20, 900, 600, 5, 5, 9, 999, 10);
    SwitcherCore::Manager mgrClamped;
    mgrClamped.Init(pluginDir);
    CHECK(mgrClamped.uiScalePct == 150 && mgrClamped.uiFontScalePct == 80 &&
              mgrClamped.uiOpacityPct == 35 && mgrClamped.uiBgAlphaPct == 20 &&
              mgrClamped.uiTheme == 3,
          "out-of-range UI scale and font size values are clamped safely");
  }

  std::printf("== Legacy migration: pre-upgrade suspend state with LIVE ini in library ==\n");
  fs::remove_all(sandbox, ec);
  // Old version suspended by moving folders wholesale - ini stayed live.
  MakeMod(pluginDir, L"mod_library", L"legacy_susp", "actor_chen_body", true);
  WriteFile(pluginDir / L"eff_mod_switcher_state.ini", "suspended=1\r\nmod=legacy_susp\r\n");
  SwitcherCore::Manager mgr2;
  mgr2.Init(pluginDir);
  CHECK(mgr2.globalSuspended, "legacy suspended state loaded");
  bool migOk = mgr2.ToggleGlobalSuspend();
  CHECK(migOk, "legacy suspend restore reports success");
  CHECK(Exists(pluginDir / L"mods" / L"legacy_susp" / L"mod.ini"),
        "legacy live-ini mod restored into mods/");
  int legacyActive = 0;
  for (const auto& g : mgr2.groups) legacyActive += g.activeCount;
  CHECK(legacyActive == 1, "restored legacy mod counts as active");

  std::printf("== KeySwitch parsing, state.ini sync, preview detection, and hotkey block ==\n");
  fs::remove_all(sandbox, ec);
  {
    fs::path modDir = pluginDir / L"mods" / L"akekuri_gui_test";
    std::string ini;
    ini += "[Mod]\n";
    ini += "id=akekuri_gui_test\n";
    ini += "name=Akekuri Rabbit\n";
    ini += "key_switch_enabled=1\n";
    ini += "[Constants]\n";
    ini += "$sw_ears=1\n";
    ini += "$sw_pants=0\n";
    ini += "persist $shape_mesh_ab12=0.25\n";
    ini += "[KeySwitch1]\n";
    ini += "key=CTRL+SHIFT+F4\n";
    ini += "type=cycle\n";
    ini += "label=EFMI_Ears\n";
    ini += "$sw_ears=0,1\n";
    ini += "[KeySwitch2]\n";
    ini += "key=CTRL+SHIFT+F5\n";
    ini += "type=cycle\n";
    ini += "label=Pants Style\n";
    ini += "$sw_pants=0,1,2\n";
    ini += "[ShapeControl1]\n";
    ini += "variable=$shape_mesh_ab12\n";
    ini += "label=Thigh\n";
    ini += "min=0\n";
    ini += "max=1\n";
    ini += "[ShapeControl2]\n";
    ini += "variable=$shape_mesh_cd34\n";
    ini += "label=EFMI_Boobs\n";
    ini += "min=0\n";
    ini += "max=1.5\n";
    ini += "[PartBody]\n";
    ini += "shape.Thigh=$shape_mesh_ab12\n";
    ini += "[TextureOverride_Test]\n";
    ini += "target.path=assets/beyond/dynamicassets/gameplay/actors/actor_akekuri_body/mesh.fbx\n";
    WriteFile(modDir / L"mod.ini", ini);
    WriteFile(modDir / L"state.ini", "[Values]\n$sw_pants=2\n$shape_mesh_cd34=1.25\n");
    WriteFile(modDir / L"preview.jpg", "fakejpeg");

    SwitcherCore::Manager mgr3;
    mgr3.Init(pluginDir);
    CHECK(!mgr3.blockModHotkeys && !EffHotkeyBridge::GetBlockModHotkeys(),
          "native mod hotkeys are allowed without saved preferences");

    const SwitcherCore::ModEntry* found = nullptr;
    for (const auto& g : mgr3.groups) {
      for (const auto& m : g.mods) {
        if (m.folderName == L"akekuri_gui_test") found = &m;
      }
    }
    CHECK(found != nullptr, "found akekuri_gui_test mod");
    if (found) {
      CHECK(found->previewPath.filename() == L"preview.jpg", "detected preview.jpg in mod root");
      CHECK(found->runtimeInstanceId.rfind("akekuri_gui_test_INSTANCE_", 0) == 0,
            "computed EFF runtime instance id prefix");
      CHECK(
          found->runtimeInstanceId.size() == std::string("akekuri_gui_test_INSTANCE_").size() + 64,
          "runtime instance id carries 64-char SHA256 suffix");
      CHECK(found->switches.size() == 2, "parsed 2 KeySwitch sections");
      if (found->switches.size() == 2) {
        CHECK(found->switches[0].label == L"Ears", "stripped EFMI_ prefix from label");
        CHECK(found->switches[0].currentVal == 1, "loaded default from [Constants]");
        CHECK(found->switches[1].currentVal == 2, "overrode currentVal from state.ini");
      }
      CHECK(found->sliders.size() == 2, "parsed 2 ShapeControl sections");
      if (found->sliders.size() == 2) {
        CHECK(found->sliders[0].variable == "$shape_mesh_ab12", "slider variable name");
        CHECK(found->sliders[0].label == L"Thigh", "slider label");
        CHECK(found->sliders[0].minimum == 0.0 && found->sliders[0].maximum == 1.0, "slider range");
        CHECK(found->sliders[0].defaultVal == 0.25, "slider default from persist constant");
        CHECK(found->sliders[0].currentVal == 0.25, "slider current falls back to default");
        CHECK(found->sliders[1].label == L"Boobs", "stripped EFMI_ prefix from slider label");
        CHECK(found->sliders[1].currentVal == 1.25, "slider current overridden by state.ini float");
        CHECK(found->sliders[1].maximum == 1.5, "slider fractional maximum");
      }
    }

    // Invoke switch 0 (values {0, 1}, currentVal=1 -> wraps to 0)
    bool swOk = mgr3.InvokeModSwitch(found ? found->charKey : "other", L"akekuri_gui_test", 0);
    CHECK(swOk, "InvokeModSwitch succeeds for active mod");
    int afterVal = -1;
    for (const auto& g : mgr3.groups) {
      for (const auto& m : g.mods) {
        if (m.folderName == L"akekuri_gui_test" && !m.switches.empty())
          afterVal = m.switches[0].currentVal;
      }
    }
    CHECK(afterVal == 0, "InvokeModSwitch cycled $sw_ears 1 -> 0");

    WriteFile(mgr3.stateFile, "block_hotkeys=1\r\nmulti=akekuri\r\n");
    mgr3.Refresh();
    CHECK(!mgr3.blockModHotkeys && !EffHotkeyBridge::GetBlockModHotkeys() &&
              mgr3.multiModCharacters.count("akekuri"),
          "upgrade resets only legacy hotkey blocking, not the multi-mod preference");
    mgr3.ToggleBlockModHotkeys();
    CHECK(EffHotkeyBridge::GetBlockModHotkeys(), "blocking can be enabled explicitly");
    SwitcherCore::Manager mgr4;
    mgr4.Init(pluginDir);
    CHECK(mgr4.blockModHotkeys && EffHotkeyBridge::GetBlockModHotkeys(),
          "re-enabling blocking after the reset survives restart");
    mgr4.ToggleBlockModHotkeys();
    mgr3.Refresh();
    CHECK(!mgr3.blockModHotkeys && !EffHotkeyBridge::GetBlockModHotkeys(),
          "disabling blocking restores native hotkeys on refresh");

    auto chord = EffHotkeyBridge::ParseKeyChord("CTRL+SHIFT+F4");
    CHECK(chord.vk == VK_F4 && chord.mods == (MOD_CONTROL | MOD_SHIFT),
          "ParseKeyChord parses CTRL+SHIFT+F4");

    EffHotkeyBridge::LoadEffGlobalKeys(pluginDir);
    CHECK(EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_LBUTTON) &&
              EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_RBUTTON) &&
              EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_MBUTTON) &&
              EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_XBUTTON1) &&
              EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_XBUTTON2),
          "hotkey blocking preserves mouse buttons for EFF 3D pointer interaction");
    CHECK(EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_F10) &&
              EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_INSERT),
          "hotkey blocking preserves EFF global reload and GUI keys");
    CHECK(!EffHotkeyBridge::ShouldAllowKeyWhileBlocking('1') &&
              !EffHotkeyBridge::ShouldAllowKeyWhileBlocking('K') &&
              !EffHotkeyBridge::ShouldAllowKeyWhileBlocking(VK_F4),
          "hotkey blocking still suppresses ordinary keyboard mod hotkeys");

    const std::string fixedInstance =
        EffControlApi::InstanceIdFromNormalizedPath("foo", "e:/test/plugin/mods/foo");
    CHECK(fixedInstance ==
              "foo_INSTANCE_E1CECD5AC0717BED956B84297469DA4E8F28C0532DF2EFA16B42B6D8875F0B72",
          "runtime instance id matches independent SHA256 vector");
  }

  std::printf("== I18n normalization, priority, placeholders, and character names ==\n");
  CHECK(SwitcherI18n::NormalizeLanguageCode("zh_CN") ==
            static_cast<int>(SwitcherI18n::Language::ZhCN),
        "normalizes zh_CN to zh-CN");
  CHECK(SwitcherI18n::NormalizeLanguageCode("en-us") ==
            static_cast<int>(SwitcherI18n::Language::EnUS),
        "normalizes en-us to en-US");
  CHECK(SwitcherI18n::NormalizeLanguageCode("auto") == 0,
        "auto language means no explicit override");

  SwitcherI18n::SetConfiguredLanguage("en-US");
  SwitcherI18n::SetHostLanguage("zh-CN");
  CHECK(SwitcherI18n::CurrentLanguage() == SwitcherI18n::Language::EnUS,
        "INI explicit language wins over host AP_SetLanguage");
  SwitcherI18n::SetConfiguredLanguage("auto");
  CHECK(SwitcherI18n::CurrentLanguage() == SwitcherI18n::Language::ZhCN,
        "host AP_SetLanguage is used when INI language is auto");

  SwitcherI18n::SetConfiguredLanguage("en-US");
  CHECK(SwitcherI18n::tr("overlay.refresh") == L"Refresh", "English catalog lookup");
  SwitcherI18n::SetConfiguredLanguage("zh-CN");
  CHECK(SwitcherI18n::tr("overlay.refresh") == L"刷新", "Chinese catalog lookup");
  CHECK(SwitcherI18n::tr("missing.test.key") == L"missing.test.key",
        "missing key falls back to key text");

  SwitcherI18n::SetConfiguredLanguage("en-US");
  const std::wstring formatted =
      SwitcherI18n::trf("core.refresh_summary", {
                                                    {L"characters", L"2"},
                                                    {L"mods", L"3"},
                                                    {L"active", L"1"},
                                                });
  CHECK(formatted == L"Refreshed: 2 characters · 3 mods (1 active)",
        "named placeholders substitute in order-independent form");

  std::string charKey;
  std::wstring charDisplay;
  CHECK(SwitcherChars::MatchTokenInPath(
            "assets/beyond/dynamicassets/gameplay/actors/actor_zhuangfy_body/mesh.fbx", charKey,
            charDisplay),
        "character token matches zhuangfy path");
  CHECK(charKey == "zhuangfangyi" && charDisplay == L"Zhuang Fangyi",
        "English character display name");
  SwitcherI18n::SetConfiguredLanguage("zh-CN");
  CHECK(SwitcherChars::MatchTokenInPath(
            "assets/beyond/dynamicassets/gameplay/actors/actor_zhuangfy_body/mesh.fbx", charKey,
            charDisplay) &&
            charDisplay == L"庄方宜",
        "Chinese character display name");
  SwitcherI18n::SetConfiguredLanguage("auto");
  SwitcherI18n::SetHostLanguage("auto");

  std::printf("== Ultimate & Boss form separation (no mutex collision with base character) ==\n");
  fs::remove_all(sandbox, ec);
  {
    // Base Zhuang Fangyi (note: base also has cloth_02!) + Ult Zhuang Fangyi (no manifest)
    WriteFile(pluginDir / L"mods" / L"fangyi_base" / L"mod.ini",
              "[Mod]\nid=fangyi_base\n"
              "[Part0]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/"
              "s_actor_zhuangfy_body_01_lod0.asset\n"
              "target.asset=S_actor_zhuangfy_body_01_lod0\n"
              "[Part1]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/"
              "s_actor_zhuangfy_cloth_02_lod0.asset\n"
              "target.asset=S_actor_zhuangfy_cloth_02_lod0\n"
              "[Part2]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/"
              "sk_actor_zhuangfy_01.fbx\n");
    WriteFile(pluginDir / L"mods" / L"fangyi_ult" / L"mod.ini",
              "[Mod]\nid=fangyi_ult\n"
              "[Tex0]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/"
              "t_actor_zhuangfy_cloth_02_d.tga\n"
              "[Tex1]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/"
              "t_actor_zhuangfy_hair_02_d.tga\n"
              "[Tex2]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/"
              "t_actor_zhuangfy_face_02_d.tga\n"
              "[Part0]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/"
              "s_actor_zhuangfy_body_02_lod0.asset\n"
              "target.asset=S_actor_zhuangfy_body_02_lod0\n");

    // Base Si (jsspsi) + Boss Si (si_boss, no manifest, more shared base textures than boss meshes)
    WriteFile(pluginDir / L"mods" / L"si_base" / L"mod.ini",
              "[Mod]\nid=si_base\n"
              "[Part0]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/models/"
              "s_actor_jsspsi_body_01_lod0.asset\n");
    WriteFile(pluginDir / L"mods" / L"si_boss_mod" / L"mod.ini",
              "[Mod]\nid=si_boss_mod\n"
              "[Tex0]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/"
              "t_actor_jsspsi_body_01_d.tga\n"
              "[Tex1]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/"
              "t_actor_jsspsi_cloth_01_d.tga\n"
              "[Tex2]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/"
              "t_actor_jsspsi_face_01_d.tga\n"
              "[Part0]\ntarget.path=assets/beyond/arts/entity/monster/boss/jsspsi/models/"
              "sk_monster_boss_jsspsi_01.fbx\n"
              "target.asset=S_monster_boss_jsspsi_body_01_lod0\n");

    // Nested mod.ini whose root carries .eff-studio-export.json with empty character + eny_0134_jsspsi
    WriteFile(pluginDir / L"mod_library" / L"si_boss_nested" / L"sub" / L"mod.ini.off",
              "[Mod]\nid=si_boss_nested\n"
              "[Tex0]\nsource.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/"
              "t_actor_jsspsi_body_01_d.tga\n");
    WriteFile(pluginDir / L"mod_library" / L"si_boss_nested" / L".eff-studio-export.json",
              "{\"character\": \"\", \"source_package\": \"eny_0134_jsspsi_postmodel.eff\"}");

    SwitcherCore::Manager mgrForm;
    mgrForm.Init(pluginDir);

    int baseFangyi = 0, ultFangyi = 0, baseSi = 0, bossSi = 0, bossSiTotal = 0;
    for (const auto& g : mgrForm.groups) {
      if (g.charKey == "zhuangfangyi") baseFangyi = g.activeCount;
      if (g.charKey == "zhuangfangyi_ult") ultFangyi = g.activeCount;
      if (g.charKey == "jsspsi") baseSi = g.activeCount;
      if (g.charKey == "si_boss") {
        bossSi = g.activeCount;
        bossSiTotal = static_cast<int>(g.mods.size());
      }
    }
    CHECK(baseFangyi == 1, "base zhuangfangyi stays active alongside ult form");
    CHECK(ultFangyi == 1, "zhuangfangyi_ult stays active alongside base form (no mutex conflict)");
    CHECK(baseSi == 1, "base jsspsi stays active alongside boss form");
    CHECK(bossSi == 1, "si_boss stays active alongside base form (boss beats shared base textures)");
    CHECK(bossSiTotal == 2, "nested mod.ini with root manifest eny_0134_jsspsi groups under si_boss");
    CHECK(SwitcherChars::BaseCharKeyForVariant("zhuangfangyi_ult") == "zhuangfangyi" &&
              SwitcherChars::BaseCharKeyForVariant("si_boss") == "jsspsi",
          "variant avatar fallback resolves ult/boss to base character icon");
  }

  RunMultiModTests(sandbox / L"multi_plugin");
  RunExclusionTests(sandbox / L"exclusion_plugin");
  RunControlTests(sandbox / L"control_plugin");
  RunPanelTests();
  std::printf("\n==== %d passed, %d failed ====\n", g_pass, g_fail);
  fs::remove_all(sandbox, ec);
  return g_fail == 0 ? 0 : 1;
}
