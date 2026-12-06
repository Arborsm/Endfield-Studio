// Offline regression: export-manifest character wins over reused asset names.
#define NOMINMAX
#include <windows.h>

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <string>

#include "switcher_core.h"

namespace fs = std::filesystem;

static void Write(const fs::path& p, const std::string& text) {
  std::error_code ec;
  fs::create_directories(p.parent_path(), ec);
  std::ofstream out(p, std::ios::binary | std::ios::trunc);
  out << text;
}

static void Make(const fs::path& plugin, const wchar_t* folder, const char* character) {
  const fs::path dir = plugin / "mod_library" / folder;
  Write(dir / "mod.ini.off",
        "[Mod]\nid=" + std::string(character) + "-eff\n"
        "[TextureOverride_0]\n"
        "target.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/"
        "s_actor_zhuangfy_body_02_lod0.asset\n");
  Write(dir / ".eff-studio-export.json",
        std::string("{\"character\": \"") + character +
            "\", \"source_package\": \"chr_0030_zhuangfy_ult_postmodel.eff\"}");
}

int wmain() {
  std::error_code ec;
  const fs::path sandbox = fs::temp_directory_path() / L"eff_switcher_manifest_test";
  fs::remove_all(sandbox, ec);
  const fs::path plugin = sandbox / L"plugin";
  Make(plugin, L"Fangyi_Base", "zhuangfangyi");
  Make(plugin, L"Fangyi_Ult", "zhuangfangyi_ult");

  SwitcherCore::Manager mgr;
  mgr.Init(plugin);
  int normal = 0, ultimate = 0;
  for (const auto& group : mgr.groups) {
    if (group.charKey == "zhuangfangyi") normal += static_cast<int>(group.mods.size());
    if (group.charKey == "zhuangfangyi_ult") ultimate += static_cast<int>(group.mods.size());
  }
  std::printf("groups=%zu normal=%d ultimate=%d\n", mgr.groups.size(), normal, ultimate);
  return (normal == 1 && ultimate == 1 && mgr.groups.size() == 2) ? 0 : 1;
}
