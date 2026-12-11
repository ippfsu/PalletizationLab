param([string]$MesaBin)
$ErrorActionPreference = 'Stop'
$executable = (Resolve-Path '.\dist\PalletizationLab\PalletizationLab.exe').Path
$log = Join-Path (Split-Path $executable) 'pallet-render-check.log'
if (Test-Path $log) { Remove-Item $log }

if ($MesaBin) {
    $env:PALLETIZATIONLAB_TEST_MESA_BIN = $MesaBin
    $env:GALLIUM_DRIVER = 'llvmpipe'
    $env:LIBGL_ALWAYS_SOFTWARE = '1'
    $driver = Join-Path (Split-Path $executable) 'opengl32.dll'
    Copy-Item (Join-Path $MesaBin 'opengl32.dll') $driver
}

try {
    $app = Start-Process -FilePath $executable -WorkingDirectory (Split-Path $executable) -ArgumentList '--check-rendering', 'pallet-render-check.log' -PassThru
    if (-not $app.WaitForExit(90000)) {
        Stop-Process -Id $app.Id -Force
        throw 'Pallet rendering check timed out'
    }
    if ($app.ExitCode -ne 0) { throw "Pallet rendering check exited with code $($app.ExitCode)" }
    if (-not (Test-Path $log)) { throw 'Pallet rendering check did not produce its report' }
}
finally {
    if (Test-Path $log) { Get-Content $log }
    if ($MesaBin) { Remove-Item $driver }
}
