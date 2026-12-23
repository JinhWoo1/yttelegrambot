# Installs everything the bot needs on Windows, then starts it.
# Run it by double-clicking install.bat. It is safe to run more than once.

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Write-Step($Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }

function Update-SessionPath {
    # Newly installed programs are only on the PATH saved in the registry.
    $env:Path = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
        [Environment]::GetEnvironmentVariable('Path', 'User')
        $env:Path
    ) -join ';'
}

function Get-ToolOutput($Command, $Arguments) {
    # Returns a program's output, or an empty string if it is missing or fails.
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) { return '' }
    $ErrorActionPreference = 'Continue'
    try { $output = & $Command @Arguments 2>$null } catch { return '' }
    if ($LASTEXITCODE -ne 0) { return '' }
    return ($output -join "`n").Trim()
}

function Find-Python {
    # Returns the path of a Python 3.11+ interpreter, or an empty string.
    $code = 'import sys; print(sys.executable if sys.version_info >= (3, 11) else str())'
    $path = Get-ToolOutput 'py' @('-3', '-c', $code)
    if (-not $path) { $path = Get-ToolOutput 'python' @('-c', $code) }
    return $path
}

function Test-FFmpeg { return [bool](Get-Command ffmpeg -ErrorAction SilentlyContinue) }

function Test-JsRuntime {
    # yt-dlp needs Deno 2.3+ or Node.js 22+ for YouTube.
    if ((Get-ToolOutput 'deno' @('--version')) -match 'deno (\d+\.\d+)' -and
        [version]$Matches[1] -ge [version]'2.3') { return $true }
    return (Get-ToolOutput 'node' @('--version')) -match '^v(\d+)' -and [int]$Matches[1] -ge 22
}

function Install-Tool($Name, $PackageId, $Test) {
    Write-Step "Checking $Name"
    if (& $Test) { Write-Host 'Already installed.'; return }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is missing. Install 'App Installer' from the Microsoft Store, then run this again."
    }
    winget install --id $PackageId --exact --source winget `
        --accept-package-agreements --accept-source-agreements
    Update-SessionPath
    if (-not (& $Test)) {
        throw "$Name could not be installed. Restart Windows and run this again, or install it by hand."
    }
}

function Test-Token($Token) {
    # Asks Telegram about the token. Returns $false only if Telegram rejects it.
    try {
        $me = Invoke-RestMethod "https://api.telegram.org/bot$Token/getMe" -TimeoutSec 20
        Write-Host "Token works. Your bot: https://t.me/$($me.result.username)" -ForegroundColor Green
    } catch {
        $status = 0
        if ($_.Exception.PSObject.Properties['Response'] -and $_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        if ($status -in 401, 404) { return $false }
        Write-Host "Couldn't reach Telegram to check the token. Continuing anyway." -ForegroundColor Yellow
    }
    return $true
}

function Set-BotToken {
    Write-Step 'Checking the bot token'
    # .NET file calls, because cmdlets treat [ ] in folder names as wildcards.
    $envFile = Join-Path $PSScriptRoot '.env'
    if ([IO.File]::Exists($envFile) -and
        [IO.File]::ReadAllText($envFile) -match '(?m)^TELEGRAM_BOT_TOKEN=[ \t]*([^\s#]+)') {
        $token = $Matches[1].Trim('"', "'")
        if (Test-Token $token) { return }
        Write-Host 'Telegram rejected the token saved in .env.' -ForegroundColor Yellow
    }
    Write-Host 'To get a token, message @BotFather on Telegram and send /newbot.'
    while ($true) {
        $token = "$(Read-Host 'Paste your bot token and press Enter')".Trim()
        if ($token -notmatch '^\d+:[\w-]+$') {
            Write-Host "That doesn't look like a token. It should look like 123456789:ABC..." -ForegroundColor Yellow
        } elseif (Test-Token $token) {
            break
        } else {
            Write-Host 'Telegram rejected that token. Please copy it again.' -ForegroundColor Yellow
        }
    }
    [IO.File]::WriteAllText($envFile, "TELEGRAM_BOT_TOKEN=$token`r`n")
}

try {
    Install-Tool 'Python 3.11+' 'Python.Python.3.13' { Find-Python }
    Install-Tool 'FFmpeg' 'Gyan.FFmpeg' { Test-FFmpeg }
    Install-Tool 'Deno or Node.js' 'DenoLand.Deno' { Test-JsRuntime }

    Write-Step 'Installing Python packages'
    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        & (Find-Python) -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
    }
    & $venvPython -m pip install --disable-pip-version-check --upgrade -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python packages. Check your internet connection.' }

    Set-BotToken

    Write-Step 'Starting the bot. Keep this window open; press Ctrl+C to stop.'
    Write-Host 'Next time, just double-click start.bat.'
    & $venvPython bot.py
} catch {
    Write-Host "`nSetup stopped: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
