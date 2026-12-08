# Directivas de Operación del Proyecto — Léxico

Léxico es una app de dictado por voz local para Windows (Whisper `large-v3-turbo` con faster-whisper), pensada para dictar en el chat del editor. El nombre visible es "Léxico"; el script (`voz.py`) y el mutex conservan el nombre "voz".

## 0. Alcance de Escritura (Regla Dura)
- **Todo el código vive en `voz.py`.** No partirlo en módulos ni agregar dependencias sin que César lo pida.
- **100 % local:** la app no hace conexiones de red; la única permitida es bajar el modelo la primera vez. No agregar telemetría, actualizador ni llamadas a servicios.
- **Alcance del producto:** solo dictado para programar (VS Code y editores parecidos, vocabulario por proyecto). No ampliarlo a otros usos.
- **Rutas:** `RAIZ` en `voz.py` es la carpeta del propio script; los datos personales se guardan ahí, junto al código. Todo vive en `C:\anticesar\lexico` (disco C, SSD); el modelo queda en la caché de Hugging Face (`~/.cache/huggingface`, también en C).
- **Datos personales:** `historial.jsonl`, `audios/`, `vocabulario.md`, `config.json` y `voz.log` no se versionan ni se copian fuera de esta máquina. Las pruebas no escriben en el historial real (redirigir `voz.HISTORIAL` y `voz.AUDIOS` a una carpeta temporal).
- **Hilos:** solo el hilo de Tk toca la ventana; los demás hilos mandan mensajes por `self.q`. La ventana no roba el foco (`WS_EX_NOACTIVATE`): el texto se pega en la ventana donde estaba el cursor.
- **Colores:** salen de `TEMAS`; un color nuevo se agrega a los tres temas.
- **Documentación:** un cambio de uso se refleja en `README.md` (sección Uso) y en el docstring de `voz.py`.

## 1. Protocolo de Gobernanza de Git
- **Cero commits o pushes autónomos:** todo commit requiere confirmación explícita previa con `git diff --stat`.
- **Protocolo de Cierre:** al terminar un cambio, ejecutar `git status` y mostrar un resumen.
- Repo `cesar32777/lexico`, rama `main`, licencia GPL-3.0. La cuenta dueña es `cesar32777`.

## 2. Estructura del workspace
El workspace es el repo `cesar32777/lexico` (privado, rama `main`), clonado en `C:\anticesar\lexico`. No hay carpeta `medios/` ni Drive: el repo no tiene binarios.
- **En este repo:**
  - `AGENTS.md`: reglas del workspace.
  - `voz.py`: la app completa (transcripción, pegado, ventana).
  - `iniciar.cmd`: abre la app sin consola (`pythonw`).
  - `pyproject.toml` y `uv.lock`: dependencias (Python 3.12, `uv`).
  - `vocabulario.ejemplo.md`: plantilla del vocabulario global; la app crea `vocabulario.md` a partir de ella.
  - `README.md`: instalación y uso.
  - `HANDOFF_EJECUTABLE.md`: propuesta, sin empezar, para convertir la app en un instalador `.exe`.
  - `LICENSE`: GPL-3.0.
- **Fuera del repo (solo en esta máquina, ignorados):**
  - `vocabulario.md`: vocabulario global personal.
  - `config.json`: tema, carpetas de proyectos y ventana fijada.
  - `historial.jsonl`: todas las transcripciones (`crudo`, `final`, `audio` y, si se corrigió, `corregido`; las frases de calibración llevan además `calibracion: true` y no se listan en la ventana).
  - `audios/`: el WAV de cada dictado (16 kHz, ~2 MB por minuto), nombrado por fecha.
  - `voz.log`: errores de la app cuando corre sin consola.
  - `voz.ico`: icono generado por `voz.py --accesos`.
  - `.venv/`, `__pycache__/` y `*.bak`.
- **En otros workspaces:** el vocabulario de cada proyecto vive en `<proyecto>/.claude/voz.md`, en el repo de ese proyecto.

## 3. Correr y verificar
- **Entorno:** `uv sync` crea `.venv/`. La app se abre con `iniciar.cmd` o con el acceso directo "Léxico" (`.venv\Scripts\python voz.py --accesos` los crea).
- **Una sola instancia:** un mutex impide abrir dos. Un cambio en `voz.py` se ve hasta cerrar la app y volver a abrirla. Antes de cerrarla, avisar a César: es la app con la que dicta.
- **Sin ventana:** `.venv\Scripts\python voz.py --archivo <audio> --workspace <ruta>` transcribe un archivo e imprime el prompt, el texto crudo y el final. Ojo: también escribe en el `historial.jsonl` y en `audios/` reales; para medir sin tocarlos, importar `voz` desde un script y redirigir `voz.HISTORIAL` y `voz.AUDIOS`.
- **Pruebas de la ventana:** no hay pruebas automáticas. Se instancia `voz.App(tema)` desde un script (sin pasar por `main()`), con `voz.pegar` y los ganchos de `keyboard` sustituidos por funciones vacías: el `pegar` real manda Ctrl+V a la ventana activa y F9 queda enganchada en todo el sistema.
- **Errores:** con `pythonw` no hay consola; se leen en `voz.log`.

## 4. Subagentes
- Cuando el trabajo se reparte en subagentes (revisión de un cambio, pruebas, búsquedas), se despliegan con el modelo **Opus 5.5** (`model: "opus"`).
- Arrancan en frío: el brief lleva el archivo exacto, el formato de salida y la condición de cierre verificable, además de las restricciones de la sección 3 (no cerrar la app de César, no pegar, no escribir en el historial real).
