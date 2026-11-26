# Instalador de Weave para Windows (PowerShell 5.1 o 7).
#
#   instalar.cmd                       doble clic: instala, preguntando lo que haga falta
#   instalar.ps1 -Si                   contesta "sí" a todo (sin preguntas)
#   instalar.ps1 -Simular              muestra lo que haría, sin tocar nada
#   instalar.ps1 -SinArranque          no deja nada arrancando solo con Windows
#   instalar.ps1 -PrepararRepos        si la carpeta no es un repo git (copia de un paquete), lo crea sin preguntar
#
# Qué hace: comprueba git y Python >= 3.12 (si faltan, ofrece instalarlos con winget),
# instala Hermes Agent si falta (con su instalador oficial, preguntando antes), enlaza
# el plugin de Weave en Hermes, deja el gateway de Hermes y el cliente de Weave
# arrancando solos al iniciar sesión, crea el comando `weave` y un acceso «Weave» en el
# Escritorio y en el menú Inicio que abre Weave en su propia ventana (pywebview, en un
# entorno virtual propio). Se puede repetir: lo que ya está bien, lo deja.
# No pide ni guarda claves: van en %LOCALAPPDATA%\hermes\.env (fuera del repositorio).
param(
  [switch]$Si,
  [switch]$Simular,
  [switch]$SinArranque,
  [switch]$PrepararRepos,
  [int]$Puerto = 8765
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$WeaveDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Local = $env:LOCALAPPDATA
$HermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $Local 'hermes' }
# Lanzadores y registros de Weave, fuera del repo. En %USERPROFILE% y no en AppData: las apps
# empaquetadas (MSIX) desvían a un almacén privado las carpetas nuevas que crean en AppData, y
# una tarea programada no las vería.
$Casa = Join-Path $env:USERPROFILE '.weave'
$CasaVieja = Join-Path $Local 'weave'
$Bin = Join-Path $Casa 'bin'
$Log = Join-Path $Casa 'panel.log'
$Tarea = 'Weave panel'
$Url = "http://127.0.0.1:$Puerto/"
$PywebviewVersion = '6.2.1'   # probada en Windows con Python 3.15 el 25-11-2026
$Icono = Join-Path $WeaveDir 'weave\vista\weave.ico'

function Paso($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Magenta }
function Ok($t) { Write-Host "    ok $t" -ForegroundColor Green }
function Aviso($t) { Write-Host "    ! $t" -ForegroundColor Yellow }
function Falla($t) {
  Write-Host ''; Write-Host "Error: $t" -ForegroundColor Red
  exit 1
}
function Hacer($desc, [scriptblock]$accion) {  # ejecuta, o solo lo muestra con -Simular
  if ($Simular) { Write-Host "    [simular] $desc" } else { & $accion }
}
function Preguntar($t) {
  if ($Si) { return $true }
  if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
  $r = Read-Host "    $t [s/N]"
  return ($r -match '^(s|si|sí|y|yes)$')
}
function Escribir($ruta, $texto, $codif) {  # crea la carpeta y escribe; con -Simular solo lo dice
  if ($Simular) { Write-Host "    [simular] escribir $ruta"; return }
  New-Item -ItemType Directory -Force (Split-Path $ruta) | Out-Null
  [IO.File]::WriteAllText($ruta, ($texto -replace "`r?`n", "`r`n"), $codif)  # .vbs y .cmd, con CRLF
}
function Nativo($exe) {  # corre un programa y devuelve su salida como texto (stderr incluido)
  $salida = & $exe @args 2>&1 | ForEach-Object { "$_" }
  return ($salida -join "`n")
}
function Refrescar-Path {  # tras instalar algo con winget, el PATH nuevo está en el registro
  $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  $u = [Environment]::GetEnvironmentVariable('Path', 'User')
  $env:Path = "$m;$u"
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
$Utf8 = New-Object Text.UTF8Encoding $false
$Utf16 = [Text.Encoding]::Unicode               # los .vbs: wscript lee UTF-16, no UTF-8

# ---------------------------------------------------------------- sistema
Paso 'Sistema'
if ($env:OS -ne 'Windows_NT') { Falla 'Este instalador es para Windows. En macOS o Linux: bash instalar/macos/instalar.sh' }
Ok ("Windows " + [Environment]::OSVersion.Version + ", PowerShell " + $PSVersionTable.PSVersion)
if (-not (Test-Path (Join-Path $WeaveDir 'weave\__init__.py'))) { Falla "No encuentro Weave en $WeaveDir (¿moviste instalar.ps1 fuera del repo?)." }
Ok "Weave en $WeaveDir"
$winget = Get-Command winget -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- git
Paso 'git'
if (Get-Command git -ErrorAction SilentlyContinue) { Ok (Nativo git --version) }
elseif ($winget -and (Preguntar '¿Instalar git con winget (Git.Git)?')) {
  Hacer 'winget install --id Git.Git -e' { & winget install --id Git.Git -e --accept-package-agreements --source winget; Refrescar-Path }
  if (-not $Simular -and -not (Get-Command git -ErrorAction SilentlyContinue)) { Falla 'git se instaló pero no aparece; abre otra terminal y repite el instalador.' }
  Ok 'git instalado'
}
else { Falla 'Instala git (https://git-scm.com/download/win o winget install Git.Git) y repite.' }

# ---------------------------------------------------------------- python
Paso 'Python >= 3.12'
function Buscar-Python {
  $candidatos = @('python', 'python3', 'py')
  $candidatos += @(Get-ChildItem 'C:\Python3*\python.exe', "$Local\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
      Sort-Object FullName -Descending | ForEach-Object { $_.FullName })
  foreach ($c in $candidatos) {
    if (-not (Get-Command $c -ErrorAction SilentlyContinue)) { continue }
    $r = Nativo $c -c 'import sys; print(sys.executable); sys.exit(0 if sys.version_info >= (3, 12) else 1)'
    if ($LASTEXITCODE -eq 0 -and $r) { return ($r -split "`n")[0].Trim() }
  }
  return $null
}
$Py = Buscar-Python
if (-not $Py) {
  Aviso 'No encuentro Python 3.12 o más nuevo.'
  if ($winget -and (Preguntar '¿Instalarlo con winget (Python.Python.3.13)?')) {
    Hacer 'winget install --id Python.Python.3.13 -e' { & winget install --id Python.Python.3.13 -e --accept-package-agreements --source winget; Refrescar-Path }
    $Py = Buscar-Python
    if (-not $Py) {
      if ($Simular) { $Py = 'python' } else { Falla 'Python se instaló pero no aparece; abre otra terminal y repite el instalador.' }
    }
  }
  else { Falla 'Instala Python 3.12+ (https://www.python.org/downloads/ o winget install Python.Python.3.13) y repite.' }
}
Ok "$Py ($(Nativo $Py --version))"

# ---------------------------------------------------------------- hermes
Paso 'Hermes Agent'
$Hermes = Join-Path $HermesHome 'bin\hermes.exe'
if (-not (Test-Path $Hermes)) {
  $h = Get-Command hermes -ErrorAction SilentlyContinue
  if ($h) { $Hermes = $h.Source }
}
if (-not (Test-Path $Hermes)) {
  Aviso 'Hermes no está instalado.'
  if (Preguntar '¿Instalarlo con su instalador oficial (hermes-agent.nousresearch.com/install.ps1)?') {
    # En otro PowerShell: si su instalador sale con exit, no se lleva este por delante.
    Hacer 'instalador oficial de Hermes (hermes-agent.nousresearch.com/install.ps1)' {
      & powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://hermes-agent.nousresearch.com/install.ps1 | iex'
      Refrescar-Path
    }
    if (-not $Simular -and -not (Test-Path $Hermes)) { Falla "Hermes no quedó en $Hermes; mira la salida de su instalador." }
  }
  else { Falla 'Weave necesita Hermes: https://hermes-agent.nousresearch.com/docs' }
}
Ok "Hermes en $Hermes"

# ---------------------------------------------------------------- tests
Paso 'Tests de Weave (tardan unos minutos)'
if ($Simular) { Write-Host "    [simular] $Py -m unittest discover -s tests -t ." }
else {
  New-Item -ItemType Directory -Force $Casa | Out-Null
  Push-Location $WeaveDir
  $salida = Nativo $Py -m unittest discover -s tests -t .
  $codigo = $LASTEXITCODE
  Pop-Location
  [IO.File]::WriteAllText((Join-Path $Casa 'tests.log'), $salida, $Utf8)
  $ran = ($salida -split "`n" | Where-Object { $_ -match '^Ran ' } | Select-Object -First 1)
  if ($codigo -eq 0) { Ok "en verde ($ran)" } else { Aviso "Algunos tests fallan en este equipo: mira $Casa\tests.log. Sigo con la instalación." }
}

# ---------------------------------------------------------------- automejora
Paso 'Automejora (weave mejora su propio núcleo)'
function Preparar-Repo($ruta) {  # git init, identidad local si falta y primer commit: lo mismo que al dar de alta un proyecto
  Hacer "git init y primer commit en $ruta" {
    Push-Location $WeaveDir
    $r = Nativo $Py -X utf8 -c "import sys; from weave import ramas; print(' '.join(ramas.preparar_repo(sys.argv[1])[1]))" $ruta
    $codigo = $LASTEXITCODE
    Pop-Location
    if ($codigo -eq 0) { Ok "$ruta ya es un repo git. $r" }
    else { Aviso "No pude preparar $ruta como repo git:`n$r" }
  }
}
# Las mejoras del núcleo son tareas en este mismo repo: rama, tests y merge. Sin git no hay ramas.
if (Test-Path (Join-Path $WeaveDir '.git')) {
  $rama = Nativo git -C $WeaveDir rev-parse --abbrev-ref HEAD
  $sucio = Nativo git -C $WeaveDir status --porcelain --untracked-files=no
  Ok "repo git en $WeaveDir (rama $rama): las mejoras del núcleo van en ramas y entran con tu merge"
  if ($sucio) { Aviso 'Hay cambios sin commit en el repo de Weave: un merge que toque esos archivos fallará hasta que los guardes.' }
  Ok 'tras fusionar una mejora del núcleo: botón «reiniciar weave» en el panel, o `weave reiniciar`'
}
elseif ($PrepararRepos -or (Preguntar "$WeaveDir no es un repo git (¿copia de un paquete?). ¿Lo preparo (git init y primer commit) para que Weave pueda mejorarse a sí mismo?")) {
  Preparar-Repo $WeaveDir
}
else {
  Aviso "$WeaveDir no es un repo git. Funciona todo menos «mejorar el núcleo». Para tenerlo, repite el instalador con -PrepararRepos."
}
# Los módulos viven en un proyecto aparte, al lado. Si llegó copiado (sin .git), también se prepara:
# cada módulo nuevo es una rama de ese repo.
$ModDir = if ($env:WEAVE_MODULOS) { $env:WEAVE_MODULOS } else { Join-Path (Split-Path $WeaveDir) 'Weave-modulos' }
if ((Test-Path (Join-Path $ModDir '.weave-modulos')) -and -not (Test-Path (Join-Path $ModDir '.git'))) {
  if ($PrepararRepos -or (Preguntar "$ModDir (los módulos) no es un repo git. ¿Lo preparo?")) { Preparar-Repo $ModDir }
}

# ---------------------------------------------------------------- ventana propia
Paso 'Ventana propia de Weave (pywebview)'
# Entorno virtual propio: pywebview no toca el Python del sistema. Versión fija, la probada.
$Venv = Join-Path $Casa 'venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$PyApp = $null
$hayVentana = $false
if (Test-Path $VenvPy) {
  $r = Nativo $VenvPy -c "import webview; print(webview.__version__ if hasattr(webview, '__version__') else 'ok')"
  $hayVentana = ($LASTEXITCODE -eq 0)
}
if ($hayVentana) { Ok "pywebview ya está en $Venv" }
elseif (Preguntar "¿Instalar pywebview $PywebviewVersion en $Venv para abrir Weave en su propia ventana?") {
  Hacer "$Py -m venv $Venv; pip install pywebview==$PywebviewVersion" {
    $r = Nativo $Py -m venv $Venv
    if ($LASTEXITCODE -eq 0) { $r = Nativo $VenvPy -m pip install --disable-pip-version-check -q "pywebview==$PywebviewVersion" }
    if ($LASTEXITCODE -eq 0) { $script:hayVentana = $true; Ok "pywebview $PywebviewVersion en $Venv" }
    else { Aviso "No pude instalar pywebview; Weave se abrirá en el navegador.`n$r" }
  }
}
else { Aviso 'Sin pywebview: Weave se abrirá en el navegador.' }
$PyCmd = $Py   # el del comando weave: con pywebview si lo hay, para que `weave app` abra la ventana
if ($hayVentana) { $PyApp = Join-Path $Venv 'Scripts\pythonw.exe'; $PyCmd = $VenvPy }
else {
  $PyApp = Join-Path (Split-Path $Py) 'pythonw.exe'
  if (-not (Test-Path $PyApp)) { $PyApp = $Py }
}

# ---------------------------------------------------------------- plugin
Paso 'Plugin de Weave en Hermes'
$destino = Join-Path $WeaveDir 'weave\hermes_plugin'
$enlace = Join-Path $HermesHome 'plugins\weave-registro'
$plugin_nuevo = $false
$actual = Get-Item $enlace -Force -ErrorAction SilentlyContinue
if ($actual -and $actual.LinkType -and (@($actual.Target) -contains $destino)) { Ok "enlace ya correcto: $enlace" }
elseif ($actual -and -not $actual.LinkType) { Aviso "$enlace es una carpeta de verdad, no un enlace: no la toco. Bórrala o renómbrala y repite." }
else {
  Hacer "enlace $enlace -> $destino" {
    New-Item -ItemType Directory -Force (Split-Path $enlace) | Out-Null
    if ($actual) { [IO.Directory]::Delete($enlace) }  # solo el enlace viejo, nunca su contenido
    New-Item -ItemType Junction -Path $enlace -Target $destino | Out-Null
  }
  $plugin_nuevo = $true
  Ok "enlace $enlace -> $destino"
}
Hacer 'hermes plugins enable weave-registro' {
  $r = Nativo $Hermes plugins enable weave-registro
  if ($LASTEXITCODE -ne 0) { Aviso "No pude activarlo; hazlo con: hermes plugins enable weave-registro`n$r" }
}

# ---------------------------------------------------------------- gateway
Paso 'Gateway de Hermes'
$vivo = $false
if (-not $Simular) { $vivo = (Nativo $Hermes gateway status) -match 'is running' }
if ($SinArranque) { Ok 'sin arranque automático (-SinArranque)' }
else {
  $ahora = '--start-now'
  if ($vivo) { $ahora = '--no-start-now' }
  Hacer "hermes gateway install --start-on-login --if-missing $ahora" {
    $r = Nativo $Hermes gateway install --start-on-login --if-missing $ahora
    if ($LASTEXITCODE -eq 0) { Ok 'arranca solo al iniciar sesión' }
    else { Aviso "Hermes no pudo dejar el gateway arrancando solo:`n$r" }
  }
}
if ($plugin_nuevo -and $vivo) {
  $n = Tareas-Trabajando
  if ($n -gt 0) { Aviso "Hay $n tarea(s) trabajando: no reinicio el gateway. Cuando acaben: hermes gateway restart" }
  else { Hacer 'hermes gateway restart' { Nativo $Hermes gateway restart | Out-Null; Ok 'gateway reiniciado con el plugin' } }
}
elseif (-not $vivo -and $SinArranque) {
  Hacer 'hermes gateway start' { Nativo $Hermes gateway start | Out-Null }
}

# ---------------------------------------------------------------- lanzadores
Paso 'Lanzadores de Weave'
$panelVbs = Join-Path $Casa 'panel.vbs'
$abrirVbs = Join-Path $Casa 'abrir.vbs'
$q = '" & Chr(34) & "'   # una comilla dentro de una cadena de VBScript
Escribir $panelVbs @"
' Arranca el cliente de Weave sin ventana. Lo crea instalar\windows\instalar.ps1.
Set fso = CreateObject("Scripting.FileSystemObject")
reg = "$Log"
If fso.FileExists(reg) Then
  If fso.GetFile(reg).Size > 5242880 Then
    If fso.FileExists(reg & ".1") Then fso.DeleteFile reg & ".1"
    fso.MoveFile reg, reg & ".1"
  End If
End If
Set sh = CreateObject("WScript.Shell")
' Primero el gateway de Hermes (no hace nada si ya está en marcha): las tareas corren dentro de él.
If fso.FileExists("$Hermes") Then sh.Run "$q$Hermes$q gateway ensure --timeout 30", 0, True
' Por el guardián (guardian.py): si el cliente no arranca, lo levanta con los módulos congelados o con una copia de rescate.
' --esperar: tras un reinicio, el cliente viejo tarda un momento en soltar el puerto.
orden = "cmd /c cd /d $q$WeaveDir$q && $q$Py$q -X utf8 -u guardian.py panel --puerto $Puerto --esperar 20 >> $q" & reg & "$q 2>&1"
WScript.Quit sh.Run(orden, 0, True)
"@ $Utf16
Escribir $abrirVbs @"
' Abre Weave entero: el gateway de Hermes si no está en marcha y la ventana de Weave, que
' arranca el cliente si hace falta (sin pywebview, abre el navegador). Lo crea instalar\windows\instalar.ps1.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
If fso.FileExists("$Hermes") Then sh.Run "$q$Hermes$q gateway ensure --timeout 30", 0, False
sh.CurrentDirectory = "$WeaveDir"
sh.Run "$q$PyApp$q -X utf8 -m weave app --puerto $Puerto", 1, False
"@ $Utf16
Escribir (Join-Path $Bin 'weave.cmd') @"
@echo off
rem Comando weave. Lo crea instalar\windows\instalar.ps1.
chcp 65001 >nul
pushd "$WeaveDir"
"$PyCmd" -X utf8 -m weave %*
set "e=%errorlevel%"
popd
exit /b %e%
"@ $Utf8
Ok "$Bin\weave.cmd  ->  weave panel · weave hoy · weave sombra · weave saldo"

# PATH del usuario, leído sin expandir para no romper entradas como %USERPROFILE%\...
$clave = 'HKCU:\Environment'
$reg = Get-Item $clave
$pathUsuario = $reg.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
$tipo = 'ExpandString'
try { $tipo = $reg.GetValueKind('Path') } catch {}
$viejo = Join-Path $CasaVieja 'bin'   # de una instalación anterior en AppData
$partes = @($pathUsuario -split ';' | Where-Object { $_ })
if (($partes -contains $Bin) -and -not ($partes -contains $viejo)) { Ok 'el comando weave ya está en el PATH' }
else {
  Hacer "añadir $Bin al PATH del usuario" {
    $nuevo = (@($partes | Where-Object { $_ -ne $viejo -and $_ -ne $Bin }) + $Bin) -join ';'
    Set-ItemProperty -Path $clave -Name Path -Value $nuevo -Type $tipo
    # Que las terminales nuevas lo vean sin cerrar sesión: el valor de usuario en un nombre
    # cualquiera y vuelta atrás hace que Windows avise del cambio de entorno.
    [Environment]::SetEnvironmentVariable('WEAVE_INSTALADO', '1', 'User')
    [Environment]::SetEnvironmentVariable('WEAVE_INSTALADO', $null, 'User')
    Ok 'comando weave añadido al PATH (en terminales nuevas)'
  }
}

# ---------------------------------------------------------------- accesos
Paso 'Accesos «Weave» en el Escritorio y en el menú Inicio'
function Acceso($ruta, $vbs, $desc) {
  Hacer "acceso $ruta" {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($ruta)
    $s.TargetPath = "$env:WINDIR\System32\wscript.exe"
    $s.Arguments = '//B //Nologo "' + $vbs + '"'   # //B: un error no deja una ventana colgada
    $s.WorkingDirectory = $WeaveDir
    $s.Description = $desc
    if (Test-Path $Icono) { $s.IconLocation = "$Icono,0" } else { $s.IconLocation = "$env:WINDIR\System32\shell32.dll,13" }
    $s.Save()
  }
}
$escritorio = [Environment]::GetFolderPath('Desktop')
$inicio = Join-Path ([Environment]::GetFolderPath('Programs')) 'Weave.lnk'
Acceso (Join-Path $escritorio 'Weave.lnk') $abrirVbs 'Abre Weave en su ventana (y el gateway de Hermes y el cliente si hacen falta)'
Acceso $inicio $abrirVbs 'Abre Weave en su ventana (y el gateway de Hermes y el cliente si hacen falta)'
if ($hayVentana) { Ok 'doble clic en «Weave» abre su ventana y arranca lo que falte (gateway y cliente)' }
else { Ok "doble clic en «Weave» arranca lo que falte y abre $Url en el navegador" }

# ---------------------------------------------------------------- arranque del cliente
Paso 'Cliente de Weave al iniciar sesión'
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Weave panel.lnk'
if ($SinArranque) { Ok 'sin arranque automático (-SinArranque)' }
else {
  Hacer "tarea programada «$Tarea» al iniciar sesión" {
    try {
      $accion = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\wscript.exe" -Argument ('//B //Nologo "' + $panelVbs + '"') -WorkingDirectory $WeaveDir
      $disparo = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
      # Queue: al reiniciar (automejora), el cliente nuevo se encola y arranca cuando el viejo termina.
      $ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances Queue
      $quien = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
      Register-ScheduledTask -TaskName $Tarea -Action $accion -Trigger $disparo -Settings $ajustes -Principal $quien `
        -Description 'Arranca el cliente de Weave (http://127.0.0.1) al iniciar sesión.' -Force -ErrorAction Stop | Out-Null
      if (Test-Path $startup) { Remove-Item $startup -Force }
      Ok "tarea programada «$Tarea»"
    } catch {
      # Sin permiso para tareas programadas: un acceso en la carpeta Inicio hace lo mismo.
      Acceso $startup $panelVbs 'Arranca el cliente de Weave'
      Ok "acceso en la carpeta Inicio (no pude crear la tarea programada: $($_.Exception.Message))"
    }
  }
  if (-not $Simular) {
    if (Panel-Vivo) { Ok "el cliente ya está abierto en $Url (el arranque automático vale desde el próximo inicio de sesión)" }
    else {
      # Por el mismo camino que al iniciar sesión, para saber ya si ese camino funciona.
      $porTarea = [bool](Get-ScheduledTask -TaskName $Tarea -ErrorAction SilentlyContinue)
      if ($porTarea) { Start-ScheduledTask -TaskName $Tarea }
      else { Start-Process "$env:WINDIR\System32\wscript.exe" -ArgumentList ('//B //Nologo "' + $panelVbs + '"') }
      for ($i = 0; $i -lt 60 -and -not (Panel-Vivo); $i++) { Start-Sleep -Milliseconds 250 }
      if (Panel-Vivo) { Ok "cliente en marcha en $Url" }
      elseif ($porTarea) {
        Aviso "La tarea programada no arrancó el cliente (resultado $((Get-ScheduledTaskInfo $Tarea).LastTaskResult)); lo arranco directamente. Mira $Log"
        Start-Process "$env:WINDIR\System32\wscript.exe" -ArgumentList ('//B //Nologo "' + $panelVbs + '"')
        for ($i = 0; $i -lt 60 -and -not (Panel-Vivo); $i++) { Start-Sleep -Milliseconds 250 }
        if (Panel-Vivo) { Ok "cliente en marcha en $Url" } else { Aviso "El cliente no respondió; mira $Log" }
      }
      else { Aviso "El cliente no respondió; mira $Log" }
    }
  }
}

# ---------------------------------------------------------------- claves
Paso 'Claves'
$envf = Join-Path $HermesHome '.env'
if ((Test-Path $envf) -and (Select-String -Path $envf -Pattern '^ANTHROPIC_API_KEY=.' -Quiet)) { Ok "ANTHROPIC_API_KEY está en $envf" }
else { Aviso "Pon ANTHROPIC_API_KEY (y DEEPSEEK_API_KEY si usas DeepSeek) en $envf. Weave nunca las pide ni las guarda." }

Paso 'Listo'
Write-Host "    Abre el cliente con doble clic en «Weave» (Escritorio o menú Inicio)  ->  $Url"
Write-Host "    En una terminal nueva:  weave panel · weave hoy · weave sombra"
Write-Host "    Registro del cliente:   $Log"
Write-Host "    Desinstalar:            $PSScriptRoot\desinstalar.cmd"
if ($Simular) { Write-Host '    (simulación: no se cambió nada)' }
exit 0
