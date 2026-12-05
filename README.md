# Dictado local

Mantienes una tecla, hablas, sueltas, y el texto aparece escrito donde tengas el cursor, en cualquier app.

Todo corre en tu computador. Whisper convierte tu voz en texto y un modelo de lenguaje pequeño lo limpia: quita las muletillas, aplica tus correcciones ("el lunes, no, el martes" queda "el martes"), pone la puntuación y escribe las cifras con números. El audio nunca sale de tu equipo y no pagas nada.

Funciona en Mac (con chip Apple o Intel) y Windows. En Linux está en pruebas: necesita una sesión X11 (con Wayland la tecla no funciona).

## Qué hace

1. **Graba** solo mientras sostienes la tecla.
2. **Transcribe** con Whisper.
3. **Descarta lo inventado.** Whisper a veces escribe frases que nadie dijo, como "Gracias por ver el video", sacadas de los subtítulos de YouTube con los que lo entrenaron. Si salen más palabras de las que caben en lo que grabaste (más de 8 + 5 por segundo) o el texto se repite en bucle, no se pega nada.
4. **Limpia** con reglas y con el modelo de lenguaje. Si el modelo cambia demasiado lo que dijiste, se descarta su versión y queda la de las reglas. Nunca resume ni agrega ideas.
5. **Aplica tu diccionario**, las palabras que Whisper siempre escribe mal (`diccionario.json`).
6. **Pega** el texto donde está el cursor y te devuelve lo que tenías copiado.
7. **Guarda** el dictado en Obsidian, si lo conectas (más abajo).

Abajo al centro de la pantalla aparece una pastilla. Mientras grabas se ve tu voz en barras, mientras procesa aparecen tres puntos, y al final un chulo verde si pegó o una equis roja si no entendió nada.

## Instalación

Necesitas unos 6 GB libres (4 en Linux) para los modelos. La instalación los baja una vez; después funciona sin internet. Si no tienes un Python que sirva, el instalador baja uno solo para el dictado (con [uv](https://docs.astral.sh/uv/)) sin tocar nada más del sistema.

**La forma fácil, un solo comando.** Guía paso a paso: [jacobovillada.github.io/dictado-local](https://jacobovillada.github.io/dictado-local/).

- Mac, en la Terminal (en Linux, en pruebas, el mismo comando; si no tienes curl: `sudo apt install curl`): `curl -fsSL https://raw.githubusercontent.com/Jacobovillada/dictado-local/main/instalar-web.sh | bash`
- Windows, en PowerShell: `irm https://raw.githubusercontent.com/Jacobovillada/dictado-local/main/instalar-web.ps1 | iex`

Queda instalado en `~/.dictado-local` (Mac y Linux) o en `%LOCALAPPDATA%\dictado-local` (Windows). Si lo vuelves a correr, se actualiza y conserva tu configuración.

**A mano**, si prefieres clonar el repositorio:

### Mac

```bash
git clone https://github.com/Jacobovillada/dictado-local.git
cd dictado-local
./instalar.sh
```

Al final queda la app **Dictado Local** en `~/Applications`. Ábrela con doble clic.

### Windows

No necesitas instalar Python: el instalador baja uno solo para el dictado. Descarga este repositorio (botón Code → Download ZIP) y descomprímelo. En esa carpeta, abre PowerShell y corre:

```powershell
powershell -ExecutionPolicy Bypass -File instalar.ps1
```

Si quieres que arranque solo al prender el computador, agrega `-AlIniciar` al final. Queda **Dictado Local** en el menú Inicio.

### Linux

Necesitas Python 3.10 a 3.13 (Ubuntu 22.04 y más nuevos ya lo traen). Primero los paquetes del sistema (en Ubuntu o Debian):

```bash
sudo apt install python3-venv python3-tk libportaudio2 xclip xdotool
```

Y después:

```bash
git clone https://github.com/Jacobovillada/dictado-local.git
cd dictado-local
./instalar.sh
```

Queda el comando `dictado-local` y el acceso **Dictado Local** en el menú de aplicaciones.

## Permisos

**Mac.** La primera vez macOS te pide dos permisos para Dictado Local:

- **Accesibilidad**, para escuchar la tecla y pegar el texto. Ajustes del Sistema → Privacidad y seguridad → Accesibilidad → activa Dictado Local. El dictado lo detecta solo a los pocos segundos.
- **Micrófono**, que aparece solo en tu primer dictado.

Si vas a usar `fn`, ve a Ajustes del Sistema → Teclado y en "Al pulsar la tecla fn" (o la del globo) elige "No hacer nada". Si no, macOS abre el selector de emojis o su propio dictado cada vez.

**Windows.** Revisa que las apps de escritorio puedan usar el micrófono: Configuración → Privacidad y seguridad → Micrófono → "Permitir que las aplicaciones de escritorio accedan al micrófono". No hace falta nada más. El dictado no puede pegar en ventanas que corren como administrador si él no corre también como administrador.

**Linux.** Necesitas una sesión X11. En Wayland ninguna app puede escuchar una tecla global: cierra sesión y en la pantalla de inicio elige "Ubuntu en Xorg" (el engranaje abajo a la derecha). El micrófono no pide permiso.

## Cómo se usa

| Quiero | Cómo |
|---|---|
| Dictar | Mantén la tecla, habla, suelta |
| Cancelar | Toca otra tecla mientras sostienes la del dictado |
| Nueva línea | Di "nueva línea" |
| Párrafo nuevo | Di "punto y aparte" o "nuevo párrafo" |

La tecla por defecto es `fn` en Mac y el **Ctrl de la derecha** en Windows y Linux. Cada dictado puede durar hasta 2 minutos.

## Cambiar la tecla

Abre `config.json` (está en la carpeta del dictado) con cualquier editor, cambia `"tecla"` y vuelve a abrir el dictado.

- **Mac:** `fn`, `cmd_r` (Cmd derecho), `alt_r` (Opción derecha), `ctrl_r`, `shift_r`.
- **Windows y Linux:** `ctrl_r`, `shift_r`, `alt_r`, `f8`, `f9` (cualquier F), `scroll_lock`, `pause`, `menu`. Ojo con `alt_r` en teclados en español: es AltGr y la usas para escribir @.

Si prefieres no sostener la tecla, pon `"modo": "doble_toque"`: dos toques rápidos empiezan a grabar y un toque termina.

## Conectar Obsidian

El instalador te pregunta la ruta de tu bóveda. Si la saltaste, abre `config.json` y pon la carpeta de tu bóveda:

```json
"obsidian_boveda": "~/Documents/MiBoveda",
"obsidian_carpeta": "Diario"
```

En Windows se escribe así: `"C:/Users/tu-usuario/Documents/MiBoveda"`.

Desde ahí, cada dictado queda en `Diario/AAAA-MM-DD.md`: la hora, la app donde lo pegaste, lo que quedó escrito y, plegado debajo, lo que dijiste de verdad. Sirve para encontrar lo que dictaste ayer y para ver cómo hablas cuando le escribes a una IA.

Antes de guardar pasan dos filtros:

- Lo que Whisper inventó no se guarda.
- Las llaves de API, los tokens y las contraseñas que dictes se reemplazan por `[credencial omitida]`. Tampoco se guarda lo que dictes dentro de un gestor de contraseñas (la lista está en `obsidian_apps_excluidas`).

El dictado solo agrega al final de la nota. Si la editas a mano, tus cambios se quedan. Para apagarlo, deja `"obsidian_boveda": ""`.

## Más opciones de `config.json`

| Opción | Qué hace |
|---|---|
| `idioma` | `es`, `en` o `auto` |
| `contexto_whisper` | Nombres propios que usas mucho, separados por comas. Ayuda a Whisper a escribirlos bien |
| `limpieza_inteligente` | `false` deja solo las reglas: más rápido, menos pulido |
| `pastilla`, `sonidos` | `false` para quitarlos |
| `atajo_pegar` | En Linux, `ctrl+shift+v` si dictas sobre todo en la terminal |
| `modelo_whisper` | `auto` elige solo. En Windows y Linux puedes poner `large-v3-turbo` si tu computador es rápido, o `base` si es lento |

Cada cambio necesita cerrar y volver a abrir el dictado. Si cambias `modelo_whisper` o `modelo_limpieza`, vuelve a correr el instalador: el dictado funciona sin internet y solo puede abrir modelos que ya estén bajados.

## Probar sin micrófono

Con el Python del dictado (`~/.dictado-local/venv/bin/python` en Mac y Linux, `%LOCALAPPDATA%\dictado-local\venv\Scripts\python.exe` en Windows):

```bash
python dictado.py --revisar
python dictado.py --probar-texto "eh mándale el informe a Laura el lunes no el martes"
python dictado.py --probar grabacion.wav
```

`--revisar` te muestra la tecla, el motor, el micrófono, si Obsidian está conectado y dónde queda el registro. Si algo no funciona, empieza por ahí.

## Cerrar y desinstalar

- **Cerrar:** en Mac, `pkill -f dictado.py`. En Windows, desde el Administrador de tareas (proceso `pythonw`). En Linux, `pkill -f dictado.py`.
- **Desinstalar:** borra la carpeta del dictado y el entorno (`~/.dictado-local`, o `%LOCALAPPDATA%\dictado-local` en Windows). En Mac borra también `~/Applications/Dictado Local.app`. Los modelos quedan en `~/.cache/huggingface`; bórralos si quieres recuperar el espacio.

## Qué tan rápido es

En un Mac con chip Apple, un dictado de 10 segundos queda pegado en unos 2 segundos. En Windows y Linux sin tarjeta gráfica NVIDIA se usa un Whisper más pequeño y un limpiador más pequeño, y tarda de 2 a 5 segundos según el procesador. Con NVIDIA y CUDA instalado, el dictado usa la tarjeta solo.

El primer dictado después de abrir la app tarda más porque carga los modelos. Te avisa cuando está listo.

## Cómo está hecho

| Archivo | Qué tiene |
|---|---|
| `dictado.py` | El programa: tecla → grabar → transcribir → limpiar → pegar |
| `limpieza.py` | Filtros de alucinaciones y credenciales, reglas, instrucciones del limpiador y guardarraíles |
| `motores.py` | Whisper y el limpiador: MLX en Mac con chip Apple, faster-whisper y llama.cpp en lo demás |
| `obsidian.py` | La nota diaria |
| `microfono.py` | La grabación |
| `sistema_mac.py`, `sistema_general.py` | Tecla, pegado y pastilla de cada sistema |
| `pruebas/` | Pruebas que no necesitan modelos: `python -m unittest discover pruebas` |

Licencia MIT.
