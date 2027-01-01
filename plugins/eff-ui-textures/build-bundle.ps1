param([string]$EffSource)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
if(!$EffSource){$EffSource="$root/upstream/EFF"}
& "$PSScriptRoot/build.ps1" -EffSource $EffSource
& "$PSScriptRoot/stage.ps1"
