# -*- coding: utf-8 -*-
"""Configuración: valores por defecto según la plataforma + lo que pongas en config.json.

Todo lo que no esté en tu config.json toma el valor de aquí. Así un config.json viejo sigue
sirviendo cuando salen opciones nuevas.
"""

import json
import os
import platform
import sys

BASE = os.path.dirname(os.path.abspath(__file__))

SISTEMA = platform.system()          # "Darwin", "Windows" o "Linux"
ES_MAC = SISTEMA == "Darwin"
ES_WINDOWS = SISTEMA == "Windows"
ES_LINUX = SISTEMA == "Linux"
APPLE_SILICON = ES_MAC and platform.machine() == "arm64"

# En Windows y Linux no existe fn: la tecla por defecto es el Ctrl de la derecha, que casi
# nadie usa para atajos. El Alt de la derecha es AltGr en teclados en español: no sirve.
TECLA_POR_DEFECTO = "fn" if ES_MAC else "ctrl_r"

DEFECTOS = {
    "tecla": TECLA_POR_DEFECTO,
    "modo": "mantener",              # "mantener" o "doble_toque"
    "idioma": "es",                  # "es", "en", "auto"…
    "motor": "auto",                 # "auto", "mlx" (Mac con chip Apple) o "general"
    "modelo_whisper": "auto",
    "modelo_limpieza": "auto",
    "limpieza_inteligente": True,
    "limpieza_max_palabras": 180,
    "contexto_whisper": "",          # nombres propios que Whisper suele oír mal
    "pastilla": True,
    "sonidos": True,
    "espacio_final": True,
    "restaurar_portapapeles": True,
    "max_segundos": 120,
    "obsidian_boveda": "",           # vacío = no guarda nada
    "obsidian_carpeta": "Diario",
    "obsidian_apps_excluidas": [
        "1Password", "Bitwarden", "KeePassXC", "KeePass", "LastPass", "Dashlane",
        "NordPass", "Proton Pass", "Keychain Access", "Acceso a Llaveros",
    ],
}


def ruta(nombre):
    return os.path.join(BASE, nombre)


def _leer_json(nombre):
    """Lee nombre; si no existe, el .ejemplo.json; si tampoco, {}."""
    for candidato in (nombre, nombre.replace(".json", ".ejemplo.json")):
        p = ruta(candidato)
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as f:
                    return json.load(f)
            except Exception as e:
                print("No pude leer %s (%s). Sigo con los valores por defecto." % (candidato, e),
                      file=sys.stderr)
                return {}
    return {}


def cargar():
    cfg = dict(DEFECTOS)
    otra = os.environ.get("DICTADO_CONFIG")   # otra configuración, útil para probar
    if otra:
        with open(os.path.expanduser(otra), encoding="utf-8-sig") as f:
            propia = json.load(f)
    else:
        propia = _leer_json("config.json")
    cfg.update({k: v for k, v in propia.items() if not k.startswith("_")})
    if cfg["tecla"] in ("", "auto"):
        cfg["tecla"] = TECLA_POR_DEFECTO
    if cfg["motor"] == "auto":
        cfg["motor"] = "mlx" if APPLE_SILICON else "general"
    return cfg


def cargar_diccionario():
    d = _leer_json("diccionario.json")
    return {k: v for k, v in d.items() if not k.startswith("_")}


def carpeta_datos():
    """Donde va el registro (log). Fuera del repositorio y fuera de carpetas en la nube."""
    if ES_MAC:
        d = os.path.expanduser("~/Library/Logs")
    elif ES_WINDOWS:
        d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "dictado-local")
    else:
        d = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
                         "dictado-local")
    os.makedirs(d, exist_ok=True)
    return d
