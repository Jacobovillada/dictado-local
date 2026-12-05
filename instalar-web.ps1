# Instalación en un solo comando, para Windows. En PowerShell:
#
#   irm https://raw.githubusercontent.com/Jacobovillada/dictado-local/main/instalar-web.ps1 | iex
#
# Baja el dictado a %LOCALAPPDATA%\dictado-local\app y corre instalar.ps1. Si ya estaba
# instalado, lo actualiza y conserva tu config.json y tu diccionario.json.
& {
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072
$Repo = "Jacobovillada/dictado-local"
$Rama = "main"
$Fuente = if ($env:DICTADO_FUENTE) { $env:DICTADO_FUENTE } else { "https://codeload.github.com/$Repo/zip/refs/heads/$Rama" }
$Base = Join-Path $env:LOCALAPPDATA "dictado-local"
$AppDir = Join-Path $Base "app"

Write-Host ""
Write-Host "  Dictado local · todo corre en tu computador, el audio no sale de ahí."
Write-Host "  Necesita unos 4 GB libres y tarda entre 10 y 30 minutos según tu internet."
Write-Host ""

New-Item -ItemType Directory -Force -Path $Base | Out-Null

# lo tuyo se respalda fuera de la carpeta que se reemplaza
$Respaldo = Join-Path $Base "respaldo"
New-Item -ItemType Directory -Force -Path $Respaldo | Out-Null
foreach ($f in @("config.json", "diccionario.json")) {
    $Viejo = Join-Path $AppDir $f
    if (Test-Path $Viejo) { Copy-Item $Viejo (Join-Path $Respaldo $f) -Force }
}

$Tmp = Join-Path $Base ("tmp-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
try {
    Write-Host "== Bajando el dictado" -ForegroundColor Cyan
    $Zip = Join-Path $Tmp "dictado.zip"
    if (Test-Path $Fuente) { Copy-Item $Fuente $Zip } else {
        $ProgressPreference = "SilentlyContinue"
        Invoke-WebRequest -Uri $Fuente -OutFile $Zip -UseBasicParsing
    }
    # ZipFile y no Expand-Archive: ese vive en un módulo que la política de scripts por defecto bloquea
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($Zip, (Join-Path $Tmp "x"))
    $Nuevo = Get-ChildItem (Join-Path $Tmp "x") -Directory | Select-Object -First 1
    if (-not (Test-Path (Join-Path $Nuevo.FullName "instalar.ps1"))) { throw "Lo que bajé no trae instalar.ps1." }
    foreach ($f in @("config.json", "diccionario.json")) {
        $Guardado = Join-Path $Respaldo $f
        if (Test-Path $Guardado) { Copy-Item $Guardado (Join-Path $Nuevo.FullName $f) -Force }
    }
    # ya bajó todo: ahora sí se cierra el dictado abierto (Windows no deja reemplazar archivos en uso)
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*dictado-local*dictado.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 800
    # la versión vieja se aparta entera (o se mueve toda o nada), y se borra cuando la nueva ya está puesta
    $Vieja = $null
    if (Test-Path $AppDir) {
        $Vieja = Join-Path $Base ("vieja-" + [guid]::NewGuid())
        for ($i = 0; $i -lt 3 -and (Test-Path $AppDir); $i++) {  # el antivirus puede tener archivos tomados un momento
            try { Move-Item $AppDir $Vieja } catch { Start-Sleep 1 }
        }
        if (Test-Path $AppDir) { throw "No pude reemplazar la versión anterior. Cierra el dictado y vuelve a pegar el comando." }
    }
    Move-Item $Nuevo.FullName $AppDir
    if ($Vieja) { Remove-Item $Vieja -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item $Respaldo -Recurse -Force -ErrorAction SilentlyContinue
} finally {
    Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}

# Se corre en un PowerShell aparte, como bloque de texto: así no estorba la política de scripts del equipo.
$Inst = (Join-Path $AppDir "instalar.ps1").Replace("'", "''")
$DirArg = $AppDir.Replace("'", "''")
powershell -NoProfile -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create([IO.File]::ReadAllText('$Inst'))) -AlIniciar -Dir '$DirArg'"
}
