# -*- coding: utf-8 -*-
"""Todo lo que le pasa al texto entre Whisper y el cursor. No depende de la plataforma.

1. Filtros: descartan lo que Whisper inventó (alucinaciones) antes de pegarlo o guardarlo.
2. Reglas: muletillas obvias y comandos de voz. Instantáneo.
3. Modelo de lenguaje local: muletillas sutiles, autocorrecciones, puntuación, cifras.
   Con guardarraíles: si el modelo se pasa de listo, se descarta su versión.
4. Diccionario: tus correcciones fijas, al final, siempre.
"""

import re
import unicodedata

# ─────────────────────────── filtros ───────────────────────────

# Frases que Whisper suele pegar cuando el audio está casi mudo: las aprendió de subtítulos de
# videos de YouTube. Con voz real no se descartan, solo si el audio era casi silencio.
FRASES_FANTASMA = (
    "gracias", "muchas gracias", "gracias por ver", "gracias por ver el video",
    "gracias por ver el vídeo", "suscríbete", "subtítulos realizados por la comunidad de amara.org",
    "chao", "adiós", "thank you", "thanks for watching",
)


def podar_repeticiones(texto):
    """Whisper entra en bucle al llegar al silencio y repite la última frase. Deja una sola."""
    frases = re.split(r"(?<=[.!?…])\s+", (texto or "").strip())
    if len(frases) > 2:
        salida = [frases[0]]
        for f in frases[1:]:
            clave = re.sub(r"[^\w\s]", "", f.lower()).strip()
            previa = re.sub(r"[^\w\s]", "", salida[-1].lower()).strip()
            if clave and clave == previa:
                continue
            salida.append(f)
        texto = " ".join(salida)
    # una palabra repetida 4 o más veces seguidas, con o sin coma
    texto = re.sub(r"\b(\w+)([,;]?\s+\1\b){3,}", r"\1", texto, flags=re.IGNORECASE)
    return texto.strip()


def es_alucinacion(texto, segundos, volumen=1.0):
    """Devuelve el motivo si el texto no puede venir de lo que se grabó; None si está bien.

    - Nadie habla a más de ~5 palabras por segundo: más de 8 + 5 por segundo es inventado.
    - Más de 15 palabras con menos de 20 % distintas: Whisper quedó en bucle.
    - Una frase fantasma con el audio casi mudo (volumen < 0,02).
    """
    palabras = (texto or "").split()
    if len(palabras) > 8 + 5 * segundos:
        return "%d palabras en %.1f s" % (len(palabras), segundos)
    if len(palabras) > 15 and len(set(p.lower() for p in palabras)) / len(palabras) < 0.2:
        return "repetición en bucle"
    limpio = re.sub(r"[^\w ]", "", (texto or "").lower()).strip()
    if volumen < 0.02 and limpio in FRASES_FANTASMA:
        return "frase fantasma con el audio casi mudo"
    return None


# Nunca guardar algo que parezca una credencial: llaves de API, tokens, contraseñas dictadas.
_CREDENCIAL = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}"                       # OpenAI, Anthropic y similares
    r"|gh[pousr]_[A-Za-z0-9]{20,}"                   # GitHub
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"                # Slack
    r"|AKIA[0-9A-Z]{16}"                             # AWS
    r"|AIza[0-9A-Za-z_\-]{35}"                       # Google
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"  # JWT
    r"|Bearer\s+[A-Za-z0-9._\-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:\b(?:password|passwd|contrase[ñn]a|clave|pin|token|api[ _-]?key)\b\s*(?:[:=]|es|is)\s*\S+))"
)


def ocultar_credenciales(texto):
    """Devuelve (texto con las credenciales tapadas, cuántas tapó)."""
    return _CREDENCIAL.subn("[credencial omitida]", texto or "")


# ─────────────────────────── reglas ───────────────────────────

_MULETILLAS = re.compile(r"(?i)(?<![\w])(?:e+h+m*|u+h+m*|m+h*m+|hmm+|ehh+)(?![\w])[,.]?\s*")
# "e," suelto: Whisper escribe así el "eh" corto. Solo con coma, para no tocar la conjunción ("e hijos").
_E_SUELTA = re.compile(r"(?i)(?:^|(?<=[\s,.]))e,\s*")
_COMANDOS = [
    (re.compile(r"(?i)[,.]?\s*\b(?:punto y aparte|nuevo p[aá]rrafo)\b[.,]?\s*"), ".\n\n"),
    (re.compile(r"(?i)[,.]?\s*\b(?:nueva l[ií]nea|salto de l[ií]nea)\b[.,]?\s*"), "\n"),
    (re.compile(r"(?i)[,.]?\s*\bpunto y seguido\b[.,]?\s*"), ". "),
]


def limpiar_reglas(texto):
    t = _E_SUELTA.sub("", _MULETILLAS.sub("", texto or ""))
    for patron, reemplazo in _COMANDOS:
        t = patron.sub(reemplazo, t)
    t = re.sub(r"(?<!\.)\.\.(?!\.)", ".", t)   # ".." que dejan los comandos; "…" se respeta
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    t = re.sub(r"(^|\n|[.!?]\s+)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t


def aplicar_diccionario(texto, diccionario):
    """El orden importa: en diccionario.json los patrones de varias palabras van primero."""
    for patron, reemplazo in (diccionario or {}).items():
        texto = re.sub(r"\b%s\b" % re.escape(patron), reemplazo, texto, flags=re.IGNORECASE)
    return texto


# ─────────────────────────── modelo de lenguaje ───────────────────────────

SISTEMA_LLM = (
    "Corriges transcripciones de dictado por voz en español. Devuelves el mismo mensaje, limpio y "
    "listo para pegar, como si la persona lo hubiera escrito con cuidado. Quita: muletillas (eh, este, "
    "pues, o sea, bueno, ¿sí?, ¿cierto?), palabras repetidas, frases que el hablante empezó y abandonó, "
    "y lo que él mismo corrigió («el lunes, no, el martes» queda «el martes»). Arregla puntuación, "
    "mayúsculas y tildes, pasa números dichos a cifras (139.900) y pon en lista lo que enumera. Corrige "
    "palabras que Whisper oyó mal cuando el contexto lo deja claro. Nunca agregues ideas, no resumas, "
    "no respondas al mensaje, no traduzcas, no cambies vos/tú/usted. {terminos}Responde solo con el "
    "texto final."
)

# A un modelo pequeño hay que mostrarle el trabajo, no explicárselo.
EJEMPLOS_LLM = [
    ("App: WhatsApp\neh, mándale el informe a Laura el lunes, no, el martes, ¿sí?",
     "Mándale el informe a Laura el martes."),
    ("App: Notas\nel precio es ciento treinta y nueve mil novecientos pesos con envío gratis, o sea, este, a todo el país",
     "El precio es 139.900 pesos con envío gratis a todo el país."),
    ("App: Notas\ntres cosas pendientes primero revisar el inventario segundo llamar al proveedor y tercero pues publicar el video",
     "Tres cosas pendientes:\n1. Revisar el inventario.\n2. Llamar al proveedor.\n3. Publicar el video."),
    ("App: WhatsApp\n¿Cómo estás? Quedo atento, feliz día.",
     "¿Cómo estás? Quedo atento, feliz día."),
    ("App: Slack\nbueno este la reunión es a las tres y media eh en la sala dos",
     "La reunión es a las 3:30 en la sala 2."),
    ("App: Notas\nhay que hay que mandar la la factura a a contabilidad hoy",
     "Hay que mandar la factura a contabilidad hoy."),
]


def mensajes_prefijo(diccionario):
    terminos = sorted(set((diccionario or {}).values()))
    t = ("Nombres y términos se escriben así: %s. " % ", ".join(terminos)) if terminos else ""
    msgs = [{"role": "system", "content": SISTEMA_LLM.format(terminos=t)}]
    for u, a in EJEMPLOS_LLM:
        msgs.append({"role": "user", "content": u})
        msgs.append({"role": "assistant", "content": a})
    return msgs


def mensaje_usuario(texto, app):
    return {"role": "user", "content": "App: %s\n%s" % (app or "desconocida", texto)}


def normalizar_salida(s):
    s = (s or "").strip()
    s = re.sub(r"(?is)^(texto (?:corregido|final|limpio)\s*:\s*)", "", s)
    s = re.sub(r"(?i)^app:\s*[^\n]*\n", "", s)
    if len(s) >= 2 and s[0] in "\"'«“`" and s[-1] in "\"'»”`":
        s = s[1:-1].strip()
    return s


def _palabras(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return re.findall(r"[a-zñ]+", t)


def rechazar(entrada, salida):
    """Guardarraíles: devuelve el motivo para descartar lo que dijo el modelo, o None."""
    if not salida:
        return "vacío"
    dichas = set(_palabras(entrada))
    fuera = [w for w in _palabras(salida) if w not in dichas]
    if len(fuera) > max(3, 0.10 * max(1, len(_palabras(salida)))):
        return "parafraseó (" + ", ".join(fuera[:5]) + ")"
    r = len(salida) / max(1, len(entrada))
    if r < 0.4 or r > 1.6:
        return "tamaño %.2fx" % r
    if salida.count("\n") > entrada.count("\n") + 8:
        return "demasiadas líneas"
    # solo cuenta si la frase no venía en lo que dijiste («claro que sí» es un dictado válido)
    conversa = re.compile(r"(?i)^(lo siento|claro|aquí tienes|por supuesto|como modelo)\b")
    if conversa.match(salida) and not conversa.match(entrada.strip()):
        return "se puso a conversar"
    return None
