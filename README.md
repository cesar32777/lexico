# Léxico

Dictado por voz local para Windows, pensado para programar: dictas en español y el texto se pega en el chat de tu editor (VS Code, Cursor, Windsurf, Antigravity), con el vocabulario propio de cada proyecto.

## Es 100 % local

El audio se transcribe en tu computadora con Whisper (`large-v3-turbo`). Ni el audio ni el texto salen de ella, y la app funciona sin conexión.

Internet solo hace falta dos veces, al instalar:

1. Para bajar las librerías (`uv sync`).
2. Para bajar el modelo (1.6 GB), la primera vez que abres la app. Queda guardado en disco y la app no vuelve a conectarse.

## Requisitos

- Windows 10 u 11.
- [uv](https://docs.astral.sh/uv/).
- Recomendado: tarjeta NVIDIA con CUDA. Sin ella funciona en CPU, más lento.

## Instalación

El repo puede quedar en cualquier carpeta: la app guarda sus datos (historial, audio de cada dictado, vocabulario, configuración y log) junto a `voz.py`.

```
git clone https://github.com/cesar32777/lexico C:\anticesar\lexico
cd C:\anticesar\lexico
uv sync
.venv\Scripts\python voz.py --accesos
```

El último comando crea el acceso directo "Léxico" en el escritorio y el menú Inicio. También se abre con `iniciar.cmd`.

## Uso

- **F9** (o clic en el micrófono) empieza a grabar; **F9** otra vez transcribe y pega donde está el cursor. Mientras hablas se ve el texto en vivo y el micrófono late en rojo, sin sonidos.
- **Mayús+F9** (o el botón de pausa junto al micrófono) apaga el micrófono sin terminar el dictado: lo dicho se queda en el cuadro. Otra vez para seguir hablando; **F9** lo envía completo y limpia el cuadro.
- En un editor de código solo pega si el cursor está en un chat. Si no, deja el texto copiado para pegarlo con Ctrl+V.
- **Proyecto** (arriba): de qué proyecto se toma el vocabulario. En automático sigue al último VS Code que usaste.
- **Alfiler**: deja la ventana siempre encima de las demás, o la suelta para que otras puedan taparla.
- **Menú ≡**: abre los vocabularios y la carpeta de datos, y cambia el tema.
- **Calibrar con frases** (Menú ≡): muestra dos frases por cada palabra del vocabulario (el del proyecto y el global). Lee cada una con F9 como un dictado; no se pega nada. Si Whisper escribe mal la palabra, la app aprende la regla de reemplazo, y al final te dice qué palabras fallaron. El audio y la frase quedan guardados para adaptar el modelo a tu voz más adelante; no aparecen en Transcripciones.
- **Transcripciones**: el historial. Empieza plegado; clic para abrirlo y copiar o corregir cualquier dictado. Al corregir, las palabras que cambias se agregan como reemplazos a `vocabulario.md` y ya se aplican en el siguiente dictado. El audio de cada dictado se guarda en `audios/` (unos 2 MB por minuto), para medir los errores y más adelante adaptar el modelo a tu voz.
- **Si la GPU falla**: el audio se guarda antes de transcribir, así que el dictado no se pierde. Si la transcripción da error, Léxico recarga el modelo (en CPU si la GPU no responde) y la reintenta una vez. Si se queda trabada (más de 20 s, más medio segundo por cada segundo de audio), avisa y se reinicia sola; el audio queda en `audios/` para dictarlo de nuevo.

## Vocabulario

- Global: `vocabulario.md`, en la carpeta de la app.
- Por proyecto: `<proyecto>/.claude/voz.md`.

En los dos, las palabras van separadas por coma y las correcciones una por línea, como `lo que escribe mal -> lo correcto`. Las correcciones que haces en el historial se agregan solas al vocabulario global; si alguna sobra, bórrala de `vocabulario.md`.

## Carpetas de proyectos

Léxico busca tus proyectos en `Documentos` y hasta dos niveles adentro (por ejemplo, `Documentos\trabajo\mi-app`). Cuenta como proyecto una carpeta que tenga `.git`, `AGENTS.md`, `.claude` o `package.json`.

Si tus proyectos están en otro lado, abre `config.json` (Menú ≡ → carpeta de datos) y agrega la lista de carpetas:

```json
"carpetas_proyectos": ["~/Documents", "D:/proyectos"]
```

`~` es tu carpeta de usuario. Si tienes Documentos en OneDrive, pon esa ruta, por ejemplo `~/OneDrive/Documents`. Cierra y vuelve a abrir Léxico para que tome los cambios.

## Limitaciones

- Solo transcribe español.

## Pendientes

- Inglés además de español: el modelo ya es multilingüe; falta elegir el idioma (en `config.json`) y traducir la interfaz.

## Licencia

Software libre bajo [GPL-3.0](LICENSE): puedes usarlo, modificarlo y compartirlo, siempre que lo que compartas siga bajo la misma licencia.
