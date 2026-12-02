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
    [switch]$AlIniciar
)
$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot
$Venv = if ($env:DICTADO_VENV) { $env:DICTADO_VENV } else { Join-Path $env:LOCALAPPDATA "dictado-local\venv" }

function Paso($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }

# 1. Python
Paso "Buscando Python 3.9 o más nuevo"
$Py = $null
$Candidatos = @("py -3", "python", "python3")
if ($env:DICTADO_PYTHON) { $Candidatos = @($env:DICTADO_PYTHON) }
if (-not $env:DICTADO_FORZAR_UV) {
    foreach ($c in $Candidatos) {
        $partes = if ($c -eq $env:DICTADO_PYTHON) { @($c) } else { $c.Split(" ") }
        $resto = @($partes | Select-Object -Skip 1)
        try {
            & $partes[0] @resto -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { $Py = $partes; break }
        } catch { }
    }
}
# Si no hay un Python que sirva, se baja uno solo para el dictado con uv (de Astral).
# Queda dentro de %LOCALAPPDATA%\dictado-local y no toca nada más del sistema.
if (-not $Py) {
    Write-Host "No encontré un Python que sirva. Bajo uno solo para el dictado (no toca nada más)."
    $BaseUv = Join-Path $env:LOCALAPPDATA "dictado-local"
    $Uv = Join-Path $BaseUv "uv\uv.exe"
    if (-not (Test-Path $Uv)) {
        $env:UV_INSTALL_DIR = Join-Path $BaseUv "uv"
        $env:UV_NO_MODIFY_PATH = "1"
        try { powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Null } catch { }
    }
    if (-not (Test-Path $Uv)) {
        Write-Host "No pude bajar uv. Instala Python con:  winget install Python.Python.3.12" -ForegroundColor Red
        Write-Host "y vuelve a correr este instalador."
        exit 1
    }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $BaseUv "python"
    & $Uv python install 3.12 | Out-Null
    $Encontrado = (& $Uv python find 3.12).Trim()
    if (-not $Encontrado -or -not (Test-Path $Encontrado)) { Write-Host "No pude instalar Python 3.12 con uv." -ForegroundColor Red; exit 1 }
    $Py = @($Encontrado)
}
$PyArgs = @($Py | Select-Object -Skip 1)

# 2. Entorno
Paso "Entorno de Python en $Venv"
$PyVenv = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $PyVenv)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $Venv) | Out-Null
    & $Py[0] @PyArgs -m venv $Venv
}
& $PyVenv -m pip install -q --upgrade pip
& $PyVenv -m pip install -q -r (Join-Path $Dir "requirements-general.txt")
if ($LASTEXITCODE -ne 0) { Write-Host "Falló la instalación de paquetes." -ForegroundColor Red; exit 1 }

Paso "Limpiador (llama.cpp)"
& $PyVenv -m pip install -q --only-binary=llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python
if ($LASTEXITCODE -ne 0) {
    Write-Host "AVISO: no hay una versión lista de llama-cpp-python para tu Python. El dictado funciona" -ForegroundColor Yellow
    Write-Host "igual, solo con la limpieza por reglas. Con Python 3.11 o 3.12 suele instalarse sin problema." -ForegroundColor Yellow
}

# 3. Configuración
Paso "Configuración"
$Cfg = Join-Path $Dir "config.json"
if (-not (Test-Path $Cfg)) { Copy-Item (Join-Path $Dir "config.ejemplo.json") $Cfg }
$Dic = Join-Path $Dir "diccionario.json"
if (-not (Test-Path $Dic)) { Copy-Item (Join-Path $Dir "diccionario.ejemplo.json") $Dic }
if (-not $SinObsidian -and -not $Obsidian) {
    Write-Host "¿Quieres que cada dictado quede en una nota diaria de Obsidian?"
    $Obsidian = Read-Host "Ruta de tu bóveda (Enter para saltar)"
}
if ($Obsidian) {
    $Obsidian = $Obsidian.Trim('"')
    & $PyVenv -c "import json,sys; r=sys.argv[1]; c=json.load(open(r,encoding='utf-8')); c['obsidian_boveda']=sys.argv[2]; json.dump(c,open(r,'w',encoding='utf-8'),ensure_ascii=False,indent=2)" $Cfg $Obsidian
    if (Test-Path $Obsidian) { Write-Host "Obsidian conectado: $Obsidian" }
    else { Write-Host "Obsidian conectado: $Obsidian (OJO: esa carpeta no existe todavía)" -ForegroundColor Yellow }
}

# 4. Modelos
Paso "Modelos (la primera vez bajan unos 1 a 2 GB)"
& $PyVenv (Join-Path $Dir "dictado.py") --descargar-modelos

# 5. Accesos directos: pythonw corre el dictado sin dejar una ventana negra abierta
Paso "Accesos directos"
$PywVenv = Join-Path $Venv "Scripts\pythonw.exe"
$Shell = New-Object -ComObject WScript.Shell
$Menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Dictado Local.lnk"
$Acc = $Shell.CreateShortcut($Menu)
$Acc.TargetPath = $PywVenv
$Acc.Arguments = '"' + (Join-Path $Dir "dictado.py") + '"'
$Acc.WorkingDirectory = $Dir
$Acc.Save()
Write-Host "Creé «Dictado Local» en el menú Inicio."
if ($AlIniciar) {
    $Inicio = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Dictado Local.lnk"
    Copy-Item $Menu $Inicio -Force
    Write-Host "Va a arrancar solo cada vez que prendas el computador."
}

Paso "Listo"
& $PyVenv (Join-Path $Dir "dictado.py") --revisar
Write-Host ""
Write-Host "Para arrancar: busca «Dictado Local» en el menú Inicio."
Write-Host "Para dictar: mantén el Ctrl de la derecha, habla y suelta."
