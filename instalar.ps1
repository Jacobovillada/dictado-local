# Instalador del dictado local para Windows. Se puede correr las veces que quieras.
#
#   powershell -ExecutionPolicy Bypass -File instalar.ps1
#   powershell -ExecutionPolicy Bypass -File instalar.ps1 -Obsidian "C:\Users\tu\MiBoveda"
#   powershell -ExecutionPolicy Bypass -File instalar.ps1 -SinObsidian -AlIniciar
#
# -AlIniciar deja el dictado arrancando solo cuando prendes el computador.
param(
    [string]$Obsidian = "",
    [switch]$SinObsidian,
    [switch]$AlIniciar,
    [string]$Dir = ""
)
$ErrorActionPreference = "Stop"
if (-not $Dir) { $Dir = $PSScriptRoot }
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072  # TLS 1.2 en Windows 10 viejos
$Base = Join-Path $env:LOCALAPPDATA "dictado-local"
$Venv = if ($env:DICTADO_VENV) { $env:DICTADO_VENV } else { Join-Path $Base "venv" }
$Cfg = Join-Path $Dir "config.json"

function Paso($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }
function Falla($t) { Write-Host ""; Write-Host $t -ForegroundColor Red; Write-Host "Vuelve a pegar el mismo comando: sigue donde iba."; exit 1 }

# 0. Espacio en disco
try { $LibreGB = [math]::Floor((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($env:LOCALAPPDATA))).AvailableFreeSpace / 1GB) } catch { $LibreGB = 99 }
$Minimo = if (Test-Path (Join-Path $Base "venv")) { 1 } else { 4 }  # al actualizar, los modelos ya están bajados
if ($LibreGB -lt $Minimo) { Write-Host "Necesito unos $Minimo GB libres y tienes $LibreGB GB. Libera espacio y vuelve a pegar el comando." -ForegroundColor Red; exit 1 }

# 1. Las preguntas van primero, para que nadie tenga que quedarse esperando a mitad de la instalación
Paso "Dos preguntas antes de empezar"
try { $Host.UI.RawUI.FlushInputBuffer() } catch { }  # un Enter apretado mientras bajaba no responde solo
if (-not $SinObsidian -and -not $Obsidian) {
    Write-Host "¿Quieres que cada dictado quede en una nota diaria de Obsidian?"
    Write-Host "Arrastra aquí la carpeta de tu bóveda y dale Enter (o solo Enter para saltar)."
    $Obsidian = Read-Host "Bóveda"
}
if ($Obsidian) { $Obsidian = $Obsidian.Trim().Trim('"').Trim("'").TrimEnd('\', '/') }
$Tecla = ""
if (-not (Test-Path $Cfg)) {
    Write-Host ""
    Write-Host "El dictado se activa manteniendo el Ctrl de la DERECHA. Muchos portátiles nuevos no lo tienen."
    $r = Read-Host "¿Tu teclado tiene Ctrl a la derecha? (Enter = sí; escribe n para usar F9)"
    if ($r -match '^\s*n') { $Tecla = "f9" }
}
Write-Host ""
Write-Host "Listo. Ahora instalo todo: tarda entre 10 y 30 minutos según tu internet. No cierres esta ventana."

# 2. Python: siempre uno propio, 3.12 de 64 bits, bajado con uv (de Astral). Así no importa qué
#    Python tenga el equipo (muy nuevo, de 32 bits, de la Microsoft Store o de procesador ARM).
#    Queda dentro de %LOCALAPPDATA%\dictado-local y no toca nada más del sistema.
Paso "Python"
if ($env:DICTADO_PYTHON) { $Py = $env:DICTADO_PYTHON }
else {
    $Uv = Join-Path $Base "uv\uv.exe"
    if (-not (Test-Path $Uv)) {
        $env:UV_INSTALL_DIR = Join-Path $Base "uv"
        $env:UV_NO_MODIFY_PATH = "1"
        try { powershell -ExecutionPolicy Bypass -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.ServicePointManager]::SecurityProtocol -bor 3072; irm https://astral.sh/uv/install.ps1 | iex" | Out-Null } catch { }
    }
    if (-not (Test-Path $Uv)) { Falla "No pude bajar uv. Revisa tu internet. Si es un computador de empresa, puede que lo bloqueen." }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Base "python"
    & $Uv python install cpython-3.12-windows-x86_64-none | Out-Null
    $Py = & $Uv python find cpython-3.12-windows-x86_64-none
    if ($Py) { $Py = "$Py".Trim() }
    if (-not $Py -or -not (Test-Path $Py)) { Falla "No pude instalar Python 3.12." }
}
Write-Host "Uso $Py"

# 3. Entorno
Paso "Entorno de Python en $Venv"
$PyVenv = Join-Path $Venv "Scripts\python.exe"
# un entorno de un instalador viejo (otro Python, 32 bits) se rehace
$VenvOk = $false
if (Test-Path $PyVenv) {
    $Prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    & $PyVenv -c "import sys,struct; sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" 2>$null
    $VenvOk = ($LASTEXITCODE -eq 0) -or [bool]$env:DICTADO_PYTHON
    $ErrorActionPreference = $Prev
}
if (-not $VenvOk) {
    if (Test-Path $Venv) { Remove-Item $Venv -Recurse -Force }
    New-Item -ItemType Directory -Force -Path (Split-Path $Venv) | Out-Null
    & $Py -m venv $Venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $PyVenv)) { Falla "No pude crear el entorno de Python." }
}
& $PyVenv -m pip install -q --upgrade pip
if ($LASTEXITCODE -ne 0) { Falla "No pude actualizar pip. Revisa tu internet." }
Write-Host "Instalando librerías (5 a 20 minutos; puede pasar un rato sin que se vea nada)…"
& $PyVenv -m pip install -q -r (Join-Path $Dir "requirements-general.txt")
if ($LASTEXITCODE -ne 0) { Falla "Falló la instalación de las librerías." }

Paso "Limpiador (llama.cpp)"
& $PyVenv -m pip install -q --only-binary=llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python
# con "Stop", el texto de error de Python tumbaría el instalador: aquí solo importa si importó o no
$Prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
& $PyVenv -c "import llama_cpp" 2>$null
$LlamaOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $Prev
if (-not $LlamaOk) {
    Write-Host "AVISO: el limpiador no quedó listo. El dictado funciona igual, solo con la limpieza por reglas." -ForegroundColor Yellow
    Write-Host "Si quieres el limpiador, instala esto y vuelve a pegar el comando:  winget install Microsoft.VCRedist.2015+.x64" -ForegroundColor Yellow
}

# 4. Configuración
Paso "Configuración"
if (-not (Test-Path $Cfg)) { Copy-Item (Join-Path $Dir "config.ejemplo.json") $Cfg }
$Dic = Join-Path $Dir "diccionario.json"
if (-not (Test-Path $Dic)) { Copy-Item (Join-Path $Dir "diccionario.ejemplo.json") $Dic }
$Cambios = @{}
if ($Obsidian) { $Cambios["obsidian_boveda"] = $Obsidian }
if ($Tecla) { $Cambios["tecla"] = $Tecla }
if ($Cambios.Count -gt 0) {
    $Json = ($Cambios | ConvertTo-Json -Compress)
    $Tmp = Join-Path $Base "cambios.json"; [IO.File]::WriteAllText($Tmp, $Json, (New-Object Text.UTF8Encoding $false))
    & $PyVenv -c "import json,sys; r=sys.argv[1]; c=json.load(open(r,encoding='utf-8-sig')); c.update(json.load(open(sys.argv[2],encoding='utf-8'))); json.dump(c,open(r,'w',encoding='utf-8'),ensure_ascii=False,indent=2)" $Cfg $Tmp
    Remove-Item $Tmp -ErrorAction SilentlyContinue
}
if ($Obsidian) {
    if (Test-Path $Obsidian) { Write-Host "Obsidian conectado: $Obsidian" }
    else { Write-Host "Obsidian conectado: $Obsidian (OJO: esa carpeta no existe todavía)" -ForegroundColor Yellow }
}
if ($Tecla) { Write-Host "Tecla del dictado: F9" }

# 5. Modelos
Paso "Modelos (la primera vez bajan unos 2 GB)"
& $PyVenv (Join-Path $Dir "dictado.py") --descargar-modelos
if ($LASTEXITCODE -ne 0) { Falla "No pude bajar los modelos." }

# 6. Accesos directos: pythonw corre el dictado sin dejar una ventana negra abierta
Paso "Accesos directos"
$PywVenv = Join-Path $Venv "Scripts\pythonw.exe"
$Shell = New-Object -ComObject WScript.Shell
$Menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Dictado Local.lnk"
$Acc = $Shell.CreateShortcut($Menu)
$Acc.TargetPath = $PywVenv
$Acc.Arguments = '"' + (Join-Path $Dir "dictado.py") + '"'
$Acc.WorkingDirectory = $Dir
$Acc.IconLocation = (Join-Path $Dir "iconos\dictado.ico")
$Acc.Save()
Write-Host "Creé «Dictado Local» en el menú Inicio."
if ($AlIniciar) {
    $Inicio = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Dictado Local.lnk"
    Copy-Item $Menu $Inicio -Force
    Write-Host "Va a arrancar solo cada vez que prendas el computador."
}

Paso "Listo"
$env:DICTADO_INSTALANDO = "1"
& $PyVenv (Join-Path $Dir "dictado.py") --revisar
Remove-Item Env:\DICTADO_INSTALANDO -ErrorAction SilentlyContinue
Start-Process $PywVenv -ArgumentList ('"' + (Join-Path $Dir "dictado.py") + '"') -WorkingDirectory $Dir
$TeclaCfg = ""
try { $TeclaCfg = (Get-Content $Cfg -Raw -Encoding UTF8 | ConvertFrom-Json).tecla } catch { }
$NombreTecla = if ($TeclaCfg -and $TeclaCfg -notin @("auto", "ctrl_r")) { "$TeclaCfg".ToUpper() } else { "Ctrl de la derecha" }
Write-Host ""
Write-Host "Ya quedó abierto: en un minuto sale el aviso «Dictado listo»."
Write-Host "Pruébalo en el Bloc de notas: mantén $NombreTecla, habla y suelta."
