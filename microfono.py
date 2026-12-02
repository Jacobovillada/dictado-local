# -*- coding: utf-8 -*-
"""El micrófono: se abre solo mientras sostienes la tecla. Igual en las tres plataformas.

Abrir y cerrar el micrófono va con tiempo límite. En macOS ya pasó que el sistema de audio se
traba al cerrar (al cambiar de audífonos, por ejemplo) y el hilo que graba se quedaba esperando
para siempre: la tecla dejaba de responder sin ningún error. Con el tope, se usa lo que ya se
alcanzó a grabar y se avisa.
"""

import math
import queue
import threading
import time

import numpy as np

FRECUENCIA = 16000  # Whisper trabaja a 16 kHz mono


def con_tope(funcion, segundos):
    """Corre funcion en un hilo aparte y espera como máximo `segundos`. Devuelve (terminó, error)."""
    hecho = threading.Event()
    error = []

    def correr():
        try:
            funcion()
        except Exception as e:
            error.append(e)
        finally:
            hecho.set()

    threading.Thread(target=correr, daemon=True, name="con-tope").start()
    return hecho.wait(segundos), (error[0] if error else None)


def remuestrear(audio, sr):
    if sr == FRECUENCIA:
        return audio.astype(np.float32)
    if sr % FRECUENCIA == 0:
        f = int(sr // FRECUENCIA)
        audio = audio[: (len(audio) // f) * f]
        return audio.reshape(-1, f).mean(axis=1).astype(np.float32)
    n = int(len(audio) * FRECUENCIA / sr)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


class Grabadora:
    def __init__(self, max_segundos=120, log=print, al_estado=lambda e: None, app_activa=lambda: ""):
        self.max_s = max_segundos
        self.log = log
        self.al_estado = al_estado       # avisa a la pastilla: grabando, procesando, reposo, error
        self.app_activa = app_activa
        self.listos = queue.Queue()      # (audio 16 kHz, app destino, segundos)
        self.nivel = 0.0                 # nivel instantáneo para las barras de la pastilla
        self._frames = []
        self._arrancar = threading.Event()
        self._soltada = threading.Event()
        self._cancelada = False
        threading.Thread(target=self._bucle, daemon=True, name="grabadora").start()

    def iniciar(self):
        self._cancelada = False
        self._soltada.clear()
        self._arrancar.set()

    def detener(self):
        self._soltada.set()

    def cancelar(self):
        """La tecla se usó como parte de un atajo (Ctrl+C, fn+flecha…): no era un dictado."""
        self._cancelada = True
        self._soltada.set()

    def _abrir(self):
        import sounddevice as sd  # aquí y no arriba: en macOS importarlo antes de tiempo puede colgar el arranque
        frames = self._frames

        def cb(indata, n, tiempo, status):
            frames.append(indata.copy())
            rms = float(np.sqrt(np.mean(indata ** 2)))
            self.nivel = min(1.0, math.sqrt(rms) * 2.6)

        # Se graba a la tasa nativa del micrófono y se remuestrea aquí: pedirle 16 kHz al
        # sistema mete un conversor en vivo que degrada la señal.
        info = sd.query_devices(kind="input")
        self._sr = int(info["default_samplerate"])
        self._dispositivo = info["name"]
        return sd.InputStream(samplerate=self._sr, channels=1, dtype="float32", callback=cb)

    def _bucle(self):
        while True:
            self._arrancar.wait()
            self._arrancar.clear()
            try:
                self._una()
            except Exception as e:
                self.log("ERROR grabando: %r" % e)
                self.al_estado("error")

    def _una(self):
        self._frames = []
        self.nivel = 0.0
        caja = []

        def abrir():
            st = self._abrir()
            st.start()
            caja.append(st)

        termino, err = con_tope(abrir, 6)
        if not termino or err is not None or not caja:
            self.log("No pude abrir el micrófono: %s" % (err or "no respondió en 6 s"))
            self.al_estado("error")
            return
        stream = caja[0]
        app = self.app_activa()
        t0 = time.time()
        while not self._soltada.is_set() and time.time() - t0 < self.max_s:
            time.sleep(0.02)
        duracion = time.time() - t0
        frames = list(self._frames)
        termino, err = con_tope(lambda: (stream.stop(), stream.close()), 4)
        self.nivel = 0.0
        if not termino:
            self.log("el micrófono no cerró en 4 s; sigo con lo que alcancé a grabar")
        if self._cancelada:
            self.al_estado("reposo")
            return
        if duracion < 0.35 or not frames:
            self.al_estado("reposo")   # toque accidental
            return
        audio = remuestrear(np.concatenate(frames)[:, 0], self._sr)
        self.log("grabado: %.1f s por «%s»" % (duracion, self._dispositivo))
        self.al_estado("procesando")
        self.listos.put((audio, app, duracion))
