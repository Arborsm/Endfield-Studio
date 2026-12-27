param(
    [Parameter(Mandatory)][string]$Game,
    [string]$Root = (Resolve-Path "$PSScriptRoot/../..").Path
)
$ErrorActionPreference = 'Stop'
$data = $env:ENDFIELD_STUDIO_DATA_ROOT
if (!$data) { $data = $env:EFMI2EFF_DATA_ROOT }
if (!$data) { $data = Join-Path $Root 'data' }
$deps = $env:ENDFIELD_STUDIO_DEPS_DIR
if (!$deps) { $deps = $env:EFMI2EFF_DEPS_DIR }
if (!$deps) { $deps = Join-Path $data 'dependencies' }
$workspace = Join-Path $deps 'animestudio-workspace'
$toolDir = Join-Path $deps 'animestudio'
$destination = Join-Path $data 'work/cache/viewer/previews'
$scan = @'
import mmap, re, sys
with open(sys.argv[1], 'rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
    pattern = rb'/ui/sprites/gachaweapon/(wpn_[a-z0-9_]+)\.png\x09Texture2D.{8}(?:[\x01-\x7f])(Bundles/Windows/[^\x00-\x20]+?\.ab)'
    for name, bundle in sorted(set(re.findall(pattern, data, re.DOTALL))):
        print(name.decode(), bundle.decode(), sep='\t')
'@
$records = python -c $scan (Join-Path $workspace 'index/endfield_assets.eidx')
if ($LASTEXITCODE -ne 0 -or !$records) { throw 'Could not read weapon previews from the AnimeStudio index.' }
$dll = [Reflection.Assembly]::LoadFrom((Join-Path $toolDir 'bin/AnimeStudio.GUI.dll'))
$archiveType = $dll.GetType('AnimeStudio.GUI.EndfieldVfsArchive', $true)
$archive = $archiveType.GetMethod('Open').Invoke($null, [string[]]@($Game))
$tables = foreach ($name in 'ItemTable','I18nTextTable_CN','I18nTextTable_EN','NpcPrefabCorrespondingCharTable','EnemyDisplayInfoTable','EnemyTemplateDisplayInfoTable') {
    $archiveType.GetMethod('ExtractToCache').Invoke($archive, [string[]]@("TableCfg/$name.bytes", $workspace))
}
$names = @'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from studio.core.viewer_item_names import enemy_names, npc_characters, weapon_names
directory, items, cn, en, npc, enemy, templates = map(Path, sys.argv[2:])
directory.mkdir(parents=True, exist_ok=True)
names = {lang: weapon_names(items, table) for lang, table in [('zh', cn), ('en', en)]}
if not all(names.values()):
    raise ValueError('Empty weapon name mapping')
from tempfile import NamedTemporaryFile
with NamedTemporaryFile('w', dir=directory, encoding='utf-8', delete=False) as stream:
    json.dump(names, stream, ensure_ascii=False)
Path(stream.name).replace(directory / 'weapon-names.json')
with NamedTemporaryFile('w', dir=directory, encoding='utf-8', delete=False) as stream:
    json.dump({lang: enemy_names(enemy, templates, table) for lang, table in [('zh', cn), ('en', en)]}, stream, ensure_ascii=False)
Path(stream.name).replace(directory / 'enemy-names.json')
with NamedTemporaryFile('w', dir=directory, encoding='utf-8', delete=False) as stream:
    json.dump(npc_characters(npc), stream)
Path(stream.name).replace(directory / 'npc-characters.json')
'@
python -c $names $Root $destination @tables
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve weapon names.' }
$enemyRecords = python -c ($scan.Replace('gachaweapon/(wpn_', 'monstericon/(adventure_eny_')) (Join-Path $workspace 'index/endfield_assets.eidx')
if ($LASTEXITCODE -ne 0) { throw 'Could not read enemy preview index.' }
foreach ($record in (@($records) + @($enemyRecords))) {
    $name, $source = $record -split "`t", 2
    $bundle = $archiveType.GetMethod('ExtractToCache').Invoke($archive, [string[]]@($source, $workspace))
    $file = Join-Path $destination "Texture2D/$name.png"
    if ((Test-Path -LiteralPath $file) -and (Get-Item $file).LastWriteTimeUtc -ge (Get-Item $bundle).LastWriteTimeUtc) { continue }
    $temp = New-Item -ItemType Directory -Path (Join-Path $destination ([guid]::NewGuid())) -Force
    try {
        & (Join-Path $toolDir 'AnimeStudio.CLI.exe') $bundle $temp.FullName --game ArknightsEndfield --types Texture2D --names "^$name$" --silent
        $png = Join-Path $temp.FullName "Texture2D/$name.png"
        if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $png)) { throw "Failed to export $name" }
        [IO.Directory]::CreateDirectory((Split-Path $file)) | Out-Null
        [IO.File]::Move($png, $file, $true)
    } finally { $temp.Delete($true) }
}
$thumbnails = @'
from pathlib import Path
from tempfile import NamedTemporaryFile
import sys
from PIL import Image
root = Path(sys.argv[1])
icons = root / 'weapon-icons'
icons.mkdir(exist_ok=True)
for source in (root / 'Texture2D').glob('wpn_*.png'):
    with Image.open(source) as original:
        weapon = original.convert('RGBA')
    weapon = weapon.crop(weapon.getchannel('A').getbbox())
    if source.stem.split('_')[1] in ('sword', 'claym', 'lance'):
        weapon = weapon.rotate(135, Image.Resampling.BICUBIC, expand=True)
        weapon = weapon.crop(weapon.getchannel('A').getbbox())
    weapon.thumbnail((252, 252), Image.Resampling.LANCZOS)
    icon = Image.new('RGBA', (256, 256))
    icon.alpha_composite(weapon, ((256 - weapon.width) // 2, (256 - weapon.height) // 2))
    with NamedTemporaryFile(dir=icons, suffix='.png', delete=False) as tmp:
        icon.save(tmp, format='PNG')
    Path(tmp.name).replace(icons / source.name)
'@
python -c $thumbnails $destination
if ($LASTEXITCODE -ne 0) { throw 'Could not generate weapon thumbnails.' }
Write-Output "Verified $($records.Count) weapon preview records."
