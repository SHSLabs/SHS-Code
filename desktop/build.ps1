[CmdletBinding()]
param([switch]$DryRun)
$Options = @('--platform', 'windows')
if ($DryRun) { $Options += '--dry-run' }
python "$PSScriptRoot\build.py" @Options
exit $LASTEXITCODE
