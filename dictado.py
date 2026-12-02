#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dictado local: mantén una tecla, habla, suelta, y el texto limpio aparece donde está el cursor.

Todo corre en tu computador: Whisper transcribe y un modelo de lenguaje pequeño quita muletillas
y arregla la puntuación. El audio nunca sale de tu equipo.

Uso:
    python dictado.py                          arranca el dictado
    python dictado.py --probar-texto "eh hola"  prueba solo la limpieza
    python dictado.py --probar audio.wav        transcribe y limpia un archivo wav
    python dictado.py --revisar                 muestra qué configuración y motor va a usar
    python dictado.py --descargar-modelos       baja los modelos (lo hace el instalador)
"""

import os
import socket
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import limpieza  # noqa: E402

VERSION = "1.0.0"
PUERTO_INSTANCIA = 48790  # una sola instancia a la vez: dos dictados se pelean la tecla y el micrófono

_candado_log = threading.Lock()
_archivo_log = None


def log(msg):
    linea = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg)
    with _candado_log:
        print(linea, flush=True)
        if _archivo_log is not None:
            try:
                _archivo_log.write(linea + "\n")
                _archivo_log.flush()
            except Exception:
                pass


def abrir_log():
    global _archivo_log
    ruta = os.path.join(config.carpeta_datos(), "dictado-local.log")
    try:
        if os.path.exists(ruta) and os.path.getsize(ruta) > 5 * 1024 * 1024:
            os.replace(ruta, ruta + ".1")
        _archivo_log = open(ruta, "a", encoding="utf-8")
    except Exception:
        _archivo_log = None
    return ruta


def cargar_sistema(cfg):
    if config.ES_MAC:
        import sistema_mac
        return sistema_mac.Sistema(cfg, log)
    import sistema_general
    return sistema_general.Sistema(cfg, log)


class Dictador:
    def __init__(self, cfg, diccionario):
        import motores
        import microfono
        import obsidian
        self.cfg = cfg
        self.dicc = diccionario
        self.motor = motores.Motor(cfg, diccionario, log)
        self.sistema = cargar_sistema(cfg)
        self.diario = obsidian.Diario(cfg, log)
        self.grabadora = microfono.Grabadora(
            max_segundos=cfg.get("max_segundos", 120), log=log,
            al_estado=self._estado, app_activa=self.sistema.app_activa)
        self.grabando = False
        self.listo = False
        self._ultimo_toque = 0.0
        self._inicio = 0.0

    # ── la tecla ──
    def _estado(self, e):
        if e != "grabando":
            self.grabando = False
        self.sistema.pastilla(e)
        if e == "error":
            self.sistema.sonido("error")

    def _empezar(self):
        if not self.listo:
            self.sistema.notificar("Todavía estoy cargando los modelos. Un momento.")
            return
        self.grabando = True
        self._inicio = time.time()
        self.sistema.pastilla("grabando")
        self.sistema.sonido("inicio")
        self.grabadora.iniciar()

    def al_presionar(self):
        if self.cfg.get("modo") == "doble_toque":
            ahora = time.time()
            if self.grabando:
                if ahora - self._inicio > 0.6:   # ignora el rebote del toque que arrancó
                    self.grabando = False
                    self.grabadora.detener()
            elif ahora - self._ultimo_toque < 0.65:
                self._empezar()
            self._ultimo_toque = ahora
            return
        if not self.grabando:
            self._empezar()

    def al_soltar(self):
        if self.cfg.get("modo") != "doble_toque" and self.grabando:
            self.grabando = False
            self.grabadora.detener()

    def al_otra_tecla(self):
        # otra tecla mientras sostienes la del dictado: era un atajo, no un dictado
        if self.cfg.get("modo") != "doble_toque" and self.grabando:
            self.grabando = False
            self.grabadora.cancelar()

    # ── el trabajo ──
    def limpiar(self, crudo, app=""):
        base = limpieza.limpiar_reglas(crudo)
        n = len(base.split())
        if (not self.cfg.get("limpieza_inteligente", True) or not self.motor.limpieza_lista()
                or n < 3 or n > self.cfg.get("limpieza_max_palabras", 180)):
            return limpieza.aplicar_diccionario(base, self.dicc)
        t0 = time.time()
        try:
            texto, motivo = self.motor.limpiar(base, app)
        except Exception as e:
            log("la limpieza falló (%r); queda la de reglas" % e)
            texto, motivo = base, None
        if motivo:
            log("limpieza descartada (%s) en %.1f s" % (motivo, time.time() - t0))
        return limpieza.aplicar_diccionario(texto, self.dicc)

    def procesar(self, audio, app, segundos):
        import numpy as np
        volumen = float(np.sqrt(np.mean(audio ** 2)))
        if volumen < 0.0015:
            log("solo silencio; no pego nada")
            self._estado("error")
            return
        t0 = time.time()
        crudo = limpieza.aplicar_diccionario(self.motor.transcribir(audio), self.dicc).strip()
        if not crudo:
            self._estado("error")
            return
        motivo = limpieza.es_alucinacion(crudo, segundos, volumen)
        if motivo:
            log("descarté una alucinación de Whisper (%s): «%s»" % (motivo, crudo[:60]))
            self._estado("error")
            return
        t1 = time.time()
        texto = self.limpiar(crudo, app)
        t2 = time.time()
        self.sistema.pegar(texto + (" " if self.cfg.get("espacio_final", True) else ""))
        self.sistema.sonido("listo")
        self.sistema.pastilla("listo")
        self.diario.registrar(crudo, texto, app, segundos, volumen)
        log("%.1f s de audio → whisper %.1f s + limpieza %.1f s · %s" % (segundos, t1 - t0, t2 - t1, app or "?"))

    def transcriptor(self):
        log("Cargando Whisper (%s)…" % self.motor.nombre_whisper)
        try:
            self.motor.cargar_whisper()
        except Exception as e:
            log("ERROR: no pude cargar Whisper (%r). Corre de nuevo el instalador." % e)
            self.sistema.notificar("No pude cargar Whisper. Mira el registro.")
            return
        if self.cfg.get("limpieza_inteligente", True):
            log("Cargando el limpiador (%s)…" % self.motor.nombre_limpieza)
            try:
                self.motor.cargar_limpieza()
            except Exception as e:
                log("No pude cargar el limpiador (%r). Sigo solo con las reglas." % e)
        self.diario.iniciar()
        self.listo = True
        gesto = ("doble toque de «%s» para grabar, un toque para terminar" % self.cfg["tecla"]
                 if self.cfg.get("modo") == "doble_toque" else "mantén «%s» y habla" % self.cfg["tecla"])
        log("Listo · " + gesto)
        self.sistema.notificar("Dictado listo: " + gesto)
        while True:
            audio, app, segundos = self.grabadora.listos.get()
            try:
                self.procesar(audio, app, segundos)
            except Exception as e:
                log("ERROR procesando un dictado: %r" % e)
                self._estado("error")

    def correr(self):
        threading.Thread(target=self.transcriptor, daemon=True, name="transcriptor").start()
        self.sistema.correr(self.al_presionar, self.al_soltar, self.al_otra_tecla,
                            lambda: self.grabadora.nivel)


# ─────────────────────────── modos de prueba ───────────────────────────

def leer_wav(ruta):
    import wave
    import numpy as np
    import microfono
    with wave.open(ruta, "rb") as w:
        sr, canales, ancho = w.getframerate(), w.getnchannels(), w.getsampwidth()
        datos = w.readframes(w.getnframes())
    if ancho != 2:
        raise SystemExit("El wav tiene que ser PCM de 16 bits.")
    audio = np.frombuffer(datos, dtype=np.int16).astype(np.float32) / 32768.0
    if canales > 1:
        audio = audio.reshape(-1, canales).mean(axis=1)
    return microfono.remuestrear(audio, sr)


def _dictador_sin_sistema(cfg, dicc):
    """Para las pruebas: motor y limpieza, sin tecla, pastilla ni micrófono."""
    import motores

    class Prueba(Dictador):
        def __init__(self):
            self.cfg, self.dicc = cfg, dicc
            self.motor = motores.Motor(cfg, dicc, log)
    return Prueba()


def probar_texto(cfg, dicc, texto):
    d = _dictador_sin_sistema(cfg, dicc)
    print("reglas : " + limpieza.aplicar_diccionario(limpieza.limpiar_reglas(texto), dicc))
    if cfg.get("limpieza_inteligente", True):
        t0 = time.time()
        d.motor.cargar_limpieza()
        print("(limpiador cargado en %.1f s)" % (time.time() - t0))
        t0 = time.time()
        print("limpio : %s   [%.1f s]" % (d.limpiar(texto, "Notas"), time.time() - t0))


def probar_wav(cfg, dicc, ruta):
    import numpy as np
    d = _dictador_sin_sistema(cfg, dicc)
    audio = leer_wav(ruta)
    segundos = len(audio) / 16000.0
    t0 = time.time()
    crudo = limpieza.aplicar_diccionario(d.motor.transcribir(audio), dicc)
    print("whisper: %s   [%.1f s para %.1f s de audio]" % (crudo, time.time() - t0, segundos))
    if not crudo.strip():
        print("Whisper no entendió nada: no se pegaría nada.")
        return
    motivo = limpieza.es_alucinacion(crudo, segundos, float(np.sqrt(np.mean(audio ** 2))))
    if motivo:
        print("descartado por el filtro de alucinaciones: " + motivo)
        return
    if cfg.get("limpieza_inteligente", True):
        d.motor.cargar_limpieza()
        t0 = time.time()
        print("limpio : %s   [%.1f s]" % (d.limpiar(crudo, "Notas"), time.time() - t0))


def revisar(cfg, dicc):
    import motores
    m = motores.Motor(cfg, dicc, log)
    print("Dictado local %s · Python %s" % (VERSION, sys.version.split()[0]))
    print("Sistema        : %s (%s)" % (config.SISTEMA, "Apple Silicon" if config.APPLE_SILICON else "otro"))
    print("Motor          : %s" % m.tipo)
    print("Whisper        : %s" % m.nombre_whisper)
    print("Limpiador      : %s (%s)" % (m.nombre_limpieza, "encendido" if cfg.get("limpieza_inteligente", True) else "apagado"))
    print("Tecla y modo   : %s · %s" % (cfg["tecla"], cfg["modo"]))
    print("Idioma         : %s" % cfg["idioma"])
    print("Diccionario    : %d entradas" % len(dicc))
    b = os.path.expanduser(cfg.get("obsidian_boveda") or "")
    if b:
        print("Obsidian       : %s/%s (%s)" % (b, cfg["obsidian_carpeta"], "existe" if os.path.isdir(b) else "NO EXISTE"))
    else:
        print("Obsidian       : apagado")
    try:
        import sounddevice as sd
        print("Micrófono      : %s" % sd.query_devices(kind="input")["name"])
    except Exception as e:
        print("Micrófono      : no lo encuentro (%s)" % e)
    if config.ES_MAC:
        try:
            import sistema_mac
            ok = sistema_mac.Sistema(cfg, log).tiene_accesibilidad()
            print("Accesibilidad  : %s" % ("concedida" if ok else "FALTA (ver LEEME)"))
        except Exception as e:
            print("Accesibilidad  : no pude revisarla (%s)" % e)
    print("Registro       : %s" % os.path.join(config.carpeta_datos(), "dictado-local.log"))


def descargar_modelos(cfg, dicc):
    import motores
    m = motores.Motor(cfg, dicc, log)
    print("Bajando Whisper (%s)…" % m.nombre_whisper, flush=True)
    m.cargar_whisper()
    if cfg.get("limpieza_inteligente", True):
        print("Bajando el limpiador (%s)…" % m.nombre_limpieza, flush=True)
        try:
            m.cargar_limpieza()
        except Exception as e:
            print("No pude preparar el limpiador (%r). El dictado funciona igual, solo con reglas." % e)
    print("Modelos listos.")


def main():
    args = sys.argv[1:]
    cfg = config.cargar()
    dicc = config.cargar_diccionario()
    if args[:1] == ["--version"]:
        print(VERSION)
        return
    if args[:1] == ["--revisar"]:
        return revisar(cfg, dicc)
    if args[:1] in (["--descargar-modelos"], ["--probar-texto"], ["--probar"]):
        # los modelos se bajan solo aquí; en el uso normal todo corre sin internet
        if args[0] == "--descargar-modelos":
            return descargar_modelos(cfg, dicc)
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        if args[0] == "--probar-texto" and len(args) > 1:
            return probar_texto(cfg, dicc, " ".join(args[1:]))
        if args[0] == "--probar" and len(args) > 1:
            return probar_wav(cfg, dicc, args[1])
        print(__doc__)
        return
    if args:
        print(__doc__)
        return

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    candado = socket.socket()
    try:
        candado.bind(("127.0.0.1", PUERTO_INSTANCIA))
    except OSError:
        print("Ya hay un dictado corriendo. Ciérralo antes de abrir otro.")
        return
    ruta = abrir_log()
    log("Dictado local %s · %s · motor %s · tecla %s · registro en %s"
        % (VERSION, config.SISTEMA, cfg["motor"], cfg["tecla"], ruta))
    Dictador(cfg, dicc).correr()


if __name__ == "__main__":
    main()
