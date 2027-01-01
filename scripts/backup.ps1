# Taslim backup (section 11: "a timed restore of database and media").
# Backs up the SQL Server database and every media folder into one dated folder, and prints how long it took.
#
# Run in PowerShell as an account that can back up the database:
#   powershell -ExecutionPolicy Bypass -File C:\inetpub\wwwroot\Postroom\scripts\backup.ps1 -Dest D:\TaslimBackups
param(
  [string]$Dest = "",
  [string]$Database = "PostroomDB",
  [string]$SqlServer = "localhost",
  [string]$App = "C:\inetpub\wwwroot\Postroom"
)
if (-not $Dest) { $Dest = $(if (Test-Path "D:\") { "D:\TaslimBackups" } else { "C:\TaslimBackups" }) }

$ErrorActionPreference = "Stop"
$sw = [Diagnostics.Stopwatch]::StartNew()
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
$target = Join-Path $Dest "taslim-$stamp"
New-Item -ItemType Directory -Force -Path $target | Out-Null

# 1. Database (full backup, copy only so normal backups are not disturbed)
$bak = Join-Path $target "$Database.bak"
sqlcmd -S $SqlServer -E -b -Q "BACKUP DATABASE [$Database] TO DISK = N'$bak' WITH COPY_ONLY, INIT, CHECKSUM"
Write-Host "Database saved to $bak"

# 2. Media: pictures, videos, client clips, logos and settings kept on disk
$envFile = Join-Path $App ".env"
function EnvValue($name) {
  if (Test-Path $envFile) {
    $line = Select-String -Path $envFile -Pattern "^\s*$name\s*=" | Select-Object -First 1
    if ($line) { return ($line.Line -split "=", 2)[1].Trim() }
  }
  return ""
}
$images = EnvValue "TEMP_IMAGE_DIR"; if (-not $images) { $images = Join-Path $env:TEMP "postroom_temp_images" }
$videos = EnvValue "TEMP_VIDEO_DIR"; if (-not $videos) { $videos = Join-Path $env:TEMP "postroom_temp_videos" }
$folders = @{ "images" = $images; "videos" = $videos; "data" = (Join-Path $App ".data") }
foreach ($k in $folders.Keys) {
  $src = $folders[$k]
  if (Test-Path $src) {
    robocopy $src (Join-Path $target $k) /E /R:1 /W:1 /NFL /NDL /NJH /NJS | Out-Null
    Write-Host "Copied $k from $src"
  } else {
    Write-Host "Skipped $k (not found: $src)"
  }
}
Copy-Item $envFile (Join-Path $target "env.backup") -ErrorAction SilentlyContinue
$sw.Stop()
Write-Host ("Backup finished in {0:N1} minutes: {1}" -f $sw.Elapsed.TotalMinutes, $target)
Write-Host "Keep env.backup private: it holds the keys."
