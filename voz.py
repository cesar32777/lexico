"""Léxico: dictado local en español con Whisper, pensado para trabajar en VS Code.

F9 (o el botón) empieza a grabar; F9 otra vez transcribe, guarda y pega donde
esté el cursor. Mientras grabas se ve el texto en vivo. Mayús+F9 (o el botón de
pausa) apaga el micrófono sin perder lo dictado. El vocabulario sale de
vocabulario.md (junto a voz.py) + <proyecto>/.claude/voz.md del proyecto abierto en VS Code.
Al corregir un dictado en el historial, lo que cambias se agrega solo a los reemplazos de vocabulario.md.
Menú ≡ → Calibrar con frases: lees frases con tus palabras y aprende cómo las escribe mal Whisper.

Todo corre en esta computadora: el audio y el texto no salen de ella. Cada dictado queda en
historial.jsonl y su audio en audios/, para medir errores y adaptar el modelo a tu voz. La única
conexión que hace la app es bajar el modelo la primera vez, si aún no está en disco.

Si la GPU falla a media transcripción, el modelo se recarga y se reintenta una vez; si se cuelga,
la app avisa y se reinicia sola. El audio ya quedó en audios/ antes de transcribir.

Uso:
  iniciar.cmd                                                  # ventana de dictado
  uv run voz.py --archivo audio.wav --workspace <ruta>
"""
import argparse
import base64
import ctypes
import difflib
import importlib.util
import io
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

# ---------- Configuración ----------
NOMBRE = "Léxico"  # título de la ventana y de los accesos directos
RAIZ = Path(__file__).resolve().parent  # código y datos personales viven juntos
VOCAB_GLOBAL = RAIZ / "vocabulario.md"  # personal, no se versiona
VOCAB_EJEMPLO = RAIZ / "vocabulario.ejemplo.md"
HISTORIAL = RAIZ / "historial.jsonl"
AUDIOS = RAIZ / "audios"  # un WAV por dictado, para medir y adaptar el modelo a tu voz; no se versiona
CARPETAS_PROYECTOS_INICIAL = ["~/Documents"]  # se cambia con "carpetas_proyectos" en config.json
VOCAB_WORKSPACE = Path(".claude") / "voz.md"
TECLA = "f9"
MODELO = "large-v3-turbo"
COMPUTE_GPU = "int8_float16"  # mitad de VRAM que float16 (1.1 vs 2.1 GB), misma precisión medida
MAX_PROMPT_CHARS = 600  # Whisper solo usa ~224 tokens de contexto
SR = 16000
VENTANA_PARCIAL = 12  # segundos que transcribe cada pasada de la vista previa en vivo
MAX_HISTORIAL_UI = 100
CONFIG = RAIZ / "config.json"
ICONO_ARCHIVO = RAIZ / "voz.ico"
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# En estos editores solo se pega si el cursor está en un chat (webview o panel de chat);
# en documentos, terminal o paneles laterales el texto se queda en el portapapeles.
EDITORES = {"code.exe", "code - insiders.exe", "antigravity.exe", "cursor.exe", "windsurf.exe", "kiro.exe"}
MARCAS_CHAT = ("webview", "interactive-session", "interactive-input", "chat-")

# Temas: se elige en el pie de la ventana y se guarda en config.json
TEMAS = {
    "Oscuro": dict(FONDO="#16171b", PANEL="#1e2026", BORDE="#2b2e37", HOVER="#23262e", TEXTO="#ececf1",
                   TENUE="#8a8f9c", ACENTO="#6c8cff", ROJO="#ff5c5c", AMBAR="#f0a63a", GRIS="#3a3d46",
                   ICONO="#ffffff"),
    # Colores de Monokai Pro (Filter Spectrum), sacados del tema instalado en VS Code. El rojo no es
    # el del tema (#fc618d, que es rosa): al grabar tiene que verse rojo.
    "Monokai Pro": dict(FONDO="#191919", PANEL="#222222", BORDE="#363537", HOVER="#262527", TEXTO="#f7f1ff",
                        TENUE="#8b888f", ACENTO="#fce566", ROJO="#ff4040", AMBAR="#fd9353", GRIS="#525053",
                        ICONO="#222222"),
    "Claro": dict(FONDO="#f6f6f8", PANEL="#ffffff", BORDE="#dcdde3", HOVER="#ececf1", TEXTO="#1d1e22",
                  TENUE="#6b6f7b", ACENTO="#3d63e6", ROJO="#e0444a", AMBAR="#d98a14", GRIS="#b9bcc6",
                  ICONO="#ffffff"),
}
TEMA_INICIAL = "Oscuro"
FONDO = PANEL = BORDE = HOVER = TEXTO = TENUE = ACENTO = ROJO = AMBAR = GRIS = ICONO = ""
N_BARRAS = 40
N_AURA = 12  # cuadros del resplandor que late alrededor del micrófono al grabar
PULSO = 1.4  # segundos que dura cada latido


def leer_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_config(**cambios):
    CONFIG.write_text(json.dumps({**leer_config(), **cambios}, ensure_ascii=False, indent=2), encoding="utf-8")


def carpetas_proyectos():
    """Dónde se buscan los proyectos (hasta 2 niveles adentro)."""
    rutas = leer_config().get("carpetas_proyectos") or CARPETAS_PROYECTOS_INICIAL
    return [Path(r).expanduser() for r in rutas]


def aplicar_tema(nombre):
    nombre = nombre if nombre in TEMAS else TEMA_INICIAL
    globals().update(TEMAS[nombre])
    return nombre

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.restype = wintypes.HANDLE
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]


def traer_al_frente():
    """Sube la ventana ya abierta por si otra la tapa: sin fijar no hay otra forma de encontrarla,
    porque no tiene botón en la barra de tareas."""
    h = user32.FindWindowW("TkTopLevel", NOMBRE)
    if h and not user32.GetWindowLongPtrW(h, -20) & 0x8:  # WS_EX_TOPMOST: fijada, ya está encima
        for z in (-1, -2):  # HWND_TOPMOST y luego HWND_NOTOPMOST: sube sin fijarla ni darle el foco
            user32.SetWindowPos(h, z, 0, 0, 0, 0, 0x13)  # NOSIZE | NOMOVE | NOACTIVATE


def _cargar_dlls_cuda():
    spec = importlib.util.find_spec("nvidia")
    if not spec or not spec.submodule_search_locations:
        return
    for base in spec.submodule_search_locations:
        for sub in ("cublas", "cudnn"):
            d = Path(base) / sub / "bin"
            if d.is_dir():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ["PATH"]


# ---------- Vocabulario ----------
def leer_vocab(ruta: Path):
    terminos, reemplazos = [], []
    if not ruta.is_file():
        return terminos, reemplazos
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        linea = re.sub(r"^[-*]\s+", "", linea)
        if "->" in linea:
            mal, bien = (p.strip() for p in linea.split("->", 1))
            if mal and bien:
                reemplazos.append((mal, bien))
        else:
            terminos += [t.strip() for t in linea.split(",") if t.strip()]
    return terminos, reemplazos


def vocab_workspace(ws: Path | None):
    if not ws:
        return [], []
    # Solo el archivo propio de la app: CONTEXT.md, GLOSSARY.md, etc. son documentación, no vocabulario de voz
    return leer_vocab(ws / VOCAB_WORKSPACE)


def armar_prompt(terminos):
    """Whisper toma el prompt como lo dicho justo antes: una frase normal le sirve más que una lista
    (medido con voz sintética: 34 de 41 términos bien escritos contra 32 con "Vocabulario: a, b, c.")."""
    vistos, unicos = set(), []
    for t in terminos:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            unicos.append(t)
    inicio, cierre = "Hoy estuve trabajando con ", ". Ahora sigo con lo siguiente."
    elegidos, largo = [], len(inicio) + len(cierre)
    for t in unicos:
        if largo + len(t) + 2 > MAX_PROMPT_CHARS:
            break
        elegidos.append(t)
        largo += len(t) + 2
    if not elegidos:
        return None
    lista = elegidos[0] if len(elegidos) == 1 else f"{', '.join(elegidos[:-1])} y {elegidos[-1]}"
    return inicio + lista + cierre


def aplicar_reemplazos(texto, reemplazos):
    for mal, bien in reemplazos:
        # entre palabras también acepta coma, punto y coma o dos puntos: "TikToks, Chapel" -> "TikTok Shop"
        patron = r"[,;:]?\s+".join(re.escape(p) for p in mal.split())
        texto = re.sub(r"(?<!\w)" + patron + r"(?!\w)", bien, texto, flags=re.IGNORECASE)
    return texto


# ---------- Aprender de las correcciones ----------
# Palabras tan comunes que una regla basada solo en ellas rompería otros dictados
COMUNES = set("""a al algo ante con de del el en es esa ese eso esta este esto ha hay la las le les lo los me
mi mis muy ni no o os para pero por que qué se si sí sin su sus te tu tus un una uno unos unas y ya yo""".split())
_PALABRA = re.compile(r"\w+(?:[-'.]\w+)*")
_candado_historial = threading.Lock()  # el hilo del final agrega líneas; corregir reescribe el archivo


def _sin_acentos(t):
    return unicodedata.normalize("NFD", t).encode("ascii", "ignore").decode().lower()


def _es_flexion(mal, bien):
    """Palabras comunes cambiadas por otra forma de sí mismas ("Revisar" -> "Revisa", "unas dudas" ->
    "una duda"): es redactar, y como regla cambiaría esas palabras en todos los dictados. Si la palabra
    nueva lleva mayúsculas que la vieja no tenía ("vercell" -> "Vercel"), es un nombre y sí cuenta."""
    pm, pb = mal.split(), bien.split()
    if len(pm) != len(pb):
        return False
    for m, b in zip(pm, pb):
        if any(c.isupper() for c in b[1:]) or (b[0].isupper() and not m[0].isupper()):
            return False
        m, b = _sin_acentos(m), _sin_acentos(b)
        comun = len(next((m[:k] for k in range(min(len(m), len(b)), 0, -1) if m[:k] == b[:k]), ""))
        if comun < min(3, len(m), len(b)) or len(m) - comun > 3 or len(b) - comun > 3:
            return False
    return True


def reglas_de_correccion(antes, despues, terminos=()):
    """Pares (mal, bien) de lo que cambió al corregir un dictado. Solo cambios cortos (hasta 5 palabras)
    que no sean de puros acentos, mayúsculas al inicio, otra forma de la misma palabra ni palabras
    comunes: eso es redactar, no un error de Whisper que vaya a repetirse. Un cambio de solo mayúsculas cuenta si `bien` es un término
    del vocabulario ("supabase" -> "Supabase")."""
    a, b = _PALABRA.findall(antes), _PALABRA.findall(despues)
    # se alinea sin mayúsculas: si no, una palabra vecina que solo cambia de mayúscula ("Sigue" -> "sigue")
    # se pega a la regla y la vuelve inútil; los cambios de mayúsculas se ven palabra por palabra
    cambios = []
    sm = difflib.SequenceMatcher(a=[x.lower() for x in a], b=[x.lower() for x in b], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            cambios += [(i, i + 1, j, j + 1) for i, j in zip(range(i1, i2), range(j1, j2)) if a[i] != b[j]]
        elif tag == "replace" and i2 - i1 <= 5 and j2 - j1 <= 5:
            cambios.append((i1, i2, j1, j2))
    reglas = []
    for i1, i2, j1, j2 in cambios:
        mal, bien = " ".join(a[i1:i2]), " ".join(b[j1:j2])
        if mal.lower() == bien.lower():
            if bien not in terminos and not any(c.isupper() for c in bien[1:]):  # "github" -> "GitHub" sí; "la" -> "La" no
                continue
        elif _sin_acentos(mal) == _sin_acentos(bien):
            continue
        elif bien not in terminos and _es_flexion(mal, bien):
            continue
        if len(mal) < 4 or all(p.lower() in COMUNES for p in a[i1:i2]):
            continue
        if (mal, bien) not in reglas:
            reglas.append((mal, bien))
    return reglas


# ---------- Calibración ----------
# Frases para leer en voz alta: el texto se conoce, así que no hay que corregir nada. Dos por término.
PLANTILLAS_CALIBRACION = [
    "Revisa lo de {t} antes de seguir.",
    "Ahora vamos a trabajar con {t}.",
    "Tengo una duda sobre {t}, ¿me ayudas?",
    "El problema está en {t}, no en lo demás.",
    "Quiero que uses {t} en este proyecto.",
    "Ya quedó lo de {t}, sigue con lo siguiente.",
]


def frases_calibracion(terminos):
    """[(frase, término)]: una vuelta con todos los términos y luego otra con otra plantilla, para que
    el mismo término no salga seguido y la segunda vuelta ya use las reglas aprendidas en la primera."""
    vistos, unicos = set(), []
    for t in terminos:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            unicos.append(t)
    n = len(PLANTILLAS_CALIBRACION)
    return [(PLANTILLAS_CALIBRACION[(k + vuelta * 3) % n].format(t=t), t)
            for vuelta in range(2) for k, t in enumerate(unicos)]


def guardar_reglas(reglas, ruta=None):
    """Agrega las reglas al final de "## Reemplazos" del vocabulario global. Si ya hay una regla para
    lo mismo, se queda la que estaba. Devuelve las que agregó."""
    ruta = ruta or VOCAB_GLOBAL
    _, existentes = leer_vocab(ruta)
    ya = {m.lower() for m, _ in existentes}
    nuevas = [(m, b) for m, b in reglas if m.lower() not in ya]
    if not nuevas:
        return []
    lineas = ruta.read_text(encoding="utf-8").splitlines() if ruta.is_file() else []
    i = next((k for k, l in enumerate(lineas) if l.strip().lower() == "## reemplazos"), None)
    if i is None:
        lineas += ["", "## Reemplazos"]
        i = len(lineas) - 1
    fin = next((k for k in range(i + 1, len(lineas)) if lineas[k].startswith("## ")), len(lineas))
    while fin > i + 1 and not lineas[fin - 1].strip():
        fin -= 1
    lineas[fin:fin] = [f"{m} -> {b}" for m, b in nuevas]
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return nuevas


# ---------- Workspace activo ----------
_cache_ws: dict[str, Path | None] = {}


def titulo_de(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def titulo_ventana_activa():
    return titulo_de(user32.GetForegroundWindow())


def buscar_carpeta(nombre: str):
    if nombre in _cache_ws:
        return _cache_ws[nombre]
    encontrado = None
    for base in carpetas_proyectos():
        for candidato in [base / nombre, *base.glob(f"*/{nombre}")]:
            if candidato.is_dir():
                encontrado = candidato
                break
        if encontrado:
            break
    _cache_ws[nombre] = encontrado
    return encontrado


def workspace_desde_titulo(titulo: str):
    """'archivo.py - test - Visual Studio Code' -> carpeta 'test'."""
    if "Visual Studio Code" not in titulo:
        return None
    partes = [p.strip("● ").strip() for p in titulo.split(" - ")][:-1]
    for parte in reversed(partes):
        if not parte or any(c in parte for c in '<>:"/\\|?*'):
            continue
        ws = buscar_carpeta(parte)
        if ws:
            return ws
    return None


def listar_workspaces():
    """Carpetas con pinta de proyecto (.git, AGENTS.md, .claude o package.json), hasta 2 niveles."""
    marcas = (".git", "AGENTS.md", ".claude", "package.json")
    es_proyecto = lambda d: any((d / m).exists() for m in marcas)
    hijos = lambda d: sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")
                             and p.name != "node_modules")
    res = []
    for base in carpetas_proyectos():
        try:
            for d in hijos(base):
                if es_proyecto(d):
                    res.append((d.name, d))
                for s in hijos(d):
                    if es_proyecto(s):
                        res.append((f"{d.name} / {s.name}", s))
        except OSError:
            continue
    return res


# ---------- Historial ----------
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def leer_historial():
    """Transcripciones guardadas, la más reciente primero."""
    if not HISTORIAL.is_file():
        return []
    entradas = []
    for linea in HISTORIAL.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(linea)
        except ValueError:
            continue
        if e.get("final") and not e.get("calibracion"):  # las frases de calibración no se listan
            entradas.append(e)
    return entradas[::-1][:MAX_HISTORIAL_UI]


def texto_de(entrada):
    """Lo que se muestra y se copia: la corrección si la hay."""
    return entrada.get("corregido") or entrada["final"]


def guardar_correccion(entrada, texto):
    """Pone "corregido" en la línea del historial de esa entrada; crudo y final se quedan como
    estaban, para medir después cuánto se equivoca Whisper. Devuelve False si no la encontró."""
    with _candado_historial:
        lineas = HISTORIAL.read_text(encoding="utf-8").splitlines()
        for k in range(len(lineas) - 1, -1, -1):
            try:
                e = json.loads(lineas[k])
            except ValueError:
                continue
            if e.get("fecha") == entrada.get("fecha") and e.get("final") == entrada.get("final"):
                e["corregido"] = texto
                lineas[k] = json.dumps(e, ensure_ascii=False)
                break
        else:
            return False
        temporal = HISTORIAL.with_name(HISTORIAL.name + ".tmp")
        temporal.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        temporal.replace(HISTORIAL)
        return True


def fecha_corta(iso):
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    if dt.date() == datetime.now().date():
        return f"{dt:%H:%M}"
    return f"{dt.day} {MESES[dt.month - 1]} {dt:%H:%M}"


# ---------- Transcripción ----------
class Dictado:
    def __init__(self, avisar=print):
        _cargar_dlls_cuda()
        from faster_whisper.utils import download_model

        # 100 % local: el modelo se lee del disco sin tocar la red. Solo si aún no está
        # (primera vez) se descarga; es la única conexión que hace la app.
        try:
            self.ruta = download_model(MODELO, local_files_only=True)
        except Exception:
            avisar("Descargando el modelo (1.6 GB, solo esta vez)…")
            self.ruta = download_model(MODELO)
        self._cargar()
        self.candado = threading.Lock()  # el parcial y el final no corren a la vez
        # Con el final pendiente, el parcial cede el turno: el final solo espera, como mucho,
        # a la pasada de vista previa que ya estaba corriendo.
        self.final_pendiente = threading.Event()

    def _cargar(self):
        from faster_whisper import WhisperModel

        try:
            self.modelo = WhisperModel(self.ruta, device="cuda", compute_type=COMPUTE_GPU)
            self.dispositivo = "GPU"
        except Exception as e:  # sin CUDA: CPU es más lento pero funciona
            print(f"[voz] CUDA no disponible ({e}); usando CPU")
            self.modelo = WhisperModel(self.ruta, device="cpu", compute_type="int8")
            self.dispositivo = "CPU"

    def _vocab(self, ws):
        t_glob, r_glob = leer_vocab(VOCAB_GLOBAL)
        t_ws, r_ws = vocab_workspace(ws)
        # lo del workspace primero: es lo más específico
        return armar_prompt(t_ws + t_glob), r_ws + r_glob

    def _correr(self, audio, prompt, beam, cede=False):
        with self.candado:
            if cede and self.final_pendiente.is_set():
                return ""
            try:
                return self._whisper(audio, prompt, beam)
            except Exception as e:
                if cede:  # la vista previa no recarga: lo hace el final, que sí importa
                    raise
                # un reinicio del driver de la GPU deja el modelo inservible: se recarga y se reintenta una vez
                print(f"[voz] falló la transcripción ({e}); recargo el modelo y reintento")
                self._cargar()
                return self._whisper(audio, prompt, beam)

    def _whisper(self, audio, prompt, beam):
        segmentos, _ = self.modelo.transcribe(
            audio,
            language="es",
            initial_prompt=prompt,
            beam_size=beam,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(s.text.strip() for s in segmentos).strip()

    def parcial(self, audio, ws: Path | None):
        """Vista previa rápida mientras se graba; no se guarda."""
        prompt, reemplazos = self._vocab(ws)
        return aplicar_reemplazos(self._correr(audio, prompt, 1, cede=True), reemplazos)

    def transcribir(self, audio, ws: Path | None, referencia=None):
        """`referencia`: el texto que se leyó en la calibración; se guarda como la corrección."""
        # el audio se guarda antes de transcribir: si la GPU se cuelga, el dictado no se pierde
        fecha = datetime.now()
        nombre = guardar_audio(audio, fecha)
        self.final_pendiente.set()
        try:
            prompt, reemplazos = self._vocab(ws)
            t0 = time.perf_counter()
            crudo = self._correr(audio, prompt, 5)
        finally:
            self.final_pendiente.clear()
        final = aplicar_reemplazos(crudo, reemplazos)
        segundos = time.perf_counter() - t0
        if not final and nombre:  # sin texto (solo silencio) no se guarda nada, como antes
            (AUDIOS / nombre).unlink(missing_ok=True)
        if final:
            with _candado_historial, HISTORIAL.open("a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "fecha": fecha.isoformat(timespec="seconds"),
                    "workspace": ws.name if ws else None,
                    "crudo": crudo,
                    "final": final,
                    "audio": nombre,
                    **({"corregido": referencia, "calibracion": True} if referencia else {}),
                }, ensure_ascii=False) + "\n")
        return final, crudo, prompt, segundos


def guardar_audio(audio, fecha):
    """Guarda el dictado en audios/ como WAV de 16 kHz y 16 bits (~2 MB por minuto). Devuelve el nombre
    del archivo, o None si no se pudo: el dictado no se pierde por eso."""
    import wave

    import numpy as np

    try:
        AUDIOS.mkdir(exist_ok=True)
        base = f"{fecha:%Y-%m-%d_%H-%M-%S}"
        ruta, n = AUDIOS / f"{base}.wav", 2
        while ruta.exists():
            ruta, n = AUDIOS / f"{base}_{n}.wav", n + 1
        with wave.open(str(ruta), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return ruta.name
    except OSError as e:
        print(f"[voz] no se guardó el audio: {e}")
        return None


def leer_audio(ruta):
    """Decodifica a mono 16 kHz. No usa faster_whisper.decode_audio: falla con av 15+."""
    import av
    import numpy as np

    partes = []
    with av.open(ruta) as contenedor:
        rs = av.AudioResampler(format="s16", layout="mono", rate=SR)
        for frame in contenedor.decode(audio=0):
            partes += [f.to_ndarray().reshape(-1) for f in rs.resample(frame)]
        partes += [f.to_ndarray().reshape(-1) for f in rs.resample(None)]
    return np.concatenate(partes).astype(np.float32) / 32768.0


def dibujar_microfono(im, fondo, trazo):
    """Pinta un círculo de color `fondo` con un micrófono de color `trazo` sobre toda la imagen."""
    from PIL import ImageDraw

    n = im.width
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, n - 1, n - 1), fill=fondo)
    c, u = n / 2, n / 100
    linea = int(4 * u)
    d.rounded_rectangle((c - 9 * u, c - 27 * u, c + 9 * u, c + 5 * u), radius=9 * u, fill=trazo)
    d.arc((c - 17 * u, c - 15 * u, c + 17 * u, c + 17 * u), start=0, end=180, fill=trazo, width=linea)
    d.line((c, c + 17 * u, c, c + 26 * u), fill=trazo, width=linea)
    d.line((c - 9 * u, c + 26 * u, c + 9 * u, c + 26 * u), fill=trazo, width=linea)
    return im


def crear_accesos():
    """Genera voz.ico y los accesos directos de la app en el escritorio y el menú Inicio."""
    from PIL import Image

    im = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    dibujar_microfono(im, TEMAS["Oscuro"]["ACENTO"], "#ffffff")
    im.resize((256, 256), Image.LANCZOS).save(
        ICONO_ARCHIVO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    escritorio = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
        capture_output=True, text=True).stdout.strip() or str(Path.home() / "Desktop")
    inicio = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for carpeta in (Path(escritorio), inicio):
        (carpeta / "Voz.lnk").unlink(missing_ok=True)  # nombre anterior de la app
        lnk = carpeta / f"{NOMBRE}.lnk"
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              f"$s.TargetPath='{pythonw}';$s.Arguments='\"{Path(__file__).resolve()}\"';"
              f"$s.WorkingDirectory='{RAIZ}';$s.IconLocation='{ICONO_ARCHIVO},0';"
              f"$s.Description='Dictado por voz';$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
        print(f"creado: {lnk}")


def mezclar(a, b, t):
    """Color intermedio entre dos "#rrggbb": t=0 da `a` y t=1 da `b`."""
    ca, cb = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def exe_de(hwnd):
    """Nombre del ejecutable dueño de una ventana, en minúsculas ('code.exe')."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return ""
        return Path(buf.value).name.lower()
    finally:
        kernel32.CloseHandle(h)


def hilo_uia():
    """Contexto para usar UI Automation (COM) desde un hilo que no es el principal."""
    import uiautomation as auto

    return auto.UIAutomationInitializerInThread()


def foco_en_chat():
    """(en_chat, nombre): si el elemento con el foco está dentro de un chat (webview o panel de
    chat del editor) y el nombre del chat si lo expone ('Claude Code').

    Chromium expone su árbol de accesibilidad solo cuando alguien lo pide: la primera consulta
    puede devolver un panel genérico, por eso se reintenta hasta ver el documento web.
    Si no se logra saber, devuelve (False, '') (no pegar es lo seguro).
    """
    import uiautomation as auto

    for _ in range(5):
        clases, web, nombre = [], False, ""
        c = auto.GetFocusedControl()
        while c:
            clases.append(c.ClassName or "")
            web = web or c.AutomationId == "RootWebArea"
            if c.AutomationId == "active-frame" and not nombre:
                nombre = c.Name
            c = c.GetParentControl()
        if web:
            return any(tok.startswith(MARCAS_CHAT) for cl in clases for tok in cl.split()), nombre
        time.sleep(0.25)
    return False, ""


def pegar(texto, hwnd_destino=None, hwnd_propia=None):
    """Copia al portapapeles y pega donde está el cursor. En editores de código solo pega en el chat.

    Devuelve True si pegó, False si lo dejó solo en el portapapeles.
    """
    import keyboard
    import pyperclip

    pyperclip.copy(texto)
    if hwnd_destino and user32.GetForegroundWindow() == hwnd_propia:
        user32.SetForegroundWindow(hwnd_destino)
        time.sleep(0.08)
    if exe_de(user32.GetForegroundWindow()) in EDITORES and not foco_en_chat()[0]:
        return False
    keyboard.send("ctrl+v")
    return True


# ---------- Ventana ----------
class App:
    def __init__(self, tema):
        import tkinter as tk

        self.tk = tk
        self.tema, self.reiniciar = tema, False
        self.menu_ancla = None
        self.q = queue.Queue()  # los hilos mandan aquí; solo el hilo de Tk toca la UI
        self.estado = "cargando"  # cargando | listo | grabando | pausado | transcribiendo
        self.d = None
        self.bloques, self.stream, self.gen = [], None, 0
        self.tecla_abajo = False
        self.ws = self.ws_grabacion = self.ws_fijo = None
        self.menu = None
        self.abiertos: set[str] = set()
        self.lista_visible = False  # las transcripciones empiezan plegadas
        self.fijada = leer_config().get("fijada", True)  # siempre encima de las demás ventanas
        self.texto_carga = "Cargando modelo…"
        self.hwnd = self.hwnd_destino = None
        self.titulo_visto = ""
        self.nivel = 0.0
        self.niveles = deque([0.0] * N_BARRAS, maxlen=N_BARRAS)
        self.t_inicio = self.t_grabado = 0.0  # inicio del tramo actual y segundos de los tramos ya pausados
        self.i_aura = -1
        self.aviso, self.aviso_hasta = "", 0.0
        self.entradas = []
        self.editor = None  # ventana de corregir un dictado
        self.calib = None  # calibración en curso: frases, posición, aciertos por término y reglas
        self._construir()
        threading.Thread(target=self._cargar_modelo, daemon=True).start()
        threading.Thread(target=self._vigilar_destino, daemon=True).start()
        self.root.after(40, self._tick)

    # ----- construcción -----
    def _construir(self):
        tk = self.tk
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        self.root = root = tk.Tk()
        root.title(NOMBRE)
        root.overrideredirect(True)
        root.attributes("-topmost", self.fijada)
        s = root.winfo_fpixels("1i") / 96
        self.px = px = lambda n: int(round(n * s))
        ancho, self.alto_completo = px(380), px(640)
        root.configure(bg=BORDE)
        self.cuerpo = cuerpo = tk.Frame(root, bg=FONDO)
        cuerpo.pack(fill="both", expand=True, padx=1, pady=1)

        # Cabecera (también sirve para arrastrar)
        cab = tk.Frame(cuerpo, bg=FONDO)
        cab.pack(fill="x", padx=(px(16), px(10)), pady=(px(12), 0))
        titulo = tk.Label(cab, text=NOMBRE, font=("Segoe UI Semibold", 12), fg=TEXTO, bg=FONDO)
        titulo.pack(side="left")
        # Los botones se empacan antes que el chip para que un nombre de proyecto largo no los tape
        self._icono(cab, "", self.cerrar, ROJO).pack(side="right")
        self.btn_menu = self._icono(cab, "", self._menu_opciones)
        self.btn_menu.pack(side="right")
        self.btn_pin = self._icono(cab, "", self._alternar_fijada)
        self.btn_pin.pack(side="right")
        self._pintar_pin()
        self.chip = tk.Label(cab, text="", font=("Segoe UI", 9), fg=TENUE, bg=PANEL,
                             padx=px(8), pady=px(2), cursor="hand2")
        self.chip.pack(side="left", padx=px(10))
        self.chip.bind("<Button-1>", lambda e: self._menu_ws())
        self.chip.bind("<Enter>", lambda e: self.chip.config(bg=BORDE))
        self.chip.bind("<Leave>", lambda e: self.chip.config(bg=PANEL))
        root.bind_all("<Button-1>", self._clic, add="+")
        self._pintar_chip()
        for w in (cab, titulo):
            w.bind("<Button-1>", self._ini_arrastre)
            w.bind("<B1-Motion>", self._arrastrar)

        # Botón de micrófono
        # Todas las imágenes llevan el mismo margen alrededor (ahí cabe el aura) para que nada se mueva.
        tam, margen = px(84), px(12)
        self.aura = [self._imagen_boton(ROJO, tam, margen, 0.15 + 0.85 * i / (N_AURA - 1)) for i in range(N_AURA)]
        self.imgs = {e: self._imagen_boton(c, tam, margen) for e, c in
                     (("cargando", GRIS), ("listo", ACENTO), ("pausado", mezclar(ROJO, FONDO, 0.55)),
                      ("transcribiendo", AMBAR))}
        self.imgs["grabando"] = self.aura[0]
        self.boton = tk.Label(cuerpo, image=self.imgs["cargando"], bg=FONDO, cursor="hand2", bd=0)
        self.boton.pack(pady=(px(2), 0))
        self.boton.bind("<Button-1>", lambda e: self.alternar())
        # Pausa: solo se ve mientras hay un dictado abierto (_poner_estado lo pone y lo quita)
        self.btn_pausa = self._icono(cuerpo, "", self.pausar)
        self.btn_pausa.config(font=("Segoe MDL2 Assets", 13))

        # Barras de nivel
        self.ancho_barras, self.alto_barras = px(6) * N_BARRAS, px(34)
        self.cv = tk.Canvas(cuerpo, width=self.ancho_barras, height=self.alto_barras, bg=FONDO,
                            highlightthickness=0)
        self.cv.pack()
        self.barras = [self.cv.create_rectangle(0, 0, 0, 0, fill=BORDE, outline="") for _ in range(N_BARRAS)]

        self.lbl_estado = tk.Label(cuerpo, text="Cargando modelo…", font=("Segoe UI", 10), fg=TENUE, bg=FONDO)
        self.lbl_estado.pack(pady=(px(6), 0))
        self.lbl_destino = tk.Label(cuerpo, text="Pega en: haz clic en la ventana donde quieres el texto",
                                    font=("Segoe UI", 8), fg=TENUE, bg=FONDO)
        self.lbl_destino.pack(pady=(px(2), px(10)))

        # Texto en vivo
        caja = tk.Frame(cuerpo, bg=PANEL)
        caja.pack(fill="x", padx=px(16))
        self.vivo = tk.Text(caja, height=5, wrap="word", bg=PANEL, fg=TEXTO, bd=0, highlightthickness=0,
                            padx=px(12), pady=px(10), font=("Segoe UI", 11), cursor="arrow", takefocus=0)
        self.vivo.pack(fill="x")
        self.vivo.tag_configure("tenue", foreground=TENUE)
        self._poner_vivo("Aquí aparece lo que vas diciendo.", tenue=True)

        # Historial: empieza plegado; la cabecera lo abre y lo cierra (_alternar_lista empaca la lista)
        fila = tk.Frame(cuerpo, bg=FONDO)
        fila.pack(fill="x", padx=px(16), pady=(px(14), px(10)))
        self.lbl_hist = tk.Label(fila, text="Transcripciones", font=("Segoe UI Semibold", 10), fg=TEXTO, bg=FONDO,
                                 cursor="hand2")
        self.lbl_hist.pack(side="left")
        self.lbl_hist.bind("<Button-1>", lambda e: self._alternar_lista())
        self.lnk_todo = self._enlace(fila, "Mostrar", self._alternar_lista)
        self.lnk_todo.pack(side="right")

        self.hist = tk.Text(cuerpo, wrap="word", bg=FONDO, fg=TEXTO, bd=0, highlightthickness=0,
                            padx=px(16), pady=px(2), font=("Segoe UI", 10), cursor="arrow", takefocus=0)
        self.hist.tag_configure("meta", font=("Segoe UI", 8), foreground=TENUE, spacing1=px(9))
        self.hist.tag_configure("txt", spacing3=px(3), lmargin1=px(16), lmargin2=px(16))
        self.hist.tag_configure("flecha", font=("Segoe UI", 10))
        self.hist.tag_configure("copiar", font=("Segoe UI Semibold", 9), foreground=ACENTO,
                                lmargin1=px(16), spacing3=px(4))
        self.hist.tag_configure("vacio", foreground=TENUE, spacing1=px(9))
        self.hist.tag_bind("copiar", "<Enter>", lambda e: self.hist.config(cursor="hand2"))
        self.hist.tag_bind("copiar", "<Leave>", lambda e: self.hist.config(cursor="arrow"))
        self._cargar_historial()

        # Abajo a la derecha, con el alto justo de lo que se ve
        root.update_idletasks()
        alto = cuerpo.winfo_reqheight() + 2
        root.geometry(f"{ancho}x{alto}+{root.winfo_screenwidth() - ancho - px(24)}"
                      f"+{root.winfo_screenheight() - alto - px(72)}")

        # No robar el foco: el texto debe pegarse en la ventana donde estabas
        root.update_idletasks()
        try:
            self.hwnd = int(root.wm_frame(), 16)
        except ValueError:
            self.hwnd = root.winfo_id()
        estilo = user32.GetWindowLongPtrW(self.hwnd, -20)
        user32.SetWindowLongPtrW(self.hwnd, -20, estilo | 0x08000000)  # WS_EX_NOACTIVATE
        try:  # esquinas redondeadas en Windows 11
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(self.hwnd), 33, ctypes.byref(ctypes.c_int(2)), 4)
        except Exception:
            pass

        import keyboard

        keyboard.on_press_key(TECLA, self._tecla_abajo, suppress=True)
        keyboard.on_release_key(TECLA, self._tecla_arriba, suppress=True)

    def _imagen_boton(self, color, tam, margen=0, aura=0.0):
        """Círculo con micrófono, dibujado a 4x y reducido para que salga suave.

        Alrededor queda un `margen` del color del fondo; `aura` (0 a 1) lo llena con un resplandor
        del mismo color del círculo, más grande e intenso cuanto mayor es.
        """
        from PIL import Image, ImageDraw, ImageFilter

        n, m = tam * 4, margen * 4
        im = Image.new("RGB", (n + 2 * m, n + 2 * m), FONDO)
        if aura:
            halo = Image.new("L", im.size, 0)
            sale = m * (0.15 + 0.3 * aura)  # cuánto asoma del círculo; el desenfoque no llega al borde
            ImageDraw.Draw(halo).ellipse((m - sale, m - sale, m + n + sale, m + n + sale), fill=int(230 * aura))
            im.paste(color, mask=halo.filter(ImageFilter.GaussianBlur(m * 0.17)))
        disco = dibujar_microfono(Image.new("RGBA", (n, n), (0, 0, 0, 0)), color, ICONO)
        im.paste(disco, (m, m), disco)
        buf = io.BytesIO()
        im.resize((tam + 2 * margen, tam + 2 * margen), Image.LANCZOS).save(buf, "PNG")
        return self.tk.PhotoImage(data=base64.b64encode(buf.getvalue()))

    def _enlace(self, padre, texto, accion):
        lbl = self.tk.Label(padre, text=texto, font=("Segoe UI", 9), fg=TENUE, bg=FONDO, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: accion())
        lbl.bind("<Enter>", lambda e: lbl.config(fg=ACENTO))
        lbl.bind("<Leave>", lambda e: lbl.config(fg=TENUE))
        return lbl

    def _icono(self, padre, glifo, accion, sobre=None):
        """Botón de la cabecera: un glifo de la fuente de iconos de Windows."""
        lbl = self.tk.Label(padre, text=glifo, font=("Segoe MDL2 Assets", 10), fg=TENUE, bg=FONDO,
                            cursor="hand2", padx=self.px(6), pady=self.px(4))
        lbl.reposo = TENUE  # color cuando el ratón no está encima
        lbl.bind("<Button-1>", lambda e: accion())
        lbl.bind("<Enter>", lambda e: lbl.config(fg=sobre or TEXTO))
        lbl.bind("<Leave>", lambda e: lbl.config(fg=lbl.reposo))
        return lbl

    # ----- fijar encima de las demás ventanas -----
    def _pintar_pin(self):
        self.btn_pin.reposo = ACENTO if self.fijada else TENUE
        self.btn_pin.config(text="" if self.fijada else "", fg=self.btn_pin.reposo)

    def _alternar_fijada(self):
        self.fijada = not self.fijada
        self.root.attributes("-topmost", self.fijada)
        guardar_config(fijada=self.fijada)
        self._pintar_pin()
        self._avisar("Fijada: siempre encima" if self.fijada else "Suelta: otras ventanas pueden taparla")

    def _clic(self, e):
        """Cualquier clic en la ventana: la sube si no está fijada y cierra el menú si fue fuera de él."""
        try:
            if not self.fijada:  # no toma el foco, así que Windows no la sube sola al hacerle clic
                self.root.attributes("-topmost", True)
                self.root.attributes("-topmost", False)
        except self.tk.TclError:  # el clic fue en cerrar: la ventana ya no existe
            return
        if not self.menu:
            return
        w = str(e.widget)
        if not (w.startswith(str(self.menu)) or w == str(self.menu_ancla)):
            self._cerrar_menu()

    def _ini_arrastre(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _arrastrar(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    # ----- contenido -----
    def _poner_vivo(self, texto, tenue=False):
        self.vivo.config(state="normal")
        self.vivo.delete("1.0", "end")
        self.vivo.insert("1.0", texto, ("tenue",) if tenue else ())
        self.vivo.see("end")
        self.vivo.config(state="disabled")

    @staticmethod
    def _clave(e):
        return f"{e.get('fecha')}|{e['final'][:30]}"

    def _cargar_historial(self, releer=True):
        """Acordeón: cada transcripción es una línea; clic la expande con su botón Copiar."""
        if releer:
            self.entradas = leer_historial()
        h = self.hist
        scroll = h.yview()[0]
        h.config(state="normal")
        h.delete("1.0", "end")
        for tag in h.tag_names():
            if re.fullmatch(r"[eck]\d+", tag):
                h.tag_delete(tag)
        if not self.entradas:
            h.insert("end", "Aún no hay transcripciones guardadas.", ("vacio",))
        for i, e in enumerate(self.entradas):
            tag, abierto = f"e{i}", self._clave(e) in self.abiertos
            h.insert("end", "▾  " if abierto else "▸  ", ("meta", "flecha", tag))
            h.insert("end", f"{fecha_corta(e.get('fecha'))} · {e.get('workspace') or 'sin workspace'}\n",
                     ("meta", tag))
            texto = texto_de(e)
            if abierto:
                h.insert("end", texto + "\n", ("txt", tag))
                h.insert("end", "Copiar", ("copiar", f"c{i}"))
                h.insert("end", "      ", ("copiar",))
                h.insert("end", "Corregir", ("copiar", f"k{i}"))
                h.insert("end", "\n", ("copiar",))
                h.tag_bind(f"c{i}", "<Button-1>", lambda ev, i=i: self._copiar(i))
                h.tag_bind(f"k{i}", "<Button-1>", lambda ev, i=i: self._corregir(i))
            else:
                corto = texto if len(texto) <= 48 else texto[:48].rstrip() + "…"
                h.insert("end", corto + "\n", ("txt", tag))
            h.tag_bind(tag, "<Button-1>", lambda ev, i=i: self._alternar_entrada(i))
            h.tag_bind(tag, "<Enter>", lambda ev, t=tag: (h.tag_configure(t, background=HOVER),
                                                          h.config(cursor="hand2")))
            h.tag_bind(tag, "<Leave>", lambda ev, t=tag: (h.tag_configure(t, background=""),
                                                          h.config(cursor="arrow")))
        h.config(state="disabled")
        h.yview_moveto(scroll)
        self._pintar_cabecera_lista()

    def _pintar_cabecera_lista(self):
        flecha = "▾" if self.lista_visible else "▸"
        self.lbl_hist.config(text=f"{flecha}  Transcripciones ({len(self.entradas)})")
        self.lnk_todo.config(text="Ocultar" if self.lista_visible else "Mostrar")

    def _alternar_entrada(self, i):
        clave = self._clave(self.entradas[i])
        self.abiertos ^= {clave}
        self._cargar_historial(releer=False)

    def _alternar_lista(self):
        """Oculta o muestra toda la lista; la ventana se encoge manteniendo fijo su borde inferior."""
        r = self.root
        abajo = r.winfo_y() + r.winfo_height()
        self.lista_visible = not self.lista_visible
        if self.lista_visible:
            self.hist.pack(fill="both", expand=True, pady=(0, self.px(10)))
            alto = self.alto_completo
        else:
            self.hist.pack_forget()
            r.update_idletasks()
            alto = self.cuerpo.winfo_reqheight() + 2
        r.geometry(f"{r.winfo_width()}x{alto}+{r.winfo_x()}+{max(0, abajo - alto)}")
        self._pintar_cabecera_lista()

    def _copiar(self, i):
        import pyperclip

        pyperclip.copy(texto_de(self.entradas[i]))
        self._avisar("Copiado al portapapeles")

    def _corregir(self, i):
        """Ventana para corregir un dictado. La principal no toma el foco (WS_EX_NOACTIVATE) y aquí hay
        que escribir: por eso es una ventana aparte."""
        tk, px = self.tk, self.px
        self._cerrar_editor()
        entrada = self.entradas[i]
        antes = texto_de(entrada)
        w = self.editor = tk.Toplevel(self.root, bg=FONDO)
        w.title(f"Corregir · {NOMBRE}")
        w.attributes("-topmost", True)
        tk.Label(w, text="Corrige el texto. Las palabras que cambies se agregan a los reemplazos del vocabulario.",
                 font=("Segoe UI", 9), fg=TENUE, bg=FONDO, anchor="w", justify="left",
                 wraplength=px(440)).pack(fill="x", padx=px(14), pady=(px(12), px(6)))
        caja = tk.Text(w, wrap="word", width=58, height=9, bg=PANEL, fg=TEXTO, insertbackground=TEXTO,
                       selectbackground=ACENTO, bd=0, highlightthickness=1, highlightbackground=BORDE,
                       highlightcolor=ACENTO, padx=px(10), pady=px(8), font=("Segoe UI", 10), undo=True)
        caja.insert("1.0", antes)
        caja.pack(fill="both", expand=True, padx=px(14))
        fila = tk.Frame(w, bg=FONDO)
        fila.pack(fill="x", padx=px(14), pady=px(10))

        def guardar(_=None):
            nuevo = " ".join(caja.get("1.0", "end").split())
            self._cerrar_editor()
            if nuevo and nuevo != antes:
                self._guardar_correccion(entrada, antes, nuevo)
            return "break"

        guardar_btn = tk.Label(fila, text="Guardar", font=("Segoe UI Semibold", 9), fg=ACENTO, bg=FONDO,
                               cursor="hand2")
        guardar_btn.bind("<Button-1>", guardar)
        guardar_btn.pack(side="right")
        self._enlace(fila, "Cancelar", self._cerrar_editor).pack(side="right", padx=px(14))
        tk.Label(fila, text="Ctrl+Enter guarda · Esc cancela", font=("Segoe UI", 8), fg=TENUE,
                 bg=FONDO).pack(side="left")
        w.bind("<Control-Return>", guardar)
        w.bind("<Escape>", lambda e: self._cerrar_editor())
        w.protocol("WM_DELETE_WINDOW", self._cerrar_editor)
        w.update_idletasks()  # encima de la ventana principal, sin salirse de la pantalla
        x = min(self.root.winfo_x(), w.winfo_screenwidth() - w.winfo_reqwidth() - px(8))
        y = max(0, self.root.winfo_y() - w.winfo_reqheight() - px(40))
        w.geometry(f"+{max(0, x)}+{y}")
        w.after(50, lambda: (w.lift(), w.focus_force(), caja.focus_set(), caja.mark_set("insert", "end")))

    def _cerrar_editor(self):
        if self.editor:
            self.editor.destroy()
            self.editor = None

    def _guardar_correccion(self, entrada, antes, nuevo):
        try:
            terminos = vocab_workspace(self.ws)[0] + leer_vocab(VOCAB_GLOBAL)[0]
            nuevas = guardar_reglas(reglas_de_correccion(antes, nuevo, terminos))
            guardado = guardar_correccion(entrada, nuevo)
        except OSError as e:
            self._avisar(f"No se guardó la corrección: {e}", 6)
            return
        self._cargar_historial()
        if not guardado:
            self._avisar("No encontré ese dictado en el historial", 5)
        elif nuevas:
            self._avisar("Aprendí: " + ", ".join(f"{m} → {b}" for m, b in nuevas), 6)
        else:
            self._avisar("Corrección guardada")

    # ----- selector de workspace -----
    def _pintar_chip(self):
        if self.ws_fijo:
            texto, color = f"Proyecto: {self.ws_fijo.name}  ▾", ACENTO
        elif self.ws:
            texto, color = f"Proyecto: {self.ws.name} · auto  ▾", ACENTO
        else:
            texto, color = "Proyecto: ninguno  ▾", TENUE
        self.chip.config(text=texto, fg=color)

    def _menu_ws(self):
        opciones = [("Automático (el último de VS Code)", None, not self.ws_fijo)]
        opciones += [(nombre, ruta, ruta == self.ws_fijo) for nombre, ruta in listar_workspaces()]
        self._menu(self.chip, opciones, self._elegir_ws)

    def _menu_opciones(self):
        """El menú de las tres barras: vocabularios, carpeta de datos y tema."""
        if self.calib:
            opciones = [("Saltar frase", self._saltar_frase, False),
                        ("Terminar calibración", self._terminar_calibracion, False)]
        else:
            opciones = [("Calibrar con frases", self._calibrar, False)]
        opciones += [("Vocabulario", lambda: self._abrir_en_editor(VOCAB_GLOBAL), False),
                    ("Vocabulario del proyecto", self._abrir_vocab_ws, False),
                    ("Carpeta", lambda: self._abrir(RAIZ), False),
                    "Tema"]
        opciones += [(n, lambda n=n: self._elegir_tema(n), n == self.tema) for n in TEMAS]
        self._menu(self.btn_menu, opciones, lambda accion: accion())

    def _menu(self, ancla, opciones, al_elegir):
        """Lista desplegable bajo `ancla`. Cada opción es (nombre, valor, activa); un texto suelto
        es el título de un grupo. Clic otra vez en el ancla la cierra."""
        era_de = self.menu_ancla if self.menu else None
        self._cerrar_menu()
        if era_de is ancla:
            return
        tk, px = self.tk, self.px
        self.menu = marco = tk.Frame(self.cuerpo, bg=BORDE)
        self.menu_ancla = ancla
        dentro = tk.Frame(marco, bg=PANEL)
        dentro.pack(padx=1, pady=1)
        for opcion in opciones:
            if isinstance(opcion, str):
                tk.Frame(dentro, bg=BORDE, height=1).pack(fill="x", pady=(px(4), px(2)))
                tk.Label(dentro, text=opcion, anchor="w", font=("Segoe UI", 8), fg=TENUE, bg=PANEL,
                         padx=px(10), pady=px(3)).pack(fill="x")
                continue
            nombre, valor, activa = opcion
            fila = tk.Label(dentro, text=("✓  " if activa else "     ") + nombre, anchor="w",
                            font=("Segoe UI", 9), fg=ACENTO if activa else TEXTO, bg=PANEL,
                            padx=px(10), pady=px(5), cursor="hand2")
            fila.pack(fill="x")
            fila.bind("<Button-1>", lambda e, v=valor: (self._cerrar_menu(), al_elegir(v)))
            fila.bind("<Enter>", lambda e, f=fila: f.config(bg=HOVER))
            fila.bind("<Leave>", lambda e, f=fila: f.config(bg=PANEL))
        marco.update_idletasks()
        ancho, alto = marco.winfo_reqwidth(), marco.winfo_reqheight()
        x = ancla.winfo_rootx() - self.cuerpo.winfo_rootx()
        y = ancla.winfo_rooty() - self.cuerpo.winfo_rooty() + ancla.winfo_height() + px(4)
        if y + alto > self.cuerpo.winfo_height() and not self.lista_visible:
            self._alternar_lista()  # no cabe con la lista plegada: se abre para darle espacio
        # sin salirse por la derecha (el menú de las tres barras está pegado al borde)
        marco.place(x=max(0, min(x, self.cuerpo.winfo_width() - ancho - px(8))), y=y)
        marco.lift()

    def _elegir_tema(self, nombre):
        if nombre == self.tema:
            return
        if self.estado in ("grabando", "pausado", "transcribiendo"):
            self._avisar("Termina el dictado antes de cambiar el tema")
            return
        guardar_config(tema=nombre)
        self.reiniciar = True  # los colores se aplican al construir la ventana: se reabre
        self.cerrar()

    def _cerrar_menu(self):
        if self.menu:
            self.menu.destroy()
            self.menu = None

    def _elegir_ws(self, ruta):
        self.ws_fijo = ruta
        if ruta:
            self.ws = ruta
        else:  # automático: vuelve a leer el título de la última ventana
            self.titulo_visto = ""
            self.ws = workspace_desde_titulo(titulo_de(self.hwnd_destino)) if self.hwnd_destino else None
        self._pintar_chip()

    # ----- abrir archivos -----
    def _abrir(self, ruta):
        try:
            os.startfile(ruta)
        except OSError as e:
            self._avisar(f"No se pudo abrir: {e}")

    def _abrir_en_editor(self, ruta):
        """Los .md no tienen programa asociado en este Windows: se abren en VS Code."""
        code = shutil.which("code")
        if not code:
            self._abrir(ruta)
            return
        subprocess.Popen([code, "-r", str(ruta)], creationflags=subprocess.CREATE_NO_WINDOW)
        self._avisar(f"Abriendo {ruta.name} en VS Code")

    def _abrir_vocab_ws(self):
        if not self.ws:
            self._avisar("Elige un proyecto arriba primero")
            return
        ruta = self.ws / VOCAB_WORKSPACE
        if not ruta.is_file():
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(f"# Vocabulario de voz de este workspace (lo lee {NOMBRE})\n\n"
                            "## Palabras\n\n\n## Reemplazos\n", encoding="utf-8")
        self._abrir_en_editor(ruta)

    def _avisar(self, texto, segundos=2.5):
        self.aviso, self.aviso_hasta = texto, time.monotonic() + segundos

    def _poner_estado(self, estado):
        self.estado = estado
        self.i_aura = -1  # al grabar, _animar va cambiando la imagen para que el aura lata
        self.boton.config(image=self.imgs[estado])
        if estado in ("grabando", "pausado"):
            self.btn_pausa.config(text="" if estado == "grabando" else "")  # pausa | seguir
            self.btn_pausa.place(in_=self.boton, relx=1.0, rely=0.5, anchor="w", x=self.px(2))
        else:
            self.btn_pausa.place_forget()

    # ----- teclado (hilo de keyboard: solo encola) -----
    def _tecla_abajo(self, _):
        if self.tecla_abajo:
            return  # autorepetición mientras la tecla sigue abajo
        self.tecla_abajo = True
        mayus = user32.GetAsyncKeyState(0x10) & 0x8000  # VK_SHIFT
        self.q.put(("pausar",) if mayus else ("alternar",))

    def _tecla_arriba(self, _):
        self.tecla_abajo = False

    # ----- grabación -----
    def alternar(self):
        """F9 o clic en el micrófono: empieza el dictado o lo termina (también desde la pausa)."""
        if self.estado == "listo":
            self._iniciar()
        elif self.estado in ("grabando", "pausado"):
            self._detener()

    def pausar(self):
        """Mayús+F9 o el botón de pausa: apaga o vuelve a encender el micrófono sin terminar el
        dictado. Lo grabado y el texto en vivo se conservan hasta que se termina con F9."""
        if self.estado == "grabando":
            self._cerrar_stream()
            self.t_grabado += time.monotonic() - self.t_inicio
            self._poner_estado("pausado")
        elif self.estado == "pausado" and self._abrir_stream():
            self.t_inicio = time.monotonic()
            self._poner_estado("grabando")

    def _callback_audio(self, indata, frames, t, status):
        self.bloques.append(indata.copy())
        self.nivel = float((indata ** 2).mean() ** 0.5)

    def _audio(self):
        import numpy as np

        bloques = list(self.bloques)
        return np.concatenate(bloques)[:, 0] if bloques else None

    def _abrir_stream(self):
        """Enciende el micrófono; lo que llega se suma a self.bloques. Devuelve False si no pudo."""
        import sounddevice as sd

        s = None
        try:
            s = sd.InputStream(samplerate=SR, channels=1, dtype="float32", callback=self._callback_audio)
            s.start()
        except Exception as e:
            if s:  # se creó pero no arrancó: sin cerrarlo se queda abierto hasta salir de la app
                s.close()
            self._avisar(f"Micrófono: {e}", 5)
            return False
        self.stream = s
        return True

    def _cerrar_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        self.nivel = 0.0

    def _iniciar(self):
        self.ws_grabacion = self.ws
        self.bloques = []
        if not self._abrir_stream():
            return
        self.gen += 1
        self.t_inicio, self.t_grabado = time.monotonic(), 0.0
        self._poner_estado("grabando")
        if self.calib:
            return  # la frase se queda a la vista; sin vista previa en vivo
        self._poner_vivo("Escuchando…", tenue=True)
        threading.Thread(target=self._bucle_parcial, args=(self.gen,), daemon=True).start()

    def _bucle_parcial(self, gen):
        """Vuelve a transcribir lo grabado hasta ahora para mostrarlo en vivo."""
        vigente = lambda: self.estado in ("grabando", "pausado") and self.gen == gen
        visto = 0
        while vigente():
            time.sleep(0.7)
            n = len(self.bloques)
            if not vigente() or n == visto:
                continue  # en pausa no llega audio: tras la última pasada el texto se queda como está
            audio = self._audio()
            if audio is None or len(audio) < SR:
                continue
            visto = n
            prefijo = ""
            if len(audio) > SR * VENTANA_PARCIAL:  # la vista previa solo sigue lo último
                audio, prefijo = audio[-SR * VENTANA_PARCIAL:], "… "
            try:
                texto = self.d.parcial(audio, self.ws_grabacion)
            except Exception as e:
                print(f"[voz] parcial: {e}")
                continue
            if vigente() and texto:
                self.q.put(("parcial", prefijo + texto))

    def _detener(self):
        self._cerrar_stream()
        audio = self._audio()
        if audio is None or len(audio) < SR * 0.3:
            self._poner_estado("listo")
            self._avisar("Muy corto, no se transcribió")
            return
        self._poner_estado("transcribiendo")
        lectura = None
        if self.calib:
            frase, termino = self.calib["frases"][self.calib["i"]]
            lectura = (frase, termino, self.calib["terminos"])
        threading.Thread(target=self._final, args=(audio, self.ws_grabacion, lectura), daemon=True).start()
        # normal tarda ~1 s por cada 30 s de audio; si pasa del límite, la GPU se colgó
        limite = 20 + 0.5 * len(audio) / SR
        self.root.after(int(limite * 1000), self._vigilar_final, self.gen)

    def _vigilar_final(self, gen):
        """Un hilo colgado dentro de CUDA no se puede detener ni reintentar: solo queda reabrir la app."""
        if self.estado != "transcribiendo" or self.gen != gen or self.d.dispositivo != "GPU":
            return  # en CPU es lento de por sí: el límite está pensado para la GPU
        print("[voz] la transcripción no terminó a tiempo; reinicio la app")
        self._avisar("La GPU no responde: reinicio Léxico. El audio quedó en audios/", 4)
        self.reiniciar = True
        self.root.after(4000, self.cerrar)

    def _final(self, audio, ws, lectura=None):
        try:
            if lectura:  # calibración: no se pega; se compara con la frase y se aprende
                frase, termino, terminos = lectura
                texto = self.d.transcribir(audio, ws, referencia=frase)[0]
                # solo lo que toca al término: lo demás de la frase es relleno ("Revísalo" -> "Revisa lo")
                suyas = set(_PALABRA.findall(termino.lower()))
                reglas = [(m, b) for m, b in reglas_de_correccion(texto, frase, terminos)
                          if suyas & set(_PALABRA.findall(b.lower()))]
                nuevas = guardar_reglas(reglas) if texto else []
                self.q.put(("calibrado", texto, lectura, nuevas))
                return
            texto, _, _, seg = self.d.transcribir(audio, ws)
            pego = False
            if texto:
                with hilo_uia():
                    pego = pegar(texto, self.hwnd_destino, self.hwnd)
            self.q.put(("final", texto, seg, pego))
        except Exception as e:
            self.q.put(("error", str(e)))

    # ----- calibración -----
    def _calibrar(self):
        if self.estado != "listo":
            self._avisar("Termina el dictado antes de calibrar")
            return
        terminos = vocab_workspace(self.ws)[0] + leer_vocab(VOCAB_GLOBAL)[0]
        frases = frases_calibracion(terminos)
        if not frases:
            self._avisar("El vocabulario no tiene palabras todavía", 4)
            return
        self.calib = {"frases": frases, "i": 0, "terminos": terminos, "aciertos": {}, "reglas": []}
        self._mostrar_frase()

    def _mostrar_frase(self):
        c = self.calib
        v = self.vivo
        v.config(state="normal")
        v.delete("1.0", "end")
        v.insert("end", f"Calibración · frase {c['i'] + 1} de {len(c['frases'])}\n", ("tenue",))
        v.insert("end", c["frases"][c["i"]][0] + "\n")
        v.insert("end", "F9, léela en voz alta y F9 otra vez. Menú ≡ para saltar o terminar.", ("tenue",))
        v.config(state="disabled")

    def _calibrado(self, texto, lectura, nuevas):
        c = self.calib
        if not c:
            return
        frase, termino, _ = lectura
        if not texto:
            self._avisar("No se escuchó nada: léela otra vez", 4)
            self._mostrar_frase()
            return
        bien = re.search(r"(?<!\w)" + re.escape(termino) + r"(?!\w)", texto) is not None
        c["aciertos"].setdefault(termino, []).append(bien)
        c["reglas"] += nuevas
        if nuevas:
            self._avisar("Aprendí: " + ", ".join(f"{m} → {b}" for m, b in nuevas), 4)
        else:
            self._avisar(f"Bien: {termino}" if bien else f"No entendí «{termino}»", 3)
        self._saltar_frase()

    def _saltar_frase(self):
        if not self.calib or self.estado != "listo":
            return
        self.calib["i"] += 1
        if self.calib["i"] >= len(self.calib["frases"]):
            self._terminar_calibracion()
        else:
            self._mostrar_frase()

    def _terminar_calibracion(self):
        if self.estado != "listo":  # si no, la frase en curso se pegaría como un dictado normal
            self._avisar("Termina la frase antes de salir de la calibración")
            return
        c, self.calib = self.calib, None
        if not c or not c["aciertos"]:
            self._poner_vivo("Aquí aparece lo que vas diciendo.", tenue=True)
            return
        leidas = sum(len(v) for v in c["aciertos"].values())
        bien = sum(sum(v) for v in c["aciertos"].values())
        fallos = sorted(((t, v) for t, v in c["aciertos"].items() if not all(v)), key=lambda x: sum(x[1]))
        texto = f"Calibración: {bien} de {leidas} frases con el término bien escrito."
        if fallos:
            texto += " Fallaron: " + ", ".join(f"{t} ({sum(v)}/{len(v)})" for t, v in fallos) + "."
        if c["reglas"]:
            n = len(c["reglas"])
            texto += f" Aprendí {n} regla{'s' if n > 1 else ''}; está{'n' if n > 1 else ''} en vocabulario.md."
        self._poner_vivo(texto)

    def _cargar_modelo(self):
        try:
            self.d = Dictado(lambda texto: setattr(self, "texto_carga", texto))
            self.q.put(("cargado",))
        except Exception as e:
            self.q.put(("error", f"No cargó el modelo: {e}"))

    # ----- bucle de la UI -----
    def _manejar(self, m):
        if m[0] == "alternar":
            self.alternar()
        elif m[0] == "pausar":
            self.pausar()
        elif m[0] == "cargado":
            self._poner_estado("listo")
        elif m[0] == "parcial" and self.estado in ("grabando", "pausado"):
            self._poner_vivo(m[1])
        elif m[0] == "final":
            _, texto, seg, pego = m
            self._poner_estado("listo")
            # el cuadro de arriba es solo para lo que se está dictando; lo terminado ya queda en el historial
            self._poner_vivo("Aquí aparece lo que vas diciendo.", tenue=True)
            if texto:
                self._cargar_historial()
                if pego:
                    self._avisar(f"Pegado y guardado · {seg:.1f} s")
                else:
                    self._avisar("No es un chat: copiado, pega con Ctrl+V", 4)
            else:
                self._poner_vivo("Aquí aparece lo que vas diciendo.", tenue=True)
                self._avisar("No se escuchó nada")
        elif m[0] == "calibrado":
            self._poner_estado("listo")
            self._calibrado(*m[1:])
        elif m[0] == "destino":
            self.lbl_destino.config(text=m[1], fg=m[2])
        elif m[0] == "error":
            print(f"[voz] error: {m[1]}")
            if self.d:
                self._poner_estado("listo")
            self._avisar(m[1], 6)

    def _seguir_ventana(self):
        """Recuerda la última ventana activa que no es esta: ahí se pega y de ahí sale el workspace."""
        h = user32.GetForegroundWindow()
        if not h or h == self.hwnd:
            return
        self.hwnd_destino = h
        titulo = titulo_de(h)
        if titulo == self.titulo_visto:
            return
        self.titulo_visto = titulo
        if self.ws_fijo:
            return
        ws = workspace_desde_titulo(titulo)
        if ws and ws != self.ws:
            self.ws = ws
            self._pintar_chip()

    def _vigilar_destino(self):
        """Hilo: dice en la etiqueta dónde se pegaría, con la misma regla que usa pegar().

        En VS Code el título de la ventana es el del archivo activo aunque el cursor esté en
        el chat, así que se mira el elemento con el foco, no el título.
        """
        ultimo = None
        with hilo_uia():
            while True:
                time.sleep(0.5)
                h = self.hwnd_destino
                if not h:
                    continue
                try:
                    if exe_de(h) in EDITORES:
                        if user32.GetForegroundWindow() != h:
                            continue  # el foco del editor solo se puede leer si está al frente
                        chat, nombre = foco_en_chat()
                        if chat:
                            msg = (f"Pega en: chat de {nombre}" if nombre else "Pega en: chat", ACENTO)
                        else:
                            msg = ("Aquí no pega (no es un chat): solo copia", AMBAR)
                    else:
                        titulo = titulo_de(h) or "(ventana sin título)"
                        msg = ("Pega en: " + (titulo if len(titulo) <= 52 else titulo[:51] + "…"), TENUE)
                except Exception as e:
                    print(f"[voz] destino: {e}")
                    continue
                if msg != ultimo:
                    ultimo = msg
                    self.q.put(("destino", *msg))

    def _animar(self):
        grabando = self.estado == "grabando"
        self.niveles.append(min(1.0, self.nivel * 6) ** 0.7 if grabando else 0.0)
        paso, medio = self.ancho_barras / N_BARRAS, self.alto_barras / 2
        for i, (barra, nivel) in enumerate(zip(self.barras, self.niveles)):
            alto = max(self.px(2), nivel * self.alto_barras) / 2
            self.cv.coords(barra, i * paso + paso * 0.25, medio - alto, i * paso + paso * 0.75, medio + alto)
            self.cv.itemconfig(barra, fill=ROJO if grabando and nivel > 0.02 else BORDE)
        if grabando:  # el aura late: sube y baja de intensidad una vez por PULSO
            fase = (time.monotonic() - self.t_inicio) % PULSO / PULSO
            i = round((0.5 - 0.5 * math.cos(2 * math.pi * fase)) * (N_AURA - 1))
            if i != self.i_aura:
                self.i_aura = i
                self.boton.config(image=self.aura[i])
        seg = int(self.t_grabado + (time.monotonic() - self.t_inicio if grabando else 0))
        if time.monotonic() < self.aviso_hasta:
            texto, color = self.aviso, TEXTO
        elif grabando:
            texto, color = f"Grabando {seg // 60}:{seg % 60:02d} · F9 para terminar", ROJO
        elif self.estado == "pausado":
            texto, color = f"En pausa {seg // 60}:{seg % 60:02d} · F9 para enviar", AMBAR
        else:
            texto, color = {"cargando": self.texto_carga, "listo": "F9 o clic para dictar",
                            "transcribiendo": "Transcribiendo…"}[self.estado], TENUE
        self.lbl_estado.config(text=texto, fg=color)

    def _tick(self):
        try:
            while True:
                self._manejar(self.q.get_nowait())
        except queue.Empty:
            pass
        self._seguir_ventana()
        self._animar()
        self.root.after(40, self._tick)

    def cerrar(self):
        import keyboard

        keyboard.unhook_all()
        if self.stream:
            self.stream.close()
        self.root.destroy()

    def correr(self):
        self.root.mainloop()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--archivo", help="transcribir un archivo de audio en vez de abrir la ventana")
    p.add_argument("--workspace", help="ruta del workspace para el vocabulario (con --archivo)")
    p.add_argument("--accesos", action="store_true", help="crear icono y accesos directos")
    a = p.parse_args()
    tema = aplicar_tema(leer_config().get("tema", TEMA_INICIAL))
    if a.accesos:
        crear_accesos()
        return
    if a.archivo:
        d = Dictado()
        ws = Path(a.workspace) if a.workspace else None
        final, crudo, prompt, seg = d.transcribir(leer_audio(a.archivo), ws)
        print(f"dispositivo: {d.dispositivo} | {seg:.1f}s")
        print(f"prompt: {prompt}")
        print(f"crudo:  {crudo}")
        print(f"final:  {final}")
        return
    if sys.stdout is None:  # pythonw no tiene consola: los mensajes van a un log
        sys.stdout = sys.stderr = open(RAIZ / "voz.log", "a", encoding="utf-8", buffering=1)
    if not VOCAB_GLOBAL.exists() and VOCAB_EJEMPLO.exists():  # primera vez: cada quien arma el suyo
        shutil.copyfile(VOCAB_EJEMPLO, VOCAB_GLOBAL)
    mutex = kernel32.CreateMutexW(None, False, "voz_dictado_local")
    if ctypes.get_last_error() == 183:  # ya hay una ventana abierta: dos pegarían doble
        traer_al_frente()
        return
    app = App(tema)
    app.correr()
    if app.reiniciar:  # cambio de tema o GPU colgada: soltar el mutex antes de abrir la ventana nueva
        kernel32.CloseHandle(mutex)
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())])
    # salir sin esperar a los hilos: uno colgado en CUDA dejaría el proceso vivo, sin ventana y con
    # el mutex tomado, y la app ya no abriría
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
