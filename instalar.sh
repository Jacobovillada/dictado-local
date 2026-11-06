#!/bin/bash
# Instala el Dictado local: entorno Python, modelos y Dictado.app en ~/Applications.
# Se puede correr las veces que sea: si algo ya está, lo deja.
set -euo pipefail

if [ "$(uname -m)" != "arm64" ]; then echo "Este dictado necesita un Mac con chip Apple (M1 o superior)."; exit 1; fi
if ! xcode-select -p >/dev/null 2>&1 || ! command -v cc >/dev/null; then
  echo "Faltan las Command Line Tools de Apple. Instálalas con:  xcode-select --install   (y vuelve a correr este instalador)"
  exit 1
fi

DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$HOME/.dictado-venv"
APP="$HOME/Applications/Dictado.app"

echo "1) Entorno Python en $VENV"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q mlx-whisper mlx-lm sounddevice pyobjc-framework-Quartz pyobjc-framework-ApplicationServices

echo "2) Modelos (Whisper y el de limpieza) en la caché de Hugging Face, unos 3 GB la primera vez"
# En algunas redes el protocolo xet de Hugging Face se queda colgado; por HTTP plano baja bien.
export HF_HUB_DISABLE_XET=1
DIR="$DIR" "$VENV/bin/python" - <<'PY'
import json, os
from huggingface_hub import snapshot_download
cfg = {}
try:
    with open(os.path.join(os.environ["DIR"], "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
except Exception:
    pass
for repo in (cfg.get("modelo", "mlx-community/whisper-large-v3-turbo"),
             cfg.get("modelo_llm", "mlx-community/Qwen2.5-3B-Instruct-4bit")):
    print("   ", repo)
    snapshot_download(repo)
PY

echo "3) Dictado.app en ~/Applications"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key>            <string>Dictado</string>
	<key>CFBundleDisplayName</key>     <string>Dictado</string>
	<key>CFBundleIdentifier</key>      <string>local.dictado.app</string>
	<key>CFBundleExecutable</key>      <string>dictado</string>
	<key>CFBundlePackageType</key>     <string>APPL</string>
	<key>CFBundleShortVersionString</key> <string>1.0</string>
	<key>CFBundleVersion</key>         <string>1</string>
	<key>LSUIElement</key>             <true/>
	<key>NSMicrophoneUsageDescription</key>
	<string>Dictado por voz local: el micrófono solo se usa mientras mantienes la tecla presionada. Nada sale del Mac.</string>
</dict>
</plist>
PLIST

# Abrir la app significa REINICIAR: cierra la instancia anterior y arranca limpia.
# Se mata solo el pid que dejó escrito el cerrojo, y únicamente después de confirmar que
# ese proceso es python corriendo dictado.py.
cat > "$APP/Contents/Resources/lanzador.sh" <<LANZADOR
#!/bin/bash
LOG="\$HOME/Library/Logs/dictado.log"
CERROJO="$DIR/.dictado.lock"

[ -f "\$LOG" ] && [ "\$(stat -f%z "\$LOG")" -gt 5242880 ] && mv "\$LOG" "\$LOG.1"
exec >> "\$LOG" 2>&1

if [ -f "\$CERROJO" ]; then
  VIEJO=\$(cat "\$CERROJO" 2>/dev/null | tr -dc '0-9')
  if [ -n "\$VIEJO" ] && kill -0 "\$VIEJO" 2>/dev/null; then
    CMD=\$(ps -o command= -p "\$VIEJO" 2>/dev/null)
    case "\$CMD" in
      *[Pp]ython*dictado.py*)
        echo "[\$(date '+%H:%M:%S')] ya estaba corriendo (pid \$VIEJO), lo cierro y arranco limpio"
        kill "\$VIEJO" 2>/dev/null
        for i in 1 2 3 4 5 6 7 8 9 10; do
          sleep 0.4
          kill -0 "\$VIEJO" 2>/dev/null || break
        done
        kill -0 "\$VIEJO" 2>/dev/null && { kill -9 "\$VIEJO" 2>/dev/null; sleep 0.6; }
        ;;
    esac
  fi
fi

exec "\$HOME/.dictado-venv/bin/python" "$DIR/dictado.py"
LANZADOR
chmod +x "$APP/Contents/Resources/lanzador.sh"

# macOS 15 exige que el ejecutable principal sea un binario Mach-O (un script de shell
# da error -10669 al abrir), así que se compila un lanzador mínimo en C.
TMPC="$(mktemp -d)/lanzador.c"
cat > "$TMPC" <<C
#include <unistd.h>
int main(void) {
    execl("/bin/bash", "bash", "$APP/Contents/Resources/lanzador.sh", (char *)0);
    return 1;
}
C
cc -O2 -o "$APP/Contents/MacOS/dictado" "$TMPC"
codesign --force -s - "$APP" >/dev/null 2>&1 || true
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP"

echo "4) Listo."
echo
echo "Para arrancar:  open ~/Applications/Dictado.app"
echo "Para detener:   pkill -f dictado.py"
echo "Permisos que macOS va a pedir la primera vez:"
echo "  Accesibilidad  (Ajustes > Privacidad y seguridad > Accesibilidad > Dictado)"
echo "  Micrófono      (aparece solo al primer dictado)"
echo "Detalles: README.md en esta carpeta."
