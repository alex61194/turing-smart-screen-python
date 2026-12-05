# Compatibility entry point. All screen services use one launcher.
param([switch]$ValidateOnly)
& (Join-Path $PSScriptRoot 'start_turing_all.ps1') -ValidateOnly:$ValidateOnly
