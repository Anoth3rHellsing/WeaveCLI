# Instala Weave desde un paquete para compartir (PowerShell 5.1 o 7).
#
#   INSTALAR.cmd                         doble clic: copia Weave a tu usuario e instala, preguntando
#   instalar-paquete.ps1 -Destino D:\Weave   otra carpeta (los módulos van al lado, en D:\Weave-modulos)
#   instalar-paquete.ps1 -Simular        enseña lo que haría, sin tocar nada
#   instalar-paquete.ps1 -Si             contesta "sí" a todo
#
# Qué hace: copia las carpetas Weave y Weave-modulos del paquete a su sitio definitivo y llama
# al instalador de Weave (git, Python, Hermes, plugin, arranque con Windows y accesos). Al final
# abre el archivo de claves de Hermes para que pongas las tuyas. El paquete no trae ninguna clave.
param(
  [string]$Destino = (Join-Path $env:USERPROFILE 'Weave'),
  [switch]$Si,
  [switch]$Simular,
  [switch]$SinArranque
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

function Paso($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Magenta }
function Ok($t) { Write-Host "    ok $t" -ForegroundColor Green }
function Aviso($t) { Write-Host "    ! $t" -ForegroundColor Yellow }
function Falla($t) {
  Write-Host ''; Write-Host "Error: $t" -ForegroundColor Red
  exit 1
}
function Preguntar($t) {
  if ($Si) { return $true }
  if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
  $r = Read-Host "    $t [s/N]"
  return ($r -match '^(s|si|sí|y|yes)$')
}
function Copiar($origen, $destino) {
  if ($Simular) { Write-Host "    [simular] copiar $origen -> $destino"; return }
  New-Item -ItemType Directory -Force $destino | Out-Null
  Copy-Item -Path (Join-Path $origen '*') -Destination $destino -Recurse -Force
  # Lo que sale de un ZIP descargado lleva la marca «viene de internet»: sin quitarla, Windows
  # pregunta por cada script.
  Get-ChildItem -LiteralPath $destino -Recurse -File -Force | Unblock-File -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------- paquete
Paso 'Paquete'
if ($env:OS -ne 'Windows_NT') { Falla 'Este paquete es para Windows.' }
$Origen = Join-Path $PSScriptRoot 'Weave'
$OrigenMod = Join-Path $PSScriptRoot 'Weave-modulos'
if (-not (Test-Path (Join-Path $Origen 'weave\__init__.py'))) {
  Falla "No encuentro la carpeta Weave junto a este instalador. Descomprime el ZIP entero (clic derecho, «Extraer todo») y abre INSTALAR.cmd desde la carpeta descomprimida."
}
Ok "paquete en $PSScriptRoot"
$Destino = [IO.Path]::GetFullPath($Destino)
$DestinoMod = Join-Path (Split-Path $Destino) 'Weave-modulos'
if ($Destino.TrimEnd('\') -eq (Split-Path $Destino -Qualifier) -or $Destino -eq $env:USERPROFILE) {
  Falla "Elige una carpeta para Weave, no la raíz de una unidad ni tu carpeta personal: $Destino"
}
if ($Destino.StartsWith($PSScriptRoot, [StringComparison]::OrdinalIgnoreCase)) {
  Falla "El destino no puede estar dentro del paquete descomprimido: esa carpeta la puedes borrar después."
}

# ---------------------------------------------------------------- copia
Paso 'Copia'
if (Test-Path (Join-Path $Destino 'weave\__init__.py')) {
  Aviso "Ya hay un Weave en ${Destino}: no copio encima (podrías tener mejoras tuyas). Sigo con su instalador."
}
elseif ((Test-Path $Destino) -and @(Get-ChildItem -LiteralPath $Destino -Force).Count -gt 0) {
  Falla "$Destino ya existe y no es Weave. Elige otra carpeta: instalar-paquete.ps1 -Destino D:\otra\Weave"
}
else {
  Copiar $Origen $Destino
  Ok "Weave en $Destino"
}
if (-not (Test-Path $OrigenMod)) { Ok 'el paquete no trae módulos' }
elseif (Test-Path (Join-Path $DestinoMod '.weave-modulos')) {
  Aviso "Ya hay módulos en ${DestinoMod}: no copio encima."
}
elseif ((Test-Path $DestinoMod) -and @(Get-ChildItem -LiteralPath $DestinoMod -Force).Count -gt 0) {
  Aviso "$DestinoMod ya existe y no es la carpeta de módulos de Weave: no copio los módulos."
}
else {
  Copiar $OrigenMod $DestinoMod
  $ids = @(Get-ChildItem -LiteralPath $OrigenMod -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'modulo.json') } | ForEach-Object { $_.Name })
  Ok "módulos en $DestinoMod ($($ids -join ', '))"
}

# ---------------------------------------------------------------- instalador de Weave
Paso 'Instalador de Weave'
# En simulación no se copió nada: se simula con el instalador que viene en el paquete.
$base = $Destino
if ($Simular -and -not (Test-Path (Join-Path $Destino 'instalar\windows\instalar.ps1'))) { $base = $Origen }
$instalador = Join-Path $base 'instalar\windows\instalar.ps1'
$argumentos = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $instalador, '-PrepararRepos')
if ($Si) { $argumentos += '-Si' }
if ($Simular) { $argumentos += '-Simular' }
if ($SinArranque) { $argumentos += '-SinArranque' }
& powershell @argumentos
if ($LASTEXITCODE -ne 0) { Falla "El instalador de Weave no terminó bien. Corrige lo que diga arriba y repite INSTALAR.cmd: lo que ya quedó hecho no se repite." }

# ---------------------------------------------------------------- claves
Paso 'Tus claves'
$HermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }
$envf = Join-Path $HermesHome '.env'
if ((Test-Path $envf) -and (Select-String -Path $envf -Pattern '^ANTHROPIC_API_KEY=.' -Quiet)) { Ok "ANTHROPIC_API_KEY ya está en $envf" }
elseif ($Simular) { Write-Host "    [simular] abrir $envf en el Bloc de notas para que pongas tus claves" }
else {
  if (-not (Test-Path $envf)) {
    New-Item -ItemType Directory -Force $HermesHome | Out-Null
    $plantilla = @(
      '# Claves de Hermes Agent. Este archivo es solo tuyo: no lo compartas ni lo subas a ningún sitio.',
      '# Quita el # de la línea, pega tu clave después del = y guarda.',
      '# Anthropic (Claude): https://console.anthropic.com  ->  API keys',
      '# ANTHROPIC_API_KEY=',
      '# DeepSeek (opcional, más barato): https://platform.deepseek.com  ->  API keys',
      '# DEEPSEEK_API_KEY=',
      '# Google Gemini (opcional): https://aistudio.google.com/apikey',
      '# GEMINI_API_KEY=',
      ''
    ) -join "`r`n"
    [IO.File]::WriteAllText($envf, $plantilla, (New-Object Text.UTF8Encoding $false))
  }
  Aviso "Weave usa TUS claves de API (cada tarea gasta de tu saldo). Van en $envf"
  if (Preguntar '¿Abro ese archivo en el Bloc de notas para que las pongas ahora?') {
    Start-Process notepad.exe -ArgumentList ('"' + $envf + '"') -Wait
    # El Bloc de notas de Windows 11 a veces devuelve el control antes de cerrarse.
    if (-not (Select-String -Path $envf -Pattern '^ANTHROPIC_API_KEY=.' -Quiet) -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
      Read-Host '    Cuando hayas guardado y cerrado el Bloc de notas, pulsa Intro' | Out-Null
    }
    if (Select-String -Path $envf -Pattern '^ANTHROPIC_API_KEY=.' -Quiet) {
      Ok 'clave guardada'
      $hermes = Join-Path $HermesHome 'bin\hermes.exe'
      if (Test-Path $hermes) { & $hermes gateway restart 2>&1 | Out-Null; Ok 'gateway de Hermes reiniciado para que las lea' }
    }
    else { Aviso "Sigue sin ANTHROPIC_API_KEY. Cuando la pongas: hermes gateway restart" }
  }
  else { Aviso "Cuando las pongas: hermes gateway restart" }
}

Paso 'Listo'
Write-Host "    Weave está en $Destino. Ábrelo con doble clic en «Weave» (Escritorio o menú Inicio)."
Write-Host "    La carpeta descomprimida del paquete ya no hace falta: puedes borrarla."
Write-Host "    Los módulos con backend (como el Laboratorio MT5) piden tu visto bueno la primera vez:"
Write-Host "    en su pestaña, «revisar backend» y «aprobar»."
Write-Host "    Desinstalar: $Destino\instalar\windows\desinstalar.cmd"
if ($Simular) { Write-Host '    (simulación: no se cambió nada)' }
exit 0
