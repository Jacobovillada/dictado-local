#!/usr/bin/env bash
# Instalador del dictado local para Mac y Linux. Se puede correr las veces que quieras.
#
#   ./instalar.sh                          instala y pregunta por tu bóveda de Obsidian
#   ./instalar.sh --obsidian "~/MiBoveda"  instala y conecta esa bóveda sin preguntar
#   ./instalar.sh --sin-obsidian           instala sin conectar Obsidian
#
# Variables opcionales: DICTADO_VENV (dónde va el entorno de Python) y DICTADO_APPS (en Mac,
# la carpeta donde queda «Dictado Local.app»; por defecto ~/Applications).
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="${DICTADO_VENV:-$HOME/.dictado-local/venv}"
SO="$(uname -s)"
ARQ="$(uname -m)"
OBSIDIAN=""
PREGUNTAR_OBSIDIAN=1

while [ $# -gt 0 ]; do
  case "$1" in
    --obsidian) OBSIDIAN="${2:-}"; PREGUNTAR_OBSIDIAN=0; shift 2 ;;
    --sin-obsidian) PREGUNTAR_OBSIDIAN=0; shift ;;
    *) echo "Opción desconocida: $1"; exit 1 ;;
  esac
done

paso() { printf '\n== %s\n' "$1"; }

# ── 1. Python ──
# En Mac no sirve el Python que trae Apple (/usr/bin/python3, el de las herramientas de
# desarrollo): es 3.9 y su Tcl/Tk viejo puede cerrar Python de golpe. Hace falta uno de
# python.org o de Homebrew, 3.11 o más nuevo.
if [ "$SO" = "Darwin" ]; then MIN_MENOR=11; else MIN_MENOR=9; fi
paso "Buscando Python 3.$MIN_MENOR o más nuevo"
es_python_valido() {
  "$1" - "$MIN_MENOR" "$SO" <<'PYCHK' 2>/dev/null
import sys
menor, so = int(sys.argv[1]), sys.argv[2]
if sys.version_info < (3, menor):
    sys.exit(1)
if so == "Darwin":
    base = sys.base_prefix
    if base.startswith(("/Library/Developer/CommandLineTools", "/Applications/Xcode", "/System/")):
        sys.exit(1)   # el Python de Apple
sys.exit(0)
PYCHK
}
PY=""
CANDIDATOS=(python3.13 python3.12 python3.11 python3.10 python3 python)
if [ "$SO" = "Darwin" ]; then
  # primero las rutas de python.org y Homebrew, por si no están en el PATH
  for v in 3.13 3.12 3.11; do
    CANDIDATOS=("/Library/Frameworks/Python.framework/Versions/$v/bin/python$v" "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v" "${CANDIDATOS[@]}")
  done
fi
# DICTADO_PYTHON obliga a usar ese Python; DICTADO_FORZAR_UV salta la búsqueda (para probar).
if [ -n "${DICTADO_PYTHON:-}" ]; then CANDIDATOS=("$DICTADO_PYTHON"); fi
if [ -z "${DICTADO_FORZAR_UV:-}" ]; then
  for c in "${CANDIDATOS[@]}"; do
    [ "$c" = "/usr/bin/python3" ] && continue
    if command -v "$c" >/dev/null 2>&1 && es_python_valido "$(command -v "$c")"; then
      PY="$(command -v "$c")"; break
    fi
  done
fi
# Si no hay un Python que sirva, se baja uno solo para el dictado con uv (de Astral). Queda
# dentro de ~/.dictado-local y no toca nada más del sistema.
if [ -z "$PY" ]; then
  echo "No encontré un Python que sirva. Bajo uno solo para el dictado (no toca nada más)."
  BASE_UV="$HOME/.dictado-local"
  if [ ! -x "$BASE_UV/uv/uv" ]; then
    if ! curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BASE_UV/uv" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1; then
      echo "No pude bajar uv. Revisa tu conexión a internet y vuelve a intentar."
      if [ "$SO" = "Darwin" ]; then echo "O instala Python 3.12 de https://www.python.org/downloads/macos/ y vuelve a correr el instalador."; fi
      if [ "$SO" = "Linux" ]; then echo "O instala Python con: sudo apt install python3 python3-venv"; fi
      exit 1
    fi
  fi
  export UV_PYTHON_INSTALL_DIR="$BASE_UV/python"
  "$BASE_UV/uv/uv" python install 3.12 >/dev/null 2>&1 || { echo "No pude instalar Python 3.12 con uv."; exit 1; }
  PY="$("$BASE_UV/uv/uv" python find 3.12)"
  if ! es_python_valido "$PY"; then echo "El Python que bajé no sirve ($PY)."; exit 1; fi
fi
echo "Uso $PY ($("$PY" --version 2>&1))"

# ── 2. Lo que el sistema necesita aparte de Python (solo Linux) ──
if [ "$SO" = "Linux" ]; then
  paso "Revisando paquetes del sistema"
  FALTA=()
  ldconfig -p 2>/dev/null | grep -q libportaudio || FALTA+=("libportaudio2")
  "$PY" -c 'import tkinter' 2>/dev/null || FALTA+=("python3-tk")
  "$PY" -c 'import venv, ensurepip' 2>/dev/null || FALTA+=("python3-venv")
  command -v xclip >/dev/null 2>&1 || command -v xsel >/dev/null 2>&1 || command -v wl-copy >/dev/null 2>&1 || FALTA+=("xclip")
  command -v xdotool >/dev/null 2>&1 || FALTA+=("xdotool")
  if [ ${#FALTA[@]} -gt 0 ]; then
    echo "Faltan: ${FALTA[*]}"
    echo "En Ubuntu o Debian:  sudo apt install ${FALTA[*]}"
    echo "Instálalos y vuelve a correr este instalador."
    exit 1
  fi
  if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    echo "AVISO: tu sesión es Wayland. Ahí ninguna app puede escuchar una tecla global."
    echo "Cierra sesión y entra con «Ubuntu en Xorg» (el engranaje de la pantalla de inicio). Más en el LEEME."
  fi
fi

if [ "$SO" = "Darwin" ] && [ "$ARQ" = "arm64" ]; then
  MOTOR="mlx"; REQ="$DIR/requirements-mac.txt"
else
  MOTOR="general"; REQ="$DIR/requirements-general.txt"
fi

# ── 3. Entorno de Python ──
paso "Entorno de Python en $VENV (motor: $MOTOR)"
mkdir -p "$(dirname "$VENV")"
if [ -x "$VENV/bin/python" ] && ! es_python_valido "$VENV/bin/python"; then
  echo "El entorno que había se hizo con un Python que no sirve; lo rehago."
  rm -rf "$VENV"
fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r "$REQ"

if [ "$MOTOR" = "general" ]; then
  paso "Limpiador (llama.cpp)"
  EXTRA=()
  [ "$SO" = "Linux" ] && EXTRA=(--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu)
  if ! "$VENV/bin/python" -m pip install -q --prefer-binary ${EXTRA[@]+"${EXTRA[@]}"} llama-cpp-python; then
    echo "AVISO: no se pudo instalar llama-cpp-python. El dictado funciona igual, solo con la"
    echo "limpieza por reglas. Para compilarlo hace falta un compilador de C++ (build-essential o Xcode)."
  fi
fi

# ── 4. Configuración ──
paso "Configuración"
[ -f "$DIR/config.json" ] || cp "$DIR/config.ejemplo.json" "$DIR/config.json"
[ -f "$DIR/diccionario.json" ] || cp "$DIR/diccionario.ejemplo.json" "$DIR/diccionario.json"
if [ "$PREGUNTAR_OBSIDIAN" = "1" ] && [ -t 0 ]; then
  echo "¿Quieres que cada dictado quede en una nota diaria de Obsidian?"
  read -r -p "Ruta de tu bóveda (Enter para saltar): " OBSIDIAN || true
fi
if [ -n "$OBSIDIAN" ]; then
  "$VENV/bin/python" - "$DIR/config.json" "$OBSIDIAN" <<'PY'
import json, os, sys
ruta, boveda = sys.argv[1], sys.argv[2]
# Si arrastraron la carpeta a la Terminal llega con espacios escapados o entre comillas.
boveda = boveda.strip().strip("'\"").replace("\\ ", " ").rstrip("/") or boveda
cfg = json.load(open(ruta, encoding="utf-8"))
cfg["obsidian_boveda"] = boveda
json.dump(cfg, open(ruta, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("Obsidian conectado:", os.path.expanduser(boveda),
      "" if os.path.isdir(os.path.expanduser(boveda)) else "(OJO: esa carpeta no existe todavía)")
PY
fi

# ── 5. Modelos ──
paso "Modelos (la primera vez bajan unos 2 a 3 GB)"
"$VENV/bin/python" "$DIR/dictado.py" --descargar-modelos

# ── 6. Lanzador ──
paso "Lanzador"
if [ "$SO" = "Darwin" ]; then
  APPS="${DICTADO_APPS:-$HOME/Applications}"
  APP="$APPS/Dictado Local.app"
  rm -rf "$APP"
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key><string>Dictado Local</string>
	<key>CFBundleDisplayName</key><string>Dictado Local</string>
	<key>CFBundleIdentifier</key><string>io.github.dictado-local</string>
	<key>CFBundleExecutable</key><string>dictado</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>1.0</string>
	<key>CFBundleVersion</key><string>1</string>
	<key>LSUIElement</key><true/>
	<key>NSMicrophoneUsageDescription</key>
	<string>El micrófono solo se usa mientras sostienes la tecla del dictado. El audio no sale de tu Mac.</string>
</dict>
</plist>
PLIST
  cat > "$APP/Contents/Resources/lanzador.sh" <<LANZ
#!/bin/bash
exec "$VENV/bin/python" "$DIR/dictado.py" >/dev/null 2>&1
LANZ
  chmod +x "$APP/Contents/Resources/lanzador.sh"
  # El ejecutable viene compilado en mac/lanzador (universal), así nadie necesita Xcode.
  if [ -f "$DIR/mac/lanzador" ]; then
    cp "$DIR/mac/lanzador" "$APP/Contents/MacOS/dictado"
  elif xcode-select -p >/dev/null 2>&1; then
    cc -O2 -o "$APP/Contents/MacOS/dictado" "$DIR/mac/lanzador.c"
  fi
  if [ -x "$APP/Contents/MacOS/dictado" ]; then
    chmod +x "$APP/Contents/MacOS/dictado"
    xattr -cr "$APP" 2>/dev/null || true
    codesign --force -s - "$APP" >/dev/null 2>&1 || true
    echo "Creé «$APP»."
    ARRANCAR="open \"$APP\""
  else
    echo "Sin las herramientas de compilación de Apple no puedo crear la app; el dictado corre desde la Terminal."
    ARRANCAR="\"$VENV/bin/python\" \"$DIR/dictado.py\""
  fi
else
  mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
  cat > "$HOME/.local/bin/dictado-local" <<LANZ
#!/bin/bash
exec "$VENV/bin/python" "$DIR/dictado.py" "\$@"
LANZ
  chmod +x "$HOME/.local/bin/dictado-local"
  cat > "$HOME/.local/share/applications/dictado-local.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Dictado Local
Comment=Dictado por voz que corre en tu computador
Exec=$HOME/.local/bin/dictado-local
Terminal=false
Categories=Utility;
DESK
  echo "Creé el comando dictado-local y el acceso «Dictado Local» en el menú de aplicaciones."
  ARRANCAR="$HOME/.local/bin/dictado-local"
fi

paso "Listo"
"$VENV/bin/python" "$DIR/dictado.py" --revisar || true
echo
echo "Para arrancar:  $ARRANCAR"
if [ "$SO" = "Darwin" ]; then
  echo "La primera vez macOS te pide dos permisos: Accesibilidad y Micrófono. El LEEME explica cómo."
fi
