# -*- coding: utf-8 -*-
"""Defensa contra el bloqueo del audio de macOS.

Lo que pasa: a veces, al soltar fn, `stream.stop()` se quedaba esperando para
siempre un candado interno de CoreAudio (HALC_ProxyIOContext::StopIOProc → HALB_Mutex::Lock),
trabado a su vez por el hilo de audio del sistema. El hilo que graba quedaba congelado y el
dictado dejaba de responder sin error ni registro: la pastilla seguía ahí, pero fn ya no hacía
nada. Suele coincidir con cambios de dispositivo de audio (audífonos, subir o quitar el
silencio de los parlantes). No se puede arreglar desde Python: el candado es de macOS.

La defensa: abrir y cerrar el micrófono en un hilo aparte con tiempo límite. Si no termina a
tiempo, se usa el audio que ya se había grabado y el dictado se reinicia solo (el lanzador de
Dictado.app cierra la instancia trabada y arranca una limpia), esperando a que no haya un
dictado en curso.
"""

import os
import subprocess
import threading
import time

APP = os.path.expanduser("~/Applications/Dictado.app")
_reiniciando = threading.Event()


def con_tope(funcion, segundos):
    """Corre `funcion` en un hilo aparte y espera como máximo `segundos`.

    Devuelve (terminó, error). Si no terminó, el hilo queda colgado en segundo plano: es lo
    que se busca, para que el hilo que llamó pueda seguir con su vida.
    """
    hecho = threading.Event()
    error = []

    def correr():
        try:
            funcion()
        except Exception as e:  # el error se le devuelve a quien llamó
            error.append(e)
        finally:
            hecho.set()

    threading.Thread(target=correr, daemon=True, name="audio-con-tope").start()
    return hecho.wait(segundos), (error[0] if error else None)


def reiniciando():
    return _reiniciando.is_set()


def reiniciar_app(log, motivo, puede=None, max_espera_s=6 * 3600):
    """Abre una instancia nueva de Dictado.app, que cierra a esta. Una sola vez por proceso.

    `puede`: función que dice si ya es seguro reiniciar (sin dictado en curso).
    Se consulta cada segundo.
    """
    if _reiniciando.is_set():
        return
    _reiniciando.set()

    def ir():
        t0 = time.time()
        aviso = False
        while puede is not None and time.time() - t0 < max_espera_s:
            try:
                if puede():
                    break
            except Exception:
                break
            if not aviso:
                log(f"reinicio pendiente ({motivo}): espero a que termine lo que está en curso")
                aviso = True
            time.sleep(1)
        log(f"reinicio automático: {motivo}")
        if os.path.isdir(APP):
            subprocess.Popen(["open", "-n", APP])
        else:
            log(f"no encuentro {APP}; cierra y abre el dictado a mano")

    threading.Thread(target=ir, daemon=True, name="reinicio").start()
