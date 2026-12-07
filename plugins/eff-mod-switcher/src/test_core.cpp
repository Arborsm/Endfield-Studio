// Offline regression harness for eff_mod_switcher core semantics.
// Drives SwitcherCore::Manager directly against a sandboxed plugin dir.
#define NOMINMAX
#include <windows.h>

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <string>

#include "switcher_core.h"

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
    std::ifstream ifs(pluginDir / L"eff_mod_switcher_state.ini", std::ios::binary);
    std::string state((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
    CHECK(state.find("sel_zhuangfangyi=") != std::string::npos,
          "selection persisted in state file");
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
    CHECK(mgr3.blockModHotkeys == true, "blockModHotkeys defaults to ON");
    CHECK(EffHotkeyBridge::GetBlockModHotkeys() == true, "EffHotkeyBridge mirrors default ON");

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

    // Toggle blockModHotkeys OFF and verify persistence across re-init
    mgr3.ToggleBlockModHotkeys();
    CHECK(mgr3.blockModHotkeys == false, "ToggleBlockModHotkeys flipped to OFF");
    SwitcherCore::Manager mgr4;
    mgr4.Init(pluginDir);
    CHECK(mgr4.blockModHotkeys == false, "block_hotkeys=0 persisted across Manager::Init");

    auto chord = EffHotkeyBridge::ParseKeyChord("CTRL+SHIFT+F4");
    CHECK(chord.vk == VK_F4 && chord.mods == (MOD_CONTROL | MOD_SHIFT),
          "ParseKeyChord parses CTRL+SHIFT+F4");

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

  std::printf("\n==== %d passed, %d failed ====\n", g_pass, g_fail);
  fs::remove_all(sandbox, ec);
  return g_fail == 0 ? 0 : 1;
}
