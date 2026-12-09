<#
.SYNOPSIS
Installs this checkout into .venv using an installed Python 3.11+.
.DESCRIPTION
Creates a project-local virtual environment and installs the package. Does not
download Python or read/change interview data and ChatGPT credentials. Set
PYTHON to an executable path to select a specific Python installation.
#>
[CmdletBinding()]
param([switch]$Dev)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvDirectory = Join-Path $ProjectRoot '.venv'
$PythonCommand = $null
$PythonPrefix = @()

function Test-SupportedPython {
    param([string]$Command, [string[]]$Prefix = @())
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) { return $false }
    try {
        & $Command @Prefix -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Invoke-Checked {
    param([string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE. Installation stopped."
    }
}

if ($env:PYTHON) {
    if (-not (Test-SupportedPython -Command $env:PYTHON)) {
        throw 'PYTHON must name one installed Python 3.11+ executable (arguments are not supported).'
    }
    $PythonCommand = $env:PYTHON
} else {
    $Candidates = @(
        @{ Command = 'py'; Prefix = @('-3.12') },
        @{ Command = 'py'; Prefix = @('-3') },
        @{ Command = 'python3.12'; Prefix = @() },
        @{ Command = 'python3'; Prefix = @() },
        @{ Command = 'python'; Prefix = @() }
    )
    foreach ($Candidate in $Candidates) {
        if (Test-SupportedPython -Command $Candidate.Command -Prefix $Candidate.Prefix) {
            $PythonCommand = $Candidate.Command
            $PythonPrefix = $Candidate.Prefix
            break
        }
    }
}
if (-not $PythonCommand) {
    throw 'Python 3.11+ was not found. Install Python 3.12, then run this script again.'
}

if (Test-Path -LiteralPath $VenvDirectory) {
    $VenvItem = Get-Item -LiteralPath $VenvDirectory -Force
    if ($VenvItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw 'Refusing to install through a .venv symlink or junction.'
    }
}
$WindowsPlatform = [System.IO.Path]::DirectorySeparatorChar -eq '\'
$VenvPython = if ($WindowsPlatform) {
    Join-Path $VenvDirectory 'Scripts/python.exe'
} else {
    Join-Path $VenvDirectory 'bin/python'
}
$VenvCli = if ($WindowsPlatform) {
    Join-Path $VenvDirectory 'Scripts/interview-copilot.exe'
} else {
    Join-Path $VenvDirectory 'bin/interview-copilot'
}
if ((Test-Path -LiteralPath $VenvDirectory) -and -not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
    throw 'An incomplete or incompatible .venv exists. Move it aside before retrying.'
}
if (-not (Test-Path -LiteralPath $VenvDirectory)) {
    Invoke-Checked -Command $PythonCommand -Arguments ($PythonPrefix + @('-m', 'venv', $VenvDirectory))
}
if (-not (Test-SupportedPython -Command $VenvPython)) {
    throw 'The existing .venv uses Python older than 3.11. Move it aside and run setup again.'
}

$Package = if ($Dev) { '.[dev]' } else { '.' }
Push-Location -LiteralPath $ProjectRoot
try {
    Invoke-Checked -Command $VenvPython -Arguments @('-m', 'pip', 'install', $Package)
    Invoke-Checked -Command $VenvPython -Arguments @('-m', 'pip', 'check')
    Invoke-Checked -Command $VenvCli -Arguments @('--version')
} finally { Pop-Location }
Write-Host ''
Write-Host 'Installation complete. Explore the sample interview (no account needed):'
Write-Host "  & `"$VenvCli`" --demo"
Write-Host 'To work with ChatGPT:'
Write-Host "  & `"$VenvCli`" --provider chatgpt"
