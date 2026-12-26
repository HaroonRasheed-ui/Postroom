param(
    [string]$ServerInstance = "localhost",
    [string]$DatabaseName = "PostroomDB",
    [string]$BackupDir = "C:\Sajjad\backups\PostroomDB",
    [string]$MediaRoot = ".\data\media",
    [int]$KeepLast = 14
)

$ErrorActionPreference = "Stop"
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$BakFile = Join-Path $BackupDir "${DatabaseName}_${Stamp}.bak"
$Sql = "BACKUP DATABASE [$DatabaseName] TO DISK = N'$BakFile' WITH INIT, FORMAT, NAME = N'${DatabaseName}-Full-${Stamp}';"

Write-Host "Backing up SQL Server database $DatabaseName on $ServerInstance to $BakFile ..."
sqlcmd -S $ServerInstance -E -b -Q $Sql
if ($LASTEXITCODE -ne 0) {
    throw "sqlcmd BACKUP DATABASE failed with exit code $LASTEXITCODE"
}

# Keep only the last $KeepLast .bak files
$OldBaks = Get-ChildItem -Path $BackupDir -Filter "${DatabaseName}_*.bak" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $KeepLast
foreach ($f in $OldBaks) {
    Remove-Item -Force $f.FullName
}

if (Test-Path $MediaRoot) {
    $MediaZip = Join-Path $BackupDir "media_${Stamp}.zip"
    Write-Host "Archiving media to $MediaZip ..."
    Compress-Archive -Path "$MediaRoot\*" -DestinationPath $MediaZip -Force -ErrorAction SilentlyContinue
}

Write-Host "Backup complete: $BakFile (kept last $KeepLast backups)"
