# Dictado local para macOS

**Mantén `fn`, habla y suelta.** El texto, ya limpio, aparece donde esté el cursor, en cualquier app.

Todo corre **en el Mac**: Whisper transcribe y un modelo de lenguaje pequeño limpia el texto, los dos en la GPU del chip Apple. El audio nunca sale del equipo, no hay suscripción y funciona sin internet una vez instalado.

Abajo al centro de la pantalla vive una **pastilla**: pequeña en reposo, se estira y muestra la onda de tu voz mientras grabas, muestra tres puntos mientras procesa y da un destello al pegar.

## Requisitos

* Mac con chip Apple (M1 o superior). Con 16 GB de memoria va holgado; con 8 GB conviene el modelo de limpieza más pequeño (ver Configurar).
* macOS 14 o superior.
* Command Line Tools de Apple: `xcode-select --install`.
* Python 3 (el que traen las Command Line Tools sirve).
* Unos 3 GB libres para los modelos.

## Instalación

```bash
git clone <url-de-este-repo> ~/dictado
bash ~/dictado/instalar.sh
open ~/Applications/Dictado.app
```

El instalador crea un entorno Python en `~/.dictado-venv`, baja los modelos a la caché de Hugging Face y arma `Dictado.app` en `~/Applications`.

Conviene dejar la carpeta del código fuera de iCloud Drive: una app siempre encendida no puede depender de archivos que iCloud puede desalojar.

### Primera vez

1. Ajustes del sistema > Teclado > **"Al pulsar la tecla 🌐"** > **"No hacer nada"**. Si no, `fn` abre el selector de emojis o el dictado de Apple.
2. Permisos para **Dictado**: **Accesibilidad** (Ajustes > Privacidad y seguridad > Accesibilidad) y **Micrófono** (lo pide solo al primer dictado).
3. Cuando salga la notificación "Dictado listo 🎙️", mantén `fn`, habla y suelta.

**Para que arranque sola al prender el Mac:** Ajustes > General > Ítems de inicio > **+** > `~/Applications/Dictado.app`.

## Qué hace la limpieza inteligente

1. **Reglas instantáneas**: quita "eh", "ehm", "mmm" y entiende comandos de voz: *"nueva línea"*, *"punto y aparte"* o *"nuevo párrafo"*, *"punto y seguido"*.
2. **Modelo de lenguaje local** (Qwen 2.5 3B, 4 bits): quita muletillas ("este", "o sea", "pues", "¿sí?"), aplica las autocorrecciones del que habla (*"el lunes, no, el martes"* queda *"el martes"*), arregla puntuación, mayúsculas y tildes, escribe las cifras con números y separa las listas en líneas. Sabe en qué app vas a pegar (WhatsApp, Mail, Notas) para ajustar el tono.
3. **Guardarraíles**: si el modelo cambia demasiado el texto (largo, palabras nuevas, se pone a conversar), se descarta su versión y se pega la de las reglas. Nunca inventa ni resume.
4. **Diccionario** (`diccionario.json`): correcciones finales que se aplican siempre, por ejemplo `"chat gpt": "ChatGPT"`. Los nombres de ahí también se le pasan al modelo para que los escriba bien.

Se apaga con `"inteligente": false` en `config.json`: queda solo la capa de reglas, que es instantánea.

## La pastilla

| Se ve | Significa |
|---|---|
| Pastilla chica translúcida | En reposo, escuchando la tecla |
| Pastilla blanca con barras moviéndose | Grabando (las barras son tu voz) |
| Tres puntos que laten | Transcribiendo y limpiando |
| Destello blanco | Texto pegado |
| Destello gris | No entendió nada, solo silencio o error |

Es transparente a los clics, aparece en todos los escritorios y encima de apps a pantalla completa. Si tocas otra tecla mientras sostienes `fn` (fn+flecha, fn+borrar), el dictado se cancela: era un atajo, no un dictado.

## Uso diario

| Acción | Cómo |
|---|---|
| Dictar | Mantén `fn`, habla, suelta |
| Arrancar o reiniciar | `open ~/Applications/Dictado.app` (abrirla de nuevo reinicia) |
| Detener | `pkill -f dictado.py` |
| Ver qué está pasando | `tail -f ~/Library/Logs/dictado.log` |

## Configurar

Edita `config.json` con cualquier editor y después reinicia la app.

* `"modo"`: `mantener` (graba mientras sostienes) o `doble_tap` (doble toque graba, un toque termina). `"doble_tap_ms"`: ventana del doble toque.
* `"tecla"`: `fn`, `cmd_r`, `alt_r` o `ctrl_r`.
* `"idioma"`: `es`, `en` o `auto`.
* `"prompt_contexto"`: una frase con nombres y términos propios ayuda a Whisper a escribirlos bien. Ejemplo: `"Notas de trabajo: Salesforce, HubSpot, Bogotá, facturación electrónica."`
* `"inteligente"`: `true` o `false`. `"modelo_llm"`: modelo de limpieza. `mlx-community/Qwen2.5-1.5B-Instruct-4bit` es más rápido y algo más torpe, buena opción en Macs de 8 GB. `"inteligente_max_palabras"`: por encima de eso se salta el modelo (180).
* `"pastilla"`: `true` o `false`. `"pastilla_margen"`: píxeles desde el borde inferior. `"pastilla_sobre_dock"`: `true` la pega al borde de la pantalla, `false` la deja justo encima del Dock.
* `"volumen_entrada"`: a cuánto sube el micrófono si lo encuentra bajo (`0` = no tocarlo). `"volumen_entrada_min"`: el umbral.
* `"sonidos"`, `"espacio_final"`, `"restaurar_portapapeles"`: se explican solos.
* `"guardar_audio"`: guarda el último dictado en `ultimo-dictado.wav` para diagnosticar. `"solo_log"`: no pega nada, solo escribe en el log.

Si cambias `modelo` o `modelo_llm`, vuelve a correr `instalar.sh` para que baje el nuevo.

## Si algo falla

* **No entiende la voz o pega poco texto:** revisa primero el volumen de entrada del micrófono (Ajustes > Sonido > Entrada). Algunas apps lo bajan solas; el dictado lo sube antes de cada uso, pero vale la pena mirarlo.
* **No pega en un campo:** en campos de contraseña macOS bloquea el pegado (entrada segura). El texto queda en el portapapeles para pegarlo con ⌘V.
* **`fn` no hace nada:** revisa que Dictado esté activo en Accesibilidad. Si aparece dos veces en esa lista, activa las dos.
* **Se traba el audio de macOS:** pasa a veces al conectar o quitar audífonos. El dictado lo detecta, avisa y se reinicia solo en unos segundos, sin perder lo que alcanzaste a dictar.

Un vigía revisa cada 3 segundos que la tecla, la grabación y la transcripción sigan vivas, y al despertar el Mac vuelve a encender el escucha de teclas. Solo puede correr una instancia a la vez.

Los errores quedan en `~/Library/Logs/dictado.log` como `ERROR en …`.

## Probar sin micrófono

```bash
~/.dictado-venv/bin/python ~/dictado/dictado.py --probar-texto "eh mándale el correo el lunes no el martes"
~/.dictado-venv/bin/python ~/dictado/dictado.py --probar archivo.wav
```

## Límites

* Primer dictado tras abrir la app: unos segundos mientras cargan los modelos. Después, del orden de 1 s de Whisper y 1 s de limpieza.
* Dictados de más de unas 180 palabras se pegan solo con la capa de reglas, para no esperar.
* Máximo 2 minutos por dictado.

## Piezas

* `dictado.py`: la app (tecla global, grabación, Whisper, limpieza, pegado) y la pastilla.
* `audio_seguro.py`: tiempo límite al abrir y cerrar el micrófono y reinicio automático.
* `instalar.sh`: entorno, modelos y `Dictado.app`.
* `config.json` y `diccionario.json`: la configuración.
