# -*- coding: utf-8 -*-
"""Pruebas sin modelos, sin micrófono y sin teclado. Corren igual en Mac, Windows y Linux:

    python -m unittest discover pruebas
"""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import limpieza  # noqa: E402
import obsidian  # noqa: E402


class Filtros(unittest.TestCase):
    def test_demasiadas_palabras_para_el_tiempo(self):
        texto = " ".join(["palabra"] * 30)
        self.assertIsNotNone(limpieza.es_alucinacion(texto, 2.0))       # tope: 8 + 5*2 = 18

    def test_habla_normal_pasa(self):
        self.assertIsNone(limpieza.es_alucinacion("Mándale el informe a Laura el martes.", 2.5))

    def test_bucle(self):
        texto = " ".join(["sí", "no"] * 10)
        self.assertEqual(limpieza.es_alucinacion(texto, 30.0), "repetición en bucle")

    def test_frase_fantasma_solo_con_audio_mudo(self):
        self.assertIsNotNone(limpieza.es_alucinacion("Gracias por ver el video.", 3.0, volumen=0.005))
        self.assertIsNone(limpieza.es_alucinacion("Gracias por ver el video.", 3.0, volumen=0.1))

    def test_podar_repeticiones(self):
        t = limpieza.podar_repeticiones("Hola. Nos vemos mañana. Nos vemos mañana. Nos vemos mañana.")
        self.assertEqual(t, "Hola. Nos vemos mañana.")
        self.assertEqual(limpieza.podar_repeticiones("no no no no no"), "no")

    def test_credenciales(self):
        casos = [
            "mi llave es sk-ant-api03-abcdefghijklmnopqrstuvwx",
            "el token ghp_abcdefghijklmnopqrstuvwxyz0123",
            "la contraseña: Perro2026!",
            "AKIAIOSFODNN7EXAMPLE",
        ]
        for c in casos:
            tapado, n = limpieza.ocultar_credenciales(c)
            self.assertGreater(n, 0, c)
            self.assertIn("[credencial omitida]", tapado)
        _, n = limpieza.ocultar_credenciales("Mañana reviso la clave del éxito con el equipo")
        self.assertEqual(n, 0)


class Reglas(unittest.TestCase):
    def test_muletillas_y_comandos(self):
        t = limpieza.limpiar_reglas("eh hola equipo nueva línea mmm mañana hay reunión punto y aparte gracias")
        self.assertEqual(t, "Hola equipo\nMañana hay reunión.\n\nGracias")

    def test_e_suelta(self):
        self.assertEqual(limpieza.limpiar_reglas("E, mándale el informe"), "Mándale el informe")
        self.assertEqual(limpieza.limpiar_reglas("padres e hijos"), "Padres e hijos")

    def test_diccionario(self):
        d = {"chat gpt": "ChatGPT", "github": "GitHub"}
        self.assertEqual(limpieza.aplicar_diccionario("subelo a github y pregúntale a chat gpt", d),
                         "subelo a GitHub y pregúntale a ChatGPT")


class Guardarrailes(unittest.TestCase):
    def test_acepta_limpieza_fiel(self):
        self.assertIsNone(limpieza.rechazar("eh mándale el informe a Laura el lunes no el martes",
                                            "Mándale el informe a Laura el martes."))

    def test_rechaza_parafrasis(self):
        self.assertIsNotNone(limpieza.rechazar("nos vemos mañana",
                                               "Claro, aquí tienes un resumen elegante de tu agenda."))

    def test_rechaza_conversacion(self):
        self.assertEqual(limpieza.rechazar("nos vemos mañana", "Claro, nos vemos mañana."),
                         "se puso a conversar")
        # si tú lo dijiste, no es que el modelo se puso a conversar
        self.assertIsNone(limpieza.rechazar("claro que sí", "Claro que sí."))
        self.assertIsNone(limpieza.rechazar("lo siento no puedo ir hoy", "Lo siento, no puedo ir hoy."))

    def test_prefijo_sin_diccionario(self):
        msgs = limpieza.mensajes_prefijo({})
        self.assertNotIn("Nombres y términos", msgs[0]["content"])
        self.assertIn("ChatGPT", limpieza.mensajes_prefijo({"chat gpt": "ChatGPT"})[0]["content"])


class Obsidian(unittest.TestCase):
    def setUp(self):
        self.boveda = tempfile.mkdtemp(prefix="boveda-")

    def tearDown(self):
        shutil.rmtree(self.boveda, ignore_errors=True)

    def diario(self, **extra):
        cfg = dict(config.DEFECTOS, obsidian_boveda=self.boveda, **extra)
        return obsidian.Diario(cfg, log=lambda m: None)

    def nota(self):
        ruta = os.path.join(self.boveda, "Diario", datetime.now().strftime("%Y-%m-%d") + ".md")
        with open(ruta, encoding="utf-8") as f:
            return f.read()

    def test_guarda_dicho_y_escrito(self):
        d = self.diario()
        self.assertTrue(d.registrar("eh mándale el informe el lunes no el martes",
                                    "Mándale el informe el martes.", "Slack", 4.0))
        self.assertTrue(d.registrar("hola", "Hola.", "Notas", 1.0))
        n = self.nota()
        self.assertTrue(n.startswith("---\ntags: [dictado]"))
        self.assertEqual(n.count("# Dictado del"), 1)          # un solo encabezado por día
        self.assertIn("Mándale el informe el martes.", n)
        self.assertIn("> [!quote]- Lo que dije\n> eh mándale", n)
        self.assertIn("· Slack · 4 s", n)

    def test_no_guarda_alucinaciones(self):
        d = self.diario()
        self.assertFalse(d.registrar("Gracias por ver el video.", "Gracias por ver el video.", "WhatsApp",
                                     2.0, volumen=0.004))
        self.assertFalse(os.path.exists(os.path.join(self.boveda, "Diario")))

    def test_tapa_credenciales(self):
        d = self.diario()
        d.registrar("la clave es sk-proj-abcdefghijklmnopqrstuv", "La clave es sk-proj-abcdefghijklmnopqrstuv",
                    "Terminal", 3.0)
        n = self.nota()
        self.assertNotIn("sk-proj", n)
        self.assertIn("[credencial omitida]", n)

    def test_apps_excluidas(self):
        d = self.diario()
        self.assertFalse(d.registrar("mi clave", "Mi clave", "1Password 8", 1.0))

    def test_apagado_por_defecto(self):
        cfg = dict(config.DEFECTOS)
        d = obsidian.Diario(cfg, log=lambda m: None)
        self.assertFalse(d.activo)
        self.assertFalse(d.registrar("hola", "Hola.", "Notas", 1.0))

    def test_respeta_lo_que_editaste(self):
        d = self.diario()
        d.registrar("uno", "Uno.", "Notas", 1.0)
        ruta = os.path.join(self.boveda, "Diario", datetime.now().strftime("%Y-%m-%d") + ".md")
        with open(ruta, "a", encoding="utf-8") as f:
            f.write("\nNota mía escrita a mano.\n")
        d.registrar("dos", "Dos.", "Notas", 1.0)
        n = self.nota()
        self.assertIn("Nota mía escrita a mano.", n)
        self.assertLess(n.index("Nota mía"), n.index("Dos."))


class Pastilla(unittest.TestCase):
    def test_tk_viejo_no_abre_ventana(self):
        try:
            import sistema_general
        except ImportError:
            self.skipTest("sin pynput")
        if config.ES_MAC:
            self.assertFalse(sistema_general.tk_seguro())   # en Mac nunca se usa tkinter
        import tkinter
        if float(tkinter.TkVersion) < 8.6:
            self.assertFalse(sistema_general.tk_seguro())


class Configuracion(unittest.TestCase):
    def test_tecla_por_plataforma(self):
        cfg = config.cargar()
        if config.ES_MAC:
            self.assertIn(cfg["tecla"], ("fn", "cmd_r", "alt_r", "ctrl_r", "shift_r"))
        self.assertIn(cfg["motor"], ("mlx", "general"))

    def test_ejemplos_son_json_valido(self):
        import json
        for nombre in ("config.ejemplo.json", "diccionario.ejemplo.json"):
            with open(config.ruta(nombre), encoding="utf-8") as f:
                json.load(f)


if __name__ == "__main__":
    unittest.main()
