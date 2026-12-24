# Lets the website's "Sign in to IB" button start ib-login on this computer. Run once; -Remove takes it away again.
#
#   powershell -ExecutionPolicy Bypass -File ibkr-gateway\install-button.ps1            # -WhatIf only shows what it would write
#
# It registers the ib-login: link type for the current user only (HKCU, no administrator rights).
[CmdletBinding(SupportsShouldProcess)]
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$key = "HKCU:\Software\Classes\ib-login"

if ($Remove) {
    if ((Test-Path $key) -and $PSCmdlet.ShouldProcess($key, "Remove the ib-login: link type")) { Remove-Item $key -Recurse }
    Write-Host "Removed."
    return
}

$button = Join-Path $PSScriptRoot "ib-login-button.cmd"
if (-not (Test-Path $button)) { throw "Not found: $button" }
# The address itself is never handed over: see ib-login-button.cmd.
$command = '"{0}\System32\cmd.exe" /c "{1}"' -f $env:SystemRoot, $button
if ($PSCmdlet.ShouldProcess($key, "Open ib-login: links with $command")) {
    $null = New-Item -Path "$key\shell\open\command" -Force
    Set-ItemProperty $key -Name "(default)" -Value "URL:IB login"
    Set-ItemProperty $key -Name "URL Protocol" -Value ""
    Set-ItemProperty "$key\shell\open\command" -Name "(default)" -Value $command
    Write-Host "Done. Press 'Sign in to IB' on the website; the browser asks once whether it may open the program."
}
