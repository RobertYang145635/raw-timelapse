# Windows inventory. No host startup, preference changes or writes to the catalog.
param([string]$OutputFile)
$ErrorActionPreference='Stop'
$keys = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
          'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
          'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*')
$apps = Get-ItemProperty -Path $keys -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match '^LRTimelapse\b|^Adobe Lightroom Classic|^DaVinci Resolve( Studio)?$' }
function Read-InstalledProgram([string]$match,[string[]]$paths) {
    $matchesFound = @($apps | Where-Object {$_.DisplayName -match $match} |
        Sort-Object -Property @{Expression={try{[version]$_.DisplayVersion}catch{[version]'0.0'}}} -Descending)
    $reg = $matchesFound | Select-Object -First 1
    $candidates = foreach ($entry in $matchesFound) {
        if ($entry.InstallLocation -and (Test-Path -LiteralPath $entry.InstallLocation)) {
            foreach($path in $paths){ Join-Path $entry.InstallLocation (Split-Path $path -Leaf) }
            if($entry.DisplayName -match '^Adobe Lightroom Classic') {
                Join-Path $entry.InstallLocation 'Adobe Lightroom Classic*\Lightroom.exe'
            }
        }
    }
    $hit = @(@($candidates) + $paths | Where-Object {$_} | ForEach-Object {
        Get-Item -Path $_ -ErrorAction SilentlyContinue
    }) | Select-Object -First 1
    $version = $reg.DisplayVersion
    if ($hit -and $hit.VersionInfo.ProductVersion -match '^(\d+(\.\d+)+)') { $version=$Matches[1] }
    [ordered]@{version=$version;executable=$hit.FullName;registry=@($matchesFound.DisplayVersion)}
}
$lrFolder = Join-Path $env:APPDATA 'Adobe\Lightroom'
$lrt = Read-InstalledProgram '^LRTimelapse\b' @("$env:ProgramFiles\LRTimelapse*\LRTimelapse*.exe")
$lr = Read-InstalledProgram '^Adobe Lightroom Classic' @("$env:ProgramFiles\Adobe\Adobe Lightroom Classic*\Lightroom.exe")
$resolve = Read-InstalledProgram '^DaVinci Resolve' @("$env:ProgramFiles\Blackmagic Design\DaVinci Resolve\Resolve.exe")
$api = Join-Path $env:ProgramData 'Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting'
$plugins = @(Get-ChildItem -Path "$lrFolder\Modules\LRTExport*.lrplugin" -Directory -ErrorAction SilentlyContinue | ForEach-Object {$_.Name})
$sync = @(Get-ChildItem -Path "$lrFolder\Scripts\*LRTimelapse*.lua" -ErrorAction SilentlyContinue|ForEach-Object {$_.Name})
$preset = @(Get-ChildItem -Path "$lrFolder\Filter Presets\LRTimelapse\*.lrtemplate" -ErrorAction SilentlyContinue |ForEach-Object {$_.Name})
$major = ([string]$lrt.version).Split('.')[0]
$matched = [bool]($major -and $plugins -contains "LRTExport$major.lrplugin")
$sdk = Test-Path -LiteralPath "$api\README.txt"
$report = [ordered]@{lrt=$lrt;lightroom=$lr;resolve=$resolve;lrtExport=$plugins;majorMatches=$matched;
    syncScripts=$sync;filterPresets=$preset;resolveSDK=$sdk;hostValidated=$false}
if($OutputFile) {
    $stream=[IO.File]::Open([IO.Path]::GetFullPath($OutputFile),[IO.FileMode]::CreateNew)
    try {
        $b=[Text.Encoding]::UTF8.GetBytes(($report|ConvertTo-Json -Depth 5))
        $stream.Write($b,0,$b.Length)
    } finally {$stream.Dispose()}
}
"LRT $($lrt.version) | Classic $($lr.version) | export matched=$matched | sync=$($sync.Count) | filters=$($preset.Count) | Resolve $($resolve.version) SDK=$sdk | inventory only"
