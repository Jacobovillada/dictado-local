# -*- coding: utf-8 -*-
"""Lo que en macOS depende del sistema: la tecla, el pegado, la pastilla, sonidos y avisos.

La tecla se escucha con un "event tap" de Quartz, que sí ve fn (pynput no la ve bien en Mac).
Por eso hace falta el permiso de Accesibilidad. El tap es de solo escucha: nunca frena tu
teclado aunque el dictado esté ocupado.
"""

import math
import subprocess
import threading
import time

import objc
import Quartz
from AppKit import (
    NSGradient,
    NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSBezierPath,
    NSColor, NSGraphicsContext, NSPasteboard, NSPasteboardItem, NSPasteboardTypeString, NSScreen,
    NSShadow, NSView, NSWindow, NSWindowStyleMaskBorderless, NSWorkspace,
)
from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
from Foundation import NSMakeRect, NSObject, NSRunLoop, NSRunLoopCommonModes, NSTimer

KEY_V = 9
MARCA_PROPIA = 0x44494354  # va en las teclas que simula el dictado, para no confundirlas con las tuyas

# tecla → (keycode del evento flagsChanged, bandera que se enciende)
TECLAS = {
    "fn":     (63, Quartz.kCGEventFlagMaskSecondaryFn),
    "cmd_r":  (54, Quartz.kCGEventFlagMaskCommand),
    "alt_r":  (61, Quartz.kCGEventFlagMaskAlternate),
    "ctrl_r": (62, Quartz.kCGEventFlagMaskControl),
    "shift_r": (60, Quartz.kCGEventFlagMaskShift),
}

SONIDOS = {"inicio": "Pop", "listo": "Tink", "error": "Basso"}


class Sistema:
    def __init__(self, cfg, log=print):
        self.cfg = cfg
        self.log = log
        self.tap = None
        self.pastilla_obj = None
        self.nivel = lambda: 0.0
        if cfg["tecla"] not in TECLAS:
            raise SystemExit("Tecla «%s» no disponible en Mac. Opciones: %s"
                             % (cfg["tecla"], ", ".join(TECLAS)))
        self.keycode, self.mascara = TECLAS[cfg["tecla"]]

    # ── utilidades ──
    def sonido(self, tipo):
        if not self.cfg.get("sonidos", True):
            return
        nombre = SONIDOS.get(tipo)
        if nombre:
            subprocess.Popen(["afplay", "-v", "0.4", "/System/Library/Sounds/%s.aiff" % nombre],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def notificar(self, msg):
        msg = msg.replace('"', "'").replace("\\", "")

        def correr():
            try:
                subprocess.run(["osascript", "-e", 'display notification "%s" with title "Dictado"' % msg],
                               capture_output=True, timeout=10)
            except Exception:
                pass
        h = threading.Thread(target=correr, daemon=True)
        h.start()
        return h

    def app_activa(self):
        try:
            a = NSWorkspace.sharedWorkspace().frontmostApplication()
            return str(a.localizedName()) if a else ""
        except Exception:
            return ""

    # ── pegar ──
    def _foto_portapapeles(self):
        """Todo lo que hay en el portapapeles (texto, imagen, archivos), para devolverlo después."""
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

    def _poner_portapapeles(self, texto=None, items=None):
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

    def _cmd_v(self):
        for abajo in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, KEY_V, abajo)
            Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MARCA_PROPIA)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.01)

    def pegar(self, texto):
        previo = None
        if self.cfg.get("restaurar_portapapeles", True):
            try:
                previo = self._foto_portapapeles()
            except Exception:
                previo = None
        cuenta = self._poner_portapapeles(texto=texto)
        if not self.tiene_accesibilidad():
            # sin permiso el ⌘V no llega: el texto se queda copiado para que no se pierda
            self.notificar("Falta el permiso de Accesibilidad. El texto quedó copiado: pégalo con ⌘V")
            return False
        time.sleep(0.06)
        self._cmd_v()
        if previo:
            time.sleep(0.6)  # apps lentas (Electron) leen el portapapeles tarde
            if NSPasteboard.generalPasteboard().changeCount() == cuenta:  # nadie copió otra cosa
                self._poner_portapapeles(items=previo)

    # ── pastilla ──
    def pastilla(self, estado):
        if self.pastilla_obj is not None:
            self.pastilla_obj.performSelectorOnMainThread_withObject_waitUntilDone_("setEstado:", estado, False)

    # ── permisos ──
    def tiene_accesibilidad(self, pedir=False):
        return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: pedir}))

    # ── bucle principal ──
    def correr(self, al_presionar, al_soltar, al_otra_tecla, nivel):
        """Bloquea el hilo principal. Llama al_presionar/al_soltar con la tecla del dictado y
        al_otra_tecla cuando tocas cualquier otra tecla."""
        self.nivel = nivel
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # sin icono en el Dock

        estado = {"abajo": False}

        def callback(proxy, tipo, evento, refcon):
            try:
                if tipo in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                    Quartz.CGEventTapEnable(self.tap, True)
                    return evento
                if tipo == Quartz.kCGEventKeyDown:
                    if Quartz.CGEventGetIntegerValueField(evento, Quartz.kCGEventSourceUserData) != MARCA_PROPIA:
                        al_otra_tecla()
                    return evento
                if tipo != Quartz.kCGEventFlagsChanged:
                    return evento
                keycode = Quartz.CGEventGetIntegerValueField(evento, Quartz.kCGKeyboardEventKeycode)
                abajo = bool(Quartz.CGEventGetFlags(evento) & self.mascara)
                if keycode != self.keycode:
                    # otra modificadora: sus banderas dicen si nuestra tecla sigue abajo
                    # (si se perdió el evento de soltar, aquí se corrige)
                    if estado["abajo"] and not abajo:
                        estado["abajo"] = False
                        al_soltar()
                    elif estado["abajo"]:
                        al_otra_tecla()
                    return evento
                if abajo and not estado["abajo"]:
                    estado["abajo"] = True
                    al_presionar()
                elif not abajo and estado["abajo"]:
                    estado["abajo"] = False
                    al_soltar()
            except Exception as e:
                self.log("ERROR en la tecla: %r" % e)
            return evento

        mascara = (Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged)
                   | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown))
        avisado = False
        while True:
            self.tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionListenOnly, mascara, callback, None)
            # escuchar la tecla no basta: para pegar hace falta Accesibilidad (el tap también se crea
            # solo con "Monitoreo de entrada", y entonces grabaría sin poder pegar)
            if self.tap and self.tiene_accesibilidad():
                break
            if self.tap:
                Quartz.CFMachPortInvalidate(self.tap)
                self.tap = None
            if not avisado:
                self.tiene_accesibilidad(pedir=True)
                # sin ventana ni ícono, lo único visible es Ajustes abierto en el lugar exacto
                subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.log("Falta el permiso de Accesibilidad. Ajustes del Sistema → Privacidad y "
                         "seguridad → Accesibilidad → activa la app que corre el dictado. Reintento cada 5 s…")
                self.notificar("Dale permiso de Accesibilidad al dictado")
                avisado = True
            time.sleep(5)
        fuente = Quartz.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetMain(), fuente, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self.tap, True)

        if self.cfg.get("pastilla", True):
            self.pastilla_obj = Pastilla.alloc().init()
            self.pastilla_obj.nivel = nivel
            self.pastilla_obj.montar()

        # vigía: macOS apaga el tap sin avisar tras dormir o con mucha carga
        self._vigia = Vigia.alloc().init()
        self._vigia.sistema = self
        NSRunLoop.mainRunLoop().addTimer_forMode_(
            NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(3.0, self._vigia, "latido:", None, True),
            NSRunLoopCommonModes)
        app.run()


class Vigia(NSObject):
    def latido_(self, timer):
        s = self.sistema
        if s.tap is not None and not Quartz.CGEventTapIsEnabled(s.tap):
            s.log("el escucha de teclas estaba apagado; lo vuelvo a encender")
            Quartz.CGEventTapEnable(s.tap, True)


# ─────────────────────────── la pastilla ───────────────────────────
# Ventana sin bordes abajo al centro, siempre encima, en todos los escritorios y transparente
# a los clics. Reposo: chica. Grabando: se estira y muestra tu voz. Procesando: tres puntos.
# Listo: un chulo verde. Error: una equis roja.

N_BARRAS = 16
ANCHO_REPOSO, ALTO_REPOSO = 44.0, 8.0
ANCHO_ACTIVO, ALTO_ACTIVO = 156.0, 34.0
VENTANA_W, VENTANA_H = 240.0, 72.0
MARGEN = 8.0
# Colores de Parches de IA: negro #080808 con el glow cálido #262312, lima #a8e028 como único
# acento (con su versión brillante #c2f050) y hueso #f0f0e0 en vez de blanco. El rojo queda solo
# para el error, porque ahí avisa algo.
NEGRO = (0.031, 0.031, 0.031)
GLOW = (0.149, 0.137, 0.071)
ACENTO = (0.659, 0.878, 0.157)
LIMA_BRILLANTE = (0.761, 0.941, 0.314)
HUESO = (0.941, 0.941, 0.878)
VERDE = ACENTO
ROJO = (0.95, 0.33, 0.28)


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
        W = self.bounds().size.width
        w, h = c.ancho, c.alto
        x, y = (W - w) / 2.0, MARGEN
        camino = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), h / 2.0, h / 2.0)
        grande = w > ANCHO_ACTIVO * 0.7
        col = NSColor.colorWithCalibratedRed_green_blue_alpha_

        NSGraphicsContext.saveGraphicsState()
        sombra = NSShadow.alloc().init()
        sombra.setShadowColor_(col(0, 0, 0, 0.45 if grande else 0.3))
        sombra.setShadowBlurRadius_(12.0)
        sombra.setShadowOffset_((0, -2))
        sombra.set()
        col(*NEGRO, 0.86 if c.estado == "reposo" else 0.96).set()
        camino.fill()
        NSGraphicsContext.restoreGraphicsState()
        if grande:
            # el glow cálido de Parches, desde arriba y detrás del contenido
            NSGradient.alloc().initWithStartingColor_endingColor_(
                col(*NEGRO, 0.0), col(*GLOW, 0.9)).drawInBezierPath_angle_(camino, 90.0)

        # contenedor de línea fina: borde lima de 1 px mientras trabaja, apenas visible en reposo
        borde = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x + 0.5, y + 0.5, w - 1, h - 1), (h - 1) / 2.0, (h - 1) / 2.0)
        borde.setLineWidth_(1.0)
        if c.estado == "error":
            col(*ROJO, 0.55).set()
        elif c.estado != "reposo":
            col(*ACENTO, 0.85).set()
        else:
            col(*HUESO, 0.12).set()
        borde.stroke()

        if not grande:
            # en reposo, el punto lima de «parches.»
            col(*ACENTO, 0.9).set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + w / 2.0 - 1.6, y + h / 2.0 - 1.6, 3.2, 3.2)).fill()
            return
        if c.estado == "grabando":
            # punto lima de grabación que late, y barras hueso con tu nivel de voz
            rc, rcy = x + 17.0, y + h / 2.0
            pulso = 0.5 + 0.5 * math.sin(c.fase * 0.7)
            col(*ACENTO, 0.22 * pulso).set()
            halo = 6.0 + 2.5 * pulso
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(rc - halo, rcy - halo, 2 * halo, 2 * halo)).fill()
            col(*LIMA_BRILLANTE, 1.0).set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(rc - 4.5, rcy - 4.5, 9.0, 9.0)).fill()
            n = len(c.barras)
            paso = (w - 50.0) / n
            bw = min(3.0, paso * 0.5)
            col(*HUESO, 0.95).set()
            for i, lvl in enumerate(c.barras):
                peso = 0.55 + 0.45 * math.sin(math.pi * (i + 0.5) / n)
                bh = max(3.0, 3.0 + lvl * peso * (h - 13.0))
                bx = x + 33.0 + i * paso + (paso - bw) / 2.0
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(bx, y + (h - bh) / 2.0, bw, bh), bw / 2.0, bw / 2.0).fill()
        elif c.estado == "procesando":
            for i in range(3):
                a = 0.35 + 0.65 * max(0.0, math.sin(c.fase * 0.5 - i * 0.9))
                col(*ACENTO, a).set()
                cx = x + w / 2.0 + (i - 1) * 14.0
                NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - 3.5, y + h / 2.0 - 3.5, 7.0, 7.0)).fill()
        elif c.estado in ("listo", "error"):
            a = max(0.0, 1.0 - (time.time() - c.t_estado) / 0.8)
            cx, cy, r = x + w / 2.0, y + h / 2.0, 6.0
            trazo = NSBezierPath.bezierPath()
            trazo.setLineWidth_(2.4)
            trazo.setLineCapStyle_(1)
            if c.estado == "listo":
                col(*VERDE, a).set()
                trazo.moveToPoint_((cx - r, cy))
                trazo.lineToPoint_((cx - r * 0.25, cy - r * 0.7))
                trazo.lineToPoint_((cx + r, cy + r * 0.75))
            else:
                col(*ROJO, a).set()
                trazo.moveToPoint_((cx - r * 0.7, cy - r * 0.7))
                trazo.lineToPoint_((cx + r * 0.7, cy + r * 0.7))
                trazo.moveToPoint_((cx - r * 0.7, cy + r * 0.7))
                trazo.lineToPoint_((cx + r * 0.7, cy - r * 0.7))
            trazo.stroke()


class Pastilla(NSObject):
    def init(self):
        self = objc.super(Pastilla, self).init()
        if self is None:
            return None
        self.estado = "reposo"
        self.t_estado = time.time()
        self.ancho, self.alto = ANCHO_REPOSO, ALTO_REPOSO
        self.barras = [0.0] * N_BARRAS
        self.fase = 0.0
        self.timer = None
        self.nivel = lambda: 0.0
        return self

    def montar(self):
        v = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, VENTANA_W, VENTANA_H), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        v.setOpaque_(False)
        v.setBackgroundColor_(NSColor.clearColor())
        v.setHasShadow_(False)
        v.setLevel_(101)                 # encima del Dock y de todo lo normal
        v.setIgnoresMouseEvents_(True)   # los clics pasan a lo que haya debajo
        v.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 8) | (1 << 6))
        self.vista = VistaPastilla.alloc().initWithFrame_(NSMakeRect(0, 0, VENTANA_W, VENTANA_H))
        self.vista.ctrl = self
        v.setContentView_(self.vista)
        p = NSScreen.screens()[0].frame()
        v.setFrameOrigin_((p.origin.x + (p.size.width - VENTANA_W) / 2.0, p.origin.y))
        v.orderFrontRegardless()
        self.ventana = v
        self.animar()

    def animar(self):
        # el reloj corre solo mientras algo se mueve: en reposo, cero gasto de procesador
        if self.timer is None:
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0 / 30.0, self, "tick:", None, True)
            NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

    def setEstado_(self, estado):
        self.estado = str(estado)
        self.t_estado = time.time()
        if self.estado == "grabando":
            self.barras = [0.0] * N_BARRAS
        self.vista.setNeedsDisplay_(True)
        self.animar()

    def tick_(self, timer):
        activo = self.estado != "reposo"
        ow, oh = (ANCHO_ACTIVO, ALTO_ACTIVO) if activo else (ANCHO_REPOSO, ALTO_REPOSO)
        moviendo = abs(ow - self.ancho) > 0.4 or abs(oh - self.alto) > 0.4
        self.ancho += (ow - self.ancho) * 0.32
        self.alto += (oh - self.alto) * 0.32
        if self.estado == "grabando":
            self.barras = self.barras[1:] + [max(self.barras[-1] * 0.55, self.nivel())]
        if self.estado in ("listo", "error") and time.time() - self.t_estado > 0.8:
            self.estado = "reposo"
        self.fase += 0.28
        self.vista.setNeedsDisplay_(True)
        if not activo and not moviendo:
            self.ancho, self.alto = ow, oh
            timer.invalidate()
            self.timer = None
