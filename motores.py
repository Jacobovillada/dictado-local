# -*- coding: utf-8 -*-
"""Los dos modelos: Whisper (voz a texto) y el limpiador (un modelo de lenguaje pequeño).

Dos motores con la misma cara:
- "mlx": Mac con chip Apple. mlx-whisper + mlx-lm, en la GPU del Mac.
- "general": Windows, Linux y Mac Intel. faster-whisper + llama.cpp (llama-cpp-python).
  Usa la tarjeta NVIDIA si hay una con CUDA; si no, el procesador.

Los modelos se bajan de Hugging Face la primera vez (el instalador lo hace por ti) y quedan en
la caché de tu equipo. Después todo corre sin internet: el audio nunca sale de tu computador.
"""

import threading

import limpieza

FRECUENCIA = 16000

MODELOS = {
    "mlx": {
        "whisper": "mlx-community/whisper-large-v3-turbo",
        "limpieza": "mlx-community/Qwen2.5-3B-Instruct-4bit",
    },
    "general": {
        # En procesador, el modelo "small" responde en 1 a 3 s; con tarjeta NVIDIA vale la
        # pena el "large-v3-turbo", mucho más preciso. Se elige solo (ver _whisper_general).
        "whisper_cpu": "small",
        "whisper_gpu": "large-v3-turbo",
        "limpieza": ("Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
    },
}


def _hay_cuda():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class Motor:
    """Whisper y limpiador. Un solo candado: los dos comparten GPU o procesador y se turnan."""

    def __init__(self, cfg, diccionario, log=print):
        self.cfg = cfg
        self.dicc = diccionario
        self.log = log
        self.tipo = cfg["motor"]
        self.candado = threading.Lock()
        self._whisper = None
        self._llm = None
        self._cache = None
        self._prefijo = None
        self.nombre_whisper = self._elegir_whisper()
        self.nombre_limpieza = self._elegir_limpieza()

    # ── nombres ──
    def _elegir_whisper(self):
        m = self.cfg.get("modelo_whisper") or "auto"
        if m != "auto":
            return m
        if self.tipo == "mlx":
            return MODELOS["mlx"]["whisper"]
        return MODELOS["general"]["whisper_gpu" if _hay_cuda() else "whisper_cpu"]

    def _elegir_limpieza(self):
        m = self.cfg.get("modelo_limpieza") or "auto"
        if m != "auto":
            return m
        if self.tipo == "mlx":
            return MODELOS["mlx"]["limpieza"]
        repo, archivo = MODELOS["general"]["limpieza"]
        return "%s/%s" % (repo, archivo)

    # ── Whisper ──
    def cargar_whisper(self):
        if self.tipo == "mlx":
            import mlx_whisper  # noqa: F401
            import numpy as np
            self._transcribir_mlx(np.zeros(3200, dtype=np.float32))  # baja y calienta los pesos
            self._whisper = True
        else:
            from faster_whisper import WhisperModel
            if _hay_cuda():
                try:
                    self._whisper = WhisperModel(self.nombre_whisper, device="cuda", compute_type="float16")
                    return
                except Exception as e:
                    # hay tarjeta NVIDIA pero faltan las librerías de CUDA (cuBLAS, cuDNN)
                    self.log("No pude usar la tarjeta gráfica (%s). Sigo con el procesador." % e)
                    if (self.cfg.get("modelo_whisper") or "auto") == "auto":
                        self.nombre_whisper = MODELOS["general"]["whisper_cpu"]
            self._whisper = WhisperModel(self.nombre_whisper, device="cpu", compute_type="int8")

    def _idioma(self):
        i = self.cfg.get("idioma") or "es"
        return None if i == "auto" else i

    def _transcribir_mlx(self, audio):
        import mlx_whisper
        r = mlx_whisper.transcribe(
            audio, path_or_hf_repo=self.nombre_whisper, language=self._idioma(),
            initial_prompt=self.cfg.get("contexto_whisper") or None,
            condition_on_previous_text=False,   # evita bucles de repetición
            temperature=(0.0, 0.4),             # máximo 2 pasadas
        )
        return r.get("text") or ""

    def _transcribir_general(self, audio):
        segmentos, _ = self._whisper.transcribe(
            audio, language=self._idioma(),
            initial_prompt=self.cfg.get("contexto_whisper") or None,
            condition_on_previous_text=False, temperature=[0.0, 0.4], beam_size=5,
        )
        return " ".join(s.text.strip() for s in segmentos)

    def transcribir(self, audio):
        """audio: numpy float32 mono a 16 kHz. Devuelve el texto crudo, sin bucles."""
        with self.candado:
            if self._whisper is None:
                self.cargar_whisper()
            if self.tipo == "mlx":
                texto = self._transcribir_mlx(audio)
            else:
                texto = self._transcribir_general(audio)
        return limpieza.podar_repeticiones(texto)

    # ── limpiador ──
    def cargar_limpieza(self):
        with self.candado:
            if self.tipo == "mlx":
                from mlx_lm import load
                self._llm = load(self.nombre_limpieza)
                try:
                    self._prellenar_cache()
                except Exception as e:
                    self.log("sin caché de prefijo (%s); la limpieza funciona igual, algo más lenta" % e)
                    self._cache = None
            else:
                from huggingface_hub import hf_hub_download
                from llama_cpp import Llama
                repo, archivo = self.nombre_limpieza.rsplit("/", 1)
                # hf_hub_download lee de la caché sin internet; Llama.from_pretrained no
                ruta = hf_hub_download(repo_id=repo, filename=archivo)
                self._llm = Llama(model_path=ruta, n_ctx=4096, n_gpu_layers=-1, verbose=False)
                # llama.cpp reutiliza solo el prefijo que ya procesó: el primer llamado lo deja listo
                self._generar_general("hola", "Notas")

    def limpieza_lista(self):
        return self._llm is not None

    def _prellenar_cache(self):
        """mlx: procesa una vez las instrucciones y los ejemplos; cada dictado paga solo lo suyo."""
        import mlx.core as mx
        from mlx_lm.models.cache import make_prompt_cache
        modelo, tok = self._llm
        prefijo = list(tok.apply_chat_template(limpieza.mensajes_prefijo(self.dicc),
                                               add_generation_prompt=False))
        cache = make_prompt_cache(modelo)
        for i in range(0, len(prefijo), 512):
            modelo(mx.array(prefijo[i:i + 512])[None], cache=cache)
        mx.eval([c.state for c in cache])
        self._cache, self._prefijo = cache, prefijo

    def _generar_mlx(self, texto, app):
        from mlx_lm import generate, stream_generate
        from mlx_lm.models.cache import trim_prompt_cache
        modelo, tok = self._llm
        msgs = limpieza.mensajes_prefijo(self.dicc) + [limpieza.mensaje_usuario(texto, app)]
        completo = list(tok.apply_chat_template(msgs, add_generation_prompt=True))
        max_t = min(600, int(len(tok.encode(texto)) * 1.8) + 24)
        if self._cache is not None and completo[:len(self._prefijo)] == self._prefijo:
            salida, ultimo = "", None
            try:
                for r in stream_generate(modelo, tok, prompt=completo[len(self._prefijo):],
                                         max_tokens=max_t, prompt_cache=self._cache):
                    salida += r.text
                    ultimo = r
            finally:
                # la caché vuelve a quedar solo con el prefijo; si algo no cuadra, se rehace
                try:
                    trim_prompt_cache(self._cache, ultimo.prompt_tokens + ultimo.generation_tokens)
                    if getattr(self._cache[0], "offset", len(self._prefijo)) != len(self._prefijo):
                        raise ValueError("offset")
                except Exception:
                    self._prellenar_cache()
            return salida
        return generate(modelo, tok, prompt=completo, max_tokens=max_t, verbose=False)

    def _generar_general(self, texto, app):
        msgs = limpieza.mensajes_prefijo(self.dicc) + [limpieza.mensaje_usuario(texto, app)]
        max_t = min(600, int(len(texto.split()) * 3) + 24)
        r = self._llm.create_chat_completion(messages=msgs, max_tokens=max_t, temperature=0.0)
        return r["choices"][0]["message"]["content"] or ""

    def limpiar(self, texto, app=""):
        """Devuelve (texto limpio, motivo si se descartó lo del modelo o None)."""
        with self.candado:
            if self.tipo == "mlx":
                salida = self._generar_mlx(texto, app)
            else:
                salida = self._generar_general(texto, app)
        salida = limpieza.normalizar_salida(salida)
        motivo = limpieza.rechazar(texto, salida)
        return (texto, motivo) if motivo else (salida, None)
