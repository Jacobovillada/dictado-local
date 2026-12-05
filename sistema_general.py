# -*- coding: utf-8 -*-
"""Lo que en Windows y Linux depende del sistema: la tecla, el pegado, la pastilla y sonidos.

- Tecla: pynput escucha el teclado de todo el sistema. En Linux necesita una sesión X11
  (en Wayland las apps no pueden escuchar teclas globales; ver README).
- Pegado: pone el texto en el portapapeles, simula Ctrl+V y devuelve lo que había antes.
- Pastilla: una ventanita de tkinter abajo al centro, siempre encima.
"""

import math
import threading
import subprocess
import time

from config import ES_LINUX, ES_WINDOWS

SONIDOS_WINDOWS = {"inicio": 0x00000040, "listo": 0x00000000, "error": 0x00000010}


def tk_seguro():
    """True si se puede abrir una ventana de tkinter sin riesgo.

    Un Tcl/Tk viejo (el 8.5 del Python que trae macOS, por ejemplo) no avisa con un error que se
    pueda atrapar: aborta el proceso entero al crear la ventana. Por eso se revisa la versión
    antes, que se lee sin abrir nada. En Mac la pastilla es de AppKit y tkinter no se usa.
    """
    import platform
    if platform.system() == "Darwin":
        return False
    try:
        import tkinter
        return float(tkinter.TkVersion) >= 8.6
    except Exception:
        return False


def _tecla_pynput(nombre):
    from pynput import keyboard
    nombre = (nombre or "").lower()
    if hasattr(keyboard.Key, nombre):
        return getattr(keyboard.Key, nombre)
    raise SystemExit("Tecla «%s» no disponible. Ejemplos: ctrl_r, alt_r, shift_r, f8, f9, "
                     "scroll_lock, pause, menu" % nombre)


class Sistema:
    def __init__(self, cfg, log=print):
        import os
        self._ultimo_cuadro = {}
        if ES_LINUX and os.environ.get("XDG_SESSION_TYPE") == "wayland":
            self.log = log
            self.notificar("Tu sesión es Wayland: la tecla del dictado no funciona ahí. Entra con una sesión Xorg.")
        self.cfg = cfg
        self.log = log
        self.tecla = _tecla_pynput(cfg["tecla"])
        self._estado = "reposo"
        self._t_estado = time.time()
        self._pegando_hasta = 0.0
        self._controlador = None

    # ── utilidades ──
    def sonido(self, tipo):
        if not self.cfg.get("sonidos", True):
            return
        try:
            if ES_WINDOWS:
                import winsound
                winsound.MessageBeep(SONIDOS_WINDOWS.get(tipo, 0))
            elif ES_LINUX:
                archivo = {"inicio": "message", "listo": "complete", "error": "dialog-warning"}.get(tipo)
                ruta = "/usr/share/sounds/freedesktop/stereo/%s.oga" % archivo
                subprocess.Popen(["paplay", ruta], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def notificar(self, msg):
        self.log("AVISO: " + msg)
        h = None
        if ES_WINDOWS:
            # un cuadro siempre encima molesta: el mismo aviso sale como mucho una vez cada 30 s
            ahora = time.monotonic()
            if self._ultimo_cuadro.get(msg, -1e9) > ahora - 30:
                return None
            self._ultimo_cuadro[msg] = ahora
            # pythonw no tiene consola: un cuadro que se cierra solo a los 5 s es lo único que la persona ve
            def cuadro():
                try:
                    import ctypes
                    u = ctypes.windll.user32
                    if hasattr(u, "MessageBoxTimeoutW"):
                        u.MessageBoxTimeoutW(0, msg, "Dictado local", 0x40040, 0, 5000)
                    else:
                        u.MessageBoxW(0, msg, "Dictado local", 0x40040)
                except Exception:
                    pass
            h = threading.Thread(target=cuadro, daemon=True)
            h.start()
        if ES_LINUX:
            try:
                subprocess.Popen(["notify-send", "Dictado", msg],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
        return h

    def app_activa(self):
        try:
            if ES_WINDOWS:
                import ctypes
                from ctypes import wintypes
                user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
                hwnd = user32.GetForegroundWindow()
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
                if h:
                    buf = ctypes.create_unicode_buffer(512)
                    n = wintypes.DWORD(512)
                    ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
                    kernel32.CloseHandle(h)
                    if ok:
                        return buf.value.replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]
                return ""
            r = subprocess.run(["xdotool", "getactivewindow", "getwindowclassname"],
                               capture_output=True, text=True, timeout=1)
            return r.stdout.strip()
        except Exception:
            return ""

    # ── pegar ──
    def _atajo_pegar(self):
        from pynput.keyboard import Key, KeyCode
        teclas = []
        for parte in (self.cfg.get("atajo_pegar") or "ctrl+v").lower().split("+"):
            parte = parte.strip()
            teclas.append(getattr(Key, parte) if hasattr(Key, parte) else KeyCode.from_char(parte))
        return teclas

    def pegar(self, texto):
        import pyperclip
        from pynput.keyboard import Controller
        if self._controlador is None:
            self._controlador = Controller()
        previo = None
        if self.cfg.get("restaurar_portapapeles", True):
            try:
                previo = pyperclip.paste()
            except Exception:
                previo = None
        pyperclip.copy(texto)
        time.sleep(0.06)
        teclas = self._atajo_pegar()
        # El Ctrl+V simulado llega al mismo escucha de teclas: sin esta marca contaba como
        # "otra tecla" y cancelaba el dictado que estuvieras grabando en ese momento.
        self._pegando_hasta = time.time() + 5
        try:
            for t in teclas:
                self._controlador.press(t)
            for t in reversed(teclas):
                self._controlador.release(t)
        finally:
            self._pegando_hasta = time.time() + 0.3   # los eventos llegan con un poco de retraso
        if previo:
            time.sleep(0.6)
            try:
                if pyperclip.paste() == texto:  # nadie copió otra cosa mientras tanto
                    pyperclip.copy(previo)
            except Exception:
                pass

    # ── pastilla ──
    def pastilla(self, estado):
        self._estado = estado
        self._t_estado = time.time()

    def tiene_accesibilidad(self, pedir=False):
        return True

    # ── bucle principal ──
    def correr(self, al_presionar, al_soltar, al_otra_tecla, nivel):
        from pynput import keyboard
        estado = {"abajo": False}

        def presion(k):
            try:
                if k != self.tecla and time.time() < self._pegando_hasta:
                    return   # la tecla la escribió el propio dictado al pegar
                if k == self.tecla:
                    if not estado["abajo"]:      # Windows repite el evento mientras la sostienes
                        estado["abajo"] = True
                        al_presionar()
                elif estado["abajo"]:
                    al_otra_tecla()
            except Exception as e:
                self.log("ERROR en la tecla: %r" % e)

        def suelta(k):
            try:
                if k == self.tecla and estado["abajo"]:
                    estado["abajo"] = False
                    al_soltar()
            except Exception as e:
                self.log("ERROR en la tecla: %r" % e)

        escucha = keyboard.Listener(on_press=presion, on_release=suelta)
        escucha.daemon = True
        escucha.start()
        if self.cfg.get("pastilla", True) and not tk_seguro():
            self.log("Tu Python no tiene un Tk 8.6 o más nuevo: sigo sin la pastilla.")
        elif self.cfg.get("pastilla", True):
            try:
                self._pastilla_tk(nivel)
                return
            except Exception as e:
                self.log("No pude mostrar la pastilla (%r). El dictado sigue sin ella." % e)
        while escucha.is_alive():
            escucha.join(1.0)

    def _pastilla_tk(self, nivel):
        if not tk_seguro():
            raise RuntimeError("Tk viejo o ausente")
        import tkinter as tk

        FONDO = "#010203"           # color que Windows vuelve transparente
        W, H = 180, 48
        raiz = tk.Tk()
        raiz.overrideredirect(True)
        raiz.attributes("-topmost", True)
        if ES_WINDOWS:
            raiz.attributes("-transparentcolor", FONDO)
        else:
            try:
                raiz.attributes("-alpha", 0.92)
            except Exception:
                pass
        x = (raiz.winfo_screenwidth() - W) // 2
        y = raiz.winfo_screenheight() - H - 56   # encima de la barra de tareas
        raiz.geometry("%dx%d+%d+%d" % (W, H, x, y))
        lienzo = tk.Canvas(raiz, width=W, height=H, bg=FONDO if ES_WINDOWS else "#080808",
                           highlightthickness=0, bd=0)
        lienzo.pack()
        if ES_WINDOWS:
            self._transparente_a_clics(raiz)

        barras = [0.0] * 16
        fase = [0.0]

        def pildora(x0, y0, x1, y1, color):
            r = (y1 - y0) / 2.0
            lienzo.create_oval(x0, y0, x0 + 2 * r, y1, fill=color, outline=color)
            lienzo.create_oval(x1 - 2 * r, y0, x1, y1, fill=color, outline=color)
            lienzo.create_rectangle(x0 + r, y0, x1 - r, y1, fill=color, outline=color)

        def dibujar():
            lienzo.delete("all")
            e = self._estado
            if e in ("listo", "error") and time.time() - self._t_estado > 0.8:
                e = self._estado = "reposo"
            if e == "reposo":
                w, h = 44, 8
            else:
                w, h = 156, 34
            x0, y0 = (W - w) / 2.0, H - h - 6
            # colores de Parches: negro #080808, borde lima de 1 px mientras trabaja, hueso #f0f0e0
            borde = {"reposo": "#2a2a24", "error": "#7a2f2a"}.get(e, "#a8e028")
            pildora(x0, y0, x0 + w, y0 + h, borde)
            pildora(x0 + 1, y0 + 1, x0 + w - 1, y0 + h - 1, "#080808")
            cy = y0 + h / 2.0
            if e == "reposo":
                cx = x0 + w / 2.0   # el punto lima de «parches.»
                lienzo.create_oval(cx - 1.6, cy - 1.6, cx + 1.6, cy + 1.6, fill="#a8e028", outline="")
            elif e == "grabando":
                barras.pop(0)
                barras.append(max(barras[-1] * 0.55, nivel()))
                lienzo.create_oval(x0 + 12, cy - 4.5, x0 + 21, cy + 4.5, fill="#c2f050", outline="")
                paso = (w - 50.0) / len(barras)
                for i, lvl in enumerate(barras):
                    peso = 0.55 + 0.45 * math.sin(math.pi * (i + 0.5) / len(barras))
                    bh = max(3.0, 3.0 + lvl * peso * (h - 13.0))
                    bx = x0 + 33 + i * paso + paso / 2.0
                    lienzo.create_line(bx, cy - bh / 2, bx, cy + bh / 2, fill="#f0f0e0", width=3, capstyle="round")
            elif e == "procesando":
                fase[0] += 0.28
                for i in range(3):
                    a = 0.35 + 0.65 * max(0.0, math.sin(fase[0] * 0.5 - i * 0.9))
                    # verde lima #a8e028 que late (tkinter no tiene transparencia: se oscurece)
                    color = "#%02x%02x%02x" % (int(0xa8 * a), int(0xe0 * a), int(0x28 * a))
                    cx = x0 + w / 2.0 + (i - 1) * 14
                    lienzo.create_oval(cx - 3.5, cy - 3.5, cx + 3.5, cy + 3.5, fill=color, outline="")
            elif e == "listo":
                cx = x0 + w / 2.0
                lienzo.create_line(cx - 6, cy, cx - 1.5, cy + 4.2, cx + 6, cy - 4.5,
                                   fill="#a8e028", width=2.4, capstyle="round")
            elif e == "error":
                cx = x0 + w / 2.0
                lienzo.create_line(cx - 4, cy - 4, cx + 4, cy + 4, fill="#f2544a", width=2.4)
                lienzo.create_line(cx - 4, cy + 4, cx + 4, cy - 4, fill="#f2544a", width=2.4)
            raiz.after(33 if e != "reposo" else 150, dibujar)

        dibujar()
        raiz.mainloop()

    @staticmethod
    def _transparente_a_clics(raiz):
        """Windows: que los clics pasen a lo que hay debajo y que no robe el foco."""
        try:
            import ctypes
            raiz.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(raiz.winfo_id())
            GWL_EXSTYLE = -20
            estilo = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            estilo |= 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, estilo)
        except Exception:
            pass
