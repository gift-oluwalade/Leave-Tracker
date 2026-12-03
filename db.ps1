# Project-local PostgreSQL (port 5433, data in .pgdata). Your system Postgres on 5432 is untouched.
#   .\db.ps1 init    first-time setup: create the cluster and the leave_tracker database
#   .\db.ps1 start | stop | status
param([ValidateSet("init", "start", "stop", "status")][string]$Command = "status")

$ErrorActionPreference = "Stop"
$Data = Join-Path $PSScriptRoot ".pgdata"
$Port = 5433
$Bin = "C:\Program Files\PostgreSQL\18\bin"
if (Get-Command pg_ctl -ErrorAction SilentlyContinue) { $Bin = Split-Path (Get-Command pg_ctl).Source }

function Start-Db {
    # Run pg_ctl detached and wait for pg_ctl only: the server it spawns would otherwise keep
    # this console (and Start-Process -Wait, which waits for child processes) hanging.
    $log = Join-Path $Data "pg_ctl.out"
    $p = Start-Process -FilePath "$Bin\pg_ctl.exe" -PassThru -WindowStyle Hidden `
        -ArgumentList @("-D", "`"$Data`"", "-o", "`"-p $Port`"", "-l", "`"$Data\server.log`"", "-w", "start") `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $p.WaitForExit()
    Get-Content $log
    & "$Bin\pg_isready.exe" -h localhost -p $Port
}

switch ($Command) {
    "init" {
        if (Test-Path $Data) { Write-Host ".pgdata already exists"; break }
        & "$Bin\initdb.exe" -D $Data -U postgres --auth=trust --encoding=UTF8 --locale=C | Out-Null
        Start-Db
        & "$Bin\createdb.exe" -h localhost -p $Port -U postgres leave_tracker
        Write-Host "Created database leave_tracker on port $Port"
    }
    "start"  { Start-Db }
    "stop"   { & "$Bin\pg_ctl.exe" -D $Data stop -m fast }
    "status" { & "$Bin\pg_isready.exe" -h localhost -p $Port }
}
