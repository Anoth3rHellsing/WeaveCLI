# Desinstalador de Weave para Windows.
#
#   desinstalar.ps1               quita el arranque del cliente, los accesos, el comando weave y el plugin
#   desinstalar.ps1 -ConGateway   además quita el arranque automático del gateway de Hermes
#   desinstalar.ps1 -Simular      muestra lo que haría, sin tocar nada
#
# No toca Hermes, tus proyectos ni la base de datos (data\weave.db).
param(
  [switch]$ConGateway,
  [switch]$Simular
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$Local = $env:LOCALAPPDATA
$HermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $Local 'hermes' }
$Casa = Join-Path $env:USERPROFILE '.weave'
$Bin = Join-Path $Casa 'bin'
$BinViejo = Join-Path (Join-Path $Local 'weave') 'bin'   # instalaciones anteriores, en AppData
$Hermes = Join-Path $HermesHome 'bin\hermes.exe'

function Hacer($desc, [scriptblock]$accion) {
  if ($Simular) { Write-Host "    [simular] $desc" } else { & $accion; Write-Host "    ok $desc" -ForegroundColor Green }
}

if (Get-ScheduledTask -TaskName 'Weave panel' -ErrorAction SilentlyContinue) {
  Hacer 'quitar la tarea programada «Weave panel»' { Unregister-ScheduledTask -TaskName 'Weave panel' -Confirm:$false }
}
$accesos = @(
  (Join-Path ([Environment]::GetFolderPath('Startup')) 'Weave panel.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Weave.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Programs')) 'Weave.lnk')
)
foreach ($a in $accesos) {
  if (Test-Path $a) { Hacer "rm $a" { Remove-Item $a -Force } }
}

$reg = Get-Item 'HKCU:\Environment'
$p = $reg.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
if ((($p -split ';') -contains $Bin) -or (($p -split ';') -contains $BinViejo)) {
  Hacer "quitar $Bin del PATH del usuario" {
    $tipo = 'ExpandString'
    try { $tipo = $reg.GetValueKind('Path') } catch {}
    Set-ItemProperty -Path 'HKCU:\Environment' -Name Path -Value ((($p -split ';') | Where-Object { $_ -and $_ -ne $Bin -and $_ -ne $BinViejo }) -join ';') -Type $tipo
  }
}
if (Test-Path $Casa) {
  # Los lanzadores sobran; el registro del cliente se queda por si hace falta mirarlo.
  foreach ($f in @('panel.vbs', 'abrir.vbs', 'bin', 'venv', 'webview', 'ventana.json')) {
    $r = Join-Path $Casa $f
    if (Test-Path $r) { Hacer "rm $r" { Remove-Item $r -Recurse -Force } }
  }
}

$enlace = Join-Path $HermesHome 'plugins\weave-registro'
$e = Get-Item $enlace -Force -ErrorAction SilentlyContinue
if ($e -and $e.LinkType) {
  if (Test-Path $Hermes) { Hacer 'hermes plugins disable weave-registro' { & $Hermes plugins disable weave-registro 2>&1 | Out-Null } }
  Hacer "quitar el enlace $enlace (solo el enlace)" { [IO.Directory]::Delete($enlace) }
}
if ($ConGateway -and (Test-Path $Hermes)) {
  Hacer 'hermes gateway uninstall' { & $Hermes gateway uninstall 2>&1 | ForEach-Object { "    $_" } }
}

Write-Host ''
Write-Host '    Weave quitado. Quedan tus proyectos, data\weave.db y Hermes.'
if (-not $ConGateway) { Write-Host '    El gateway de Hermes sigue arrancando solo; para quitarlo: desinstalar.ps1 -ConGateway' }
if ($Simular) { Write-Host '    (simulación: no se cambió nada)' }
exit 0
