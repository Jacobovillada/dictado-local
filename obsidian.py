# -*- coding: utf-8 -*-
"""Conexión con Obsidian: cada dictado queda en una nota por día dentro de tu bóveda.

La nota es Diario/AAAA-MM-DD.md (la carpeta se cambia en config.json). Cada dictado se agrega
al final con la hora, la app donde lo pegaste, lo que quedó escrito y, plegado, lo que dijiste
de verdad. Nunca se reescribe lo anterior: si editas la nota a mano, tus cambios se quedan.

Antes de guardar pasan dos filtros:
- Alucinaciones: lo que Whisper inventó no se guarda (ni se pega).
- Credenciales: llaves de API, tokens o contraseñas dictadas se tapan con [credencial omitida].
Tampoco se guarda nada dictado en gestores de contraseñas (lista en config.json).

Regla de la casa: esto jamás puede tumbar el dictado. Corre en un hilo aparte y, si algo
falla (bóveda movida, disco lleno, sincronización bloqueando el archivo), lo anota en el
registro y el dictado sigue.
"""

import os
import queue
import threading
import unicodedata
from datetime import datetime

import limpieza


class Diario:
    def __init__(self, cfg, log=print):
        self.log = log
        self.boveda = os.path.expanduser((cfg.get("obsidian_boveda") or "").strip())
        self.carpeta = cfg.get("obsidian_carpeta") or "Diario"
        self.excluidas = set(a.lower() for a in (cfg.get("obsidian_apps_excluidas") or []))
        self.activo = bool(self.boveda)
        self._cola = queue.Queue()
        self._hilo = None
        self._avisado = False

    def iniciar(self):
        if not self.activo:
            return False
        if not os.path.isdir(self.boveda):
            self.log("Obsidian: no encuentro la bóveda «%s». Revisa obsidian_boveda en config.json."
                     % self.boveda)
            self.activo = False
            return False
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="obsidian")
        self._hilo.start()
        self.log("Obsidian: guardando cada dictado en %s" % os.path.join(self.boveda, self.carpeta))
        return True

    # ── lo que llama el dictado ──
    def registrar(self, crudo, texto, app="", segundos=0.0, volumen=1.0):
        """Encola un dictado y vuelve de inmediato. Devuelve True si lo va a guardar."""
        try:
            if not self.activo:
                return False
            app = "".join(c for c in (app or "") if unicodedata.category(c) != "Cf").strip()
            if any(ex in app.lower() for ex in self.excluidas if ex):
                return False
            texto = (texto or "").strip()
            crudo = (crudo or "").strip()
            if not texto:
                return False
            if limpieza.es_alucinacion(crudo or texto, segundos, volumen):
                return False
            texto, n1 = limpieza.ocultar_credenciales(texto)
            crudo, n2 = limpieza.ocultar_credenciales(crudo)
            if n1 or n2:
                self.log("Obsidian: tapé %d credencial(es) antes de guardar" % (n1 + n2))
            registro = {
                "momento": datetime.now(),
                "app": app,
                "seg": float(segundos or 0),
                "texto": unicodedata.normalize("NFC", texto),
                "crudo": unicodedata.normalize("NFC", crudo),
            }
            if self._hilo is None:
                self._escribir(registro)   # sin hilo (pruebas): directo
            else:
                self._cola.put(registro)
            return True
        except Exception as e:
            self.log("Obsidian: no pude registrar el dictado (%s)" % e)
            return False

    # ── escritura ──
    def ruta_nota(self, momento):
        return os.path.join(self.boveda, self.carpeta, momento.strftime("%Y-%m-%d") + ".md")

    @staticmethod
    def encabezado(dia):
        return "---\ntags: [dictado]\nfecha: %s\n---\n\n# Dictado del %s\n" % (dia, dia)

    @staticmethod
    def bloque(r):
        partes = ["", "## %s · %s · %.0f s" % (r["momento"].strftime("%H:%M"), r["app"] or "?", r["seg"]),
                  "", r["texto"], ""]
        if r["crudo"] and r["crudo"] != r["texto"]:
            partes.append("> [!quote]- Lo que dije")
            partes += ["> " + linea for linea in r["crudo"].split("\n")]
            partes.append("")
        return "\n".join(partes)

    def _escribir(self, r):
        ruta = self.ruta_nota(r["momento"])
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        nueva = not os.path.exists(ruta)
        with open(ruta, "a", encoding="utf-8") as f:
            if nueva:
                f.write(self.encabezado(r["momento"].strftime("%Y-%m-%d")))
            f.write(self.bloque(r))

    def _bucle(self):
        while True:
            r = self._cola.get()
            try:
                self._escribir(r)
                self._avisado = False
            except Exception as e:
                if not self._avisado:
                    self.log("Obsidian: no pude escribir la nota (%s). El dictado sigue normal." % e)
                    self._avisado = True
