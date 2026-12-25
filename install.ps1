param(
  [string]$Client = "auto",
  [switch]$Uninstall,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ArgsList = @("$RepoRoot\scripts\install.py", "--client", $Client)
if ($Uninstall) { $ArgsList += "--uninstall" }
if ($DryRun) { $ArgsList += "--dry-run" }
python @ArgsList
