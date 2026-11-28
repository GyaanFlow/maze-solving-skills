# One script to play the ROE maze. It asks for what it needs; keys and links are typed hidden and never saved.
#   powershell -ExecutionPolicy Bypass -File .\start.ps1                 (practice maze)
#   powershell -ExecutionPolicy Bypass -File .\start.ps1 -World <id>     (another maze; "auto" picks the open one)
#   Add -Desk to let your AI agent answer through runs/desk (no key).
#   Add -VisitObservatory to let it enter the observatory (one way in; a lift brings you back).
param([string]$World = "auto", [switch]$VisitObservatory, [switch]$Desk)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Read-Hidden([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

if (-not (Get-Command python -ErrorAction SilentlyContinue)) { Write-Host "Python is not installed or not on PATH."; exit 1 }

if ($World -eq "auto") { $World = "" }
function Test-LooksLikeKey([string]$Text) {
    return ($Text -match '^(Bearer\s+)?(eyJ|sk-|sk_|AIza|hf_)') -or ($Text.Length -gt 100 -and $Text -notmatch '[\s/]')
}

$modelArgs = @()
$model = ""
while (-not $Desk) {
    $model = "$(Read-Host 'Model name, for example gpt-4.1-mini (press Enter to play without a model)')".Trim()
    if (-not $model) { break }
    if ($model -match '^(y|yes|n|no|ok)$') { Write-Host "That is not a model name. Type one, or just press Enter to play without a model."; continue }
    if (Test-LooksLikeKey $model) { Write-Host "That looks like a key. Type the model name here; the key has its own hidden prompt. (It was shown on screen: close this tab later.)"; continue }
    if ($model -match 'launch_token=') { Write-Host "That is your maze link. It is asked for later, at a hidden prompt."; continue }
    break
}
if ($model) {
    if ($model -notmatch ":") { $model = "openai:$model" }
    if ($model -like "openai:*") {
        while (-not $env:GAME_BASE_URL) {
            $url = "$(Read-Host 'API address (press Enter for https://aipipe.org/openai/v1). Do NOT paste your key here')".Trim()
            if (-not $url) { $url = "https://aipipe.org/openai/v1" }
            if ($url -match 'launch_token=') { Write-Host "That is your maze link. It is asked for later, at a hidden prompt."; continue }
            if ($url -notmatch '^https?://') { Write-Host "An address starts with https://. If that was your key, press Enter here and paste it at the next, hidden prompt."; continue }
            $env:GAME_BASE_URL = $url
        }
        while (-not $env:GAME_API_KEY) {
            $key = "$(Read-Hidden 'API key (hidden)')".Trim() -replace '^Bearer\s+', ''
            if ($key -match 'launch_token=') { Write-Host "That is your maze link, not an API key. It is asked for next."; continue }
            if (-not $key) { Write-Host "No key entered. Press Ctrl+C and start again to play without a model."; continue }
            $env:GAME_API_KEY = $key
        }
    }
    $modelArgs = @("--model", $model)   # tested by the agent before it signs in or enters anything
}

$gameArgs = @("play", "maze") + $modelArgs + @("--inbox", "runs/inbox.txt")
if ($World) { $gameArgs += @("--world", $World) }
if ($VisitObservatory) { $gameArgs += "--visit-observatory" }
if ($Desk) { $gameArgs += "--desk" }
python -m gameagent @gameArgs
exit $LASTEXITCODE
