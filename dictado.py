#!/usr/bin/env python3
# Dictado local para macOS (100% offline, gratis).
# Mantén fn y habla; suelta y el texto limpio se pega donde esté el cursor.
# Whisper (mlx) transcribe en la GPU del Mac; un modelo de lenguaje local
# quita muletillas y arregla puntuación. El audio nunca sale del equipo.
# Una pastilla flotante abajo al centro muestra el estado.
#
# Uso normal:  lo lanza ~/Applications/Dictado.app (ver instalar.sh)
# Pruebas:     python3 dictado.py --probar archivo.wav       (transcribe un wav y sale)
#              python3 dictado.py --probar-texto "eh hola"   (solo la limpieza inteligente)

import ctypes
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import queue
from datetime import datetime

# Los modelos ya están en la caché de Hugging Face (los baja instalar.sh). En modo
# offline ninguna carga se queda esperando a la red: si un modelo falta, falla rápido
# y el dictado sigue funcionando (sin la capa inteligente).
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import objc

import audio_seguro
import Quartz
from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
from AppKit import (
    NSApplication, NSApplicationActivationPolicyAccessory, NSWindow, NSView, NSColor,
    NSBezierPath, NSScreen, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, NSWorkspace,
    NSApplicationDidChangeScreenParametersNotification,
)
from Foundation import NSObject, NSTimer, NSRunLoop, NSRunLoopCommonModes, NSMakeRect, NSNotificationCenter

# OJO: sounddevice NO se importa aquí arriba. Su import llama Pa_Initialize(),
# que habla con coreaudiod por el run loop principal: si el run loop aún no
# corre (app recién lanzada), el proceso se cuelga. Se importa en _abrir().

BASE = os.path.dirname(os.path.abspath(__file__))
FRECUENCIA = 16000  # Whisper trabaja a 16 kHz mono
KEY_V = 9           # keycode de la letra V (para simular Cmd+V)


def log(msg):
    print(f"[{datetime.now():%H:%M:%S.%f}"[:-3] + f"] {msg}", flush=True)


def log_error(donde):
    """Registra la excepción en curso con su traza completa. Para que nada falle en silencio."""
    log(f"ERROR en {donde}:\n" + traceback.format_exc().rstrip())


def cargar_json(nombre, defecto):
    try:
        with open(os.path.join(BASE, nombre), encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log(f"No pude leer {nombre} ({e}); sigo con valores por defecto")
        return defecto


CFG = cargar_json("config.json", {})
TECLA = CFG.get("tecla", "fn")
IDIOMA = CFG.get("idioma", "es")          # "es", "en" o "auto"
MODELO = CFG.get("modelo", "mlx-community/whisper-large-v3-turbo")
SONIDOS = CFG.get("sonidos", True)
ESPACIO_FINAL = CFG.get("espacio_final", True)
RESTAURAR_CLIP = CFG.get("restaurar_portapapeles", True)
PROMPT = CFG.get("prompt_contexto", "") or None
DICC = cargar_json("diccionario.json", {})
IDIOMA_ARG = None if IDIOMA == "auto" else IDIOMA
DEBUG_TECLAS = CFG.get("debug_teclas", False)
MODO = CFG.get("modo", "mantener")             # "mantener" o "doble_tap"
DOBLE_S = CFG.get("doble_tap_ms", 400) / 1000  # ventana del doble toque
INTELIGENTE = CFG.get("inteligente", True)     # limpieza con modelo de lenguaje local
MODELO_LLM = CFG.get("modelo_llm", "mlx-community/Qwen2.5-3B-Instruct-4bit")
MAX_PAL_LLM = CFG.get("inteligente_max_palabras", 180)
PASTILLA_ON = CFG.get("pastilla", True)
PASTILLA_MARGEN = CFG.get("pastilla_margen", 8)
PASTILLA_SOBRE_DOCK = CFG.get("pastilla_sobre_dock", True)
VOL_ENTRADA = CFG.get("volumen_entrada", 80)          # a cuánto subir el mic; 0 = no tocarlo
VOL_ENTRADA_MIN = CFG.get("volumen_entrada_min", 60)  # por debajo de esto se corrige

# tecla → (keycode del evento flagsChanged, máscara del flag que enciende)
TECLAS = {
    "fn":     (63, Quartz.kCGEventFlagMaskSecondaryFn),
    "cmd_r":  (54, Quartz.kCGEventFlagMaskCommand),
    "alt_r":  (61, Quartz.kCGEventFlagMaskAlternate),
    "ctrl_r": (62, Quartz.kCGEventFlagMaskControl),
}


def sonido(nombre):
    if not SONIDOS:
        return
    subprocess.Popen(
        ["afplay", "-v", "0.4", f"/System/Library/Sounds/{nombre}.aiff"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def notificar(msg):
    """En un hilo aparte y con tiempo límite: osascript puede tardar o colgarse, y no puede
    frenar ni la grabación ni el pegado."""
    msg = msg.replace('"', "'").replace("\\", "")

    def correr():
        try:
            subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "Dictado"'],
                           capture_output=True, timeout=10)
        except Exception:
            pass

    threading.Thread(target=correr, daemon=True, name="notificar").start()


def aplicar_diccionario(texto):
    # El orden del JSON importa: los patrones de varias palabras van primero.
    for patron, reemplazo in DICC.items():
        texto = re.sub(rf"\b{re.escape(patron)}\b", reemplazo, texto, flags=re.IGNORECASE)
    return texto


def remuestrear(audio, sr):
    if sr == FRECUENCIA:
        return audio.astype(np.float32)
    if sr % FRECUENCIA == 0:
        f = int(sr // FRECUENCIA)
        audio = audio[: (len(audio) // f) * f]
        return audio.reshape(-1, f).mean(axis=1).astype(np.float32)
    n = int(len(audio) * FRECUENCIA / sr)
    return np.interp(
        np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio
    ).astype(np.float32)


def _cmd_v():
    for presionar in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, KEY_V, presionar)
        Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.01)


try:
    _CARBON = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    _CARBON.IsSecureEventInputEnabled.restype = ctypes.c_bool
except Exception:
    _CARBON = None


def entrada_segura():
    """True si hay un campo de contraseña (u otra app) con «entrada segura» activa: macOS
    puede bloquear el Cmd+V simulado y el texto no llega a pegarse."""
    try:
        return bool(_CARBON and _CARBON.IsSecureEventInputEnabled())
    except Exception:
        return False


def _foto_portapapeles():
    """Copia de TODO lo que hay en el portapapeles (texto, imagen, archivos), no solo el texto.
    Antes se usaba pbpaste, que solo ve texto: copiar una imagen y dictar la borraba."""
    from AppKit import NSPasteboard
    items = []
    for it in (NSPasteboard.generalPasteboard().pasteboardItems() or []):
        datos = {}
        for t in it.types():
            d = it.dataForType_(t)
            if d is not None:
                datos[str(t)] = d
        if datos:
            items.append(datos)
    return items


def _poner_portapapeles(texto=None, items=None):
    from AppKit import NSPasteboard, NSPasteboardItem, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    if texto is not None:
        pb.setString_forType_(texto, NSPasteboardTypeString)
    else:
        nuevos = []
        for datos in items or []:
            it = NSPasteboardItem.alloc().init()
            for t, d in datos.items():
                it.setData_forType_(d, t)
            nuevos.append(it)
        if nuevos:
            pb.writeObjects_(nuevos)
    return pb.changeCount()


def pegar(texto):
    from AppKit import NSPasteboard
    previo = None
    if RESTAURAR_CLIP:
        # leer lo que había puede pedirle los datos a la app que copió: con tope, que no trabe
        caja = []
        termino, _ = audio_seguro.con_tope(lambda: caja.append(_foto_portapapeles()), 1.5)
        previo = caja[0] if termino and caja else None
        if not termino:
            log("el portapapeles tardó en responder; esta vez no se restaura")
    cuenta = _poner_portapapeles(texto=texto)
    segura = entrada_segura()
    time.sleep(0.06)
    _cmd_v()
    if segura:
        # el Cmd+V puede no haber llegado: el texto se queda en el portapapeles para pegarlo a mano
        log("entrada segura activa: el texto queda en el portapapeles por si no se pegó")
        notificar("Si no se pegó, el texto quedó en el portapapeles: pégalo con ⌘V")
        return
    if RESTAURAR_CLIP and previo:
        time.sleep(0.6)  # apps lentas (Electron) leen el portapapeles tarde; 0,35 s se quedaba corto
        # solo si nadie copió otra cosa mientras tanto
        if NSPasteboard.generalPasteboard().changeCount() == cuenta:
            _poner_portapapeles(items=previo)


def asegurar_volumen_entrada():
    """Algunas apps (videollamadas, sobre todo) bajan el nivel del micrófono sin avisar y Whisper
    se queda sordo. Antes de cada dictado se revisa y, si está bajo, se sube."""
    if not VOL_ENTRADA:
        return
    try:
        r = subprocess.run(["osascript", "-e", "input volume of (get volume settings)"],
                           capture_output=True, text=True, timeout=3)
        actual = int(r.stdout.strip() or 0)
        if actual < VOL_ENTRADA_MIN:
            subprocess.run(["osascript", "-e", f"set volume input volume {VOL_ENTRADA}"],
                           capture_output=True, timeout=3)
            log(f"volumen de entrada del mic estaba en {actual}/100 → subido a {VOL_ENTRADA}")
    except Exception as e:
        log(f"no pude revisar el volumen de entrada: {e}")


def app_activa():
    """Nombre de la app donde va a caer el texto (contexto para la limpieza)."""
    try:
        a = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(a.localizedName()) if a else ""
    except Exception:
        return ""


# ─────────────────────────── la pastilla ───────────────────────────
# Ventana flotante sin bordes, siempre encima, en todos los escritorios,
# transparente a los clics. Reposo: pastilla chica. Grabando: se estira y
# dibuja la onda del micrófono. Procesando: tres puntos que laten. Listo: destello.
# Todo en escala de grises.

N_BARRAS = 16
ANCHO_REPOSO, ALTO_REPOSO = 48.0, 9.0
ANCHO_ACTIVO, ALTO_ACTIVO = 148.0, 32.0
VENTANA_W, VENTANA_H = 200.0, 48.0
CLARO = (0.96, 0.96, 0.96)   # grabando: pastilla blanca
LISTO = (1.0, 1.0, 1.0)      # destello blanco al pegar
ERROR = (0.45, 0.45, 0.45)   # destello gris cuando no se entendió nada


class VistaPastilla(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(VistaPastilla, self).initWithFrame_(frame)
        if self is None:
            return None
        self.ctrl = None
        return self

    def drawRect_(self, rect):
        c = self.ctrl
        if c is None:
            return
        b = self.bounds()
        W, H = b.size.width, b.size.height
        w, h = c.ancho, c.alto
        x, y = (W - w) / 2.0, float(PASTILLA_MARGEN)  # anclada por la base: crece hacia arriba
        marco = NSMakeRect(x, y, w, h)
        camino = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(marco, h / 2.0, h / 2.0)
        if c.estado == "reposo":
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.05, 0.05, 0.62).set()
        elif c.estado == "grabando":
            NSColor.colorWithCalibratedRed_green_blue_alpha_(*CLARO, 1.0).set()
        else:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.04, 0.04, 0.04, 0.93).set()
        camino.fill()
        NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.18).set()
        camino.setLineWidth_(1.0)
        camino.stroke()

        if c.estado == "grabando" and w > ANCHO_ACTIVO * 0.7:
            n = len(c.barras)
            zona = w - 28.0
            paso = zona / n
            bw = min(3.0, paso * 0.55)
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.02, 0.02, 0.02, 0.92).set()  # barras oscuras sobre blanco
            for i, lvl in enumerate(c.barras):
                bh = 3.0 + lvl * (h - 12.0)
                bx = x + 14.0 + i * paso + (paso - bw) / 2.0
                by = y + (h - bh) / 2.0
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(bx, by, bw, bh), bw / 2.0, bw / 2.0).fill()
        elif c.estado == "procesando" and w > ANCHO_ACTIVO * 0.7:
            # tres puntos blancos que laten en ola mientras transcribe
            r = 2.6
            for i in range(3):
                a = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(c.fase - i * 0.9))
                NSColor.colorWithCalibratedWhite_alpha_(1.0, a).set()
                cx = x + w / 2.0 + (i - 1) * 11.0
                cy = y + h / 2.0
                NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r)).fill()
        elif c.estado in ("listo", "error"):
            a = max(0.0, 1.0 - (time.time() - c.t_estado) / 0.8)
            color = LISTO if c.estado == "listo" else ERROR
            NSColor.colorWithCalibratedRed_green_blue_alpha_(*color, a * 0.85).set()
            camino.fill()


class Pastilla(NSObject):
    """Controlador de la pastilla. Solo el hilo principal toca AppKit;
    los demás hilos llaman poner()."""

    def init(self):
        self = objc.super(Pastilla, self).init()
        if self is None:
            return None
        self.ventana = None
        self.vista = None
        self.timer = None
        self.estado = "reposo"
        self.t_estado = time.time()
        self.ancho, self.alto = ANCHO_REPOSO, ALTO_REPOSO
        self.barras = [0.0] * N_BARRAS
        self.fase = 0.0
        return self

    def montar(self):
        self.ventana = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, VENTANA_W, VENTANA_H), NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered, False)
        v = self.ventana
        v.setOpaque_(False)
        v.setBackgroundColor_(NSColor.clearColor())
        v.setHasShadow_(False)
        v.setLevel_(101)                 # NSPopUpMenuWindowLevel: encima del Dock y de todo lo normal
        v.setIgnoresMouseEvents_(True)   # los clics pasan a lo que haya debajo
        # todos los escritorios + fija + visible sobre apps a pantalla completa + fuera del ⌘Tab
        v.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 8) | (1 << 6))
        self.vista = VistaPastilla.alloc().initWithFrame_(NSMakeRect(0, 0, VENTANA_W, VENTANA_H))
        self.vista.ctrl = self
        v.setContentView_(self.vista)
        self.reposicionar_(None)
        v.orderFrontRegardless()
        self.animar()
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "reposicionar:", NSApplicationDidChangeScreenParametersNotification, None)

    def animar(self):
        """El reloj de 30 cuadros por segundo corre solo mientras algo se mueve. Antes corría
        siempre, también con la pastilla quieta: miles de despertares por hora para nada."""
        if self.timer is None:
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0 / 30.0, self, "tick:", None, True)
            NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

    def reposicionar_(self, nota):
        pantallas = NSScreen.screens()
        if not pantallas:
            return
        p = pantallas[0]  # la principal (la de la barra de menús)
        marco = p.frame() if PASTILLA_SOBRE_DOCK else p.visibleFrame()
        x = marco.origin.x + (marco.size.width - VENTANA_W) / 2.0
        y = marco.origin.y  # la ventana toca el borde; el margen se aplica al dibujar
        self.ventana.setFrameOrigin_((x, y))

    def poner_(self, estado):
        self.performSelectorOnMainThread_withObject_waitUntilDone_("setEstado:", estado, False)

    def setEstado_(self, estado):
        self.estado = str(estado)
        self.t_estado = time.time()
        if self.estado == "grabando":
            self.barras = [0.0] * N_BARRAS
        self.vista.setNeedsDisplay_(True)
        self.animar()

    def tick_(self, timer):
        activo = self.estado != "reposo"
        obj_w = ANCHO_ACTIVO if activo else ANCHO_REPOSO
        obj_h = ALTO_ACTIVO if activo else ALTO_REPOSO
        moviendo = abs(obj_w - self.ancho) > 0.4 or abs(obj_h - self.alto) > 0.4
        self.ancho += (obj_w - self.ancho) * 0.32
        self.alto += (obj_h - self.alto) * 0.32
        if self.estado == "grabando":
            self.barras = self.barras[1:] + [max(self.barras[-1] * 0.55, grabadora.nivel)]
        if self.estado in ("listo", "error") and time.time() - self.t_estado > 0.8:
            self.estado = "reposo"
        self.fase += 0.28
        self.vista.setNeedsDisplay_(True)
        if not activo and not moviendo:
            # quieta y en reposo: se dibuja este último cuadro y el reloj se apaga
            self.ancho, self.alto = obj_w, obj_h
            timer.invalidate()
            self.timer = None


PASTILLA = None


def pastilla_poner(estado):
    if PASTILLA is not None:
        PASTILLA.poner_(estado)


# ─────────────────────────── grabación ───────────────────────────

class Grabadora:
    """Abre el micrófono solo mientras la tecla está presionada.

    Anota en qué paso va (`fase`) y desde cuándo (`fase_t`), para que el vigía pueda ver si
    se trabó. Ningún error puede matar el hilo: si una vuelta falla, se registra y sigue."""

    MAX_S = 120  # tope de un dictado

    def __init__(self):
        self.listos = queue.Queue()   # (audio, app destino) pendientes de transcribir
        self.nivel = 0.0              # nivel instantáneo para la onda de la pastilla
        self.fase = "esperando"       # esperando · abriendo · grabando · cerrando
        self.fase_t = time.time()
        self._frames = []
        self._sr = FRECUENCIA
        self._dispositivo = ""
        self._cancelada = False
        self._arrancar = threading.Event()
        self._soltada = threading.Event()
        self.hilo = None
        self.arrancar_hilo()

    def arrancar_hilo(self):
        self.hilo = threading.Thread(target=self._bucle, daemon=True, name="grabadora")
        self.hilo.start()

    def _fase(self, f):
        self.fase, self.fase_t = f, time.time()

    def iniciar(self):
        self._cancelada = False
        self._soltada.clear()
        threading.Thread(target=asegurar_volumen_entrada, daemon=True).start()
        self._arrancar.set()

    def detener(self):
        self._soltada.set()

    def cancelar(self):
        """fn se usó como modificador (fn+flecha, fn+borrar…): no era un dictado."""
        self._cancelada = True
        self._soltada.set()

    def _abrir(self):
        import sounddevice as sd  # perezoso: ver nota en la cabecera

        frames = self._frames  # cada grabación con su propia lista: un stream viejo no contamina la nueva

        def cb(indata, n, tiempo, status):
            frames.append(indata.copy())
            rms = float(np.sqrt(np.mean(indata ** 2)))
            self.nivel = min(1.0, math.sqrt(rms) * 2.6)

        # Grabar a la tasa NATIVA del dispositivo y remuestrear nosotros:
        # pedirle 16 kHz a CoreAudio mete su conversor en vivo y degrada la señal.
        info = sd.query_devices(sd.default.device[0])
        self._sr = int(info["default_samplerate"])
        self._dispositivo = info["name"]
        return sd.InputStream(samplerate=self._sr, channels=1,
                              dtype="float32", callback=cb)

    def _audio_trabado(self, que):
        pastilla_poner("error")
        sonido("Basso")
        notificar("El audio de macOS se trabó. El dictado se reinicia solo en unos segundos.")
        audio_seguro.reiniciar_app(log, f"audio trabado ({que})", puede=libre_para_reiniciar)

    def _bucle(self):
        while True:
            self._fase("esperando")
            self._arrancar.wait()
            self._arrancar.clear()
            try:
                self._una_grabacion()
            except Exception:
                log_error("la grabadora")
                pastilla_poner("error")
                soltar_tecla()

    def _una_grabacion(self):
        self._frames = []
        self.nivel = 0.0
        caja = []

        def abrir():
            st = self._abrir()
            st.start()
            caja.append(st)

        self._fase("abriendo")
        termino, err = audio_seguro.con_tope(abrir, 6)
        if not termino:
            log("el micrófono no abrió en 6 s: el audio de macOS está trabado")
            self._audio_trabado("no abrió el micrófono")
            soltar_tecla()
            return
        if err is not None or not caja:
            log(f"No pude abrir el micrófono: {err}")
            notificar("Sin acceso al micrófono. Ajustes → Privacidad → Micrófono → Dictado")
            pastilla_poner("error")
            soltar_tecla()
            return
        stream = caja[0]
        self._fase("grabando")
        sonido("Pop")
        t0 = time.time()
        while not self._soltada.is_set() and time.time() - t0 < self.MAX_S:
            time.sleep(0.02)
        duracion = time.time() - t0
        if not self._soltada.is_set():
            log(f"dictado cortado en el tope de {self.MAX_S} s")
            soltar_tecla()  # si no, la tecla queda «presionada» y el próximo fn no arranca
        frames = list(self._frames)  # copia antes de cerrar: si macOS se traba, esto ya está
        self._fase("cerrando")
        termino, err = audio_seguro.con_tope(lambda: (stream.stop(), stream.close()), 4)
        self.nivel = 0.0
        if not termino:
            log("el micrófono no cerró en 4 s: el audio de macOS está trabado")
            self._audio_trabado("no cerró el micrófono")
        elif err is not None:
            log(f"error cerrando el micrófono: {err}")
        if self._cancelada:
            log(f"cancelado: {TECLA} se usó como modificador ({duracion:.1f}s)")
            pastilla_poner("reposo")
            return
        if duracion < 0.35 or not frames:
            pastilla_poner("reposo")
            return  # toque accidental
        audio = np.concatenate(frames)[:, 0]
        log(f"capturado: {duracion:.1f}s a {self._sr}Hz por «{self._dispositivo}»")
        pastilla_poner("procesando")
        self.listos.put((remuestrear(audio, self._sr), app_activa()))


grabadora = Grabadora()
TRABAJANDO = threading.Event()  # el transcriptor está procesando un dictado
TRABAJANDO_DESDE = [0.0]        # desde cuándo (para que el vigía vea si se trabó)


def libre_para_reiniciar():
    """Seguro reiniciar: nada en cola y nada transcribiéndose."""
    return not (grabando or not grabadora.listos.empty() or TRABAJANDO.is_set())


def soltar_tecla():
    """Deja la tecla en «suelta». Lo usan la grabadora y el vigía cuando el dictado terminó
    por su cuenta o se perdió el evento de soltar fn: si no, el próximo fn no arrancaría."""
    global grabando
    grabando = False


grabando = False
ultimo_press = 0.0
inicio_grabacion = 0.0
TAP = None
KEYCODE, MASCARA = 0, 0


def callback_tap(proxy, tipo, evento, refcon):
    """Corre en el hilo principal con cada tecla modificadora. Nunca puede lanzar una
    excepción: siempre devuelve el evento."""
    try:
        _manejar_tecla(tipo, evento)
    except Exception:
        log_error("el manejo de la tecla")
    return evento


def _manejar_tecla(tipo, evento):
    global grabando, ultimo_press, inicio_grabacion
    if tipo in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
        log("macOS apagó el escucha de teclas; lo vuelvo a encender")
        Quartz.CGEventTapEnable(TAP, True)
        return
    if tipo == Quartz.kCGEventKeyDown:
        # otra tecla mientras se sostiene fn: era un atajo (fn+flecha…), no un dictado
        if grabando and MODO == "mantener":
            grabando = False
            grabadora.cancelar()
        return
    if tipo != Quartz.kCGEventFlagsChanged:
        return
    keycode = Quartz.CGEventGetIntegerValueField(evento, Quartz.kCGKeyboardEventKeycode)
    banderas = Quartz.CGEventGetFlags(evento)
    if DEBUG_TECLAS:
        log(f"[debug] flagsChanged keycode={keycode} flags={banderas:#x}")
    presionada = bool(banderas & MASCARA)

    if keycode != KEYCODE:
        # Otra tecla modificadora. Sus banderas dicen si fn sigue abajo: si se perdió el evento
        # de soltar fn (cambio de escritorio, ventana segura), aquí se corrige.
        if MODO == "mantener" and grabando and not presionada:
            log(f"se perdió el evento de soltar «{TECLA}»; lo doy por suelto")
            grabando = False
            grabadora.detener()
        return

    if MODO == "mantener":
        # grabar mientras la tecla esté presionada
        if presionada and not grabando:
            grabando = True
            pastilla_poner("grabando")
            grabadora.iniciar()
        elif not presionada and grabando:
            grabando = False
            grabadora.detener()
        return

    # doble_tap: dos toques rápidos arrancan (manos libres); un toque detiene
    if not presionada:
        return  # solo cuentan las presiones
    ahora = time.time()
    if grabando:
        if ahora - inicio_grabacion > 0.6:  # ignora rebotes del toque que arrancó
            grabando = False
            log(f"⏹ toque de cierre ({ahora - inicio_grabacion:.1f}s grabados)")
            sonido("Bottle")
            grabadora.detener()
    else:
        delta = ahora - ultimo_press
        if DEBUG_TECLAS:
            log(f"[debug] press de «{TECLA}» Δ={delta:.2f}s (ventana={DOBLE_S:.2f}s)")
        if delta < DOBLE_S:
            grabando = True
            inicio_grabacion = ahora
            log("🎙️ doble toque, grabando…")
            pastilla_poner("grabando")
            grabadora.iniciar()
        ultimo_press = ahora


# ─────────────────────────── transcripción ───────────────────────────

CANDADO_MODELO = threading.Lock()  # mlx no es thread-safe: Whisper y el LLM se turnan


def transcribir(audio):
    import mlx_whisper
    res = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=MODELO,
        language=IDIOMA_ARG,
        initial_prompt=PROMPT,
        condition_on_previous_text=False,   # evita bucles de repetición
        temperature=(0.0, 0.4),             # máx. 2 pasadas; 6 reintentos tardaban ~10s
    )
    return aplicar_diccionario(podar_repeticiones(res.get("text") or ""))


def podar_repeticiones(texto):
    """Whisper entra en bucle al llegar al silencio y repite la última frase.
    Corta esa cola dejando una sola aparición."""
    frases = re.split(r"(?<=[.!?…])\s+", texto.strip())
    if len(frases) > 2:
        salida = [frases[0]]
        for f in frases[1:]:
            clave = re.sub(r"[^\w\s]", "", f.lower()).strip()
            previa = re.sub(r"[^\w\s]", "", salida[-1].lower()).strip()
            if clave and clave == previa:
                continue  # misma frase pegada otra vez: se ignora
            salida.append(f)
        texto = " ".join(salida)
    # misma poda a nivel de palabra repetida ≥4 veces, con o sin coma en medio
    texto = re.sub(r"\b(\w+)([,;]?\s+\1\b){3,}", r"\1", texto, flags=re.IGNORECASE)
    return texto.strip()


def es_alucinacion(texto, segundos):
    """Filtro de cordura: nadie habla a más de ~5 palabras/segundo."""
    palabras = texto.split()
    if len(palabras) > 8 + 5 * segundos:
        return f"{len(palabras)} palabras en {segundos:.1f}s"
    if len(palabras) > 15 and len(set(p.lower() for p in palabras)) / len(palabras) < 0.2:
        return "repetición en bucle"
    return None


def guardar_wav(audio):
    """Guarda el último dictado tal como lo ve Whisper (para diagnóstico)."""
    import wave
    ruta = os.path.join(BASE, "ultimo-dictado.wav")
    datos = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FRECUENCIA)
        w.writeframes(datos.tobytes())


# ─────────────────────────── dictado inteligente ───────────────────────────
# Capa 1 (reglas, instantánea): muletillas obvias y comandos de voz.
# Capa 2 (modelo de lenguaje local): muletillas sutiles, autocorrecciones del
# hablante, puntuación, cifras. Con guardarraíles: si el modelo se pasa de listo,
# se descarta su salida y queda la de las reglas.

LLM = None
_MULETILLAS = re.compile(r"(?i)(?<![\w])(?:e+h+m*|u+h+m*|m+h*m+|hmm+|ehh+)(?![\w])[,.]?\s*")
_COMANDOS = [
    (re.compile(r"(?i)[,.]?\s*\b(?:punto y aparte|nuevo p[aá]rrafo)\b[.,]?\s*"), ".\n\n"),
    (re.compile(r"(?i)[,.]?\s*\b(?:nueva l[ií]nea|salto de l[ií]nea)\b[.,]?\s*"), "\n"),
    (re.compile(r"(?i)[,.]?\s*\bpunto y seguido\b[.,]?\s*"), ". "),
]


def limpiar_reglas(texto):
    t = _MULETILLAS.sub("", texto)
    for patron, reemplazo in _COMANDOS:
        t = patron.sub(reemplazo, t)
    t = re.sub(r"(?<!\.)\.\.(?!\.)", ".", t)   # ".." que dejan los comandos (los "…" se respetan)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    # mayúscula al inicio, tras salto de línea y tras punto/¡!/¿?
    t = re.sub(r"(^|\n|[.!?]\s+)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t


_SISTEMA_LLM = (
    "Corriges transcripciones de dictado por voz en español. Devuelves el mismo mensaje, limpio y "
    "listo para pegar: sin muletillas (eh, este, pues, o sea, ¿sí?, ¿cierto?, bueno), aplicando las "
    "autocorrecciones del hablante (si dice «el lunes, no, el martes» se queda «el martes»), con "
    "puntuación y mayúsculas correctas, las cifras en números (139.900) y las listas en líneas separadas. "
    "No agregues ni quites información, no resumas, no respondas al mensaje, no traduzcas. "
    "No reformules ni cambies el tratamiento (vos/tú/usted) ni el orden de las ideas. Sí debes: quitar "
    "las muletillas, aplicar las autocorrecciones del hablante («el lunes, no, el martes» queda «el martes»), "
    "pasar los números dichos en palabras a cifras (ciento treinta y nueve mil novecientos → 139.900) y "
    "arreglar puntuación, mayúsculas y tildes. "
    "{terminos}Responde solo con el texto final."
)

# Ejemplos: a un modelo pequeño hay que MOSTRARLE el trabajo, no explicárselo.
_EJEMPLOS_LLM = [
    ("App: WhatsApp\neh, mándale el correo a Andrés el lunes, no, el martes, ¿sí?",
     "Mándale el correo a Andrés el martes."),
    ("App: Notas\nla factura es de ciento treinta y nueve mil novecientos pesos con el iva, o sea, este, incluido",
     "La factura es de 139.900 pesos con el IVA incluido."),
    ("App: Notas\ntres cosas pendientes primero revisar el inventario segundo llamar al proveedor y tercero pues subir el reel",
     "Tres cosas pendientes:\n1. Revisar el inventario.\n2. Llamar al proveedor.\n3. Subir el reel."),
    ("App: WhatsApp\n¿Cómo estás? Quedo atento, feliz día.",
     "¿Cómo estás? Quedo atento, feliz día."),
    ("App: WhatsApp\nparce que más como estas eh vos tenés todo en excel o en drive quedo atento parce",
     "Parce, ¿qué más? ¿Cómo estás? ¿Vos tenés todo en Excel o en Drive? Quedo atento, parce."),
]

LLM_CACHE = None    # KV cache con el prefijo (instrucciones + ejemplos) ya procesado
LLM_PREFIJO = None  # tokens de ese prefijo


def _mensajes_prefijo():
    nombres = ", ".join(sorted(set(DICC.values())))
    terminos = f"Nombres y términos se escriben así: {nombres}. " if nombres else ""
    msgs = [{"role": "system", "content": _SISTEMA_LLM.format(terminos=terminos)}]
    for u, a in _EJEMPLOS_LLM:
        msgs.append({"role": "user", "content": u})
        msgs.append({"role": "assistant", "content": a})
    return msgs


def _prellenar_cache():
    """Procesa el prefijo una sola vez; cada dictado solo paga sus propias palabras."""
    global LLM_CACHE, LLM_PREFIJO
    import mlx.core as mx
    from mlx_lm.models.cache import make_prompt_cache
    modelo, tok = LLM
    prefijo = list(tok.apply_chat_template(_mensajes_prefijo(), add_generation_prompt=False))
    cache = make_prompt_cache(modelo)
    for i in range(0, len(prefijo), 512):
        modelo(mx.array(prefijo[i:i + 512])[None], cache=cache)
    mx.eval([c.state for c in cache])
    LLM_CACHE, LLM_PREFIJO = cache, prefijo


def cargar_llm():
    global LLM
    from mlx_lm import load
    t0 = time.time()
    LLM = load(MODELO_LLM)
    try:
        _prellenar_cache()
        extra = f", prefijo de {len(LLM_PREFIJO)} tokens en caché"
    except Exception as e:
        extra = f", sin caché de prefijo ({e})"
    log(f"Modelo de lenguaje listo ({MODELO_LLM.split('/')[-1]}) en {time.time() - t0:.1f}s{extra}")


def _normalizar_salida(s):
    s = s.strip()
    s = re.sub(r"(?is)^(texto (?:corregido|final|limpio)\s*:\s*)", "", s)
    s = re.sub(r"(?i)^app:\s*[^\n]*\n", "", s)
    if len(s) >= 2 and s[0] in "\"'«“`" and s[-1] in "\"'»”`":
        s = s[1:-1].strip()
    return s


def _palabras(t):
    import unicodedata
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")  # sin tildes
    return re.findall(r"[a-zñ]+", t)


def _rechazar(entrada, salida):
    if not salida:
        return "vacío"
    dichas = set(_palabras(entrada))
    fuera = [w for w in _palabras(salida) if w not in dichas]
    if len(fuera) > max(3, 0.10 * max(1, len(_palabras(salida)))):
        return "parafraseó (" + ", ".join(fuera[:5]) + ")"
    r = len(salida) / max(1, len(entrada))
    if r < 0.4 or r > 1.6:
        return f"tamaño {r:.2f}x"
    if salida.count("\n") > entrada.count("\n") + 8:
        return "demasiadas líneas"
    if re.match(r"(?i)^(lo siento|claro[,!]|aquí tienes|por supuesto|como modelo)", salida):
        return "se puso a conversar"
    return None


def limpiar_llm(texto, app):
    from mlx_lm import generate, stream_generate
    from mlx_lm.models.cache import trim_prompt_cache
    modelo, tok = LLM
    msgs = _mensajes_prefijo() + [{"role": "user", "content": f"App: {app or 'desconocida'}\n{texto}"}]
    completo = list(tok.apply_chat_template(msgs, add_generation_prompt=True))
    max_t = min(600, int(len(tok.encode(texto)) * 1.8) + 24)
    if LLM_CACHE is not None and completo[:len(LLM_PREFIJO)] == LLM_PREFIJO:
        sufijo = completo[len(LLM_PREFIJO):]
        salida, ultimo = "", None
        try:
            for r in stream_generate(modelo, tok, prompt=sufijo, max_tokens=max_t, prompt_cache=LLM_CACHE):
                salida += r.text
                ultimo = r
        finally:
            # devolver la caché al estado del prefijo; si algo no cuadra, se rehace
            try:
                trim_prompt_cache(LLM_CACHE, ultimo.prompt_tokens + ultimo.generation_tokens)
                if getattr(LLM_CACHE[0], "offset", len(LLM_PREFIJO)) != len(LLM_PREFIJO):
                    raise ValueError("offset")
            except Exception:
                _prellenar_cache()
        return _normalizar_salida(salida)
    salida = generate(modelo, tok, prompt=completo, max_tokens=max_t, verbose=False)
    return _normalizar_salida(salida)


def inteligente(texto, app=""):
    base = limpiar_reglas(texto)
    if not INTELIGENTE or LLM is None:
        return base
    n = len(base.split())
    if n < 3 or n > MAX_PAL_LLM:
        return base
    t0 = time.time()
    try:
        with CANDADO_MODELO:
            salida = limpiar_llm(base, app)
    except Exception as e:
        log(f"LLM falló ({e}); queda la limpieza por reglas")
        return base
    motivo = _rechazar(base, salida)
    if motivo:
        log(f"LLM descartado ({motivo}) en {time.time() - t0:.1f}s · «{salida[:70]}»")
        return base
    log(f"LLM {time.time() - t0:.1f}s")
    return aplicar_diccionario(salida)


def _cargar_whisper():
    """Carga Whisper. Si falla (caché borrada, GPU ocupada), reintenta en vez de dejar el
    dictado muerto con la pastilla en pantalla."""
    intento = 0
    while True:
        intento += 1
        t0 = time.time()
        try:
            with CANDADO_MODELO:
                transcribir(np.zeros(3200, dtype=np.float32))  # calienta pesos
            log(f"Modelo listo en {time.time() - t0:.1f}s · intento {intento}" if intento > 1
                else f"Modelo listo en {time.time() - t0:.1f}s")
            return
        except Exception:
            log_error(f"la carga de Whisper (intento {intento})")
            if intento == 1:
                notificar("No pude cargar Whisper. Reintento solo; detalle en ~/Library/Logs/dictado.log")
            time.sleep(min(60, 10 * intento))


def transcriptor():
    import mlx.core as mx
    import mlx_whisper  # noqa: F401 — importa mlx aquí para no frenar el arranque
    try:
        # mlx guarda en caché la memoria de la GPU que ya no usa y no la suelta: con los días
        # se acumula. Con tope, el resto vuelve al sistema.
        mx.set_cache_limit(int(CFG.get("mlx_cache_mb", 1024)) * 1024 * 1024)
    except Exception:
        log_error("el tope de memoria de mlx")
    log(f"Cargando modelo {MODELO} …")
    _cargar_whisper()
    if MODO == "doble_tap":
        gesto = f"doble toque de «{TECLA}» para grabar, un toque para terminar"
    else:
        gesto = f"mantén «{TECLA}» y habla"
    log(f"Listo · {gesto}")
    notificar(f"Dictado listo 🎙️ {gesto}")
    if INTELIGENTE:
        try:
            with CANDADO_MODELO:
                cargar_llm()
        except Exception:
            log_error("el modelo de lenguaje (la limpieza queda solo por reglas)")
    while True:
        TRABAJANDO.clear()
        audio, app = grabadora.listos.get()
        TRABAJANDO_DESDE[0] = time.time()
        TRABAJANDO.set()
        try:
            _procesar_dictado(audio, app)
        except Exception:
            log_error("el procesamiento de un dictado")
            sonido("Basso")
            pastilla_poner("error")


def _procesar_dictado(audio, app):
    if CFG.get("guardar_audio"):
        guardar_wav(audio)
    rms = float(np.sqrt(np.mean(audio ** 2)))
    if rms < 0.0015:
        log(f"Solo silencio (rms={rms:.4f}), ignorado")
        sonido("Basso")
        pastilla_poner("error")
        return
    t0 = time.time()
    with CANDADO_MODELO:
        crudo = transcribir(audio)
    if not crudo:
        sonido("Basso")
        pastilla_poner("error")
        return
    segundos = len(audio) / FRECUENCIA
    motivo = es_alucinacion(crudo, segundos)
    if motivo:
        log(f"Alucinación descartada ({motivo}) · «{crudo[:60]}…»")
        sonido("Basso")
        pastilla_poner("error")
        return
    t1 = time.time()
    texto = inteligente(crudo, app)
    t2 = time.time()
    if CFG.get("solo_log"):
        log(f"[solo_log] NO se pegó: «{texto}»")
    else:
        pegar(texto + (" " if ESPACIO_FINAL else ""))
    sonido("Tink")
    pastilla_poner("listo")
    log(f"{segundos:.1f}s de audio → whisper {t1 - t0:.1f}s + limpieza {t2 - t1:.1f}s"
        f" · rms={rms:.3f} · app={app} · «{texto}»"
        + (f" · crudo: «{crudo}»" if texto != crudo else ""))


# ─────────────────────────── el vigía ───────────────────────────
# Revisa cada pocos segundos que todo siga vivo, y lo arregla o reinicia si no.

VIGIA_CADA_S = 3


def vigia():
    tap_avisado = False
    while True:
        time.sleep(VIGIA_CADA_S)
        try:
            ahora = time.time()
            # 1. el escucha de teclas: macOS lo apaga sin avisar tras dormir o con mucha carga
            if TAP is not None and not Quartz.CGEventTapIsEnabled(TAP):
                if not tap_avisado:
                    log("el escucha de teclas estaba apagado; lo vuelvo a encender")
                tap_avisado = True
                Quartz.CGEventTapEnable(TAP, True)
            else:
                tap_avisado = False
            # 2. tecla «presionada» pero la grabadora quieta: se perdió el soltar
            if grabando and grabadora.fase == "esperando" and ahora - grabadora.fase_t > 3:
                if not grabadora._arrancar.is_set():
                    log("la tecla quedó marcada como presionada sin grabar; la suelto")
                    soltar_tecla()
                    pastilla_poner("reposo")
            # 3. el hilo de la grabadora murió: se levanta otro
            if not grabadora.hilo.is_alive():
                log("el hilo de la grabadora murió; arranco uno nuevo")
                grabadora.arrancar_hilo()
            # 4. abrir o cerrar el micrófono pasado de tiempo (con_tope ya lo ataja; esto es red)
            if (grabadora.fase in ("abriendo", "cerrando") and ahora - grabadora.fase_t > 20
                    and not audio_seguro.reiniciando()):
                log(f"la grabadora lleva {ahora - grabadora.fase_t:.0f} s en «{grabadora.fase}»")
                grabadora._audio_trabado(f"atascada en {grabadora.fase}")
            # 5. una transcripción que no termina (dictados de 2 min tardan ~15 s)
            if TRABAJANDO.is_set() and ahora - TRABAJANDO_DESDE[0] > 120 and not audio_seguro.reiniciando():
                log("una transcripción lleva más de 2 min; reinicio el dictado")
                notificar("El dictado se trabó transcribiendo. Se reinicia solo.")
                audio_seguro.reiniciar_app(log, "transcripción trabada")
            # 6. el transcriptor murió
            if (_HILO_TRANSCRIPTOR[0] is not None and not _HILO_TRANSCRIPTOR[0].is_alive()
                    and not audio_seguro.reiniciando()):
                log("el hilo del transcriptor murió; reinicio el dictado")
                audio_seguro.reiniciar_app(log, "transcriptor caído")
        except Exception:
            log_error("el vigía")


_HILO_TRANSCRIPTOR = [None]


# ─────────────────────────── pruebas ───────────────────────────

def modo_prueba(ruta):
    """Transcribe un wav (16 kHz mono int16) sin tocar mic ni teclado. Para QA."""
    import wave
    with wave.open(ruta, "rb") as w:
        sr = w.getframerate()
        datos = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    audio = remuestrear(datos.astype(np.float32) / 32768.0, sr)
    t0 = time.time()
    crudo = transcribir(audio)
    print(f"[whisper {time.time() - t0:.1f}s] {crudo}")
    if INTELIGENTE:
        cargar_llm()
        t0 = time.time()
        print(f"[limpio {time.time() - t0:.1f}s] {inteligente(crudo, 'Notas')}")


def modo_prueba_texto(texto):
    print("reglas :", limpiar_reglas(texto))
    if INTELIGENTE:
        cargar_llm()
        t0 = time.time()
        print(f"limpio : {inteligente(texto, 'Notas')}   [{time.time() - t0:.1f}s]")


# ─────────────────────────── arranque ───────────────────────────

class Vigia(NSObject):
    """Lo que tiene que pasar en el hilo principal."""

    def latido_(self, timer):
        # Vacío a propósito. Python solo atiende señales (el aviso de cierre que manda el
        # lanzador) cuando corre algo en el hilo principal; con la pastilla quieta, nada corría.
        pass

    def desperto_(self, nota):
        # Al despertar, macOS puede apagar el escucha de teclas y cambiar el micrófono.
        log("el Mac despertó: reviso el escucha de teclas y suelto la tecla por si acaso")
        try:
            if TAP is not None:
                Quartz.CGEventTapEnable(TAP, True)
            if grabando:
                soltar_tecla()
                grabadora.detener()
            pastilla_poner("reposo")
            threading.Thread(target=asegurar_volumen_entrada, daemon=True).start()
        except Exception:
            log_error("el despertar")


VIGIA_OBJ = None


def _al_cerrar(signum, frame):
    """El lanzador manda SIGTERM al reiniciar, y macOS al apagar."""
    log(f"me piden cerrar (señal {signum})")
    os._exit(0)


_CERROJO = None


def instancia_unica():
    """Un solo dictado a la vez.

    Dos instancias vivas se pelean la tecla fn, el micrófono y el log: las dos graban,
    las dos pegan y todo se vuelve lento. El cerrojo se suelta solo cuando el proceso muere.
    """
    global _CERROJO
    import fcntl
    ruta = os.path.join(BASE, ".dictado.lock")
    # Abrir sin truncar: si esta instancia no consigue el cerrojo, el pid de la que sí lo
    # tiene debe quedar intacto, porque el lanzador lo lee para saber a quién cerrar.
    fd = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o644)
    _CERROJO = os.fdopen(fd, "r+")
    try:
        fcntl.flock(_CERROJO, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("Ya hay otro dictado corriendo. Este no arranca (mira con: pgrep -fl dictado.py)")
        notificar("El dictado ya estaba abierto")
        raise SystemExit(0)
    _CERROJO.seek(0)
    _CERROJO.truncate()
    _CERROJO.write(str(os.getpid()))
    _CERROJO.flush()


def main():
    instancia_unica()
    global TAP, KEYCODE, MASCARA, PASTILLA
    if TECLA not in TECLAS:
        log(f"Tecla «{TECLA}» no soportada. Opciones: {', '.join(TECLAS)}")
        sys.exit(1)
    KEYCODE, MASCARA = TECLAS[TECLA]

    # una sola instancia
    candado = socket.socket()
    try:
        candado.bind(("127.0.0.1", 48762))
    except OSError:
        log("Ya hay una instancia de Dictado corriendo, salgo.")
        sys.exit(0)

    log(f"Dictado local · tecla: {TECLA} · modo: {MODO} · idioma: {IDIOMA} · whisper: {MODELO}"
        f" · inteligente: {INTELIGENTE} · pastilla: {PASTILLA_ON}")
    confiable = AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    log(f"AXIsProcessTrusted={bool(confiable)} · ejecutable={sys.executable}")

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # sin icono en el Dock

    mascara = Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
    intentos = 0
    while True:
        # Solo escuchar: nunca frena el teclado del usuario aunque el proceso esté ocupado.
        for opcion in (Quartz.kCGEventTapOptionListenOnly, Quartz.kCGEventTapOptionDefault):
            TAP = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap, opcion, mascara,
                callback_tap, None)
            if TAP:
                break
        if TAP:
            break
        intentos += 1
        if intentos == 1:
            log("Falta el permiso de Accesibilidad. Ajustes → Privacidad y seguridad → Accesibilidad → activa «Dictado». Reintento cada 5 s…")
        if intentos == 6:
            notificar("Activa Accesibilidad para Dictado y vuelve a abrir la app")
        time.sleep(5)

    log("Permiso de Accesibilidad OK, escuchando la tecla.")
    threading.Thread(target=asegurar_volumen_entrada, daemon=True).start()
    fuente = Quartz.CFMachPortCreateRunLoopSource(None, TAP, 0)
    Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetMain(), fuente, Quartz.kCFRunLoopCommonModes)
    Quartz.CGEventTapEnable(TAP, True)

    if PASTILLA_ON:
        PASTILLA = Pastilla.alloc().init()
        PASTILLA.montar()
        log("Pastilla en pantalla (abajo al centro).")

    global VIGIA_OBJ
    VIGIA_OBJ = Vigia.alloc().init()
    latido = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1.0, VIGIA_OBJ, "latido:", None, True)
    NSRunLoop.mainRunLoop().addTimer_forMode_(latido, NSRunLoopCommonModes)
    NSWorkspace.sharedWorkspace().notificationCenter().addObserver_selector_name_object_(
        VIGIA_OBJ, "desperto:", "NSWorkspaceDidWakeNotification", None)
    signal.signal(signal.SIGTERM, _al_cerrar)
    signal.signal(signal.SIGINT, _al_cerrar)

    h = threading.Thread(target=transcriptor, daemon=True, name="transcriptor")
    h.start()
    _HILO_TRANSCRIPTOR[0] = h
    threading.Thread(target=vigia, daemon=True, name="vigia").start()
    app.run()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--probar":
        modo_prueba(sys.argv[2])
    elif len(sys.argv) >= 3 and sys.argv[1] == "--probar-texto":
        modo_prueba_texto(" ".join(sys.argv[2:]))
    else:
        main()
