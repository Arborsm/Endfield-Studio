#include "switcher_core.h"

#include <system_error>

namespace SwitcherCore {

void Manager::ToggleMultiMod(const std::string& charKey) {
  std::lock_guard<std::mutex> lk(mtx);
  const auto* group = FindGroupLocked(charKey);
  if (!group || charKey == "other") return;
  const bool enabled = multiModCharacters.insert(charKey).second;
  if (!enabled) multiModCharacters.erase(charKey);
  SaveStateLocked();
  lastStatus = SwitcherI18n::trf(enabled ? "core.multi.on" : "core.multi.off",
                                 {{L"character", group->charDisplay}});
  if (!enabled) EnforceMutexLocked(true, charKey);
}

bool Manager::SelectMod(const std::string& charKey, const std::wstring& folderName) {
  std::lock_guard<std::mutex> lk(mtx);
  if (IsExcludedFolderName(folderName)) return false;
  // If user explicitly activates a mod while globally suspended, exit global suspend cleanly.
  if (globalSuspended) {
    globalSuspended = false;
    suspendedFolders.clear();
    SaveStateLocked();
  }

  const CharacterGroup* grp = FindGroupLocked(charKey);
  if (!grp) return false;

  const ModEntry* target = nullptr;
  for (const auto& m : grp->mods) {
    if (m.folderName == folderName) {
      target = &m;
      break;
    }
  }
  if (!target) return false;
  const bool multi = multiModCharacters.count(charKey) != 0;
  if (multi && target->active) return DisableModsLocked(*grp, target);
  const std::wstring charDisp = grp->charDisplay;
  const std::wstring targetDisplay = target->displayName;

  // 1. Make sure the target folder physically sits in mods/.
  //    Track the effective folder name in case a collision forced a numeric suffix.
  std::wstring effectiveFolder = folderName;
  if (!target->inMods) {
    fs::path finalDst;
    if (!MoveFolderLocked(libraryDir / folderName, modsDir / folderName, true, &finalDst)) {
      lastStatus = SwitcherI18n::trf("core.select.move_failed", {{L"folder", folderName}});
      ScanLocked();
      return false;
    }
    effectiveFolder = finalDst.filename().wstring();
  }

  // 2. Enable the target: rename any mod.ini.off back to mod.ini and tag .eff_managed.
  if (!target->live) {
    int failed = 0;
    int turned = SetInisLiveLocked(modsDir / effectiveFolder, true, failed);
    if (turned == 0 || failed > 0) {
      lastStatus = SwitcherI18n::trf("core.select.enable_failed", {{L"name", targetDisplay}});
      ScanLocked();
      return false;
    }
  }
  SetManagedMarkerLocked(modsDir / effectiveFolder, true);

  // 3. Only exclusive selections retire the previous active folders.
  int disableFailed = 0;
  std::vector<std::wstring> disabledFolders;
  if (!multi) {
    for (const auto& m : grp->mods) {
      if (m.folderName == effectiveFolder || !m.active) continue;
      int failed = 0;
      int n = SetInisLiveLocked(modsDir / m.folderName, false, failed);
      if (n > 0 && failed == 0) {
        disabledFolders.push_back(m.folderName);
      } else {
        ++disableFailed;
      }
    }
  }

  // 4. Remember the explicit selection for conflict resolution across restarts.
  selectedByChar[charKey] = effectiveFolder;
  SaveStateLocked();

  // 5. Hot reload once; afterwards the game releases the old assets so the
  //    library-organization moves below can actually succeed.
  std::wstring reloadNote;
  TriggerEffReload(reloadNote);
  ScheduleReloadRetriesLocked();

  // 6. Best-effort organization: move disabled folders out to mod_library/.
  //    Failure is cosmetic only - an ini-off folder is invisible to EFF wherever it sits.
  for (const auto& fn : disabledFolders) {
    SetManagedMarkerLocked(modsDir / fn, false);
    MoveFolderLocked(modsDir / fn, libraryDir / fn, false);
  }
  ScanLocked();

  lastStatus = SwitcherI18n::trf(
      multi ? "core.multi.enabled" : "core.select.done",
      {{L"character", charDisp}, {L"name", targetDisplay}, {L"reload", reloadNote}});
  if (disableFailed > 0) {
    lastStatus += SwitcherI18n::trf("core.select.disable_warning",
                                    {{L"count", std::to_wstring(disableFailed)}});
  }
  Log("SelectMod: char=" + charKey + " folder=" + WideToUtf8(folderName) +
      " disabled=" + std::to_string(disabledFolders.size()) +
      " disableFailed=" + std::to_string(disableFailed));
  return true;
}

bool Manager::DisableCharacter(const std::string& charKey) {
  std::lock_guard<std::mutex> lk(mtx);
  const CharacterGroup* grp = FindGroupLocked(charKey);
  return grp && DisableModsLocked(*grp, nullptr);
}

bool Manager::DisableModsLocked(const CharacterGroup& group, const ModEntry* only) {
  // The final scan replaces group and its entries.
  const std::string charKey = group.charKey;
  const std::wstring charDisp = group.charDisplay;
  const std::wstring name = only ? only->displayName : std::wstring();
  int disabled = 0;
  int failedCount = 0;
  std::vector<std::wstring> disabledFolders;
  for (const auto& m : group.mods) {
    if (!m.active || (only && &m != only)) continue;
    int failed = 0;
    int n = SetInisLiveLocked(modsDir / m.folderName, false, failed);
    if (n > 0 && failed == 0) {
      ++disabled;
      disabledFolders.push_back(m.folderName);
    } else {
      ++failedCount;
      Log("DisableCharacter: failed to disable ini in " + WideToUtf8(m.folderName));
    }
  }

  const auto sel = selectedByChar.find(charKey);
  if (sel != selectedByChar.end() && (!only || (disabled && sel->second == only->folderName))) {
    selectedByChar.erase(sel);
    SaveStateLocked();
  }
  std::wstring reloadNote;
  if (disabled > 0) {
    TriggerEffReload(reloadNote);
    ScheduleReloadRetriesLocked();
    for (const auto& fn : disabledFolders) {
      SetManagedMarkerLocked(modsDir / fn, false);
      MoveFolderLocked(modsDir / fn, libraryDir / fn, false);
    }
  }

  if (only && disabled) {
    lastStatus = SwitcherI18n::trf("core.multi.disabled", {{L"name", name}, {L"reload", reloadNote}});
  } else if (disabled > 0 && failedCount == 0) {
    lastStatus = SwitcherI18n::trf(
        "core.disable.restored",
        {{L"character", charDisp}, {L"count", std::to_wstring(disabled)}, {L"reload", reloadNote}});
  } else if (disabled > 0) {
    lastStatus =
        SwitcherI18n::trf("core.disable.partial", {{L"character", charDisp},
                                                   {L"count", std::to_wstring(disabled)},
                                                   {L"failed", std::to_wstring(failedCount)},
                                                   {L"reload", reloadNote}});
  } else if (failedCount > 0) {
    lastStatus = SwitcherI18n::trf("core.disable.failed", {{L"character", charDisp}});
  } else {
    lastStatus = SwitcherI18n::trf("core.disable.already_original", {{L"character", charDisp}});
  }
  ScanLocked();
  Log("DisableCharacter: char=" + charKey + " disabled=" + std::to_string(disabled) +
      " failed=" + std::to_string(failedCount));
  return failedCount == 0;
}

bool Manager::ToggleGlobalSuspend() {
  std::lock_guard<std::mutex> lk(mtx);
  if (!globalSuspended) {
    std::vector<std::wstring> turnedOff;
    int lockedCount = 0;
    std::error_code ec;
    for (const auto& ent : fs::directory_iterator(modsDir, ec)) {
      if (!ent.is_directory(ec)) continue;
      std::wstring fn = ent.path().filename().wstring();
      if (!fn.empty() && fn[0] == L'.') continue;
      if (IsExcludedFolderName(fn)) continue;
      FolderInfo info = ScanFolderInfo(ent.path());
      if (!info.hasLive) continue;
      int failed = 0;
      int n = SetInisLiveLocked(ent.path(), false, failed);
      if (n > 0 && failed == 0) {
        turnedOff.push_back(fn);
      } else {
        ++lockedCount;
      }
    }
    if (turnedOff.empty()) {
      lastStatus = lockedCount > 0 ? SwitcherI18n::trf("core.suspend.rename_locked",
                                                       {{L"count", std::to_wstring(lockedCount)}})
                                   : SwitcherI18n::tr("core.suspend.none_active");
      return false;
    }
    globalSuspended = true;
    suspendedFolders = std::move(turnedOff);
    SaveStateLocked();
    ScanLocked();
    std::wstring reloadNote;
    TriggerEffReload(reloadNote);
    ScheduleReloadRetriesLocked();
    // Post-reload organizational move (best effort).
    for (const auto& fn : suspendedFolders) {
      MoveFolderLocked(modsDir / fn, libraryDir / fn, false);
    }
    ScanLocked();
    lastStatus = SwitcherI18n::trf(
        "core.suspend.closed",
        {{L"count", std::to_wstring(suspendedFolders.size())},
         {L"locked", lockedCount > 0 ? SwitcherI18n::trf("core.suspend.locked_suffix",
                                                         {{L"count", std::to_wstring(lockedCount)}})
                                     : std::wstring()},
         {L"reload", reloadNote}});
    Log("GlobalSuspend ON count=" + std::to_string(suspendedFolders.size()) +
        " locked=" + std::to_string(lockedCount));
    return true;
  } else {
    int restored = 0;
    int failedRestore = 0;
    for (const auto& fn : suspendedFolders) {
      if (IsExcludedFolderName(fn)) {
        Log("GlobalSuspend restore: skipped excluded folder: " + WideToUtf8(fn));
        continue;
      }
      // Locate the folder: ideally already organized into mod_library/, but a
      // failed organizational move may have left it inside mods/.
      bool inLibrary = fs::exists(libraryDir / fn);
      bool inMods = fs::exists(modsDir / fn);
      if (!inLibrary && !inMods) {
        ++failedRestore;
        Log("GlobalSuspend restore: folder missing entirely: " + WideToUtf8(fn));
        continue;
      }
      if (inLibrary && !inMods) {
        MoveFolderLocked(libraryDir / fn, modsDir / fn, true);
        inMods = fs::exists(modsDir / fn);
      }
      if (!inMods) {
        ++failedRestore;
        Log("GlobalSuspend restore: cannot move back into mods: " + WideToUtf8(fn));
        continue;
      }
      // Legacy suspend state (pre ini-rename versions) moved folders out with their
      // mod.ini still live - nothing to rename back in that case.
      FolderInfo info = ScanFolderInfo(modsDir / fn);
      if (info.hasLive) {
        ++restored;
        continue;
      }
      int failed = 0;
      int n = SetInisLiveLocked(modsDir / fn, true, failed);
      if (n > 0 && failed == 0) {
        ++restored;
      } else {
        ++failedRestore;
      }
    }
    globalSuspended = false;
    suspendedFolders.clear();
    SaveStateLocked();
    ScanLocked();
    // A character can return to exclusive mode while all mods are suspended.
    restored -= EnforceMutexLocked(false);
    std::wstring reloadNote;
    TriggerEffReload(reloadNote);
    ScheduleReloadRetriesLocked();
    lastStatus = SwitcherI18n::trf(
        "core.suspend.restored",
        {{L"count", std::to_wstring(restored)},
         {L"failed", failedRestore > 0
                         ? SwitcherI18n::trf("core.suspend.failed_suffix",
                                             {{L"count", std::to_wstring(failedRestore)}})
                         : std::wstring()},
         {L"reload", reloadNote}});
    Log("GlobalSuspend OFF restored=" + std::to_string(restored) +
        " failed=" + std::to_string(failedRestore));
    return failedRestore == 0;
  }
}

}  // namespace SwitcherCore
