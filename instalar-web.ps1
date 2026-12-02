# Instalación en un solo comando, para Windows. En PowerShell:
#
#   irm https://raw.githubusercontent.com/Jacobovillada/dictado-local/main/instalar-web.ps1 | iex
#
# Baja el dictado a %LOCALAPPDATA%\dictado-local\app y corre instalar.ps1. Si ya estaba
# instalado, lo actualiza y conserva tu config.json y tu diccionario.json.
$ErrorActionPreference = "Stop"
$Repo = "Jacobovillada/dictado-local"
$Rama = "main"
$Fuente = if ($env:DICTADO_FUENTE) { $env:DICTADO_FUENTE } else { "https://codeload.github.com/$Repo/zip/refs/heads/$Rama" }
$Base = Join-Path $env:LOCALAPPDATA "dictado-local"
$AppDir = Join-Path $Base "app"

Write-Host ""
Write-Host "  Dictado local · todo corre en tu computador, el audio no sale de ahí."
Write-Host "  La primera vez baja unos 3 GB. Puede tardar varios minutos."
Write-Host ""

New-Item -ItemType Directory -Force -Path $Base | Out-Null
$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("dictado-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
try {
    Write-Host "== Bajando el dictado" -ForegroundColor Cyan
    $Zip = Join-Path $Tmp "dictado.zip"
    if (Test-Path $Fuente) { Copy-Item $Fuente $Zip } else {
        $ProgressPreference = "SilentlyContinue"
        Invoke-WebRequest -Uri $Fuente -OutFile $Zip -UseBasicParsing
    }
    Expand-Archive -Path $Zip -DestinationPath (Join-Path $Tmp "x") -Force
    $Nuevo = Get-ChildItem (Join-Path $Tmp "x") -Directory | Select-Object -First 1
    if (-not (Test-Path (Join-Path $Nuevo.FullName "instalar.ps1"))) { throw "Lo que bajé no trae instalar.ps1." }
    foreach ($f in @("config.json", "diccionario.json")) {
        $Viejo = Join-Path $AppDir $f
        if (Test-Path $Viejo) { Copy-Item $Viejo (Join-Path $Nuevo.FullName $f) -Force }
    }
    if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }
    Move-Item $Nuevo.FullName $AppDir
} finally {
    Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}

# Se corre en un PowerShell aparte con Bypass: así no estorba la política de scripts del equipo.
powershell -ExecutionPolicy Bypass -NoProfile -File (Join-Path $AppDir "instalar.ps1") -AlIniciar
