param([Parameter(Mandatory)][string]$HostPath)
$ErrorActionPreference='Stop'
$bin=New-Item -ItemType Directory -Force "$PSScriptRoot/bin"
Copy-Item -LiteralPath $HostPath -Destination "$bin/eff.dll"
Copy-Item -LiteralPath "$PSScriptRoot/../../data/work/scratch/eff-ui-build/plugin/eff_ui_textures.dll" -Destination $bin
$manifest=@{version='1.0.0';host='2.0.47'}
foreach($file in 'eff.dll','eff_ui_textures.dll'){
    $manifest[$file]=(Get-FileHash "$bin/$file").Hash.ToLowerInvariant()
}
$manifest | ConvertTo-Json | Set-Content -Encoding utf8 "$bin/version.json"
