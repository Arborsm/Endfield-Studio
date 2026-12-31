param([string]$EffSource)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
if(!$EffSource){$EffSource="$root/upstream/EFF"}
$tag=git -C $EffSource describe --tags --exact-match HEAD
if($tag -ne 'v2.0.47'){throw 'Texture bridge requires EFF v2.0.47'}
& "$PSScriptRoot/build.ps1" -EffSource $EffSource
& "$PSScriptRoot/build-host.ps1" -EffSource $EffSource -Bundle
