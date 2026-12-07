#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NSP2NUP — conversor de .nsp/.xci/.nsz/.xcz a un único archivo .nup para Peanuts Native / Banana Native.

Usa el importador oficial de Peanuts Native (nximport_cli, de github.com/igawa6/peanuts-native, dm/peanuts/import)
para escribir el .nup. Este programa solo hace de interfaz: elige archivos, comprueba que sean del mismo juego,
lanza la importación, verifica el resultado y lo deja en la carpeta destino.

Solo se genera el archivo .nup: nunca shaders, packs, iconos .png ni carpetas <TITLE ID>-work.
(El importador puede crear una carpeta temporal oculta al descomprimir un .nsz "solid"; se borra al terminar.)

Requisitos: Python 3.9+ con Tkinter (incluido en el instalador oficial de Python para Windows).
Funciona en Windows y Linux.
"""
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "NSP2NUP"
APP_VERSION = "1.0.0"
WINDOWS = os.name == "nt"
GAME_TYPES = [("Juegos de Switch", "*.nsp *.xci *.nsz *.xcz *.NSP *.XCI *.NSZ *.XCZ"), ("Todos los archivos", "*.*")]
NAME_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Salida de "nximport_cli probe" (mismas expresiones que peanuts/scripts/peanuts_build.py)
PROBE_FILE = re.compile(r'^(?P<path>.+)  \((?P<n>\d+) titles?, [0-9.]+s\)$')
PROBE_TITLE = re.compile(r'^\s+title (?P<title>[0-9A-Fa-f]{16})\s+app (?P<app>[0-9A-Fa-f]{16})\s+kind (?P<kind>\S+)\s+'
                         r'version (?P<version>\d+)\s+name "(?P<name>.*)"\s+publisher "(?P<publisher>.*)"\s*$')
PROBE_SIZE = re.compile(r'^\s+size (?P<title>[0-9A-Fa-f]{16})\s+(?P<size>\d+)\s+unpack (?P<unpack>\d+)\s+check (?P<check>\d+)\s*$')
# Progreso de "nximport_cli nup":  "\r  [  12.3s] update/131072/romfs           1234 / 5678 MiB"
PROGRESS = re.compile(r'\[\s*(?P<t>[0-9.]+)s\]\s+(?P<step>\S+)\s+(?P<done>-?\d+)\s*/\s*(?P<total>-?\d+)\s*MiB')

KIND_ES = {"base": "juego base", "update": "actualización", "dlc": "DLC"}


# ---------------------------------------------------------------------------------------------------------------------
# Configuración guardada entre usos (rutas del importador, prod.keys y carpeta destino)

def config_path():
    if WINDOWS:
        root = Path(os.environ.get("APPDATA") or Path.home())
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "nsp2nup" / "config.json"


def load_config():
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        p = config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def app_dir():
    """Carpeta del programa (también cuando está empaquetado con PyInstaller)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_importer():
    exe = "nximport_cli.exe" if WINDOWS else "nximport_cli"
    env = os.environ.get("NX_IMPORTER")
    if env and Path(env).is_file():
        return env
    for cand in (app_dir() / exe, app_dir() / "bin" / exe):
        if cand.is_file():
            return str(cand)
    found = shutil.which(exe)
    return found or ""


def default_keys():
    env = os.environ.get("NX_KEYS")
    if env and Path(env).is_file():
        return env
    home = os.environ.get("USERPROFILE") if WINDOWS else None
    p = Path(home or Path.home()) / ".switch" / "prod.keys"
    return str(p) if p.is_file() else ""


# ---------------------------------------------------------------------------------------------------------------------
# Llamadas al importador

def cli_path(p):
    """En Windows, nximport_cli (MinGW) recibe argv en la página de códigos ANSI: un nombre con caracteres fuera de ella
    (japonés, emojis...) no llegaría bien. En ese caso se le pasa el nombre corto 8.3 del archivo, si existe."""
    p = str(p)
    if not WINDOWS:
        return p
    try:
        p.encode("mbcs", "strict")
        return p
    except (UnicodeEncodeError, LookupError):
        pass
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(p, buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except Exception:
        pass
    return p


def short_out_path(path):
    """Para el archivo de salida (que aún no existe) solo puede acortarse la carpeta."""
    path = Path(path)
    if not WINDOWS:
        return str(path)
    try:
        path.name.encode("mbcs", "strict")
    except (UnicodeEncodeError, LookupError):
        raise RuntimeError("El nombre del juego tiene caracteres que el importador no admite en Windows.")
    return str(Path(cli_path(path.parent)) / path.name)


def popen_kwargs():
    kw = {}
    if WINDOWS:
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return kw


def probe_file(importer, keys, path):
    """-> lista de títulos de un archivo: dict(title, app, kind, version, name, publisher, size, unpack)"""
    cmd = [importer, "--keys", cli_path(keys), "probe", cli_path(path)]
    r = subprocess.run(cmd, capture_output=True, **popen_kwargs())
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace").strip()
    titles, sizes = [], {}
    for line in out.splitlines():
        m = PROBE_TITLE.match(line)
        if m:
            titles.append(dict(title=m["title"].upper(), app=m["app"].upper(), kind=m["kind"], version=int(m["version"]),
                               name=m["name"], publisher=m["publisher"], size=0, unpack=0))
            continue
        m = PROBE_SIZE.match(line)
        if m:
            sizes[m["title"].upper()] = (int(m["size"]), int(m["unpack"]))
    for t in titles:
        t["size"], t["unpack"] = sizes.get(t["title"], (0, 0))
    if not titles:
        raise RuntimeError(f"No se pudo leer {Path(path).name}:\n{err or out.strip() or 'el importador no encontró ningún título'}")
    return titles


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def version_text(v):
    """Versión NCM (131072) -> número de actualización legible (v131072 = actualización 2)."""
    return f"v{v}" + (f" (actualización n.º {v >> 16})" if v and v % 65536 == 0 else "")


def clean_name(name, fallback):
    s = NAME_BAD.sub("-", name.replace(": ", " - ")).strip().rstrip(".").strip()
    return s or fallback


# ---------------------------------------------------------------------------------------------------------------------
# Trabajo de conversión (en un hilo aparte; habla con la ventana por una cola)

class Job:
    def __init__(self, importer, keys, base, updates, dlcs, dest, all_updates, ui_queue):
        self.importer, self.keys = importer, keys
        self.base, self.updates, self.dlcs = base, updates, dlcs
        self.dest, self.all_updates = Path(dest), all_updates
        self.q = ui_queue
        self.proc = None
        self.cancelled = False
        self.tmp = None

    # mensajes a la ventana
    def log(self, text):
        self.q.put(("log", text))

    def status(self, text):
        self.q.put(("status", text))

    def progress(self, frac):
        self.q.put(("progress", frac))

    def ask(self, question):
        """Pregunta sí/no en la ventana y espera la respuesta."""
        ev, box = threading.Event(), {}
        self.q.put(("ask", question, ev, box))
        ev.wait()
        return box.get("answer", False)

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p and p.poll() is None:
            try:
                if WINDOWS:
                    p.terminate()
                else:
                    os.killpg(p.pid, signal.SIGINT)   # el importador para limpiamente con Ctrl-C
            except OSError:
                pass

    def run(self):
        try:
            result = self._run()
            self.q.put(("done", result))
        except Exception as e:  # noqa: BLE001 — cualquier error se muestra al usuario
            self._cleanup()
            self.q.put(("error", str(e)))

    def _cleanup(self):
        if self.tmp:
            try:
                Path(self.tmp).unlink(missing_ok=True)
            except OSError:
                pass
            # carpeta temporal del importador para .nsz "solid": .<nombre>.unpack junto al archivo de salida
            hidden = Path(self.tmp).parent / f".{Path(self.tmp).name}.unpack"
            if hidden.is_dir():
                shutil.rmtree(hidden, ignore_errors=True)

    def _run(self):
        # 1. Leer qué contiene cada archivo
        self.status("Leyendo los archivos…")
        files = [("base", self.base)] + [("update", u) for u in self.updates] + [("dlc", d) for d in self.dlcs]
        found = {}
        for i, (role, f) in enumerate(files):
            if self.cancelled:
                return None
            self.log(f"Leyendo {Path(f).name}")
            found[f] = probe_file(self.importer, self.keys, f)
            for t in found[f]:
                self.log(f"   {KIND_ES.get(t['kind'], t['kind'])} {t['title']}  {version_text(t['version'])}  {t['name']}")
            self.progress((i + 1) / len(files) * 0.05)

        # 2. Comprobar que todo sea del mismo juego
        bases = [t for t in found[self.base] if t["kind"] == "base"]
        if not bases:
            raise RuntimeError(f"{Path(self.base).name} no contiene un juego base.")
        apps = {t["app"] for t in bases}
        if len(apps) > 1:
            raise RuntimeError(f"{Path(self.base).name} contiene varios juegos base; elige un archivo con un solo juego.")
        app = bases[0]["app"]
        name = bases[0]["name"] or app
        problems = []
        for role, f in files[1:]:
            ts = found[f]
            want = "update" if role == "update" else "dlc"
            mine = [t for t in ts if t["app"] == app]
            if not mine:
                problems.append(f"• {Path(f).name} es de otro juego ({ts[0]['app']} \"{ts[0]['name']}\").")
            elif not any(t["kind"] == want for t in mine):
                kinds = ", ".join(sorted({KIND_ES.get(t['kind'], t['kind']) for t in mine}))
                problems.append(f"• {Path(f).name} no es {KIND_ES[want]} (contiene: {kinds}).")
        if problems:
            raise RuntimeError("Hay archivos que no corresponden:\n" + "\n".join(problems))

        # 3. Qué actualizaciones entran
        ups = {}
        for f, ts in found.items():
            for t in ts:
                if t["kind"] == "update" and t["app"] == app:
                    ups.setdefault(t["version"], f)
        newest = max(ups) if ups else 0
        inputs = [self.base]
        if self.all_updates:
            inputs += [f for f in self.updates if f not in inputs]
        elif ups:
            if ups[newest] not in inputs:
                inputs.append(ups[newest])
            skipped = [f for f in self.updates if f != ups[newest]]
            for f in skipped:
                self.log(f"   Se omite {Path(f).name}: solo entra la actualización más reciente ({version_text(newest)}).")
            # Un archivo base que ya traiga actualizaciones dentro (p. ej. un XCI) las aporta él mismo
            if any(t["kind"] == "update" for t in found[self.base]) and ups[newest] != self.base:
                self.log("   Aviso: el archivo base también contiene una actualización; el importador incluirá también esa.")
        inputs += [d for d in self.dlcs if d not in inputs]

        # 4. Nombre y espacio
        out = self.dest / f"{clean_name(name, app)} [{app}][v{newest}].nup"
        self.log(f"Juego: {name} [{app}], versión {version_text(newest)}, {len(self.dlcs)} DLC")
        if out.exists() and not self.ask(f"Ya existe:\n{out.name}\n\n¿Reemplazarlo?"):
            self.log("Cancelado: el archivo ya existe.")
            return None
        size = unpack = 0
        for f in inputs:
            for t in found[f]:
                if t["app"] == app:
                    size += t["size"]
                    unpack += t["unpack"]
        try:
            free = shutil.disk_usage(self.dest).free
        except OSError:
            free = None
        need = size + unpack
        self.log(f"El .nup ocupará unos {human(size)}" + (f" (+{human(unpack)} temporales al descomprimir .nsz)" if unpack else "")
                 + (f"; libre en destino: {human(free)}" if free is not None else ""))
        if free is not None and need and free < need:
            if not self.ask(f"Puede que no haya espacio suficiente en la carpeta destino.\n"
                            f"Se necesitan unos {human(need)} y hay {human(free)} libres.\n\n¿Continuar de todos modos?"):
                return None

        # 5. Importar a un archivo temporal y renombrarlo solo si todo salió bien
        self.tmp = str(out) + ".tmp"
        self._cleanup()
        cmd = [self.importer, "--keys", cli_path(self.keys), "nup", short_out_path(self.tmp), app.lower()] + [cli_path(f) for f in inputs]
        self.status("Creando el .nup…")
        self.log("Importando (esto puede tardar varios minutos)…")
        t0 = time.time()
        rc, tail = self._run_import(cmd)
        if self.cancelled:
            self._cleanup()
            self.log("Conversión cancelada. No se dejó ningún archivo.")
            return None
        if rc != 0:
            self._cleanup()
            raise RuntimeError(f"El importador falló (código {rc}):\n{tail or 'sin mensaje'}")

        # 6. Verificar
        self.status("Verificando el .nup…")
        self.progress(0.97)
        r = subprocess.run([self.importer, "verify", short_out_path(self.tmp)], capture_output=True, **popen_kwargs())
        vout = (r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")).strip().splitlines()
        last = vout[-1] if vout else ""
        if r.returncode != 0 or "ok," not in last:
            self._cleanup()
            raise RuntimeError(f"La verificación del .nup falló, se ha borrado:\n{last or 'sin mensaje'}")
        os.replace(self.tmp, out)
        self.tmp = None
        self.progress(1.0)
        self.log(f"Verificado: {last.split(': ', 1)[-1]}")
        self.log(f"Listo en {time.time() - t0:.0f} s: {out}")
        return str(out)

    def _run_import(self, cmd):
        """Lanza el importador y traduce sus líneas de progreso (separadas por \\r) a la barra. -> (código, últimas líneas)"""
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
        lines, buf = [], b""
        out_lines = []

        def read_stdout():
            for raw in self.proc.stdout:
                out_lines.append(raw.decode("utf-8", "replace").rstrip())
        th = threading.Thread(target=read_stdout, daemon=True)
        th.start()
        last_step = None
        while True:
            ch = self.proc.stderr.read(1)
            if not ch:
                break
            if ch in (b"\r", b"\n"):
                line = buf.decode("utf-8", "replace").strip()
                buf = b""
                if not line:
                    continue
                m = PROGRESS.search(line)
                if m:
                    done, total = int(m["done"]), int(m["total"])
                    if total > 0:
                        self.progress(0.05 + 0.90 * min(done / total, 1.0))
                    step = m["step"]
                    self.status(f"{step_es(step)} — {done:,} / {total:,} MiB".replace(",", "."))
                    if step != last_step:
                        last_step = step
                else:
                    lines.append(line)
                    self.log("   " + line)
            else:
                buf += ch
        rc = self.proc.wait()
        th.join(timeout=2)
        for l in out_lines:
            if l:
                self.log("   " + l)
        return rc, "\n".join(lines[-6:])


def step_es(step):
    if step == "probe":
        return "Analizando"
    if step == "toc":
        return "Escribiendo índice"
    if step.startswith("unpack/"):
        return "Descomprimiendo " + step[7:]
    if step.startswith("check/"):
        return "Comprobando " + step[6:]
    parts = step.split("/")
    if parts[0] == "base":
        return "Juego base " + parts[-1]
    if parts[0] == "update":
        return f"Actualización v{parts[1]} {parts[-1]}"
    if parts[0] == "addon":
        return f"DLC {parts[1].upper()} {parts[-1]}"
    return step


# ---------------------------------------------------------------------------------------------------------------------
# Ventana

class FileList(ttk.Frame):
    """Lista de archivos con botones + y −."""

    def __init__(self, master, title, hint, height=4):
        super().__init__(master)
        self.files = []
        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text=title, font=("TkDefaultFont", 10, "bold")).pack(side="left")
        ttk.Label(head, text=hint, foreground="#666").pack(side="left", padx=8)
        self.btn_del = ttk.Button(head, text="−", width=3, command=self.remove)
        self.btn_del.pack(side="right")
        self.btn_add = ttk.Button(head, text="+", width=3, command=self.add)
        self.btn_add.pack(side="right", padx=(0, 4))
        box = ttk.Frame(self)
        box.pack(fill="both", expand=True, pady=(2, 0))
        self.lb = tk.Listbox(box, height=height, selectmode="extended", activestyle="none")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.initialdir = None

    def add(self):
        paths = filedialog.askopenfilenames(title="Añadir archivos", filetypes=GAME_TYPES, initialdir=self.initialdir)
        for p in paths:
            p = os.path.normpath(p)
            if p not in self.files:
                self.files.append(p)
                self.lb.insert("end", os.path.basename(p))
            self.initialdir = os.path.dirname(p)

    def remove(self):
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)
            del self.files[i]

    def set_state(self, state):
        for w in (self.btn_add, self.btn_del):
            w.configure(state=state)
        self.lb.configure(state="normal" if state == "normal" else "disabled")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} — NSP a NUP para Peanuts / Banana Native")
        self.minsize(720, 640)
        self.cfg = load_config()
        self.q = queue.Queue()
        self.job = None
        try:
            ttk.Style(self).theme_use("vista" if WINDOWS else "clam")
        except tk.TclError:
            pass

        pad = dict(padx=12, pady=4)
        root = ttk.Frame(self)
        root.pack(fill="both", expand=True, pady=8)

        # Herramientas
        tools = ttk.LabelFrame(root, text="Herramientas")
        tools.pack(fill="x", **pad)
        self.var_importer = tk.StringVar(value=self.cfg.get("importer") or default_importer())
        self.var_keys = tk.StringVar(value=self.cfg.get("keys") or default_keys())
        self._path_row(tools, 0, "Importador (nximport_cli):", self.var_importer, self.pick_importer)
        self._path_row(tools, 1, "Claves (prod.keys):", self.var_keys, self.pick_keys)
        tools.columnconfigure(1, weight=1)

        # Juego base
        basef = ttk.Frame(root)
        basef.pack(fill="x", **pad)
        ttk.Label(basef, text="Juego base", font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, sticky="w")
        self.var_base = tk.StringVar()
        self.ent_base = ttk.Entry(basef, textvariable=self.var_base)
        self.ent_base.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.btn_base = ttk.Button(basef, text="Seleccionar…", command=self.pick_base)
        self.btn_base.grid(row=1, column=1, padx=(6, 0), pady=(2, 0))
        basef.columnconfigure(0, weight=1)

        # Actualizaciones
        self.updates = FileList(root, "Actualizaciones", "la última; pulsa + para añadir más", height=3)
        self.updates.pack(fill="both", **pad)
        self.var_all = tk.BooleanVar(value=bool(self.cfg.get("all_updates", False)))
        self.chk_all = ttk.Checkbutton(root, text="Incluir todas las actualizaciones añadidas (por defecto solo entra la más reciente; el .nup será más grande)",
                                       variable=self.var_all)
        self.chk_all.pack(anchor="w", padx=12)

        # DLC
        self.dlcs = FileList(root, "DLC", "opcional", height=4)
        self.dlcs.pack(fill="both", expand=True, **pad)

        # Destino
        destf = ttk.Frame(root)
        destf.pack(fill="x", **pad)
        ttk.Label(destf, text="Carpeta destino", font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, sticky="w")
        self.var_dest = tk.StringVar(value=self.cfg.get("dest", ""))
        self.ent_dest = ttk.Entry(destf, textvariable=self.var_dest)
        self.ent_dest.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.btn_dest = ttk.Button(destf, text="Elegir…", command=self.pick_dest)
        self.btn_dest.grid(row=1, column=1, padx=(6, 0), pady=(2, 0))
        destf.columnconfigure(0, weight=1)

        # Acción y progreso
        act = ttk.Frame(root)
        act.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_go = ttk.Button(act, text="Convertir a .nup", command=self.start)
        self.btn_go.pack(side="left")
        self.btn_cancel = ttk.Button(act, text="Cancelar", command=self.cancel, state="disabled")
        self.btn_cancel.pack(side="left", padx=6)
        self.btn_open = ttk.Button(act, text="Abrir carpeta destino", command=self.open_dest)
        self.btn_open.pack(side="right")
        self.bar = ttk.Progressbar(root, maximum=1.0)
        self.bar.pack(fill="x", padx=12, pady=(4, 0))
        self.var_status = tk.StringVar(value="Listo.")
        ttk.Label(root, textvariable=self.var_status).pack(anchor="w", padx=12)

        logf = ttk.Frame(root)
        logf.pack(fill="both", expand=True, padx=12, pady=(4, 0))
        self.txt = tk.Text(logf, height=9, wrap="word", state="disabled", font=("Consolas" if WINDOWS else "TkFixedFont", 9))
        sb = ttk.Scrollbar(logf, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)
        self.log(f"{APP_NAME} {APP_VERSION}. Solo se crea el archivo .nup (sin shaders ni carpetas -work).")

    # -- utilidades de la ventana
    def _path_row(self, parent, row, label, var, cmd):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", pady=3)
        ttk.Button(parent, text="…", width=3, command=cmd).grid(row=row, column=2, padx=6, pady=3)

    def log(self, text):
        self.txt.configure(state="normal")
        self.txt.insert("end", text + "\n")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def pick_importer(self):
        types = [("nximport_cli", "nximport_cli.exe"), ("Ejecutables", "*.exe")] if WINDOWS else [("Todos", "*")]
        p = filedialog.askopenfilename(title="Selecciona nximport_cli", filetypes=types)
        if p:
            self.var_importer.set(os.path.normpath(p))

    def pick_keys(self):
        p = filedialog.askopenfilename(title="Selecciona tu prod.keys", filetypes=[("prod.keys", "*.keys"), ("Todos", "*.*")])
        if p:
            self.var_keys.set(os.path.normpath(p))

    def pick_base(self):
        p = filedialog.askopenfilename(title="Selecciona el juego base", filetypes=GAME_TYPES)
        if p:
            p = os.path.normpath(p)
            self.var_base.set(p)
            d = os.path.dirname(p)
            self.updates.initialdir = self.updates.initialdir or d
            self.dlcs.initialdir = self.dlcs.initialdir or d

    def pick_dest(self):
        p = filedialog.askdirectory(title="Carpeta donde guardar el .nup", initialdir=self.var_dest.get() or None)
        if p:
            self.var_dest.set(os.path.normpath(p))

    def open_dest(self):
        d = self.var_dest.get()
        if not d or not os.path.isdir(d):
            return
        if WINDOWS:
            os.startfile(d)  # noqa
        else:
            subprocess.Popen(["xdg-open", d], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def set_busy(self, busy):
        st = "disabled" if busy else "normal"
        for w in (self.btn_go, self.btn_base, self.btn_dest, self.ent_base, self.ent_dest, self.chk_all):
            w.configure(state=st)
        self.updates.set_state(st)
        self.dlcs.set_state(st)
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    # -- conversión
    def start(self):
        importer, keys = self.var_importer.get().strip(), self.var_keys.get().strip()
        base, dest = self.var_base.get().strip(), self.var_dest.get().strip()
        errs = []
        if not importer or not os.path.isfile(importer):
            errs.append("• Indica dónde está nximport_cli (el importador de Peanuts Native). Mira el LEEME.")
        if not keys or not os.path.isfile(keys):
            errs.append("• Indica tu archivo prod.keys.")
        if not base or not os.path.isfile(base):
            errs.append("• Selecciona el archivo del juego base.")
        if not dest:
            errs.append("• Elige la carpeta destino.")
        for f in self.updates.files + self.dlcs.files:
            if not os.path.isfile(f):
                errs.append(f"• No se encuentra {f}")
        if errs:
            messagebox.showwarning(APP_NAME, "\n".join(errs))
            return
        try:
            os.makedirs(dest, exist_ok=True)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"No se puede usar la carpeta destino:\n{e}")
            return
        self.cfg.update(importer=importer, keys=keys, dest=dest, all_updates=self.var_all.get())
        save_config(self.cfg)
        self.bar["value"] = 0
        self.log("—" * 60)
        self.set_busy(True)
        self.job = Job(importer, keys, base, list(self.updates.files), list(self.dlcs.files), dest, self.var_all.get(), self.q)
        threading.Thread(target=self.job.run, daemon=True).start()

    def cancel(self):
        if self.job and messagebox.askyesno(APP_NAME, "¿Cancelar la conversión? Se borrará el archivo a medio hacer."):
            self.var_status.set("Cancelando…")
            self.job.cancel()

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self.log(msg[1])
                elif kind == "status":
                    self.var_status.set(msg[1])
                elif kind == "progress":
                    self.bar["value"] = msg[1]
                elif kind == "ask":
                    _, question, ev, box = msg
                    box["answer"] = messagebox.askyesno(APP_NAME, question)
                    ev.set()
                elif kind == "done":
                    self.set_busy(False)
                    self.job = None
                    if msg[1]:
                        self.var_status.set("Terminado.")
                        messagebox.showinfo(APP_NAME, f"Se creó el archivo:\n{msg[1]}\n\nCópialo al dispositivo; Peanuts / Banana Native se encarga de los shaders.")
                    else:
                        self.var_status.set("Cancelado.")
                        self.bar["value"] = 0
                elif kind == "error":
                    self.set_busy(False)
                    self.job = None
                    self.var_status.set("Error.")
                    self.log("ERROR: " + msg[1])
                    messagebox.showerror(APP_NAME, msg[1])
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def on_close(self):
        if self.job:
            if not messagebox.askyesno(APP_NAME, "Hay una conversión en curso. ¿Cancelarla y salir?"):
                return
            self.job.cancel()
            for _ in range(50):          # hasta 5 s para que el importador pare y se borre el temporal
                if self.job.proc is None or self.job.proc.poll() is not None:
                    break
                time.sleep(0.1)
            self.job._cleanup()
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
