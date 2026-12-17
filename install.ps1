<#
.SYNOPSIS
  One-click installer for the Taijutsu Antigravity Plugin (Windows).
.DESCRIPTION
  Installs the self-contained Taijutsu plugin into %USERPROFILE%\.gemini\config\plugins\taijutsu,
  creates its local Python virtualenv via uv, and writes a portable mcp_config.json using
  ${PLUGIN_ROOT} and ${PLUGIN_DATA}.
#>

$ErrorActionPreference = "Stop"

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundleDir = if (Test-Path (Join-Path $SourceDir "bundle")) { Join-Path $SourceDir "bundle" } else { $SourceDir }
$PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\taijutsu"

Write-Host "`n=== Taijutsu Antigravity Plugin Installer ===" -ForegroundColor Cyan
Write-Host "Installing to: $PluginDir"

# 1. Ensure uv is installed
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uvCmd) {
    Write-Host "Installing uv package manager..." -ForegroundColor Yellow
    irm https://astral.sh/uv/install.ps1 | iex
    $env:PATH = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;" + $env:PATH
    $uvCmd = Get-Command uv -ErrorAction Stop
}

# 2. Copy self-contained bundle to Antigravity plugins folder
New-Item -ItemType Directory -Force -Path $PluginDir | Out-Null
$items = @("plugin.json", "README.md", "pyproject.toml", "uv.lock", "assets", "rules", "skills", "taijutsu")
foreach ($item in $items) {
    $src = Join-Path $BundleDir $item
    if (Test-Path $src) {
        $dst = Join-Path $PluginDir $item
        if (Test-Path $dst) {
            Remove-Item -Recurse -Force $dst
        }
        Copy-Item -Recurse -Force $src $dst
    }
}

# 3. Install Python dependencies into local .venv
Write-Host "Installing Python dependencies with uv sync..." -ForegroundColor Yellow
Push-Location $PluginDir
try {
    & $uvCmd.Source sync
} finally {
    Pop-Location
}

# 4. Write portable mcp_config.json using ${PLUGIN_ROOT} and ${PLUGIN_DATA}
$mcpConfig = @{
    mcpServers = @{
        studio = @{
            command = '${PLUGIN_ROOT}/.venv/Scripts/python.exe'
            args    = @(
                "-m",
                "taijutsu.plugin_mcp_app",
                "--data-dir",
                '${PLUGIN_DATA}'
            )
            env     = @{
                PYTHONPATH = '${PLUGIN_ROOT}'
            }
        }
    }
} | ConvertTo-Json -Depth 5

Set-Content -Path (Join-Path $PluginDir "mcp_config.json") -Value $mcpConfig -Encoding UTF8

Write-Host "`nTaijutsu plugin installed successfully!" -ForegroundColor Green
Write-Host "Open Antigravity -> Plugins -> Taijutsu (or open Taijutsu from the left sidebar / side pane '+' menu)." -ForegroundColor Cyan
