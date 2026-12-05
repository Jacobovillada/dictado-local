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
# si la Terminal corre bajo Rosetta, uname dice x86_64 aunque el chip sea Apple
if [ "$SO" = "Darwin" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then ARQ="arm64"; fi
# y en ese caso todo el instalador se vuelve a correr en modo nativo: si no, pip baja librerías de Intel
if [ "$ARQ" = "arm64" ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null)" = "1" ] && [ -z "${DICTADO_REEXEC:-}" ]; then
  exec env DICTADO_REEXEC=1 arch -arm64 /bin/bash "$0" "$@"
fi
if [ "$SO" = "Darwin" ]; then
  MAC_VER="$(sw_vers -productVersion 2>/dev/null || echo 14)"
  # mlx (el motor de los Mac con chip Apple) solo existe para macOS 14 o más nuevo: sin este corte
  # pip fallaba a los varios minutos con un mensaje que culpaba al internet
  if [ "$ARQ" = "arm64" ]; then MAC_MIN=14; else MAC_MIN=11; fi
  if [ "${MAC_VER%%.*}" -lt "$MAC_MIN" ] 2>/dev/null; then
    echo "Tu macOS es $MAC_VER. En este Mac el dictado necesita macOS $MAC_MIN o más nuevo."
    echo "Actualízalo en Ajustes del Sistema → General → Actualización de software y vuelve a pegar el comando."
    exit 1
  fi
fi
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

# ── La pregunta va primero, para que nadie tenga que quedarse esperando a mitad de la instalación ──
if [ "$PREGUNTAR_OBSIDIAN" = "1" ] && [ -t 0 ]; then
  echo "¿Quieres que cada dictado quede en una nota diaria de Obsidian?"
  echo "Arrastra aquí la carpeta de tu bóveda y dale Enter (o solo Enter para saltar)."
  read -r -p "Bóveda: " OBSIDIAN || true
  echo "Listo. Ahora instalo todo: tarda entre 10 y 30 minutos. No cierres esta ventana."
fi

# ── 0. Espacio en disco ──
NECESITO_GB=6; [ "$SO" = "Linux" ] && NECESITO_GB=4
LIBRE_KB=$(df -Pk "$HOME" 2>/dev/null | awk 'NR==2{print $4}' || true)
if [ -n "$LIBRE_KB" ] && [ "$LIBRE_KB" -lt $((NECESITO_GB * 1048576)) ]; then
  echo "Necesito unos $NECESITO_GB GB libres y tienes $((LIBRE_KB / 1048576)) GB. Libera espacio y vuelve a pegar el comando."
  exit 1
fi

# ── 1. Python ──
# En Mac no sirve el Python que trae Apple (/usr/bin/python3, el de las herramientas de
# desarrollo): es 3.9 y su Tcl/Tk viejo puede cerrar Python de golpe. Hace falta uno de
# python.org o de Homebrew, 3.11 o más nuevo.
# Con techo: para Python muy nuevo todavía no hay librerías listas (onnxruntime, torch, llama.cpp),
# y pip se cae a mitad. En ese caso se baja un 3.12 aparte.
if [ "$SO" = "Darwin" ]; then MIN_MENOR=11; MAX_MENOR=12; else MIN_MENOR=10; MAX_MENOR=13; fi
paso "Buscando Python entre 3.$MIN_MENOR y 3.$MAX_MENOR"
es_python_valido() {
  "$1" - "$MIN_MENOR" "$MAX_MENOR" "$SO" <<'PYCHK' 2>/dev/null
import os, platform, struct, sys
menor, maximo, so = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
if not ((3, menor) <= sys.version_info[:2] <= (3, maximo)) or struct.calcsize("P") != 8:
    sys.exit(1)
if so == "Darwin":
    import subprocess   # un Python solo Intel (Homebrew viejo en /usr/local) corriendo con Rosetta en un Mac con chip Apple
    r = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True)
    if r.stdout.strip() == "1":
        sys.exit(1)
if so == "Darwin":
    base = sys.base_prefix
    if base.startswith(("/Library/Developer/CommandLineTools", "/Applications/Xcode", "/System/")):
        sys.exit(1)   # el Python de Apple
sys.exit(0)
PYCHK
}
PY=""
CANDIDATOS=(python3.12 python3.11 python3.13 python3.10 python3 python)
if [ "$SO" = "Darwin" ]; then
  # primero las rutas de python.org y Homebrew, por si no están en el PATH
  for v in 3.11 3.12; do
    CANDIDATOS=("/Library/Frameworks/Python.framework/Versions/$v/bin/python$v" "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v" "${CANDIDATOS[@]}")
  done
fi
# DICTADO_PYTHON obliga a usar ese Python; DICTADO_FORZAR_UV salta la búsqueda (para probar).
if [ -n "${DICTADO_PYTHON:-}" ]; then CANDIDATOS=("$DICTADO_PYTHON"); fi
if [ -z "${DICTADO_FORZAR_UV:-}" ]; then
  for c in "${CANDIDATOS[@]}"; do
    RUTA="$(command -v "$c" 2>/dev/null || true)"
    # el /usr/bin/python3 de Apple abre la ventana de "instalar herramientas de desarrollo"
    [ -z "$RUTA" ] && continue
    [ "$SO" = "Darwin" ] && [ "$RUTA" = "/usr/bin/python3" ] && continue
    if es_python_valido "$RUTA"; then
      PY="$RUTA"; break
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
      if [ "$SO" = "Linux" ]; then
        if command -v dnf >/dev/null 2>&1; then echo "O instala Python con: sudo dnf install python3.12"
        else echo "O instala Python con: sudo apt install python3 python3-venv"; fi
      fi
      exit 1
    fi
  fi
  export UV_PYTHON_INSTALL_DIR="$BASE_UV/python"
  "$BASE_UV/uv/uv" python install 3.12 >/dev/null 2>&1 || { echo "No pude instalar Python 3.12 con uv."; exit 1; }
  PY="$(UV_PYTHON_PREFERENCE=only-managed "$BASE_UV/uv/uv" python find 3.12)"
  if ! es_python_valido "$PY"; then echo "El Python que bajé no sirve ($PY)."; exit 1; fi
fi
echo "Uso $PY ($("$PY" --version 2>&1))"

# ── 2. Lo que el sistema necesita aparte de Python (solo Linux) ──
if [ "$SO" = "Linux" ]; then
  paso "Revisando paquetes del sistema"
  if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    echo "AVISO: tu sesión es Wayland. Ahí ninguna app puede escuchar una tecla global: el dictado no va a funcionar."
    if ls /usr/share/xsessions/*.desktop >/dev/null 2>&1; then
      echo "Cierra sesión y entra con la sesión Xorg (el engranaje de la pantalla de inicio)."
    else
      echo "Tu sistema no trae sesión Xorg, así que por ahora el dictado no funciona aquí."
      exit 1
    fi
  fi
  FALTA=()
  "$PY" -c 'import ctypes.util,sys; sys.exit(0 if ctypes.util.find_library("portaudio") else 1)' || FALTA+=("libportaudio2")
  "$PY" -c 'import tkinter' 2>/dev/null || FALTA+=("python3-tk")
  "$PY" -c 'import venv, ensurepip' 2>/dev/null || FALTA+=("python3-venv")
  command -v xclip >/dev/null 2>&1 || command -v xsel >/dev/null 2>&1 || command -v wl-copy >/dev/null 2>&1 || FALTA+=("xclip")
  command -v xdotool >/dev/null 2>&1 || FALTA+=("xdotool")
  if [ ${#FALTA[@]} -gt 0 ]; then
    echo "Faltan: ${FALTA[*]}"
    if command -v apt-get >/dev/null 2>&1; then
      echo "Instálalos con:  sudo apt install ${FALTA[*]}"
    elif command -v dnf >/dev/null 2>&1; then
      DNF=(); for p in "${FALTA[@]}"; do case "$p" in libportaudio2) DNF+=(portaudio);; python3-tk) DNF+=(python3-tkinter);; python3-venv) ;; *) DNF+=("$p");; esac; done
      echo "Instálalos con:  sudo dnf install ${DNF[*]}"
    else
      echo "Instala con el gestor de tu sistema: portaudio, tkinter de Python, xclip y xdotool."
    fi
    echo "Instálalos y vuelve a correr este instalador."
    exit 1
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
"$VENV/bin/python" -m pip install -q --upgrade pip \
  || { echo "No pude preparar pip. Revisa tu internet y vuelve a pegar el comando: sigue donde iba."; exit 1; }
echo "Instalando librerías. Tarda entre 5 y 20 minutos según tu internet: no cierres esta ventana."
"$VENV/bin/python" -m pip install -r "$REQ" | grep -E "^(Collecting|Downloading|Installing collected|Successfully)" | sed -E 's/ \(from .*//' || true
if [ "$SO" = "Linux" ]; then  # pynput pide evdev, que en Linux obliga a compilar; con X basta python-xlib
  "$VENV/bin/python" -m pip install -q --no-deps python-xlib six "pynput>=1.7,<1.9" \
    || { echo "No pude instalar la tecla (pynput). Revisa tu internet y vuelve a correr el instalador."; exit 1; }
  "$VENV/bin/python" -c "import importlib.util as u,sys; sys.exit(0 if all(u.find_spec(m) for m in ('pynput','Xlib','six')) else 1)" \
    || { echo "Falta pynput. Vuelve a correr el instalador."; exit 1; }
fi
LIBS="import sounddevice, numpy, huggingface_hub"
if [ "$MOTOR" = "general" ]; then LIBS="$LIBS, faster_whisper"; else LIBS="$LIBS, mlx_whisper"; fi
"$VENV/bin/python" -c "$LIBS" 2>/dev/null || { echo "No se instalaron las librerías. Revisa tu internet y vuelve a pegar el comando: sigue donde iba."; exit 1; }

if [ "$MOTOR" = "general" ]; then
  paso "Limpiador (llama.cpp)"
  # versión ya compilada para procesador (Linux y Mac Intel): así no hace falta Xcode ni compilar
  EXTRA=(--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu)
  if [ "$SO" = "Darwin" ]; then
    export CMAKE_ARGS="-DGGML_METAL=OFF"
    # en Mac nunca se compila: abriría la ventana de instalar las herramientas de desarrollo
    EXTRA+=(--only-binary=llama-cpp-python)
  fi
  SALTAR_LLAMA=""
  # la versión compilada usa AVX2; un Intel sin AVX2 se cerraría de golpe
  if [ "$SO" = "Darwin" ] && ! sysctl -n machdep.cpu.leaf7_features 2>/dev/null | grep -q AVX2; then SALTAR_LLAMA=1; fi
  if [ "$SO" = "Linux" ] && [ "$(uname -m)" = "x86_64" ] && ! grep -qw avx2 /proc/cpuinfo 2>/dev/null; then SALTAR_LLAMA=1; fi
  if [ -n "$SALTAR_LLAMA" ]; then
    echo "AVISO: tu procesador no tiene AVX2. El dictado funciona igual, solo con la limpieza por reglas."
  elif ! "$VENV/bin/python" -m pip install -q --prefer-binary "${EXTRA[@]}" llama-cpp-python; then
    echo "AVISO: no se pudo instalar llama-cpp-python. El dictado funciona igual, solo con la"
    echo "limpieza por reglas. Para compilarlo hace falta un compilador de C++ (build-essential o Xcode)."
  fi
fi

# ── 4. Configuración ──
paso "Configuración"
[ -f "$DIR/config.json" ] || cp "$DIR/config.ejemplo.json" "$DIR/config.json"
[ -f "$DIR/diccionario.json" ] || cp "$DIR/diccionario.ejemplo.json" "$DIR/diccionario.json"
if [ -n "$OBSIDIAN" ]; then
  "$VENV/bin/python" - "$DIR/config.json" "$OBSIDIAN" <<'PY'
import json, os, sys
ruta, boveda = sys.argv[1], sys.argv[2]
# Si arrastraron la carpeta a la Terminal llega con espacios escapados o entre comillas.
import shlex
s = boveda.strip()
if any(ch in s for ch in "\\'\""):
    try:
        boveda = shlex.split(s)[0]   # deshace \ , \(, \~ y las comillas que pone la Terminal al arrastrar
    except ValueError:
        boveda = s.strip("'\"")
else:
    boveda = s                       # escrita a mano: los espacios son parte del nombre
boveda = boveda.rstrip("/") or boveda
cfg = json.load(open(ruta, encoding="utf-8"))
cfg["obsidian_boveda"] = boveda
json.dump(cfg, open(ruta, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("Obsidian conectado:", os.path.expanduser(boveda),
      "" if os.path.isdir(os.path.expanduser(boveda)) else "(OJO: esa carpeta no existe todavía)")
PY
fi

# ── 5. Modelos ──
paso "Modelos (la primera vez bajan unos 3 GB)"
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
	<key>CFBundleIconFile</key><string>dictado</string>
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
  cp "$DIR/iconos/dictado.icns" "$APP/Contents/Resources/" 2>/dev/null || true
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
Icon=$DIR/iconos/dictado.png
Terminal=false
Categories=Utility;
DESK
  echo "Creé el comando dictado-local y el acceso «Dictado Local» en el menú de aplicaciones."
  ARRANCAR="$HOME/.local/bin/dictado-local"
fi

paso "Listo"
DICTADO_INSTALANDO=1 "$VENV/bin/python" "$DIR/dictado.py" --revisar || true
echo
echo "Para arrancar:  $ARRANCAR"
if [ "$SO" = "Darwin" ]; then
  echo "En un momento se abre Ajustes en Accesibilidad: activa «Dictado Local». El micrófono te lo pide en el primer dictado."
fi
