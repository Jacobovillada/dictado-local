#!/usr/bin/env bash
# Instalación en un solo comando, para Mac y Linux:
#
#   curl -fsSL https://raw.githubusercontent.com/Jacobovillada/dictado-local/main/instalar-web.sh | bash
#
# Baja el dictado a ~/.dictado-local/app y corre instalar.sh. Si ya estaba instalado, lo
# actualiza y conserva tu config.json y tu diccionario.json.
# DICTADO_FUENTE apunta a otro .tar.gz (local o URL) en vez del de GitHub: sirve para probar.
set -euo pipefail

REPO="Jacobovillada/dictado-local"
RAMA="main"
FUENTE="${DICTADO_FUENTE:-https://codeload.github.com/$REPO/tar.gz/refs/heads/$RAMA}"
BASE="${DICTADO_BASE:-$HOME/.dictado-local}"
APP_DIR="$BASE/app"

echo ""
echo "  Dictado local · todo corre en tu computador, el audio no sale de ahí."
echo "  Necesita unos 6 GB libres y tarda entre 10 y 30 minutos según tu internet."
echo ""

command -v curl >/dev/null 2>&1 || { echo "Necesito curl para bajar el dictado. En Ubuntu: sudo apt install curl"; exit 1; }
mkdir -p "$BASE"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "== Bajando el dictado"
if [ -f "$FUENTE" ]; then cp "$FUENTE" "$TMP/dictado.tar.gz"; else curl -fsSL "$FUENTE" -o "$TMP/dictado.tar.gz"; fi
mkdir -p "$TMP/x"
tar -xzf "$TMP/dictado.tar.gz" -C "$TMP/x"
NUEVO="$(find "$TMP/x" -mindepth 1 -maxdepth 1 -type d | head -1)"
[ -f "$NUEVO/instalar.sh" ] || { echo "Lo que bajé no trae instalar.sh. Avísale a quien te pasó el enlace."; exit 1; }

# Conservar lo tuyo si ya estaba instalado
for f in config.json diccionario.json; do
  [ -f "$APP_DIR/$f" ] && cp "$APP_DIR/$f" "$NUEVO/$f"
done
# si hay un dictado abierto, se cierra: si no, seguiría corriendo la versión vieja
pkill -f "$APP_DIR/dictado.py" 2>/dev/null || true
sleep 1
rm -rf "$APP_DIR"
mv "$NUEVO" "$APP_DIR"
chmod +x "$APP_DIR/instalar.sh" "$APP_DIR/mac/lanzador" 2>/dev/null || true

# Con `curl | bash` la entrada es el propio script: las preguntas se leen de la terminal.
if [ -r /dev/tty ] && [ -z "${DICTADO_SIN_PREGUNTAS:-}" ]; then
  bash "$APP_DIR/instalar.sh" "$@" </dev/tty
else
  bash "$APP_DIR/instalar.sh" --sin-obsidian "$@"
fi

# En Mac se abre solo al terminar, para que salgan de una vez los permisos.
APP="${DICTADO_APPS:-$HOME/Applications}/Dictado Local.app"
if [ "$(uname -s)" = "Darwin" ] && [ -d "$APP" ] && [ -z "${DICTADO_NO_ABRIR:-}" ]; then
  echo ""
  echo "Abriendo Dictado Local. No tiene ventana. Si es la primera vez, se abre Ajustes en Accesibilidad:"
  echo "activa «Dictado Local» y en unos segundos queda listo."
  open "$APP"
fi
