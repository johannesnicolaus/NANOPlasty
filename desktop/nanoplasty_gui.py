#!/usr/bin/env python3
"""NANOPlasty desktop app: a small form that writes the configuration file and runs the assembler.

On macOS the assembler runs on a Perl/BLAST/kalign engine bundled inside the .app.
On Windows it runs inside a dedicated WSL2 distribution ("NANOPlasty") that the app
imports on first use from the root filesystem shipped next to the executable.
Run from a source checkout (Linux/macOS), it uses the system perl and the repository script.
"""

import json
import os
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

APP_NAME = "NANOPlasty"
SCRIPT_NAME = "NANOPlasty0.4.pl"
WSL_DISTRO = "NANOPlasty"
WSL_SCRIPT_DIR = "/opt/nanoplasty"
DOCS_URL = "https://github.com/ndierckx/NANOPlasty/blob/main/desktop/README.md"
WSL_DOCS_URL = DOCS_URL + "#windows"

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)

# Default genome ranges shown when the user picks a type (empty = the script's own default)
DEFAULT_RANGES = {"chloro": "120000-200000", "mito": "12000-20000", "mito_plant": ""}
# The assembler builds shell command lines from these paths without quoting them
UNSAFE_PATH_CHARS = re.compile(r"[\s'\"`$&;|<>()*?!#]")


# --------------------------------------------------------------------------------------------
# Locations
# --------------------------------------------------------------------------------------------

def app_dirs():
    """Directories that may hold bundled files, most specific first."""
    dirs = []
    if FROZEN:
        exe_dir = Path(sys.executable).resolve().parent
        dirs += [exe_dir.parent / "Resources", exe_dir]  # macOS .app: Contents/MacOS -> Contents/Resources
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
    here = Path(__file__).resolve().parent
    dirs += [here, here.parent]
    return dirs


def find_bundled(*names):
    for d in app_dirs():
        for name in names:
            p = d / name
            if p.exists():
                return p
    return None


def app_version():
    p = find_bundled("version.txt")
    if p:
        try:
            return p.read_text().strip() or "dev"
        except OSError:
            pass
    return "dev"


def settings_file():
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / APP_NAME / "settings.json"


def no_window_flags():
    return subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0


# --------------------------------------------------------------------------------------------
# Configuration file
# --------------------------------------------------------------------------------------------

CONFIG_TEMPLATE = """Project:
-----------------------
Project name          = {project}
Type                  = {type}
Genome Range          = {genome_range}
Save assembled reads  = {save_reads}
Seed Input            = {seed}
Extend seed directly  = {extend_seed}
Threads               = {threads}
Chloroplast sequence  = {chloro}
Output path           = {output}

Nanopore reads:
-----------------------
Nanopore reads        = {np_reads}
Local DB and NP reads = {np_db}
R10                   = {r10}
Min read length NP    = {np_min}
Use full dataset      = {np_full}

PacBio reads:
-----------------------
PacBio reads          = {pb_reads}
Local DB and PB reads = {pb_db}
Min read length PB    = {pb_min}
Use full dataset      = {pb_full}
"""

CONFIG_KEYS = {
    "Project name": "project", "Type": "type", "Genome Range": "genome_range",
    "Save assembled reads": "save_reads", "Seed Input": "seed", "Extend seed directly": "extend_seed",
    "Threads": "threads", "Chloroplast sequence": "chloro", "Output path": "output",
    "Nanopore reads": "np_reads", "Local DB and NP reads": "np_db", "R10": "r10",
    "Min read length NP": "np_min", "PacBio reads": "pb_reads", "Local DB and PB reads": "pb_db",
    "Min read length PB": "pb_min",
}


def yes(flag):
    return "yes" if flag else ""


def build_config(values, to_engine_path):
    """values: dict from the form (host paths). to_engine_path: converts a host path for the engine."""
    def path(p, folder=False):
        if not p:
            return ""
        out = to_engine_path(p)
        if folder and not out.endswith("/"):
            out += "/"
        return out

    nanopore = values["platform"] == "nanopore"
    reads = path(values["reads"], folder=os.path.isdir(values["reads"])) if values["reads"] else ""
    db = path(values["db"], folder=True)
    return CONFIG_TEMPLATE.format(
        project=values["project"].strip(),
        type=values["type"],
        genome_range=values["genome_range"].strip(),
        save_reads=yes(values["save_reads"]),
        seed=path(values["seed"]),
        extend_seed=yes(values["extend_seed"]),
        threads=values["threads"],
        chloro=path(values["chloro"]),
        output=path(values["output"], folder=True),
        np_reads=reads if nanopore else "",
        np_db=db if nanopore else "",
        r10=yes(values["r10"]) if nanopore else "",
        np_min=values["min_len"].strip() if nanopore else "",
        np_full=yes(values["full"]) if nanopore else "",
        pb_reads="" if nanopore else reads,
        pb_db="" if nanopore else db,
        pb_min="" if nanopore else values["min_len"].strip(),
        pb_full="" if nanopore else yes(values["full"]),
    )


def parse_config(text):
    """Read an existing NANOPlasty config into form values (paths are returned as written)."""
    raw = {}
    full = []
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9 ]+?)\s+=\s?(.*?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1).strip(), m.group(2)
        if key == "Use full dataset":
            full.append(val)
        elif key in CONFIG_KEYS:
            raw.setdefault(CONFIG_KEYS[key], val)
    np_full = full[0] if full else ""
    pb_full = full[1] if len(full) > 1 else ""
    pacbio = bool(raw.get("pb_reads") or raw.get("pb_db")) and not (raw.get("np_reads") or raw.get("np_db"))
    return {
        "project": raw.get("project", ""),
        "type": raw.get("type", "chloro") or "chloro",
        "genome_range": raw.get("genome_range", ""),
        "save_reads": raw.get("save_reads", "").lower() == "yes",
        "seed": raw.get("seed", ""),
        "extend_seed": raw.get("extend_seed", "").lower() == "yes",
        "threads": raw.get("threads", ""),
        "chloro": raw.get("chloro", ""),
        "output": raw.get("output", ""),
        "platform": "pacbio" if pacbio else "nanopore",
        "reads": raw.get("pb_reads" if pacbio else "np_reads", ""),
        "db": raw.get("pb_db" if pacbio else "np_db", ""),
        "r10": raw.get("r10", "").lower() == "yes",
        "min_len": raw.get("pb_min" if pacbio else "np_min", ""),
        "full": (pb_full if pacbio else np_full).lower() == "yes",
    }


def validate(values):
    """Return a list of problems with the form, empty when it can run."""
    problems = []
    if not values["project"].strip():
        problems.append("Give the project a name.")
    if not values["reads"] and not values["db"]:
        problems.append("Choose a reads file or folder (or a previous output folder to reuse its database).")
    if values["reads"] and not os.path.exists(values["reads"]):
        problems.append("The reads file or folder does not exist: " + values["reads"])
    if values["db"] and not os.path.isdir(values["db"]):
        problems.append("The previous output folder does not exist: " + values["db"])
    if not values["output"]:
        problems.append("Choose an output folder.")
    rng = values["genome_range"].strip()
    if rng and not re.fullmatch(r"\d+-\d+", rng):
        problems.append("Genome range must look like 120000-200000.")
    if values["min_len"].strip() and not values["min_len"].strip().isdigit():
        problems.append("Minimum read length must be a whole number.")
    if not str(values["threads"]).isdigit() or int(values["threads"]) < 1:
        problems.append("Threads must be a whole number of at least 1.")
    for label, key in (("Reads", "reads"), ("Previous output folder", "db"), ("Output folder", "output"),
                       ("Seed file", "seed"), ("Chloroplast sequence", "chloro")):
        p = values[key]
        if p and UNSAFE_PATH_CHARS.search(p):
            problems.append(f"{label} path contains spaces or special characters, which NANOPlasty cannot "
                            f"handle. Move or rename it so the path has none:\n  {p}")
    for label, key in (("Seed file", "seed"), ("Chloroplast sequence", "chloro")):
        if values[key] and not os.path.isfile(values[key]):
            problems.append(f"{label} does not exist: {values[key]}")
    return problems


# --------------------------------------------------------------------------------------------
# Engines
# --------------------------------------------------------------------------------------------

class Engine:
    name = "engine"

    def status(self):
        """(ready: bool, message: str)"""
        return True, ""

    def to_engine_path(self, host_path):
        return str(Path(host_path).resolve()) if host_path else ""

    def command(self, config_host_path):
        raise NotImplementedError

    def environment(self):
        return dict(os.environ)

    def stop(self, proc):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)  # the assembler forks workers; stop the whole group
        except (OSError, AttributeError):
            proc.terminate()


class LocalEngine(Engine):
    """Source checkout: system perl and the repository's script."""
    name = "local perl"

    def __init__(self):
        self.script = find_bundled(SCRIPT_NAME)

    def status(self):
        if not self.script:
            return False, f"{SCRIPT_NAME} not found next to the app."
        if not shutil.which("perl"):
            return False, "perl is not installed."
        missing = [t for t in ("blastn", "makeblastdb", "kalign") if not shutil.which(t)]
        if missing:
            return False, "Missing tools on PATH: " + ", ".join(missing)
        return True, "Using system perl, BLAST+ and kalign."

    def command(self, cfg):
        return ["perl", str(self.script), "-c", str(cfg)]


class MacBundleEngine(Engine):
    """Perl, BLAST+, kalign and GNU coreutils bundled in NANOPlasty.app/Contents/Resources/engine."""
    name = "bundled"

    def __init__(self, engine_dir):
        self.dir = engine_dir
        self.env_dir = engine_dir / "env"
        self.script = engine_dir / SCRIPT_NAME

    def status(self):
        if not (self.env_dir / "bin" / "perl").exists() or not self.script.exists():
            return False, "The bundled engine is incomplete; download the app again."
        return True, "Bundled engine ready."

    def environment(self):
        env = dict(os.environ)
        env["PATH"] = str(self.env_dir / "bin") + os.pathsep + "/usr/bin:/bin:/usr/sbin:/sbin"
        inc_file = self.dir / "perl_inc.txt"
        if inc_file.exists():  # perl's @INC was recorded at build time relative to the env
            inc = [str(self.env_dir / l.strip()) for l in inc_file.read_text().splitlines() if l.strip()]
            env["PERL5LIB"] = os.pathsep.join(inc)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        for var in ("PERL5OPT", "PERL_LOCAL_LIB_ROOT", "PERL_MB_OPT", "PERL_MM_OPT"):
            env.pop(var, None)
        return env

    def command(self, cfg):
        return [str(self.env_dir / "bin" / "perl"), str(self.script), "-c", str(cfg)]


def _decode_wsl(data):
    """wsl.exe writes its own messages in UTF-16LE; Linux programs write UTF-8."""
    if not data:
        return ""
    if b"\x00" in data:
        try:
            return data.decode("utf-16-le", errors="replace").replace("\x00", "")
        except Exception:
            pass
    return data.decode("utf-8", errors="replace")


class WslEngine(Engine):
    """Runs the assembler inside the NANOPlasty WSL2 distribution."""
    name = "WSL2"

    def __init__(self):
        self.rootfs = find_bundled("engine/nanoplasty-wsl.tar.gz", "nanoplasty-wsl.tar.gz")
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        candidate = Path(system_root) / "System32" / "wsl.exe"
        self.wsl = str(candidate) if candidate.exists() else shutil.which("wsl.exe") or shutil.which("wsl")
        self.install_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME / "wsl"

    def _run(self, args, timeout=60):
        r = subprocess.run([self.wsl] + args, capture_output=True, timeout=timeout,
                           creationflags=no_window_flags())
        return r.returncode, _decode_wsl(r.stdout) + _decode_wsl(r.stderr)

    def wsl_available(self):
        if not self.wsl:
            return False
        try:
            code, out = self._run(["--status"], timeout=30)
            if code == 0:
                return True
            # Older inbox wsl.exe lacks --status; listing distributions works there when WSL is enabled
            code, out = self._run(["--list", "--quiet"], timeout=30)
            return code == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def distro_installed(self):
        try:
            code, out = self._run(["--list", "--quiet"], timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return code == 0 and any(l.strip() == WSL_DISTRO for l in out.splitlines())

    def installed_version(self):
        try:
            code, out = self._run(["-d", WSL_DISTRO, "--", "cat", WSL_SCRIPT_DIR + "/VERSION"], timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return out.strip() if code == 0 else None

    def status(self):
        if not self.wsl_available():
            return False, "WSL2 is not installed or not enabled. Click 'How to install WSL2'."
        if not self.distro_installed():
            return False, "The NANOPlasty engine is not set up yet. Click 'Set up engine'."
        bundled = app_version()
        installed = self.installed_version()
        if installed and bundled != "dev" and installed != bundled:
            return True, (f"Engine {installed} is installed, but this app is {bundled}. "
                          "Click 'Set up engine' to update it.")
        return True, f"WSL2 engine ready ({installed or 'unknown version'})."

    def setup(self, log):
        """Import (or re-import) the bundled root filesystem as the NANOPlasty distribution."""
        if not self.rootfs:
            raise RuntimeError("engine\\nanoplasty-wsl.tar.gz is missing next to NANOPlasty.exe; "
                               "download the full zip again and unpack all of it.")
        if self.distro_installed():
            log("Removing the old NANOPlasty engine...\n")
            self._run(["--unregister", WSL_DISTRO], timeout=300)
        self.install_dir.mkdir(parents=True, exist_ok=True)
        log(f"Importing the engine into {self.install_dir} (this takes a minute or two)...\n")
        code, out = self._run(["--import", WSL_DISTRO, str(self.install_dir), str(self.rootfs),
                               "--version", "2"], timeout=1800)
        log(out)
        if code != 0:
            raise RuntimeError("wsl --import failed (see the log above). Is WSL2 installed and "
                               "virtualisation enabled? See 'How to install WSL2'.")
        code, out = self._run(["-d", WSL_DISTRO, "--", "sh", "-c",
                               "blastn -version && command -v kalign && "
                               "perl -MMCE::Child -MParallel::ForkManager -e 'print qq{Perl modules OK\\n}'"],
                              timeout=300)
        log(out)
        if code != 0:
            raise RuntimeError("The engine was imported but its self-test failed (see the log above).")
        log("Engine ready.\n")

    def to_engine_path(self, host_path):
        if not host_path:
            return ""
        p = os.path.abspath(host_path)
        m = re.match(r"^([A-Za-z]):[\\/]?(.*)$", p)
        if not m:
            raise ValueError("Only files on a local drive letter (C:, D:, ...) can be used: " + host_path)
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{m.group(1).lower()}/{rest}".rstrip("/") if rest else f"/mnt/{m.group(1).lower()}"

    def command(self, cfg):
        return [self.wsl, "-d", WSL_DISTRO, "--", "perl", f"{WSL_SCRIPT_DIR}/{SCRIPT_NAME}",
                "-c", self.to_engine_path(str(cfg))]

    def stop(self, proc):
        try:
            self._run(["-d", WSL_DISTRO, "--", "pkill", "-TERM", "-f", SCRIPT_NAME], timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            proc.terminate()


def pick_engine():
    if IS_WINDOWS:
        return WslEngine()
    if IS_MAC and FROZEN:
        engine_dir = find_bundled("engine")
        if engine_dir:
            return MacBundleEngine(engine_dir)
    return LocalEngine()


def open_folder(path):
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# --------------------------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------------------------

def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    engine = pick_engine()
    root = tk.Tk()
    root.title(f"{APP_NAME} {app_version()}")
    root.minsize(760, 640)

    events = queue.Queue()
    state = {"proc": None}
    v = {
        "project": tk.StringVar(), "type": tk.StringVar(value="chloro"),
        "genome_range": tk.StringVar(value=DEFAULT_RANGES["chloro"]),
        "platform": tk.StringVar(value="nanopore"), "reads": tk.StringVar(), "db": tk.StringVar(),
        "r10": tk.BooleanVar(value=True), "min_len": tk.StringVar(), "full": tk.BooleanVar(),
        "output": tk.StringVar(), "threads": tk.StringVar(value=str(max(1, (os.cpu_count() or 2) - 1))),
        "seed": tk.StringVar(), "extend_seed": tk.BooleanVar(), "save_reads": tk.BooleanVar(),
        "chloro": tk.StringVar(),
    }

    def values():
        return {k: var.get() for k, var in v.items()}

    def set_values(d):
        for k, val in d.items():
            if k in v:
                try:
                    v[k].set(val)
                except tk.TclError:
                    pass

    # ---- settings -------------------------------------------------------------------------
    def load_settings():
        try:
            set_values(json.loads(settings_file().read_text()))
        except (OSError, ValueError):
            pass

    def save_settings():
        try:
            settings_file().parent.mkdir(parents=True, exist_ok=True)
            settings_file().write_text(json.dumps(values(), indent=1))
        except OSError:
            pass

    # ---- layout ---------------------------------------------------------------------------
    outer = ttk.Frame(root, padding=10)
    outer.pack(fill="both", expand=True)

    status_frame = ttk.Frame(outer)
    status_frame.pack(fill="x", pady=(0, 6))
    status_label = ttk.Label(status_frame, text="Checking engine...", wraplength=520, justify="left")
    status_label.pack(side="left", fill="x", expand=True)
    if IS_WINDOWS:
        ttk.Button(status_frame, text="How to install WSL2",
                   command=lambda: show_wsl_help()).pack(side="right", padx=(4, 0))
        setup_btn = ttk.Button(status_frame, text="Set up engine", command=lambda: setup_engine())
        setup_btn.pack(side="right", padx=(4, 0))
    ttk.Button(status_frame, text="Help", command=lambda: webbrowser.open(DOCS_URL)).pack(side="right")

    form = ttk.LabelFrame(outer, text="Assembly", padding=8)
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)
    row = [0]

    def add_row(label, widget, *buttons, hint=None, stretch=True):
        r = row[0]
        ttk.Label(form, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
        widget.grid(row=r, column=1, sticky="ew" if stretch else "w", pady=(4, 0))
        for i, b in enumerate(buttons):
            b.grid(row=r, column=2 + i, sticky="ew", padx=(4, 0), pady=(4, 0))
        row[0] += 1
        if hint:
            ttk.Label(form, text=hint, foreground="gray").grid(row=row[0], column=1, columnspan=3, sticky="w")
            row[0] += 1

    def browse_file(var, title):
        p = filedialog.askopenfilename(title=title)
        if p:
            var.set(os.path.normpath(p))

    def browse_dir(var, title):
        p = filedialog.askdirectory(title=title)
        if p:
            var.set(os.path.normpath(p))

    add_row("Project name", ttk.Entry(form, textvariable=v["project"]))

    type_box = ttk.Combobox(form, textvariable=v["type"], values=list(DEFAULT_RANGES), state="readonly", width=14)
    add_row("Type", type_box, hint="chloro = chloroplast, mito = mitochondrion, mito_plant = plant mitochondrion",
            stretch=False)

    def on_type(_event=None):
        if v["genome_range"].get().strip() in DEFAULT_RANGES.values():
            v["genome_range"].set(DEFAULT_RANGES[v["type"].get()])
    type_box.bind("<<ComboboxSelected>>", on_type)

    add_row("Genome range", ttk.Entry(form, textvariable=v["genome_range"], width=20),
            hint="minimum-maximum size in bp (leave empty for the default)", stretch=False)

    plat = ttk.Frame(form)
    ttk.Radiobutton(plat, text="Nanopore", value="nanopore", variable=v["platform"],
                    command=lambda: update_platform()).pack(side="left")
    ttk.Radiobutton(plat, text="PacBio", value="pacbio", variable=v["platform"],
                    command=lambda: update_platform()).pack(side="left", padx=(12, 0))
    r10_check = ttk.Checkbutton(plat, text="R10 chemistry", variable=v["r10"])
    r10_check.pack(side="left", padx=(24, 0))
    add_row("Reads", plat, stretch=False)

    add_row("Reads file or folder", ttk.Entry(form, textvariable=v["reads"]),
            ttk.Button(form, text="File...", command=lambda: browse_file(v["reads"], "Reads (fasta/fastq, .gz)")),
            ttk.Button(form, text="Folder...", command=lambda: browse_dir(v["reads"], "Folder of read files")))
    add_row("Reuse database", ttk.Entry(form, textvariable=v["db"]),
            ttk.Button(form, text="Folder...", command=lambda: browse_dir(v["db"], "Previous NANOPlasty output folder")),
            hint="optional: a previous NANOPlasty output folder, to skip rebuilding the read database")

    opts = ttk.Frame(form)
    ttk.Label(opts, text="Min read length").pack(side="left")
    ttk.Entry(opts, textvariable=v["min_len"], width=8).pack(side="left", padx=(6, 0))
    min_hint = ttk.Label(opts, foreground="gray")
    min_hint.pack(side="left", padx=(4, 16))
    ttk.Checkbutton(opts, text="Use full dataset (no subsampling)", variable=v["full"]).pack(side="left")
    add_row("", opts, stretch=False)

    add_row("Output folder", ttk.Entry(form, textvariable=v["output"]),
            ttk.Button(form, text="Folder...", command=lambda: browse_dir(v["output"], "Output folder")))
    add_row("Threads", ttk.Spinbox(form, from_=1, to=max(1, os.cpu_count() or 1), textvariable=v["threads"], width=6),
            stretch=False)

    adv = ttk.LabelFrame(outer, text="Advanced (optional)", padding=8)
    adv.columnconfigure(1, weight=1)
    adv_visible = tk.BooleanVar(value=False)

    def toggle_adv():
        if adv_visible.get():
            adv.pack(fill="x", pady=(6, 0), after=adv_toggle)
        else:
            adv.pack_forget()
    adv_toggle = ttk.Checkbutton(outer, text="Show advanced options", variable=adv_visible, command=toggle_adv)
    adv_toggle.pack(anchor="w", pady=(6, 0))

    def adv_row(r, label, var, title):
        ttk.Label(adv, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=2)
        ttk.Entry(adv, textvariable=var).grid(row=r, column=1, sticky="ew", pady=2)
        ttk.Button(adv, text="File...", command=lambda: browse_file(var, title)).grid(row=r, column=2, padx=(4, 0))
    adv_row(0, "Seed file", v["seed"], "Seed sequence (fasta)")
    adv_row(1, "Chloroplast sequence", v["chloro"], "Chloroplast genome (fasta) for mito_plant")
    flags = ttk.Frame(adv)
    flags.grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Checkbutton(flags, text="Extend seed directly", variable=v["extend_seed"]).pack(side="left")
    ttk.Checkbutton(flags, text="Save assembled reads", variable=v["save_reads"]).pack(side="left", padx=(16, 0))

    buttons = ttk.Frame(outer)
    buttons.pack(fill="x", pady=8)
    run_btn = ttk.Button(buttons, text="Run assembly", command=lambda: start_run())
    run_btn.pack(side="left")
    stop_btn = ttk.Button(buttons, text="Stop", state="disabled", command=lambda: stop_run())
    stop_btn.pack(side="left", padx=(6, 0))
    ttk.Button(buttons, text="Open output folder", command=lambda: open_output()).pack(side="left", padx=(6, 0))
    ttk.Button(buttons, text="Save config...", command=lambda: save_config()).pack(side="right")
    ttk.Button(buttons, text="Load config...", command=lambda: load_config()).pack(side="right", padx=(0, 6))

    log_box = ScrolledText(outer, height=14, font=("Courier", 10) if not IS_MAC else ("Menlo", 11),
                           state="disabled", wrap="none")
    log_box.pack(fill="both", expand=True)

    def log(text):
        events.put(("log", text))

    def append_log(text):
        log_box.configure(state="normal")
        log_box.insert("end", text)
        log_box.see("end")
        log_box.configure(state="disabled")

    def update_platform():
        nano = v["platform"].get() == "nanopore"
        r10_check.configure(state="normal" if nano else "disabled")
        min_hint.configure(text="(default 3000)" if nano else "(default 1000)")

    # ---- engine status ----------------------------------------------------------------------
    def refresh_status():
        def work():
            try:
                ready, msg = engine.status()
            except Exception as e:  # noqa: BLE001
                ready, msg = False, f"Could not check the engine: {e}"
            events.put(("status", (ready, msg)))
        status_label.configure(text="Checking engine...")
        threading.Thread(target=work, daemon=True).start()

    def show_wsl_help():
        win = tk.Toplevel(root)
        win.title("Installing WSL2")
        txt = ScrolledText(win, width=90, height=26, wrap="word")
        txt.pack(fill="both", expand=True, padx=8, pady=8)
        txt.insert("end", WSL_HELP)
        txt.configure(state="disabled")
        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="Open full instructions", command=lambda: webbrowser.open(WSL_DOCS_URL)).pack(side="left")
        ttk.Button(bar, text="Check again", command=lambda: (win.destroy(), refresh_status())).pack(side="right")

    def setup_engine():
        if state["proc"] is not None:
            return
        if not messagebox.askyesno(APP_NAME, "Install the NANOPlasty engine into WSL2 now?\n\n"
                                             "This replaces any older NANOPlasty engine (your data is not touched)."):
            return
        setup_btn.configure(state="disabled")
        run_btn.configure(state="disabled")

        def work():
            try:
                engine.setup(log)
            except Exception as e:  # noqa: BLE001
                log(f"\nERROR: {e}\n")
            events.put(("setup_done", None))
        threading.Thread(target=work, daemon=True).start()

    # ---- config files -------------------------------------------------------------------------
    def config_text():
        problems = validate(values())
        if problems:
            messagebox.showerror(APP_NAME, "\n\n".join(problems))
            return None
        try:
            return build_config(values(), engine.to_engine_path)
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return None

    def save_config():
        text = config_text()
        if text is None:
            return
        p = filedialog.asksaveasfilename(title="Save configuration", defaultextension=".txt",
                                         initialfile=f"config_{v['project'].get().strip() or 'nanoplasty'}.txt")
        if p:
            Path(p).write_text(text, newline="\n")

    def load_config():
        p = filedialog.askopenfilename(title="Load configuration", filetypes=[("Text", "*.txt"), ("All", "*")])
        if not p:
            return
        d = parse_config(Path(p).read_text(errors="replace"))
        if IS_WINDOWS:  # turn /mnt/c/... back into C:\...
            for k in ("reads", "db", "output", "seed", "chloro"):
                m = re.match(r"^/mnt/([a-z])(/.*)?$", d[k] or "")
                if m:
                    d[k] = f"{m.group(1).upper()}:" + (m.group(2) or "\\").replace("/", "\\")
        for k in ("reads", "db", "output"):
            if d[k] and len(d[k]) > 3:
                d[k] = d[k].rstrip("/\\")
        set_values(d)
        update_platform()

    # ---- running --------------------------------------------------------------------------------
    def start_run():
        if state["proc"] is not None:
            return
        text = config_text()
        if text is None:
            return
        out_dir = Path(v["output"].get())
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Cannot create the output folder: {e}")
            return
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", v["project"].get().strip())
        cfg = out_dir / f"config_{safe_name}.txt"
        cfg.write_text(text, newline="\n")
        save_settings()

        cmd = engine.command(cfg)
        append_log(f"\n=== Starting NANOPlasty ({engine.name}) ===\nConfig: {cfg}\n\n")
        try:
            proc = subprocess.Popen(cmd, cwd=str(out_dir), env=engine.environment(),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=no_window_flags(), start_new_session=not IS_WINDOWS)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not start the engine: {e}")
            return
        state["proc"] = proc
        run_btn.configure(state="disabled")
        stop_btn.configure(state="normal")

        def pump():
            for chunk in iter(lambda: proc.stdout.read1(4096) if hasattr(proc.stdout, "read1")
                              else proc.stdout.readline(), b""):
                events.put(("log", chunk.decode("utf-8", errors="replace")))
            events.put(("done", proc.wait()))
        threading.Thread(target=pump, daemon=True).start()

    def stop_run():
        proc = state["proc"]
        if proc and messagebox.askyesno(APP_NAME, "Stop the running assembly?"):
            append_log("\n=== Stopping... ===\n")
            threading.Thread(target=engine.stop, args=(proc,), daemon=True).start()

    def open_output():
        p = v["output"].get()
        if p and os.path.isdir(p):
            open_folder(p)
        else:
            messagebox.showinfo(APP_NAME, "Choose an existing output folder first.")

    # ---- event loop ---------------------------------------------------------------------------
    def poll():
        try:
            while True:
                kind, data = events.get_nowait()
                if kind == "log":
                    append_log(data)
                elif kind == "status":
                    ready, msg = data
                    status_label.configure(text=("Engine: " if ready else "Engine not ready: ") + msg,
                                           foreground="" if ready else "#b00020")
                    if state["proc"] is None:
                        run_btn.configure(state="normal" if ready else "disabled")
                    if IS_WINDOWS:
                        setup_btn.configure(state="normal" if engine.wsl else "disabled")
                elif kind == "setup_done":
                    refresh_status()
                elif kind == "done":
                    state["proc"] = None
                    run_btn.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    append_log(f"\n=== NANOPlasty finished (exit code {data}) ===\n")
                    if data == 0:
                        messagebox.showinfo(APP_NAME, "Assembly finished. Results are in:\n" + v["output"].get())
        except queue.Empty:
            pass
        root.after(150, poll)

    def on_close():
        if state["proc"] is not None:
            if not messagebox.askyesno(APP_NAME, "An assembly is running. Stop it and quit?"):
                return
            engine.stop(state["proc"])
        save_settings()
        root.destroy()

    load_settings()
    update_platform()
    toggle_adv()
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(150, poll)
    refresh_status()
    root.mainloop()


WSL_HELP = """NANOPlasty runs on Windows through WSL2 (Windows Subsystem for Linux). You set it up once.

1. Check your Windows version
   Windows 10 version 2004 or later, or Windows 11. Press Win+R, type  winver  and press Enter.

2. Install WSL2 (needs administrator rights)
   - Click Start, type  PowerShell, right-click "Windows PowerShell" and choose "Run as administrator".
   - Run:
         wsl --install --no-distribution
   - Restart the computer when asked.
   (If WSL is already installed, run  wsl --update  instead.)

3. If you get an error about virtualisation
   Virtualisation must be enabled in the BIOS/UEFI (Intel VT-x or AMD-V/SVM). Open Task Manager >
   Performance > CPU and check that "Virtualization: Enabled" is shown. If not, enable it in your
   computer's BIOS settings, or ask your IT department.

4. Set up the NANOPlasty engine
   Open NANOPlasty again and click "Set up engine". It imports the bundled Linux engine (about a
   minute); you do not need to install Ubuntu or anything else.

Tips
- Keep reads and output folders on a local drive (C:, D:, ...), not a network share, and use paths
  without spaces, e.g. C:\\NANOPlasty\\run1.
- WSL2 may use at most half of your memory by default. For large datasets, create the file
  %UserProfile%\\.wslconfig with:
        [wsl2]
        memory=16GB
  then run  wsl --shutdown  and start the assembly again.
- After updating NANOPlasty, click "Set up engine" once to update the engine as well.
"""


def selftest():
    """Non-GUI checks used by the build: print engine status and a sample config."""
    engine = pick_engine()
    print("version:", app_version())
    print("engine:", engine.name, engine.status())
    sample = {"project": "Test", "type": "chloro", "genome_range": "120000-200000", "platform": "nanopore",
              "reads": "", "db": "", "r10": True, "min_len": "", "full": False, "output": str(Path.home()),
              "threads": "4", "seed": "", "extend_seed": False, "save_reads": False, "chloro": ""}
    print(build_config(sample, engine.to_engine_path))
    ok = engine.status()[0]
    if ok and isinstance(engine, (MacBundleEngine, LocalEngine)):
        # Run the engine's tools exactly as a real run would (same PATH/PERL5LIB)
        perl = engine.command("x")[0]
        checks = [["blastn", "-version"], ["makeblastdb", "-version"], ["split", "--version"],
                  [perl, "-MMCE::Child", "-MMCE::Channel", "-MParallel::ForkManager", "-c", str(engine.script)]]
        env = engine.environment()
        for c in checks:
            exe = shutil.which(c[0], path=env["PATH"]) or c[0]
            r = subprocess.run([exe] + c[1:], env=env, capture_output=True, text=True)
            print("$", " ".join(c), "->", r.returncode, (r.stdout + r.stderr).strip().splitlines()[:1])
            ok = ok and r.returncode == 0
        ok = ok and shutil.which("kalign", path=env["PATH"]) is not None
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    run_gui()
