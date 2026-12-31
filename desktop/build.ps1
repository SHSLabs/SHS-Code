[CmdletBinding()]
param([switch]$DryRun, [switch]$SignedInstaller)
$Options = @('--platform', 'windows')
if ($SignedInstaller) { $Options += '--signed-installer' }
if ($DryRun) { $Options += '--dry-run' }
python "$PSScriptRoot\build.py" @Options
exit $LASTEXITCODE
