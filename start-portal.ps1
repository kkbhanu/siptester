<#
.SYNOPSIS
  Start the VoIP Operations Portal with the built-in SIP lab and mock HA pair.

.EXAMPLE
  .\start-portal.ps1
  .\start-portal.ps1 -Port 8099 -Token s3cret
  .\start-portal.ps1 -NoBrowser
#>
param(
    [int]$Port = 0,
    [string]$Token = "",
    [switch]$NoLab,
    [switch]$NoBrowser,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Get-Command py -ErrorAction SilentlyContinue
if ($python) {
    $exe = "py"
    $baseArgs = @("-3", "-m", "portal.run")
} else {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $python) { throw "Python 3 is required but was not found on PATH." }
    $exe = "python"
    $baseArgs = @("-m", "portal.run")
}

$runArgs = @($baseArgs)
$runArgs += @("--start-ha-mocks", "--find-port")
if (-not $NoLab) { $runArgs += "--start-lab" }
if (-not $NoBrowser) { $runArgs += "--open" }
if ($Port -gt 0) { $runArgs += @("--port", "$Port") }
if ($Token) { $runArgs += @("--token", $Token) }
if ($ExtraArgs) { $runArgs += $ExtraArgs }

& $exe @runArgs
exit $LASTEXITCODE
