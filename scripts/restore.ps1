# Taslim timed restore test (section 11). Restores a backup made by backup.ps1 into a SEPARATE test database
# and test folders, so the live system is not touched, then prints how long it took and counts the rows.
#
#   powershell -ExecutionPolicy Bypass -File C:\inetpub\wwwroot\Postroom\scripts\restore.ps1 -Backup D:\TaslimBackups\taslim-20270105-0200
param(
  [Parameter(Mandatory = $true)][string]$Backup,
  [string]$Database = "PostroomDB",
  [string]$TestDatabase = "PostroomDB_RestoreTest",
  [string]$SqlServer = "localhost",
  [string]$TestFolder = ""
)
if (-not $TestFolder) { $TestFolder = $(if (Test-Path "D:\") { "D:\TaslimRestoreTest" } else { "C:\TaslimRestoreTest" }) }

$ErrorActionPreference = "Stop"
$sw = [Diagnostics.Stopwatch]::StartNew()
$bak = Join-Path $Backup "$Database.bak"
if (-not (Test-Path $bak)) { throw "No database backup at $bak" }

# Move the data and log files to new names so the restore never overwrites the live database files.
$files = sqlcmd -S $SqlServer -E -h -1 -W -s "|" -Q "SET NOCOUNT ON; RESTORE FILELISTONLY FROM DISK = N'$bak'"
$moves = @()
$dataDir = (sqlcmd -S $SqlServer -E -h -1 -W -Q "SET NOCOUNT ON; SELECT SERVERPROPERTY('InstanceDefaultDataPath')").Trim()
foreach ($row in $files) {
  $parts = $row -split "\|"
  if ($parts.Count -lt 3) { continue }
  $logical = $parts[0].Trim(); $type = $parts[2].Trim()
  $ext = if ($type -eq "L") { "ldf" } else { "mdf" }
  $moves += "MOVE N'$logical' TO N'$dataDir$TestDatabase`_$logical.$ext'"
}
$moveSql = $moves -join ", "
sqlcmd -S $SqlServer -E -b -Q "RESTORE DATABASE [$TestDatabase] FROM DISK = N'$bak' WITH REPLACE, $moveSql"
Write-Host "Database restored as $TestDatabase"

New-Item -ItemType Directory -Force -Path $TestFolder | Out-Null
foreach ($k in @("images", "videos", "data")) {
  $src = Join-Path $Backup $k
  if (Test-Path $src) { robocopy $src (Join-Path $TestFolder $k) /E /R:1 /W:1 /NFL /NDL /NJH /NJS | Out-Null }
}
$sw.Stop()
Write-Host ("Restore finished in {0:N1} minutes." -f $sw.Elapsed.TotalMinutes)
sqlcmd -S $SqlServer -E -Q "SET NOCOUNT ON; USE [$TestDatabase]; SELECT 'companies' AS t, COUNT(*) AS n FROM companies UNION ALL SELECT 'drafts', COUNT(*) FROM drafts UNION ALL SELECT 'video_jobs', COUNT(*) FROM video_jobs UNION ALL SELECT 'publications', COUNT(*) FROM publications"
$img = (Get-ChildItem (Join-Path $TestFolder "images") -File -Recurse -ErrorAction SilentlyContinue).Count
$vid = (Get-ChildItem (Join-Path $TestFolder "videos") -File -Recurse -ErrorAction SilentlyContinue).Count
Write-Host "Media files restored: $img picture files, $vid video files."
Write-Host "When you are done: DROP DATABASE [$TestDatabase] and delete $TestFolder."
