# Handoff: convertir Lexico en un ejecutable instalable

**Estado:** propuesta sin empezar. Falta discutirla y decidir antes de escribir código.
**Fecha:** 2026-11-14
**Repo:** https://github.com/cesar32777/lexico (GPL-3.0). Hoy se corre desde el clone en `C:\anticesar\lexico`.

## Qué quiere el usuario

Usar Lexico como cualquier programa: descargar un instalador `.exe`, instalarlo y abrirlo desde el escritorio o la barra de tareas, sin clonar el repo ni tener Python. El repo queda solo para el código.

## Decidido el 2026-11-14 (después de escribir la propuesta)

- **100 % local.** La app no se conecta a internet: carga el modelo del disco (`local_files_only`). Solo lo descarga si falta. Esto cambia la propuesta: el instalador tiene que traer el modelo dentro (+1.6 GB) o bajarlo al instalar; la app instalada no debe depender de la red.
- **Alcance:** solo dictado para programar (VS Code y editores parecidos, vocabulario por workspace). No se amplía a otros contextos.
- **Nombre visible:** "Léxico" (constante `NOMBRE` en `voz.py`): ventana y accesos directos. `voz.py` y el mutex conservan su nombre.
- **Sin actualizador** automático por ahora.
- **Hecho en `voz.py`:** menú ≡ (vocabularios, carpeta, tema), transcripciones plegadas al abrir, botón de fijar o soltar la ventana (`fijada` en `config.json`). Abrir el acceso directo con la app ya abierta la trae al frente.

## Pendiente para que otra persona pueda usarla

- El idioma está fijo en español (`language="es"`).
- Las DLL de CUDA (cuBLAS, cuDNN) son de NVIDIA y no son software libre. Antes de meterlas en un instalador GPL hay que revisar su licencia de redistribución; la alternativa es un instalador solo CPU o que las baje al instalar. Sin verificar.

## Qué es Lexico hoy

App de dictado por voz para Windows, en un solo archivo: `voz.py`.

- **Transcripción:** faster-whisper con el modelo `large-v3-turbo` en GPU (RTX 3060, CUDA). Si no hay CUDA, usa CPU.
- **Uso:** F9 empieza a grabar y F9 otra vez transcribe. Mientras grabas se ve el texto en vivo.
- **Pegado:** pega donde está el cursor. En editores de código (VS Code, Antigravity, Cursor, Windsurf) solo pega si el cursor está en un chat; si no, deja el texto copiado. Lo detecta con UI Automation (`uiautomation`).
- **Vocabulario:** uno global en `vocabulario.md` y uno por proyecto en `<proyecto>/.claude/voz.md`. El proyecto sale del último VS Code que usaste o se fija a mano en el selector "Proyecto".
- **Ventana:** tkinter sin bordes, siempre encima y sin robar el foco. Tiene temas (Oscuro, Monokai Pro, Claro) e historial de transcripciones.
- **Entorno:** Python 3.12 con `uv` (`pyproject.toml` + `uv.lock`). Hoy se lanza con `.venv\Scripts\pythonw.exe voz.py`. `python voz.py --accesos` crea `voz.ico` y los accesos directos "Voz" del escritorio y el menú Inicio.

## Tamaños medidos (2026-11-14)

| Pieza | Tamaño | Nota |
|---|---|---|
| `.venv` completo | 2.2 GB | |
| Librerías CUDA (`site-packages/nvidia`: cuBLAS, cuDNN) | 2.0 GB | La mayor parte del peso del ejecutable |
| `ctranslate2` | 62 MB | Motor de faster-whisper |
| Modelo `large-v3-turbo` (caché de Hugging Face) | 1.6 GB | Se descarga solo la primera vez; no conviene meterlo en el instalador |

## Propuesta para discutir

1. **Separar los datos del programa.** Hoy todo cuelga de `RAIZ` (la carpeta de `voz.py`): `historial.jsonl`, `vocabulario.md`, `config.json`, `voz.log` y `voz.ico`. Un programa instalado en `Archivos de programa` no puede escribir en su propia carpeta, así que los datos irían a `%APPDATA%\Lexico`. Hay que migrar los datos que ya existen en la carpeta del clone.
2. **Empaquetar** con PyInstaller en modo carpeta (`--onedir`; `--onefile` con 2 GB tardaría mucho en abrir). Hay que incluir las DLL de CUDA: `_cargar_dlls_cuda()` hoy las busca con `importlib.util.find_spec("nvidia")`, y eso cambia al empaquetar.
3. **Instalador** con Inno Setup: instala en `Archivos de programa\Lexico`, crea los accesos directos (reemplaza `--accesos`) y aparece en "Agregar o quitar programas".
4. **Publicar** el instalador en GitHub Releases con versión (v1.0). Opcional: automatizarlo con GitHub Actions.

## Decisiones abiertas

- **Modelo:** ¿va dentro del instalador o se baja al instalar? (ver "Decidido": la app ya no lo baja en uso normal).
- **GPU o CPU:** ¿un solo instalador con CUDA (~2 GB) o una versión ligera solo CPU (más lenta) para PCs sin NVIDIA?
- **Vocabulario global:** ¿el `vocabulario.md` del repo es el valor inicial para cualquiera, o es personal del usuario y se queda fuera del instalador?
- **Firma del ejecutable:** sin firma, Windows muestra "editor desconocido" al instalar. Firmar cuesta dinero; para uso personal no hace falta.
- **Desarrollo y uso juntos:** cuando exista la versión instalada, ¿el usuario deja de correr la app desde el clone? Las dos usan la misma tecla F9 y un mutex (`voz_dictado_local`) que impide abrir dos a la vez.

## Restricciones del entorno

- Windows 11. `gh` (GitHub CLI) **no está instalado**: para publicar en Releases hay que instalarlo (`winget install GitHub.cli` y `gh auth login`) o subir el instalador a mano en la web.
- No se versionan (`.gitignore`): `.venv/`, `__pycache__/`, `historial.jsonl`, `voz.log`, `config.json`, `voz.ico`, `*.bak`.

## Sin verificar

- Que PyInstaller empaquete bien faster-whisper, ctranslate2 y las DLL de CUDA. Es el mayor riesgo técnico: probarlo primero, antes de mover datos o hacer el instalador.
- El tamaño final del instalador comprimido.
