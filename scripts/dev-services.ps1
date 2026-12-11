param(
    [ValidateSet("start", "stop", "status", "restart")]
    [string]$Action = "status"
)

$ToolsRoot = Join-Path $HOME ".local\grabpic-tools"
$PgBin = Join-Path $ToolsRoot "pgsql\bin"
$PgData = Join-Path $ToolsRoot "pgdata"
$PgLog = Join-Path $ToolsRoot "postgres.log"
$RedisDir = Join-Path $ToolsRoot "redis"
$RedisData = Join-Path $ToolsRoot "redisdata"
$RedisPidFile = Join-Path $ToolsRoot "redis.pid"
$RedisLog = Join-Path $ToolsRoot "redis.log"
$PgCtl = Join-Path $PgBin "pg_ctl.exe"
$PostgresExe = Join-Path $PgBin "postgres.exe"
$PgIsReady = Join-Path $PgBin "pg_isready.exe"
$Psql = Join-Path $PgBin "psql.exe"
$RedisServer = Join-Path $RedisDir "redis-server.exe"
$RedisCli = Join-Path $RedisDir "redis-cli.exe"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $cmdPy = Get-Command python -ErrorAction SilentlyContinue
    if ($cmdPy) {
        $PythonExe = $cmdPy.Source
    }
}

function Invoke-NativeQuiet([string]$Exe, [string[]]$ArgList) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = ($ArgList | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join ' '
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return [PSCustomObject]@{
        ExitCode = $proc.ExitCode
        StdOut = $stdout.Trim()
        StdErr = $stderr.Trim()
    }
}

function Test-PostgresReady {
    if (Test-Path $PgIsReady) {
        $res = Invoke-NativeQuiet $PgIsReady @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic")
        return ($res.ExitCode -eq 0)
    }
    $pyCode = "import socket; s = socket.socket(); s.settimeout(1.0); rc = s.connect_ex(('127.0.0.1', 5432)); s.close(); print('OK' if rc == 0 else 'NO')"
    $out = (& $PythonExe -c $pyCode 2>$null | Out-String).Trim()
    return ($out -eq "OK")
}

function Ensure-DatabasesAndVector {
    if (Test-Path $Psql) {
        $env:PGPASSWORD = "grabpic_dev_password"
        $dbRes = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "postgres", "-tAc", "SELECT 1 FROM pg_database WHERE datname='grabpic'")
        if ($dbRes.StdOut -ne "1") {
            $mk = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "postgres", "-c", "CREATE DATABASE grabpic;")
            if ($mk.ExitCode -ne 0) { throw "CREATE DATABASE grabpic failed: $($mk.StdErr)" }
        }
        $testDbRes = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "postgres", "-tAc", "SELECT 1 FROM pg_database WHERE datname='grabpic_test'")
        if ($testDbRes.StdOut -ne "1") {
            $mk = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "postgres", "-c", "CREATE DATABASE grabpic_test;")
            if ($mk.ExitCode -ne 0) { throw "CREATE DATABASE grabpic_test failed: $($mk.StdErr)" }
        }
        $ext1 = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "grabpic", "-c", "CREATE EXTENSION IF NOT EXISTS vector;")
        if ($ext1.ExitCode -ne 0) { throw "CREATE EXTENSION vector (grabpic) failed: $($ext1.StdErr)" }
        $ext2 = Invoke-NativeQuiet $Psql @("-h", "127.0.0.1", "-p", "5432", "-U", "grabpic", "-d", "grabpic_test", "-c", "CREATE EXTENSION IF NOT EXISTS vector;")
        if ($ext2.ExitCode -ne 0) { throw "CREATE EXTENSION vector (grabpic_test) failed: $($ext2.StdErr)" }
        return
    }

    $pyScript = @'
import psycopg
dsn_base = "postgresql://grabpic:grabpic_dev_password@127.0.0.1:5432"
with psycopg.connect(f"{dsn_base}/postgres", autocommit=True) as conn:
    for dbname in ("grabpic", "grabpic_test"):
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(f"CREATE DATABASE {dbname}")
for dbname in ("grabpic", "grabpic_test"):
    with psycopg.connect(f"{dsn_base}/{dbname}", autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
'@
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($pyScript))
    & $PythonExe -c "import base64; exec(base64.b64decode('$b64').decode('utf-8'))"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to initialize grabpic databases and pgvector extension via psycopg"
    }
}

function Start-DetachedProcess([string]$ExePath, [string[]]$ArgList, [string]$LogFile) {
    $argJson = ConvertTo-Json -Compress -InputObject $ArgList
    $rawB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($argJson))
    $pyCode = @"
import base64, json, subprocess, sys
exe, args_b64, log_path = sys.argv[1], sys.argv[2], sys.argv[3]
args = json.loads(base64.b64decode(args_b64).decode('utf-8'))
base_flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
with open(log_path, 'ab') as logf:
    try:
        p = subprocess.Popen(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=base_flags | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0x01000000),
        )
    except OSError:
        p = subprocess.Popen(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=base_flags,
        )
    print(p.pid)
"@
    $pidOut = & $PythonExe -c $pyCode $ExePath $rawB64 $LogFile
    return [int]($pidOut | Select-Object -Last 1)
}

function Ensure-Initialized {
    if (-not (Test-Path $PostgresExe)) {
        throw "PostgreSQL binaries not found at $PgBin"
    }
    if (-not (Test-Path $RedisServer)) {
        throw "Redis binary not found at $RedisServer"
    }
    if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
        $pwFile = Join-Path $ToolsRoot "pgpass.tmp"
        [System.IO.File]::WriteAllText($pwFile, "grabpic_dev_password")
        try {
            $res = Invoke-NativeQuiet (Join-Path $PgBin "initdb.exe") @("-D", $PgData, "-U", "grabpic", "--pwfile=$pwFile", "-E", "UTF8", "-A", "scram-sha-256")
            if ($res.ExitCode -ne 0) { throw "initdb failed: $($res.StdErr)" }
        } finally {
            Remove-Item $pwFile -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not (Test-Path $RedisData)) {
        New-Item -ItemType Directory -Path $RedisData -Force | Out-Null
    }
}

function Start-Services {
    Ensure-Initialized

    if (-not (Test-PostgresReady)) {
        $stalePid = Join-Path $PgData "postmaster.pid"
        if (Test-Path $stalePid) {
            $st = Invoke-NativeQuiet $PgCtl @("-D", $PgData, "status")
            if ($st.ExitCode -ne 0) {
                Remove-Item $stalePid -Force -ErrorAction SilentlyContinue
            }
        }
        $null = Start-DetachedProcess -ExePath $PostgresExe -ArgList @("-D", $PgData, "-p", "5432", "-h", "127.0.0.1") -LogFile $PgLog
        $pgReady = $false
        for ($i = 0; $i -lt 40; $i++) {
            if (Test-PostgresReady) { $pgReady = $true; break }
            Start-Sleep -Milliseconds 250
        }
        if (-not $pgReady) {
            throw "PostgreSQL failed to accept connections"
        }
    }

    Ensure-DatabasesAndVector

    $rCheck = Invoke-NativeQuiet $RedisCli @("-h", "127.0.0.1", "-p", "6379", "ping")
    if ($rCheck.StdOut -ne "PONG") {
        $redisDataSlash = ($RedisData -replace '\\', '/')
        $redisPid = Start-DetachedProcess -ExePath $RedisServer -ArgList @("--port", "6379", "--bind", "127.0.0.1", "--dir", $redisDataSlash, "--appendonly", "yes") -LogFile $RedisLog
        [System.IO.File]::WriteAllText($RedisPidFile, [string]$redisPid)
        for ($i = 0; $i -lt 25; $i++) {
            Start-Sleep -Milliseconds 200
            $rCheck = Invoke-NativeQuiet $RedisCli @("-h", "127.0.0.1", "-p", "6379", "ping")
            if ($rCheck.StdOut -eq "PONG") { break }
        }
        if ($rCheck.StdOut -ne "PONG") {
            throw "Redis failed to start"
        }
    }
    Write-Output "PostgreSQL (127.0.0.1:5432) with pgvector and Redis (127.0.0.1:6379) are running."
}

function Stop-Services {
    if (Test-Path (Join-Path $PgData "postmaster.pid")) {
        $null = Invoke-NativeQuiet $PgCtl @("-D", $PgData, "stop", "-m", "fast")
    }
    $rCheck = Invoke-NativeQuiet $RedisCli @("-h", "127.0.0.1", "-p", "6379", "ping")
    if ($rCheck.StdOut -eq "PONG") {
        $null = Invoke-NativeQuiet $RedisCli @("-h", "127.0.0.1", "-p", "6379", "shutdown", "nosave")
    }
    if (Test-Path $RedisPidFile) {
        $pidVal = (Get-Content $RedisPidFile -ErrorAction SilentlyContinue).Trim()
        if ($pidVal) {
            Stop-Process -Id ([int]$pidVal) -ErrorAction SilentlyContinue
        }
        Remove-Item $RedisPidFile -Force -ErrorAction SilentlyContinue
    }
    Write-Output "PostgreSQL and Redis stopped."
}

function Show-Status {
    $pgOk = Test-PostgresReady
    $rCheck = Invoke-NativeQuiet $RedisCli @("-h", "127.0.0.1", "-p", "6379", "ping")
    Write-Output ("PostgreSQL: " + ($(if ($pgOk) { "accepting connections" } else { "DOWN" })))
    Write-Output ("Redis: " + ($(if ($rCheck.StdOut -eq "PONG") { "PONG" } else { "DOWN" })))
}

switch ($Action) {
    "start" { Start-Services }
    "stop" { Stop-Services }
    "restart" { Stop-Services; Start-Services }
    "status" { Show-Status }
}
