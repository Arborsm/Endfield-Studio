param([string]$EffSource,[switch]$Bundle)
$ErrorActionPreference='Stop'
$root=Resolve-Path "$PSScriptRoot/../.."
$src=if($EffSource){(Resolve-Path $EffSource).Path}else{Join-Path $root 'upstream/EFF'}
$out=Join-Path $root ('data/work/scratch/eff-ui-build/'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $out | Out-Null
Write-Host "Build workspace: $out"
foreach($item in 'src','tools','deps','config','build.bat','VERSION') {
    Copy-Item -LiteralPath "$src/$item" -Destination $out -Recurse
}
function Insert-Bridge($file,$anchor,$snippet,$after) {
    $path=Join-Path $out "src/$file"
    $text=[IO.File]::ReadAllText($path)
    $index=$text.IndexOf($anchor,[StringComparison]::Ordinal)
    if($index -lt 0 -or $index -ne $text.LastIndexOf($anchor,[StringComparison]::Ordinal)){throw "Unexpected EFF layout: $file"}
    if($after){$index+=$anchor.Length}
    $body=[IO.File]::ReadAllText("$PSScriptRoot/$snippet")
    [IO.File]::WriteAllText($path,$text.Insert($index,"`n$body`n"))
}
Insert-Bridge 'eiem_entry_reload.h' '::Entry::EffectDebug::Frame();' 'frame.inc' $true
$panel='eiem_control_panel_win32.h'
Insert-Bridge $panel '  void DrawPerfPage() {' 'panel.inc' $false
function Replace-Panel($anchor,$replacement) {
    $path=Join-Path $out "src/$panel"
    $text=[IO.File]::ReadAllText($path)
    $index=$text.IndexOf($anchor,[StringComparison]::Ordinal)
    if($index -lt 0 -or $index -ne $text.LastIndexOf($anchor,[StringComparison]::Ordinal)){throw "Unexpected panel layout: $anchor"}
    [IO.File]::WriteAllText($path,$text.Replace($anchor,$replacement))
}
Replace-Panel 'const float coreRightW=btnW(uiLbl)+sp+btnW(perfLbl)' @'
const char* texturesLbl=showUiTextures?Localized(u8"返回###ui-textures","Back###ui-textures")
                                        :Localized(u8"UI 贴图 (测试中)###ui-textures","UI Textures (Beta)###ui-textures");
    const bool hasTextures=TextureCommand()!=nullptr;
    const float coreRightW=(hasTextures?btnW(texturesLbl)+sp:0.f)+btnW(uiLbl)+sp+btnW(perfLbl)
'@
Replace-Panel 'if(DrawNavPill(uiLbl,showGameUi,palette)){' @'
if(DrawNavPill(uiLbl,showGameUi,palette)){
      if(showUiTextures)ClosePick(true);
      showUiTextures=false;
'@
Replace-Panel 'if(DrawNavPill(perfLbl,showPerf,palette)){' @'
if(hasTextures){
      if(DrawNavPill(texturesLbl,showUiTextures,palette)){
        showUiTextures=!showUiTextures;
        if(!showUiTextures)ClosePick(true);
        showPerf=false;
        showSettings=false;
        showGameUi=false;
        saveLayoutAt=GetTickCount64()+500;
      }
      Item(Action::BrowseCharacter,"ui-textures");
      ImGui::SameLine(0.f,sp);
    }
    if(DrawNavPill(perfLbl,showPerf,palette)){
      if(showUiTextures)ClosePick(true);
      showUiTextures=false;
'@
Replace-Panel 'StopHold();ShowWindow(hwnd,SW_HIDE);' 'if(showUiTextures)ClosePick(true);StopHold();ShowWindow(hwnd,SW_HIDE);'
Replace-Panel '~Window(){' '~Window(){if(pickOverlay)ClosePick(true);'
Replace-Panel 'showSettings=!showSettings;' 'if(showUiTextures)ClosePick(true);showUiTextures=false;showSettings=!showSettings;'
Replace-Panel 'if(showGameUi)DrawGameUi();' 'if(showUiTextures)DrawUiTexturesPage(); else if(showGameUi)DrawGameUi();'
Replace-Panel '!panel->showSettings&&!panel->showPerf&&!panel->showGameUi&&panel->restoreCharacter' '!panel->showSettings&&!panel->showPerf&&!panel->showGameUi&&!panel->showUiTextures&&panel->restoreCharacter'
Push-Location $out
try {
    cmd /c build.bat
    if($LASTEXITCODE){throw 'EFF host build failed'}
} finally {Pop-Location}
if($Bundle){
    & "$PSScriptRoot/stage.ps1" -HostPath "$out/bin/resource-directory-entry-format3/eff.dll"
}
