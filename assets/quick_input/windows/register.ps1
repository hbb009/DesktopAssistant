param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$native = if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) { 'Sysnative' } else { 'System32' }
$targets = if ([Environment]::Is64BitOperatingSystem) {
    @(@("$native", 'x64'), @('SysWOW64', 'x86'))
} else {
    ,@('System32', 'x86')
}
foreach ($target in $targets) {
    $reg = Join-Path $env:WINDIR ($target[0] + '\regsvr32.exe')
    $dll = Join-Path $PSScriptRoot ($target[1] + '\quick_tip_v17.dll')
    if (-not (Test-Path -LiteralPath $dll)) { throw "Missing $dll" }
    $options = @('/s')
    if ($Uninstall) { $options += '/u' }
    $options += ('"' + $dll + '"')
    $process = Start-Process -FilePath $reg -ArgumentList $options -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Registration failed for $dll (exit $($process.ExitCode))" }
}
