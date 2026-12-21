# Desinstalador de Weave para Windows (PowerShell 5.1 o 7).
#
#   desinstalar.cmd               doble clic: quita Weave de este equipo, preguntando antes
#   desinstalar.ps1 -Si           sin preguntas
#   desinstalar.ps1 -Simular      muestra lo que haría, sin tocar nada
#   desinstalar.ps1 -ConGateway   además quita el arranque automático del gateway de Hermes
#   desinstalar.ps1 -Todo         además borra los datos de Weave (data\: registro de gasto, tareas,
#                                 miniaturas, post mortem), sus registros y las skills del Workshop
#   desinstalar.ps1 -Forzar       aunque haya tareas trabajando (se cortan)
#
# Qué quita siempre: cierra el cliente y la ventana de Weave y quita la tarea programada
# «Weave panel», los accesos del Escritorio y del menú Inicio, el comando weave (y su entrada en
# el PATH), los lanzadores, el entorno de la ventana (pywebview), las copias de rescate, el
# plugin de Weave en Hermes y sus horarios (los jobs weave-* de `hermes cron`).
# Qué no toca nunca: Hermes ni tus claves (.env), tus proyectos y sus ramas, los módulos
# (Weave-modulos), las películas (Weave-peliculas) ni la carpeta con el código de Weave. Al
# terminar dice dónde queda cada cosa, por si quieres borrarla a mano.
param(
  [switch]$Si,
  [switch]$Simular,
  [switch]$ConGateway,
  [switch]$Todo,
  [switch]$Forzar,
  [int]$Puerto = 8765
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$WeaveDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Datos = Join-Path $WeaveDir 'data'
$Local = $env:LOCALAPPDATA
$HermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $Local 'hermes' }
$Casa = Join-Path $env:USERPROFILE '.weave'
$CasaVieja = Join-Path $Local 'weave'      # instalaciones anteriores, en AppData
$Bin = Join-Path $Casa 'bin'
$BinViejo = Join-Path $CasaVieja 'bin'
$Venv = Join-Path $Casa 'venv'
$Hermes = Join-Path $HermesHome 'bin\hermes.exe'
$Tarea = 'Weave panel'
$Url = "http://127.0.0.1:$Puerto/"
# Solo para probar el desinstalador (tests): con esta variable no mira procesos, tarea programada,
# accesos ni PATH, que son del equipo de verdad. Solo las carpetas, que en el test son temporales.
$SoloCarpetas = [bool]$env:WEAVE_DESINSTALAR_SOLO_CARPETAS
$Fallos = 0

function Paso($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Magenta }
function Ok($t) { Write-Host "    ok $t" -ForegroundColor Green }
function Aviso($t) { Write-Host "    ! $t" -ForegroundColor Yellow }
function Falla($t) {
  Write-Host ''; Write-Host "Error: $t" -ForegroundColor Red
  exit 1
}
function Hacer($desc, [scriptblock]$accion) {  # ejecuta, o solo lo muestra con -Simular
  if ($Simular) { Write-Host "    [simular] $desc"; return }
  try { & $accion; Ok $desc }
  catch { $script:Fallos++; Aviso "no pude ${desc}: $($_.Exception.Message)" }
}
function Preguntar($t) {
  if ($Si) { return $true }
  if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
  $r = Read-Host "    $t [s/N]"
  return ($r -match '^(s|si|sí|y|yes)$')
}
function Nativo($exe) {  # corre un programa y devuelve su salida como texto (stderr incluido)
  $salida = & $exe @args 2>&1 | ForEach-Object { "$_" }
  return ($salida -join "`n")
}
function Panel-Vivo {
  try { return ((Invoke-WebRequest "${Url}api/modelos" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) } catch { return $false }
}
function Tareas-Trabajando {
  try {
    # En PowerShell 5.1 la lista JSON llega como un solo objeto: ForEach-Object la desenrolla.
    $t = @((Invoke-RestMethod "${Url}api/tareas" -TimeoutSec 5) | ForEach-Object { $_ })
    return @($t | Where-Object { $_.trabajando -or ($_.estado -in 'preparando', 'trabajando') }).Count
  } catch { return 0 }
}

# ---------------------------------------------------------------- borrar sin llevarse lo enlazado
# La copia de rescate enlaza su data\ con la de verdad (una unión de carpetas), y el plugin es un
# enlace al código. Un enlace se quita él solo, sin entrar: lo enlazado no se toca nunca.
function Atributos($ruta) { try { return [int][IO.File]::GetAttributes($ruta) } catch { return $null } }
function Existe($ruta) { return ($null -ne (Atributos $ruta)) }
function Es-Enlace($ruta) { $a = Atributos $ruta; return (($null -ne $a) -and (($a -band 0x400) -ne 0)) }   # punto de reanálisis
function Es-Carpeta($ruta) { $a = Atributos $ruta; return (($null -ne $a) -and (($a -band 0x10) -ne 0)) }
function Quitar-Enlaces($carpeta) {
  foreach ($d in [IO.Directory]::GetDirectories($carpeta)) {
    if (Es-Enlace $d) { [IO.Directory]::Delete($d) } else { Quitar-Enlaces $d }
  }
}
function Borrar($ruta) {
  if (-not (Existe $ruta)) { return }
  if ($Simular) { Write-Host "    [simular] borrar $ruta"; return }
  $porque = ''
  for ($i = 0; $i -lt 6 -and (Existe $ruta); $i++) {
    if ($i) { Start-Sleep -Milliseconds 700 }   # un programa recién cerrado tarda un momento en soltar sus archivos
    try {
      if (Es-Enlace $ruta) { if (Es-Carpeta $ruta) { [IO.Directory]::Delete($ruta) } else { [IO.File]::Delete($ruta) } }
      elseif (Es-Carpeta $ruta) { Quitar-Enlaces $ruta; Remove-Item -LiteralPath $ruta -Recurse -Force -ErrorAction Stop }
      else { Remove-Item -LiteralPath $ruta -Force -ErrorAction Stop }
    } catch { $porque = $_.Exception.Message }
  }
  if (Existe $ruta) { $script:Fallos++; Aviso "no pude borrar $ruta (¿algo lo tiene abierto?): $porque" }
  else { Ok "borrado $ruta" }
}
function Borrar-Si-Vacia($carpeta) {
  if ((Es-Carpeta $carpeta) -and -not (Es-Enlace $carpeta) -and -not $Simular -and
      @([IO.Directory]::GetFileSystemEntries($carpeta)).Count -eq 0) { Borrar $carpeta }
}

# ---------------------------------------------------------------- sistema
Paso 'Weave'
if ($env:OS -ne 'Windows_NT') { Falla 'Este desinstalador es para Windows. En macOS o Linux: bash instalar/macos/desinstalar.sh' }
if (-not (Test-Path (Join-Path $WeaveDir 'weave\__init__.py'))) { Falla "No encuentro Weave en $WeaveDir (¿moviste desinstalar.ps1 fuera de su carpeta?)." }
Ok "Weave en $WeaveDir"
if (-not $SoloCarpetas) {
  $n = Tareas-Trabajando
  if ($n -gt 0 -and $Forzar) { Aviso "Hay $n tarea(s) trabajando: se cortan (-Forzar)." }
  elseif ($n -gt 0 -and $Simular) { Aviso "Hay $n tarea(s) trabajando: sin -Forzar, el desinstalador se pararía aquí." }
  elseif ($n -gt 0) { Falla "Hay $n tarea(s) trabajando: desinstalar las cortaría. Espera a que acaben o páralas y repite (o usa -Forzar)." }
}
if ($Todo) { Aviso "Con -Todo también se borran los datos de Weave: $Datos (registro de gasto, tareas, miniaturas y post mortem). No se puede deshacer." }
if (-not $Simular -and -not $Si) {
  if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { Falla 'Sin nadie a quien preguntar no desinstalo nada: repite con -Si.' }
  if (-not (Preguntar '¿Quitar Weave de este equipo?')) { Write-Host '    No se cambió nada.'; exit 0 }
  if ($Todo -and ((Read-Host '    Para borrar también los datos, escribe BORRAR') -cne 'BORRAR')) { Write-Host '    No se cambió nada.'; exit 0 }
}

# ---------------------------------------------------------------- arranque y procesos
Paso 'Cliente y ventana de Weave'
if ($SoloCarpetas) { Ok 'solo carpetas (prueba): no miro procesos, tarea programada, accesos ni PATH' }
else {
  # Primero lo que lo volvería a arrancar: la tarea programada (y su cola) y el acceso de inicio.
  if (Get-ScheduledTask -TaskName $Tarea -ErrorAction SilentlyContinue) {
    Hacer "quitar la tarea programada «$Tarea»" {
      Stop-ScheduledTask -TaskName $Tarea -ErrorAction SilentlyContinue
      Unregister-ScheduledTask -TaskName $Tarea -Confirm:$false -ErrorAction Stop
    }
  }
  Borrar (Join-Path ([Environment]::GetFolderPath('Startup')) 'Weave panel.lnk')

  # El guardián antes que el cliente: si el cliente muere solo, el guardián lo levanta otra vez.
  function Del-Puerto($c) { return (($c -match "--puerto\s+$Puerto(\s|$)") -or (($Puerto -eq 8765) -and ($c -notmatch '--puerto'))) }
  function Procesos-Weave {
    $todos = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine })
    $py = @($todos | Where-Object { $_.Name -match '^pythonw?[\d.]*\.exe$' -and (Del-Puerto $_.CommandLine) })
    $r = @()
    foreach ($par in @(@('guardian\.py"?\s+panel(\s|$)', 'el guardián'), @('-m\s+weave\s+panel(\s|$)', 'el cliente'), @('-m\s+weave\s+app(\s|$)', 'la ventana'))) {
      $r += @($py | Where-Object { $_.CommandLine -match $par[0] } | ForEach-Object { [pscustomobject]@{ Id = $_.ProcessId; Que = $par[1] } })
    }
    # Lo que corra desde el entorno de la ventana o use su carpeta de WebView2: si sigue abierto, sus archivos no se dejan borrar.
    $r += @($todos | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith("$Venv\", [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.CommandLine.IndexOf("$Casa\webview", [StringComparison]::OrdinalIgnoreCase) -ge 0)
      } | ForEach-Object { [pscustomobject]@{ Id = $_.ProcessId; Que = "un proceso de la ventana ($($_.Name))" } })
    $vistos = @{}
    return @($r | Where-Object { -not $vistos.ContainsKey($_.Id) } | ForEach-Object { $vistos[$_.Id] = 1; $_ })
  }
  $procesos = @(Procesos-Weave)
  if ($procesos.Count -eq 0) { Ok 'no hay nada de Weave en marcha' }
  foreach ($p in $procesos) {
    if ($Simular) { Write-Host "    [simular] cerrar $($p.Que) (proceso $($p.Id))"; continue }
    if (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    Ok "cerrado $($p.Que) (proceso $($p.Id))"
  }
  if (-not $Simular -and $procesos.Count -gt 0) {
    for ($i = 0; $i -lt 20 -and ((Panel-Vivo) -or @(Procesos-Weave).Count -gt 0); $i++) { Start-Sleep -Milliseconds 300 }
    $quedan = @(Procesos-Weave)
    foreach ($p in $quedan) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    if (Panel-Vivo) { $Fallos++; Aviso "Algo sigue contestando en $Url y no es de esta instalación (o no pude cerrarlo)." }
  }
}

# ---------------------------------------------------------------- accesos y comando
if (-not $SoloCarpetas) {
  Paso 'Accesos y comando weave'
  Borrar (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Weave.lnk')
  Borrar (Join-Path ([Environment]::GetFolderPath('Programs')) 'Weave.lnk')
  # PATH del usuario, leído sin expandir para no romper entradas como %USERPROFILE%\...
  $reg = Get-Item 'HKCU:\Environment'
  $p = $reg.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
  $partes = @($p -split ';' | Where-Object { $_ })
  if (($partes -contains $Bin) -or ($partes -contains $BinViejo)) {
    Hacer "quitar $Bin del PATH del usuario" {
      $tipo = 'ExpandString'
      try { $tipo = $reg.GetValueKind('Path') } catch {}
      Set-ItemProperty -Path 'HKCU:\Environment' -Name Path -Value (@($partes | Where-Object { $_ -ne $Bin -and $_ -ne $BinViejo }) -join ';') -Type $tipo
      # Que las terminales nuevas lo vean sin cerrar sesión (el mismo truco que al instalar).
      [Environment]::SetEnvironmentVariable('WEAVE_INSTALADO', '1', 'User')
      [Environment]::SetEnvironmentVariable('WEAVE_INSTALADO', $null, 'User')
    }
  }
  else { Ok 'el comando weave no estaba en el PATH' }
}

# ---------------------------------------------------------------- carpeta de Weave en tu usuario
Paso "Lanzadores, ventana y copias de rescate ($Casa)"
if ($Todo) { Borrar $Casa }
else {
  # Los registros (panel.log, tests.log) se quedan por si hace falta mirarlos; con -Todo, también se van.
  foreach ($f in @('panel.vbs', 'panel.vbs.antes-del-guardian', 'abrir.vbs', 'bin', 'venv', 'webview', 'ventana.json', 'rescate')) { Borrar (Join-Path $Casa $f) }
  Borrar-Si-Vacia $Casa
}
foreach ($f in @('panel.vbs', 'abrir.vbs', 'bin\weave.cmd')) { Borrar (Join-Path $CasaVieja $f) }   # de una instalación antigua
Borrar-Si-Vacia $BinViejo
Borrar-Si-Vacia $CasaVieja
if (-not (Existe $Casa)) { Ok "no queda nada en $Casa" }

# ---------------------------------------------------------------- horarios
# Los jobs weave-* de `hermes cron` (los de Instructions\horarios.yaml) los corre Hermes, no Weave:
# si se quedan, siguen llamando a modelos y gastando saldo con Weave ya quitado.
Paso 'Horarios de Weave en Hermes (hermes cron)'
$horarios = @()
try {
  $d = Get-Content -LiteralPath (Join-Path $HermesHome 'cron\jobs.json') -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
  $lista = $d
  if ($d -isnot [array] -and ($d.PSObject.Properties.Name -contains 'jobs')) { $lista = $d.jobs }
  $horarios = @($lista | ForEach-Object { "$($_.name)" } | Where-Object { $_ -match '^weave-[\w.-]+$' } | Sort-Object -Unique)
} catch {}
if ($horarios.Count -eq 0) { Ok 'no hay horarios weave-* en Hermes' }
foreach ($h in $horarios) {
  if ($Simular) { Write-Host "    [simular] hermes cron remove $h" }
  elseif (-not (Test-Path $Hermes)) { $Fallos++; Aviso "El horario $h sigue en Hermes y no encuentro hermes.exe para quitarlo: hermes cron remove $h" }
  else {
    Hacer "hermes cron remove $h" {
      $r = Nativo $Hermes cron remove $h
      if ($LASTEXITCODE -ne 0) { throw $r }
    }
  }
}
if ($horarios.Count -gt 0) { Write-Host '    Para volver a tenerlos tras reinstalar: weave horarios --aplicar' }

# ---------------------------------------------------------------- plugin
Paso 'Plugin de Weave en Hermes'
$enlace = Join-Path $HermesHome 'plugins\weave-registro'
$pluginQuitado = $false
if (-not (Existe $enlace)) { Ok 'el plugin no estaba enlazado' }
elseif (-not (Es-Enlace $enlace)) { Aviso "$enlace es una carpeta de verdad, no el enlace que pone Weave: no la toco." }
else {
  if (Test-Path $Hermes) { Hacer 'hermes plugins disable weave-registro' { Nativo $Hermes plugins disable weave-registro | Out-Null } }
  Borrar $enlace   # solo el enlace: el código del plugin sigue en la carpeta de Weave
  $pluginQuitado = $true
}
if (Test-Path $Hermes) {
  if ($pluginQuitado) {
    # El gateway en marcha tiene el plugin cargado y seguiría apuntando gasto en data\weave.db.
    if ($Simular) { Write-Host '    [simular] hermes gateway restart (si está en marcha, para que suelte el plugin)' }
    elseif ((Nativo $Hermes gateway status) -match 'is running') { Hacer 'hermes gateway restart (para que suelte el plugin)' { Nativo $Hermes gateway restart | Out-Null } }
  }
  if ($ConGateway) { Hacer 'hermes gateway uninstall (el gateway deja de arrancar solo)' { Nativo $Hermes gateway uninstall | Out-Null } }
}

# ---------------------------------------------------------------- datos (solo con -Todo)
$skills = Join-Path $HermesHome 'skills\workshop'
if ($Todo) {
  Paso 'Datos de Weave (-Todo)'
  Borrar $Datos
  Borrar $skills   # las skills que Weave instaló desde el Workshop; las tuyas, en otras carpetas, no se tocan
}

# ---------------------------------------------------------------- lo que queda
Paso 'Listo'
if ($Simular) { Write-Host '    (simulación: no se cambió nada)' }
elseif ($Fallos -gt 0) { Aviso "Weave quitado, salvo $Fallos cosa(s) de arriba. Cierra lo que las tenga abiertas y repite: lo ya quitado no molesta." }
else { Write-Host '    Weave quitado de este equipo.' }
Write-Host '    Lo que no se toca, por si quieres borrarlo a mano:'
Write-Host "      código de Weave ........ $WeaveDir"
if (-not $Todo) {
  if (Existe $Datos) { Write-Host "      tus datos .............. $Datos   (con -Todo se borran)" }
  if (Existe $skills) { Write-Host "      skills del Workshop .... $skills   (con -Todo se borran)" }
  if (Existe $Casa) { Write-Host "      registros del cliente .. $Casa" }
}
$padre = Split-Path $WeaveDir
$modulos = if ($env:WEAVE_MODULOS) { $env:WEAVE_MODULOS } else { Join-Path $padre 'Weave-modulos' }
$peliculas = if ($env:WEAVE_CINE) { $env:WEAVE_CINE } else { Join-Path $padre 'Weave-peliculas' }
if (Existe $modulos) { Write-Host "      módulos ................ $modulos" }
if (Existe $peliculas) { Write-Host "      películas .............. $peliculas" }
Write-Host '      ramas de las tareas .... la carpeta .weave-ramas que hay junto a cada proyecto'
Write-Host "      Hermes y tus claves .... $HermesHome"
if (-not $ConGateway) { Write-Host '    El gateway de Hermes sigue arrancando solo con Windows; para quitarlo: desinstalar.ps1 -ConGateway' }
Write-Host "    Para volver a instalarlo: $PSScriptRoot\instalar.cmd"
if ($Fallos -gt 0 -and -not $Simular) { exit 1 }
exit 0
