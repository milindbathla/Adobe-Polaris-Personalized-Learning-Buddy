# Run from a dedicated PowerShell process. Never initialize or migrate a database here.
param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$eventName = 'Local\Polaris-Local-55439-Stop'
if ($Stop) {
    $signal = [Threading.EventWaitHandle]::OpenExisting($eventName)
    [void]$signal.Set()
    $signal.Dispose()
    return
}
Set-Location $PSScriptRoot
$state = Join-Path $env:LOCALAPPDATA 'Polaris'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$node = (Get-Command node.exe).Source
if (!(Test-Path $python) -or !(Test-Path web\.next\BUILD_ID)) {
    throw 'Install dependencies and build web first. See README.md.'
}
New-Item -ItemType Directory -Force $state | Out-Null
if (!$env:DATABASE_URL) {
    $saved = Get-Content "$state\local.sec" | ConvertTo-SecureString
    $env:DATABASE_URL = [Net.NetworkCredential]::new('', $saved).Password
}
$db = [uri]$env:DATABASE_URL
if ($db.Host -ne '127.0.0.1' -or $db.Port -ne 55439 -or $db.AbsolutePath -ne '/polaris_local') {
    throw 'Expected the dedicated polaris_local database on 127.0.0.1 port 55439.'
}
foreach ($port in 8100,8200,8250,3000) {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $port)
    $probe.ExclusiveAddressUse = $true
    try { $probe.Start() }
    catch { throw "Port $port is occupied or reserved. Check netstat -ano and stop the previous launcher first." }
    finally { $probe.Stop() }
}
$env:ORCH_STORE = 'pg'
$env:ORCH_RUN_SCHEDULER = '0'
$env:DEMO_LOGIN = '1'
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:CHAT_LLM_MODEL = 'placeholder/main-agent'
$env:CHAT_SUBAGENT_MODEL = 'placeholder/subagent'
$env:CHAT_DATABASE_URL = $env:DATABASE_URL
$env:RETRIEVAL_DATABASE_URL = $env:DATABASE_URL
$env:BUDDY_GATEWAY_URL = $env:CHAT_GATEWAY_URL = 'http://127.0.0.1:8100'
$env:BUDDY_ORCH_URL = $env:CHAT_ORCH_URL = 'http://127.0.0.1:8200'
$env:BUDDY_AGENT_URL = 'http://127.0.0.1:8250'
function New-PolarisKey {
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes)
}
$env:BUDDY_GATEWAY_KEY = $env:AGENT_API_KEY = New-PolarisKey
$env:BUDDY_ORCH_KEY = $env:ORCH_API_KEY = New-PolarisKey
$env:BUDDY_AGENT_KEY = $env:CHAT_AGENT_API_KEY = New-PolarisKey
$env:BUDDY_SESSION_SECRET = New-PolarisKey
& $python -B -c "import psycopg,os,sys; c=psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=4); sys.exit(0 if c.execute('SELECT 1 FROM kb.programme LIMIT 1').fetchone() else 1)" 2> "$state\database.log"
if ($LASTEXITCODE) { throw "Database unavailable or missing curriculum. Check $state\database.log." }
$created = $false
$signal = [Threading.EventWaitHandle]::new($false, 'ManualReset', $eventName, [ref]$created)
if (!$created) { throw 'The Polaris launcher is already running.' }
$services = [Collections.ArrayList]::new()
function Start-PolarisService($name, $exe, $arguments, $directory, $url) {
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $directory -WindowStyle Hidden -PassThru -RedirectStandardOutput "$state\$name.out" -RedirectStandardError "$state\$name.err"
    [void]$services.Add($process)
    for ($i = 0; $i -lt 90 -and !$process.HasExited; $i++) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
            if ($response.StatusCode -eq 200) { Write-Host "$name ready at $url"; return }
        } catch { }
        Start-Sleep -Seconds 1
    }
    throw "$name failed to start. Check $state\$name.err."
}
try {
    Start-PolarisService gateway $python '-B -m agent_gateway --host 127.0.0.1 --port 8100 --no-reload' $PWD "$env:BUDDY_GATEWAY_URL/api/health"
    Start-PolarisService orchestrator $python '-B -m orchestrator serve --host 127.0.0.1 --port 8200 --no-reload' $PWD "$env:BUDDY_ORCH_URL/api/health"
    Start-PolarisService chat $python '-B -m chat_agent --host 127.0.0.1 --port 8250' $PWD "$env:BUDDY_AGENT_URL/api/health"
    Start-PolarisService web $node 'node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3000' "$PWD\web" 'http://127.0.0.1:3000/'
    Write-Host 'Open http://localhost:3000. Press Ctrl+C to stop Polaris.'
    while (!$signal.WaitOne(1000)) {
        foreach ($child in $services) {
            if ($child.HasExited) { throw "A service exited. Check $state." }
        }
    }
} finally {
    foreach ($child in $services) {
        if (!$child.HasExited) { taskkill.exe /PID $child.Id /T /F | Out-Null }
    }
    $signal.Dispose()
}
