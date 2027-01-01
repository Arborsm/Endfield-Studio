$ErrorActionPreference='Stop'
$bin=New-Item -ItemType Directory -Force "$PSScriptRoot/bin"
Remove-Item -LiteralPath "$bin/eff.dll" -Force -ErrorAction SilentlyContinue
Copy-Item -LiteralPath "$PSScriptRoot/../../data/work/scratch/eff-ui-build/plugin/eff_ui_textures.dll" -Destination $bin
$manifest=@{
    version='1.1.0'
    mode='standalone'
    'eff_ui_textures.dll'=(Get-FileHash "$bin/eff_ui_textures.dll").Hash.ToLowerInvariant()
}
$manifest | ConvertTo-Json | Set-Content -Encoding utf8 "$bin/version.json"
