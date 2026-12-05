"""yt-reverse — scompone un video inquadratura per inquadratura con rea-video, in locale e con la rete chiusa.

Uso:
  yt-reverse status
  yt-reverse survey VIDEO -o CARTELLA [--clip INIZIO-FINE] [--no-detail] [--workers N] [--lang en|zh]
  yt-reverse decompose VIDEO -o CARTELLA [--clip INIZIO-FINE] [--lang en|zh] [--ocr-lang en|zh] [--no-stems]
                       [--no-moments] [--no-packaging] [--no-ocr] [--workers N]
  yt-reverse summary CARTELLA                      (oppure CARTELLA/breakdown.json)
  yt-reverse review CARTELLA [--force]
  yt-reverse apply-review CARTELLA [RISPOSTE.json] [--lang en|zh]
  yt-reverse moments CARTELLA [--redo]
  yt-reverse tiles CARTELLA [--start S] [--end S] [--every S] [--cols N] [--cell PX] [--max N]
                   [--focus x0,y0,x1,y1] [--grid] [-o FILE]
  yt-reverse frames CARTELLA [--every S] [--points N] [--all]
  yt-reverse videomd CARTELLA [--check]
  yt-reverse stems VIDEO -o CARTELLA
  yt-reverse probe VIDEO [--tags]

rea-video (github.com/JuneYaooo/rea-video, Apache-2.0, wheel non modificato in vendor/rea-video/) dice com'è fatto un
video: inquadrature, tagli e transizioni, ripresa vera / generata / renderizzata, testi a schermo, ritmo, voce e
musica separate. Gira nella sua venv (<data>/venv-rea) attraverso lib/rea_runner.py: Python -I -S, ambiente vuoto
ricostruito qui (HOME e TMPDIR = cartella temporanea del lancio, mai una home vera), hook di audit che nega rete e
processi diversi da ffmpeg e ffprobe del toolkit (percorsi esatti) e da sysctl e dot_clean di sistema, site-packages
aggiunto dopo l'hook senza file .pth, bytecode solo dai sorgenti (-X pycache_prefix: i __pycache__ della venv non si
leggono), VLM e Gemini spenti, telemetria di
onnxruntime spenta (ORT_DISABLE_TELEMETRY=1), CSP rigida in report.html già quando rea lo scrive. Prima di ogni
lancio i file di rea_video nella venv devono essere quelli del wheel incluso (sha256 file per file). Modelli già
scaricati da yt-install in <data>/models/rea; stato di rea (sources.json) in <data>/rea-home: a ogni lancio il wrapper
toglie le voci dei video che non esistono più. ffprobe e ffmpeg del wrapper (durata, taglio) partono con un ambiente
che ha solo PATH: niente FFREPORT o altre variabili del chiamante.

Contenimento (macOS): prima di leggere il video o di scrivere qualcosa yt-reverse si chiude in una sandbox del sistema
(sandbox_init, la stessa di sandbox-exec) che vale per lui e per ogni processo che lancia (ffprobe, ffmpeg, rea e i suoi
ffmpeg): niente scritture nei vault configurati e in Library/Mobile Documents e Library/CloudStorage delle due home
(percorsi come li vede il kernel: link, firmlink, maiuscole e forma Unicode non cambiano nulla), niente rete IP né
risoluzione dei nomi; nei sottocomandi che scrivono file-write-data negato ovunque tranne /dev e rea-home: si creano
solo file nuovi. Così un symlink messo in -o mentre rea lavora non porta le scritture nel vault, un hard link (un
secondo nome di una nota del vault in -o, anche dietro una cartella di -o diventata un symlink, che i controlli sui
percorsi non distinguono) non si tronca né si riscrive, e un ffprobe o ffmpeg diverso o codice di rea alterato non
arrivano al vault né alla rete. In più, con o senza sandbox, rea scrive sempre file nuovi (rea_runner.guard_writes:
open, io.open e os.open con troncamento tolgono il nome e creano con O_EXCL; il suo ffmpeg parte con -n dopo che il
nome d'uscita è stato tolto, sequenze di immagini e -update tornano da una pipe) e i file temporanei del wrapper hanno
nomi casuali. Se yt-reverse gira già in un'altra sandbox (Codex, sandbox di Claude Code, sandbox-exec) macOS non ne
accetta una seconda: prima di leggere il video o di scrivere qualcosa yt-reverse chiede al sistema (sandbox_check) se
quella sandbox gli lascia creare o riscrivere file in una radice vietata (ogni vault configurato, Library/Mobile
Documents e Library/CloudStorage delle due home; per una radice che non esiste, la cartella esistente più vicina; in
più la cartella corrente e TMPDIR se stanno in una radice vietata o in un vault con .obsidian/). Se sì, o se non
riesce a chiederlo, si ferma con exit 2 (status no: non scrive). Se no, valgono quella sandbox, la regola di scrittura
del runner e i controlli prima e dopo il lancio (a fine lancio la cartella e la cartella temporanea del lancio si
ricontrollano: un link comparso intanto dà exit 2). Lì resta solo lo spazio di pochi microsecondi tra il controllo di
ffmpeg -n e la sua apertura del file: un hard link messo proprio allora verrebbe riscritto e il controllo dopo il
lancio lo segnala senza poterlo annullare. Non si vede una sottocartella scrivibile dentro una radice negata (salvo
cartella corrente e TMPDIR). Su Windows non c'è sandbox (PR 2).

Regole (non disattivabili):
- VIDEO è un file multimediale locale che esiste: niente URL, protocolli di ffmpeg («concat:», «pipe:»…), «-» né
  playlist o elenchi (.m3u8, .ffconcat, .sdp: ffprobe li legge con il solo protocollo file), e non sta dentro -o.
- -o e ogni CARTELLA stanno dentro <studio_dir> (mai in src/ di una cartella di lavoro, nel vault o in cartelle
  sincronizzate) e non contengono symlink né file con più nomi
  (hard link): rea scrive nomi fissi (report.html, stems/, shots/…) e un link li porterebbe fuori. CARTELLA è un
  pacchetto di decompose (contiene breakdown.json); il suo video sorgente è un file multimediale locale con lo stesso
  sha256 della testa che breakdown.json ricorda (lo cercano tiles, moments e frames; review e apply-review se c'è).
  tiles accetta solo CARTELLA e il suo -o (relativo a CARTELLA, come nello zoom_cmd di review e moments:
  `cd CARTELLA && yt-reverse tiles . …`) resta dentro CARTELLA.
- Vault e cartelle sincronizzate, qualunque sia l'ambiente (HOME, USERPROFILE, YT_*, XDG_*), la cartella corrente, i
  link o la forma Unicode: yt-reverse non scrive (-o, CARTELLA, <studio_dir>/tmp, rea-home, modelli, taglio) in un
  percorso che passa da Library/Mobile Documents o Library/CloudStorage, né sotto una cartella con .obsidian/, né in un
  vault configurato. I vault sono quelli di YT_VAULT, del config.yaml di YT_CONFIG e del config.yaml predefinito sotto
  la home di HOME e sotto quella dell'account (database degli utenti; su Windows la cartella del profilo): spostare
  HOME non li toglie. Confronto in NFC senza maiuscole e per identità sul disco (firmlink, alias). Un vault_path (o
  YT_VAULT, YT_CONFIG) può usare solo ~ e $HOME (su Windows anche %USERPROFILE%): valgono le due home. Con altre
  variabili ($XDG_…, %OneDrive%…) yt-reverse si ferma, perché chi sposta la variabile sposterebbe il vault; scrivilo
  per intero.
- Una -o vale per un solo video e un solo tratto: survey, decompose e stems scrivono CARTELLA/_yt-reverse.json (nome,
  dimensione e sha256 della testa del file, tratto) e rifiutano una CARTELLA già usata per un altro video o un altro
  tratto («usa una cartella nuova o cancellala»): rea riuserebbe in silenzio survey e risposte vecchie.
- Il wrapper aggiunge sempre --no-vlm (survey, decompose, moments); decompose anche --no-asr --no-speakers (i dialoghi
  in italiano vengono da yt-transcribe) e, se mancano, --lang en --ocr-lang en; apply-review firma sempre
  --by youtube:producer (--by youtube:producer scritto a mano è accettato, ogni altro --by no).
- survey, decompose e stems rifiutano i video oltre 300 s. survey e decompose accettano --clip INIZIO-FINE (secondi,
  mm:ss o h:mm:ss; tratto da 1 a 300 s): il wrapper taglia quel tratto con l'ffmpeg del toolkit in
  CARTELLA/_clip.mp4 (copia dei flussi se parte da 0, altrimenti ricodifica libx264) e lavora su quello; stesso
  --clip e stessa CARTELLA per tutti e due. stems non taglia: per un tratto, decompose --clip scrive già
  CARTELLA/stems/, oppure stems CARTELLA/_clip.mp4 -o ALTRA_CARTELLA.
- Se il tratto copre tutto il video (o manca --clip) e -o sta in <studio_dir>/cache/research/reverse/, un avviso su
  stderr ricorda che di un video di terzi si analizza solo l'apertura (docs/yt/knowledge/14 §3).
- Vietate ovunque, anche prima del sottocomando e abbreviate: --vlm, --env-file, --meta, --engine, --max-vlm-shots,
  --asr-lang. Sottocomandi non elencati (plan, models, remake, remake-plan, remake-run, assemble, capsule,
  capsule-draft, code-remake, drive, compare, eval, prefs, memory, correct, clean-paths, pdf…): exit 2 con il motivo.
- Dopo decompose, apply-review e moments (anche se il wrapper riceve SIGTERM o SIGHUP: ferma rea e ripulisce),
  CARTELLA/report.html perde ogni riferimento remoto (src, srcset, poster, url() e stringhe CSS http(s) o //) e ha la
  CSP rigida (default-src 'none'; img-src 'self' data: file:; style-src 'unsafe-inline'; media-src 'self' file:).
  Filigrana e link di REA-VIDEO restano: report.html è un'appendice tecnica in inglese (o cinese), mai una consegna per
  il cliente così com'è. I .md del pacchetto possono citare immagini remote: aprili come testo.

Cartelle consigliate: <studio_dir>/work/<canale>/<episodio>/reverse/<nome>/ per l'episodio,
<studio_dir>/cache/research/reverse/<nome>/ per i teardown di ricerca (si cancellano quando la nota è scritta, al
massimo dopo 30 giorni).
Output: stdout è quello di rea-video, invariato (JSON per survey, decompose, tiles, frames, stems, probe e per i turni
di moments; testo per summary, review, apply-review, videomd); exit code di rea (apply-review dà 1 se non ha unito
nessuna risposta). status e i rifiuti sono JSON del toolkit su stdout: rifiuto 2, rea-video non installato o modelli
mancanti 3, errore del taglio 1. status: si parte solo con "ready": true.
Lingua: rea scrive solo zh/en; si usa --lang en e tutto ciò che va all'operatore si scrive in italiano.
Installazione (la fa l'operatore, mai l'agente): /youtube:setup con l'extra rea-video, cioè install.sh --yes
--with-reverse (venv <data>/venv-rea, Python 3.12, lock con hash; 4 modelli con SHA256 fissato in
setup/rea-pins.json).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import html
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as _config  # noqa: E402  (solo il parser del config.yaml, in lettura)
import ytcore  # noqa: E402
from ytcore import emit, log  # noqa: E402

# ── Costanti ────────────────────────────────────────────────────────────────
PINS_FILE = ytcore.YT_HOME / "setup" / "rea-pins.json"
RUNNER = ytcore.YT_HOME / "lib" / "rea_runner.py"
DATA_DIR = Path(ytcore.PLUGIN_DATA)
VENV = DATA_DIR / "venv-rea"
MODELS = DATA_DIR / "models" / "rea"
REA_HOME = DATA_DIR / "rea-home"
STAMP = ".yt-rea-stamp"                       # scritto da install.sh: wheel=, pins=, req= (sha256)
INSTALL_HINT = (f"lo installa l'operatore: {'$' if ytcore.CODEX_HOST else '/'}youtube:setup con l'extra rea-video "
                "(install.sh --yes --with-reverse); l'agente non installa")
MAX_SECONDS = 300.0
MIN_CLIP = 1.0
REVIEWER = "youtube:producer"
LANGS = ("en", "zh")
MARKER = "_yt-reverse.json"                   # un video e un tratto per cartella (check_out_reuse)
HEAD_BYTES = 64 << 20                         # come rea (pipeline._sha256_head): sha256 dei primi 64 MiB
# File che rea (e il wrapper) scrivono in una -o, con i nomi del wheel: se ci sono senza il segno del wrapper, la
# cartella è già stata usata.
REA_ARTIFACTS = ("breakdown.json", "survey", "_clip.json", "_clip.mp4", "stems", "VIDEO.md", "report.html", "video",
                 "report.md", "shots", "frames", "packaging", "storyboard.jpg", "audio.png", "moments", "sfx",
                 "review_tasks.json", "review_answers.json", "vlm_cache")
# Unici file .pth ammessi nella venv di rea (uv crea _virtualenv.pth); con -S non vengono comunque letti.
SITE_PTH_OK = {"_virtualenv.pth"}
RESEARCH_PARTS = ("cache", "research", "reverse")
# Cartelle sincronizzate con un servizio esterno (iCloud Drive, Obsidian in iCloud; Google Drive, Dropbox, OneDrive in
# CloudStorage): due componenti di fila, ovunque nel percorso, in NFC e senza maiuscole.
CLOUD_PARTS = (("library", "mobile documents"), ("library", "cloudstorage"))
# Windows (PR 2, non provato su Windows): un componente che è la radice di un servizio di sincronizzazione (OneDrive,
# anche «OneDrive - Azienda»; iCloud Drive; Dropbox; Google Drive con «My Drive»/«Il mio Drive»).
CLOUD_NAMES_NT = ("iclouddrive", "icloud drive", "dropbox", "google drive", "my drive", "il mio drive")
CLOUD_PREFIX_NT = ("onedrive",)
# Variabili che un percorso della configurazione può usare: valgono come la home (le due home, vedi _for_homes). Su
# Windows anche USERPROFILE (la cartella del profilo); su macOS USERPROFILE non è della home: conta come le altre.
HOME_VARS = ("HOME", "USERPROFILE")
_VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)[^}]*\}|\$([A-Za-z_][A-Za-z0-9_]*)|%([A-Za-z_][A-Za-z0-9_()]*)%")
FOLDERID_PROFILE = "5E6C858F-0E22-4760-9AFE-EA3317B67173"     # Windows: cartella del profilo dell'account

# Sottocomandi di rea consentiti (stesso elenco in bin/guard.sh, REVERSE_SUBCOMMANDS: lo verifica test_reverse.py).
SUBCOMMANDS = ("survey", "decompose", "summary", "review", "apply-review", "moments", "tiles", "frames", "videomd",
               "stems", "probe")
WRAPPER_COMMANDS = ("status",)
PACKAGE_SOURCE_NEEDED = ("tiles", "moments", "frames")       # leggono il video sorgente: deve esserci
PACKAGE_SOURCE_OPTIONAL = ("review", "apply-review")         # lo usano se c'è (apply-review: tagli degli effetti)
BLOCKED = {
    "plan": "piano di remake (riscrittura dei prompt con un modello in rete, profondità da Hugging Face)",
    "models": "mappa dei modelli generativi per il remake",
    "remake": "remake con Capsule Cinema (generazione a pagamento, upload)",
    "remake-plan": "lavori per Capsule Cinema (generazione a pagamento)",
    "remake-run": "esecuzione su Capsule Cinema (a pagamento, upload)",
    "assemble": "montaggio dei remake di Capsule Cinema",
    "capsule": "esportazione per Capsule Cinema",
    "capsule-draft": "bozze per Capsule Cinema (lancia codice esterno)",
    "code-remake": "remake dei segmenti renderizzati",
    "drive": "video guida per il remake (profondità da Hugging Face)",
    "compare": "confronto tra remake e originale",
    "eval": "valutazione su un set etichettato (anche via VLM)",
    "prefs": "preferenze di rea (prefs vlm on accenderebbe la rete in silenzio)",
    "memory": "memoria di rea ed esportazione delle etichette",
    "correct": "correzioni nella memoria di rea",
    "clean-paths": "riscrittura dei pacchetti",
    "pdf": "stampa con il Chrome di sistema",
}
FORBIDDEN = ("--vlm", "--env-file", "--meta", "--engine", "--max-vlm-shots", "--asr-lang")
FORBIDDEN_WHY = {
    "--vlm": "manderebbe fotogrammi e audio a un modello in rete",
    "--env-file": "caricherebbe chiavi di servizi esterni",
    "--meta": "metadati di piattaforma solo per il remake",
    "--engine": "modello generativo per il remake",
    "--max-vlm-shots": "solo per il VLM",
    "--asr-lang": "il riconoscimento vocale di rea non si usa: i dialoghi vengono da yt-transcribe",
}
SANITIZE_AFTER = ("decompose", "apply-review", "moments")
CSP = ("default-src 'none'; img-src 'self' data: file:; style-src 'unsafe-inline'; media-src 'self' file:")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


class UsageError(Exception):
    """Argomenti rifiutati: exit 2 con il motivo in italiano."""


class SetupError(Exception):
    """rea-video non installato o non pronto: exit 3."""


# ── Pin, venv, modelli ──────────────────────────────────────────────────────
def load_pins() -> dict:
    return json.loads(PINS_FILE.read_text(encoding="utf-8"))


def venv_python(venv: Path | None = None) -> Path:
    """Python della venv di rea: bin/python (macOS) o Scripts\\python.exe (Windows)."""
    venv = venv or VENV
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def site_packages(venv: Path | None = None) -> list[Path]:
    venv = venv or VENV
    if os.name == "nt":
        return [p for p in [venv / "Lib" / "site-packages"] if p.is_dir()]
    return sorted(p for p in venv.glob("lib/python3*/site-packages") if p.is_dir())


def site_env_files(venv: Path | None = None) -> list[Path]:
    """rea carica <site-packages>/.env (il .env accanto al pacchetto installato): con le chiavi accenderebbe il VLM."""
    return [sp / ".env" for sp in site_packages(venv) if (sp / ".env").exists()]


def site_hooks(venv: Path | None = None) -> list[Path]:
    """Codice che il modulo site eseguirebbe all'avvio di Python: file .pth diversi da _virtualenv.pth,
    sitecustomize e usercustomize. Il runner gira con -S e non li legge; qui si segnalano (status, yt-doctor) e
    yt-reverse non parte: qualcuno ha messo mano alla venv."""
    out: list[Path] = []
    for sp in site_packages(venv):
        out += sorted(p for p in sp.glob("*.pth") if p.name not in SITE_PTH_OK)
        for name in ("sitecustomize", "usercustomize"):
            out += [p for p in (sp / f"{name}.py", sp / name) if p.exists()]
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def wheel_file(pins: dict | None = None) -> Path:
    return ytcore.YT_HOME / (pins or load_pins())["wheel"]["path"]


def rea_file_problems(venv: Path | None = None, pins: dict | None = None) -> list[str]:
    """I file del pacchetto rea_video nella venv sono quelli del wheel incluso nel plugin (il cui sha256 è fissato in
    setup/rea-pins.json): stesso elenco e stesso sha256, file per file, senza symlink. I __pycache__ non contano: il
    runner non li legge (-X pycache_prefix). Un file cambiato, mancante o in più vuol dire che qualcuno ha messo mano
    a venv-rea: yt-reverse non parte (codice di rea alterato girerebbe dentro il runner)."""
    pins = pins or load_pins()
    wheel = wheel_file(pins)
    if not wheel.is_file() or _sha256(wheel) != pins["wheel"]["sha256"]:
        return ["wheel incluso nel plugin mancante o con SHA256 diverso dal pin: plugin alterato?"]
    want: dict[str, str] = {}
    with zipfile.ZipFile(wheel) as z:
        for info in z.infolist():
            if info.filename.startswith("rea_video/") and not info.is_dir():
                want[info.filename] = hashlib.sha256(z.read(info)).hexdigest()
    sps = site_packages(venv)
    if not sps:
        return ["site-packages della venv di rea non trovato"]
    have: dict[str, Path] = {}
    for sp in sps:
        root = sp / "rea_video"
        for dp, dns, fns in os.walk(root, followlinks=False):
            links = [d for d in dns if (Path(dp) / d).is_symlink()]
            dns[:] = [d for d in dns if d != "__pycache__" and d not in links]
            for name in fns + links:
                p = Path(dp) / name
                have[p.relative_to(sp).as_posix()] = p
    if not have:
        return ["rea_video non installato nella venv di rea"]
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    changed = sorted(r for r in set(want) & set(have)
                     if have[r].is_symlink() or not have[r].is_file() or _sha256(have[r]) != want[r])
    out = []
    for label, items in (("cambiati", changed), ("in più", extra), ("mancanti", missing)):
        if items:
            out.append(f"file di rea_video {label} rispetto al wheel del plugin ({', '.join(items[:3])}"
                       + (f" e altri {len(items) - 3}" if len(items) > 3 else "") + ")")
    return out


def sha256_head(path: Path, limit: int = HEAD_BYTES) -> str:
    """Come rea (pipeline._sha256_head): sha256 dei primi 64 MiB, la chiave del video in breakdown.json."""
    h = hashlib.sha256()
    left = limit
    with open(path, "rb") as fh:
        while left > 0:
            block = fh.read(min(1 << 22, left))
            if not block:
                break
            h.update(block)
            left -= len(block)
    return h.hexdigest()


def model_status(pins: dict | None = None, models_dir: Path | None = None) -> list[dict]:
    """Ogni modello dei pin: ok | mancante | dimensione diversa | sha256 diverso."""
    pins = pins or load_pins()
    root = models_dir or MODELS
    out = []
    for m in pins["models"]:
        p = root / m["file"]
        row = {"file": m["file"], "bytes": m["bytes"], "path": str(p)}
        if not p.is_file():
            row["status"] = "mancante"
        elif p.stat().st_size != m["bytes"]:
            row["status"] = "dimensione diversa"
        elif _sha256(p) != m["sha256"]:
            row["status"] = "sha256 diverso"
        else:
            row["status"] = "ok"
        out.append(row)
    return out


def read_stamp(venv: Path | None = None) -> dict:
    out: dict[str, str] = {}
    p = (venv or VENV) / STAMP
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def requirements_file(pins: dict) -> Path:
    key = "windows-x64" if os.name == "nt" else "darwin-arm64"
    return ytcore.YT_HOME / pins["requirements"][key]


# Gira con -I -S come il runner: nessun .pth né sitecustomize della venv viene eseguito; il site-packages si aggiunge
# a mano, ricavato dall'eseguibile non risolto (con -S sys.prefix è quello del Python di base).
_PROBE = r"""
import os, sys
_v = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
_sp = os.path.join(_v, "Lib", "site-packages") if os.name == "nt" else \
    os.path.join(_v, "lib", "python%d.%d" % sys.version_info[:2], "site-packages")
if not os.path.isfile(os.path.join(_v, "pyvenv.cfg")) or not os.path.isdir(_sp):
    raise SystemExit("site-packages della venv non trovato")
sys.path.append(_sp)
import importlib.metadata as m, json
out = {"python": sys.version.split()[0]}
def ver(d):
    try:
        return m.version(d)
    except m.PackageNotFoundError:
        return None
for d in ("rea-video", "onnxruntime", "opencv-python-headless", "opencv-python", "opencv-contrib-python",
          "rapidocr-onnxruntime", "numpy"):
    out[d] = ver(d)
try:
    import cv2
    out["cv2"] = cv2.__version__
except Exception as e:
    out["cv2_error"] = f"{type(e).__name__}: {e}"[:200]
try:
    import rapidocr_onnxruntime  # noqa: F401
    out["rapidocr_import"] = True
except Exception as e:
    out["rapidocr_import"] = False
    out["rapidocr_error"] = f"{type(e).__name__}: {e}"[:200]
print(json.dumps(out))
"""


def probe_venv(py: Path) -> dict:
    """Versioni e import (cv2, rapidocr) nella venv di rea, con lo stesso ambiente ripulito dei lanci veri. La cartella
    temporanea (anche HOME del processo) sta nella cartella temporanea di sistema, mai nel vault o in iCloud."""
    base = Path(tempfile.gettempdir())
    try:
        _no_sync(base, "cartella temporanea (TMPDIR)")
    except UsageError as exc:
        return {"error": f"la cartella temporanea di sistema (TMPDIR) è nel vault o in una cartella sincronizzata: "
                         f"{str(exc)[:400]}"}
    tmp = Path(tempfile.mkdtemp(prefix="yt-reverse-probe-", dir=str(base)))
    try:
        p = subprocess.run([str(py), "-I", "-S", "-B", "-X", "utf8", "-X", f"pycache_prefix={tmp / 'pyc'}",
                            "-c", _PROBE], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=rea_env(tmp), cwd=str(tmp), timeout=180)
        if p.returncode != 0:
            return {"error": (p.stderr or p.stdout).strip()[-300:] or f"exit {p.returncode}"}
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, subprocess.TimeoutExpired, IndexError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rea_status(deep: bool = True) -> dict:
    """Stato dell'installazione di rea-video (status, yt-doctor). Si parte solo con ready: true; quando ready è false,
    problems dice perché (anche «non installato»)."""
    pins = load_pins()
    py = venv_python()
    wheel = ytcore.YT_HOME / pins["wheel"]["path"]
    st: dict = {
        "installed": py.is_file() and os.access(py, os.X_OK),
        "rea_repo": pins["rea_video"]["repo"],
        "rea_commit": pins["rea_video"]["commit"],
        "rea_version": pins["rea_video"]["version"],
        "wheel": str(wheel),
        "wheel_sha256": pins["wheel"]["sha256"],
        "data_dir": str(DATA_DIR),
        "venv": str(VENV),
        "venv_python": str(py),
        "models_dir": str(MODELS),
        "rea_home": str(REA_HOME),
        "problems": [],
    }
    problems = st["problems"]
    if not wheel.is_file():
        st["wheel_vendored"] = "mancante"
        problems.append(f"wheel incluso nel plugin mancante ({wheel})")
    elif _sha256(wheel) != pins["wheel"]["sha256"]:
        st["wheel_vendored"] = "sha256 diverso"
        problems.append("wheel incluso nel plugin con SHA256 diverso dal pin: plugin alterato?")
    else:
        st["wheel_vendored"] = "ok"
    models = model_status(pins)
    st["models"] = models
    st["models_ok"] = all(m["status"] == "ok" for m in models)
    if not st["installed"]:
        st["ready"] = False
        problems.insert(0, "rea-video non installato")
        st["hint"] = f"rea-video non installato: {INSTALL_HINT} (venv ≈ {pins['venv_bytes'] / 1e6:.0f} MB + modelli " \
                     f"≈ {sum(m['bytes'] for m in pins['models']) / 1e6:.0f} MB)"
        return st
    bad = [f"{m['file']} {m['status']}" for m in models if m["status"] != "ok"]
    if bad:
        problems.append("modelli: " + ", ".join(bad))
    envs = site_env_files()
    st["site_env"] = [str(p) for p in envs]
    if envs:
        problems.append(f"file .env accanto al pacchetto ({envs[0]}): rea lo caricherebbe; toglilo tu")
    hooks = site_hooks()
    st["site_hooks"] = [str(p) for p in hooks]
    if hooks:
        problems.append(f"codice di avvio estraneo nella venv ({', '.join(p.name for p in hooks[:3])}): qualcuno ha "
                        "messo mano a venv-rea; reinstallala (--force --with-reverse)")
    files = rea_file_problems(pins=pins)
    st["rea_files"] = files or "ok"
    if files:
        problems += [f"{x}: qualcuno ha messo mano a venv-rea; reinstallala (--force --with-reverse)" for x in files]
    stamp = read_stamp()
    req = requirements_file(pins)
    want = {"wheel": pins["wheel"]["sha256"], "pins": _sha256(PINS_FILE),
            "req": _sha256(req) if req.is_file() else "-"}
    st["stamp"] = stamp
    if stamp.get("wheel") != want["wheel"] or stamp.get("pins") != want["pins"] or stamp.get("req") != want["req"]:
        problems.append("installazione non allineata ai pin del plugin (aggiornato?)")
    if deep:
        pr = probe_venv(py)
        st["venv_check"] = pr
        if "error" in pr:
            problems.append(f"Python della venv non utilizzabile: {pr['error']}")
        else:
            st["python"] = pr.get("python")
            if not str(pr.get("python", "")).startswith(pins["python"] + "."):
                problems.append(f"Python {pr.get('python')} nella venv (atteso {pins['python']})")
            if pr.get("rea-video") != pins["rea_video"]["version"]:
                problems.append(f"rea-video {pr.get('rea-video')} installato (atteso {pins['rea_video']['version']})")
            for pkg, want_v in pins["packages"].items():
                if pr.get(pkg) != want_v:
                    problems.append(f"{pkg} {pr.get(pkg)} (atteso {want_v})")
            if pr.get("opencv-python") or pr.get("opencv-contrib-python"):
                problems.append("opencv-python installato: sovrascrive il cv2 di opencv-python-headless")
            cv2v = pr.get("cv2")
            if not cv2v:
                problems.append(f"import cv2 fallito: {pr.get('cv2_error', '?')}")
            elif int(str(cv2v).split(".")[0]) >= 5:
                problems.append(f"cv2 {cv2v}: rea vuole OpenCV < 5")
            if not pr.get("rapidocr_import"):
                problems.append(f"import rapidocr_onnxruntime fallito: {pr.get('rapidocr_error', '?')}")
    st["ready"] = not problems
    if problems:
        st["hint"] = f"installazione da rifare: {INSTALL_HINT}"
    return st


# ── Ambiente di rea ─────────────────────────────────────────────────────────
def _tool_path(binary: str) -> str | None:
    """Percorso reale del binario che usa il toolkit (assoluto o cercato nel PATH)."""
    found = ytcore.which(binary)
    return os.path.realpath(found) if found else None


def _tool_dir(binary: str) -> str | None:
    p = Path(binary)
    if p.is_absolute():
        return str(p.parent) if p.parent.is_dir() else None
    found = shutil.which(binary)
    return str(Path(found).parent) if found else None


def _path_env() -> dict:
    """PATH minimo (cartelle di ffmpeg e ffprobe del toolkit, poi quelle di sistema) e, su Windows, SYSTEMROOT."""
    dirs: list[str] = []
    for b in (ytcore.FFMPEG, ytcore.FFPROBE):     # prima l'ffmpeg che usa il toolkit
        d = _tool_dir(b)
        if d and d not in dirs:
            dirs.append(d)
    env: dict[str, str] = {}
    if os.name == "nt":
        root = os.environ.get("SYSTEMROOT") or os.environ.get("SystemRoot") or r"C:\Windows"
        env["SYSTEMROOT"] = root
        dirs += [str(Path(root) / "System32"), root]
    else:
        dirs += ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]   # /usr/sbin: sysctl e dot_clean
    env["PATH"] = os.pathsep.join(dict.fromkeys(dirs))
    return env


def tool_env() -> dict:
    """Ambiente di ffprobe e ffmpeg lanciati dal wrapper (media_info, cut_clip): solo PATH (e SYSTEMROOT su Windows).
    Nessuna variabile del chiamante: con FFREPORT=file=… ffmpeg scriverebbe un log (percorso del video, riga di
    comando con -o, metadati) dove dice chi lancia, anche nel vault o in iCloud."""
    return _path_env()


def rea_env(tmpdir: Path, lang: str = "en") -> dict:
    """Ambiente del processo di rea, ricostruito da zero: nessuna variabile del chiamante passa per caso (chiavi
    GEMINI_*, GOOGLE_API_KEY, REA_VLM_*, CAPSULE_CINEMA_*, HF_*, REA_CHROME, FFREPORT…). HOME (e USERPROFILE su
    Windows) è la cartella temporanea del lancio, tolta alla fine: rea non usa la home (REA_VIDEO_HOME e
    REA_VIDEO_MODELS sono impostate qui) e quello che una libreria ci scriverebbe (la telemetria di onnxruntime, se mai
    partisse) non finisce in nessuna home vera."""
    env = _path_env()
    if os.name == "nt":
        env["USERPROFILE"] = str(tmpdir)
    env["HOME"] = str(tmpdir)
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = str(tmpdir)
    env["REA_VIDEO_HOME"] = str(REA_HOME)
    env["REA_VIDEO_MODELS"] = str(MODELS)
    env["REA_VIDEO_LANG"] = lang if lang in LANGS else "en"   # lingua dei messaggi di rea (non del report)
    env["ORT_DISABLE_TELEMETRY"] = "1"
    env["PYTHONUTF8"] = "1"
    # i soli programmi che il runner lascia partire, per percorso esatto (più sysctl e dot_clean di sistema)
    env["YT_REVERSE_TOOLS"] = os.pathsep.join(p for p in (_tool_path(ytcore.FFMPEG), _tool_path(ytcore.FFPROBE)) if p)
    return env


def runner_command(argv: list[str], pycache: Path | None = None) -> list[str]:
    """-I: niente PYTHONPATH, niente cartella dello script; -S: niente modulo site (nessun .pth né sitecustomize prima
    dell'hook del runner); -B: niente .pyc scritti; -X pycache_prefix (una cartella vuota del lancio): i .pyc nei
    __pycache__ della venv non si leggono (con -B Python li leggerebbe ancora, anche se qualcuno li ha alterati), il
    codice viene sempre dai sorgenti controllati da rea_file_problems; -X utf8 (con -I PYTHONUTF8 non vale)."""
    cache = ["-X", f"pycache_prefix={pycache}"] if pycache is not None else []
    return [str(venv_python()), "-I", "-S", "-B", "-X", "utf8", *cache, str(RUNNER), *argv]


# ── Percorsi ────────────────────────────────────────────────────────────────
def _nfc(p: Path) -> Path:
    """APFS non distingue «è» composta e scomposta: i confronti tra percorsi si fanno in NFC."""
    return Path(unicodedata.normalize("NFC", str(p)))


def _studio() -> Path:
    return Path(ytcore.STUDIO).expanduser().resolve()


def _resolve(arg: str, base: Path | None = None) -> Path:
    p = Path(arg).expanduser()
    if not p.is_absolute():
        p = (base or Path.cwd()) / p
    return p.resolve()


def _within(p: Path, root: Path) -> bool:
    """p è root o sta sotto root (confronto in NFC)."""
    return _nfc(p).is_relative_to(_nfc(root))


def _inside(p: Path, root: Path) -> bool:
    return _nfc(p) != _nfc(root) and _within(p, root)


def _no_src(p: Path, what: str) -> None:
    work = _studio() / "work"
    if _within(p, work) and "src" in _nfc(p).relative_to(_nfc(work)).parts:
        raise UsageError(f"{what} dentro src/ di una cartella di lavoro ({p}): gli originali non si toccano")


# ── Dove yt-reverse non scrive mai (vault e cartelle sincronizzate) ─────────
# Le radici vietate non dipendono dall'ambiente: valgono insieme la home di HOME (Path.home()) e quella dell'account
# (account_home(), dal database degli utenti), con il vault di YT_VAULT, del config.yaml di YT_CONFIG e del config.yaml
# predefinito sotto ognuna delle due home. Con HOME spostata (nel vault, in una cartella qualsiasi) il vault
# dell'operatore resta vietato; con HOME finta (i test) le radici vere restano vietate e quelle finte si aggiungono.
def _account_home_posix() -> Path | None:
    try:
        import pwd  # noqa: PLC0415  (solo POSIX)
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError, AttributeError):
        return None


def _win_profile_dir(windll=None) -> str | None:
    """Cartella del profilo dell'account su Windows (SHGetKnownFolderPath con FOLDERID_Profile): non legge USERPROFILE
    né HOMEDRIVE/HOMEPATH. None se la chiamata non c'è o fallisce."""
    try:
        import ctypes  # noqa: PLC0415
        import uuid  # noqa: PLC0415
        windll = windll if windll is not None else getattr(ctypes, "windll", None)
        if windll is None:
            return None

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                        ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(FOLDERID_PROFILE)
        guid = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        hr = windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            return out.value if hr == 0 and out.value else None
        finally:
            windll.ole32.CoTaskMemFree(out)       # va liberata anche se la chiamata fallisce
    except Exception:  # noqa: BLE001 — qualunque errore: si ripiega su USERPROFILE
        return None


def _account_home_nt(windll=None, environ=None) -> Path:
    env = os.environ if environ is None else environ
    p = _win_profile_dir(windll)
    if p:
        return Path(p)
    if env.get("USERPROFILE"):
        return Path(env["USERPROFILE"])
    return Path.home()


def account_home() -> Path:
    """La home dell'account che lancia yt-reverse, mai da HOME: POSIX dal database degli utenti
    (pwd.getpwuid(os.getuid()).pw_dir), Windows dalla cartella del profilo (SHGetKnownFolderPath, FOLDERID_Profile),
    poi USERPROFILE. Ultimo ripiego: Path.home()."""
    if os.name == "nt":
        return _account_home_nt()
    return _account_home_posix() or Path.home()


def _homes() -> list[Path]:
    out: list[Path] = []
    for get in (Path.home, account_home):
        try:
            h = Path(os.path.abspath(get()))
        except (RuntimeError, OSError, KeyError, ValueError):
            continue
        if h not in out:
            out.append(h)
    return out


_HOME_VAR_RE = re.compile(r"\$\{(?:HOME|USERPROFILE)\}|\$(?:HOME|USERPROFILE)(?![A-Za-z0-9_])|(?i:%USERPROFILE%)")


def foreign_vars(raw: str, nt: bool | None = None) -> list[str]:
    """Le variabili che raw usa oltre a HOME (e, su Windows, USERPROFILE): $NOME, ${NOME…}, %NOME%."""
    nt = os.name == "nt" if nt is None else nt
    allowed = HOME_VARS if nt else ("HOME",)
    out = []
    for m in _VAR_REF_RE.finditer(str(raw)):
        if m.group(3) is not None:                # %NOME% (Windows, maiuscole indifferenti): solo %USERPROFILE%
            ok = nt and m.group(3).upper() == "USERPROFILE"
        else:                                     # $NOME o ${NOME}, senza modificatori (${HOME:-…} no)
            name = m.group(1) or m.group(2)
            ok = name in allowed and m.group(0) in (f"${{{name}}}", f"${name}")
        if not ok:
            out.append(m.group(0))
    return out


def _for_homes(raw: str, homes: list[Path], what: str = "percorso della configurazione") -> list[Path]:
    """Un percorso della configurazione (o di YT_VAULT, YT_CONFIG) letto per ogni home: «~», $HOME e ${HOME} (su Windows
    anche USERPROFILE) valgono sia la home di HOME sia quella dell'account. Altre variabili no: chi le sposta
    (XDG_DATA_HOME=…, OneDrive=…) sposterebbe il vault che yt-reverse rifiuta, e il vault vero resterebbe scrivibile.
    UsageError: si scrive il percorso per intero."""
    raw = str(raw).strip()
    if not raw:
        return []
    bad = foreign_vars(raw)
    if bad:
        raise UsageError(f"{what} «{raw}» usa {', '.join(bad)}: yt-reverse non sa dov'è il vault se qualcuno sposta "
                         "quella variabile, e non scrive niente. Scrivi il percorso per intero (o con ~ o $HOME)")
    out: list[Path] = []
    for h in homes:
        t = raw
        if t == "~" or t.startswith(("~/", "~\\")):
            t = str(h) + t[1:]
        t = _HOME_VAR_RE.sub(lambda _m, h=h: str(h), t)
        out.append(Path(os.path.abspath(Path(t).expanduser())))
    plain = _config._path(raw)                    # come la legge config.py con l'ambiente di adesso
    if plain is not None:
        out.append(Path(os.path.abspath(plain)))
    return list(dict.fromkeys(out))


def _config_files(homes: list[Path]) -> list[Path]:
    files: list[Path] = []
    if os.environ.get("YT_CONFIG"):
        files += _for_homes(os.environ["YT_CONFIG"], homes, "YT_CONFIG")
    rel = _config.CONFIG_FILE.relative_to(_config.HOME)    # .config/youtube-producer/config.yaml
    files += [h / rel for h in homes]
    return list(dict.fromkeys(files))


def vault_roots(homes: list[Path] | None = None) -> list[Path]:
    """Ogni vault configurato: YT_VAULT, vault_path del config.yaml di YT_CONFIG e di quello predefinito sotto ogni
    home (letti con il parser di config.py, mai scritti). Un config.yaml che esiste ma non si legge ferma yt-reverse:
    non si sa dov'è il vault."""
    homes = homes if homes is not None else _homes()
    raws: list[tuple[str, str]] = []
    if os.environ.get("YT_VAULT"):
        raws.append((os.environ["YT_VAULT"], "YT_VAULT"))
    for f in _config_files(homes):
        if not f.is_file():
            continue
        try:
            cfg = _config.load_config(f)
        except _config.ConfigError as exc:
            raise UsageError(f"configurazione {f} illeggibile ({exc}): yt-reverse non sa dov'è il vault e non scrive "
                             "niente. Correggi il file")
        v = cfg.get("vault_path")
        if v not in (None, "", False):
            raws.append((str(v), f"vault_path di {f}"))
    if ytcore.VAULT:                              # già espanso da config.py (con le variabili di adesso)
        raws.append((str(ytcore.VAULT), "vault_path"))
    out: list[Path] = []
    for r, what in raws:
        out += _for_homes(r, homes, what)
    return list(dict.fromkeys(out))


def refused_roots() -> list[tuple[Path, str]]:
    """(radice, «vault»|«sync»): le cartelle sincronizzate delle due home e ogni vault configurato."""
    homes = _homes()
    roots: list[tuple[Path, str]] = [(h.joinpath(*parts), "sync") for h in homes
                                     for parts in (("Library", "Mobile Documents"), ("Library", "CloudStorage"))]
    roots += [(v, "vault") for v in vault_roots(homes)]
    return roots


def _abs(p: Path) -> Path:
    try:
        return Path(p).expanduser().resolve()
    except (OSError, RuntimeError):
        return Path(os.path.abspath(Path(p).expanduser()))


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _key_parts(p: Path) -> tuple[str, ...]:
    return tuple(_key(x) for x in Path(os.path.abspath(p)).parts)


def _identity(p: Path) -> tuple[int, int] | None:
    """(device, inode) di un percorso che esiste; None se non esiste o se il volume non dà un'identità (st_ino 0, o
    st_dev 0 su Windows: alcune condivisioni di rete), che non si confronta con niente."""
    try:
        st = os.stat(p)
    except (OSError, ValueError):
        return None
    if st.st_ino == 0 or (os.name == "nt" and st.st_dev == 0):
        return None
    return st.st_dev, st.st_ino


def _in_root(target: Path, root: Path) -> bool:
    """target è root o sta sotto root, anche scritto in un altro modo: confronto in NFC senza maiuscole (APFS non le
    distingue) e per identità sul disco (firmlink come /System/Volumes/Data/Users ↔ /Users, alias): una cartella
    esistente sopra target che è la stessa di root (o della sua parte esistente più profonda, con il resto uguale)."""
    t, r = _abs(target), _abs(root)
    tk, rk = _key_parts(t), _key_parts(r)
    if tk[:len(rk)] == rk:
        return True
    anchor, rest = r, ()
    while _identity(anchor) is None and anchor.parent != anchor:
        rest = (_key(anchor.name),) + rest
        anchor = anchor.parent
    aid = _identity(anchor)
    if aid is None:
        return False
    for a in (t, *t.parents):
        if _identity(a) == aid:
            below = tk[len(_key_parts(a)):]
            if below[:len(rest)] == rest:
                return True
    return False


def cloud_parts(parts: tuple[str, ...], nt: bool | None = None) -> bool:
    """Componenti (in NFC, senza maiuscole) di un percorso sincronizzato: Library/Mobile Documents o
    Library/CloudStorage; su Windows anche OneDrive*, iCloudDrive, Dropbox, Google Drive, My Drive, Il mio Drive."""
    if any((parts[i], parts[i + 1]) in CLOUD_PARTS for i in range(len(parts) - 1)):
        return True
    if os.name == "nt" if nt is None else nt:
        return any(c in CLOUD_NAMES_NT or c.startswith(CLOUD_PREFIX_NT) for c in parts)
    return False


def _cloud_path(p: Path) -> bool:
    """Il percorso passa da una cartella sincronizzata (di qualunque home): vedi cloud_parts."""
    return cloud_parts(_key_parts(_abs(p)))


def _obsidian_vault(p: Path) -> Path | None:
    """La cartella sopra p che contiene .obsidian/ (un vault di Obsidian, configurato o no)."""
    t = _abs(p)
    for a in (t, *t.parents):
        try:
            if (a / ".obsidian").is_dir():
                return a
        except OSError:
            continue
    return None


def _no_sync(p: Path, what: str) -> None:
    """Mai nel vault né in cartelle sincronizzate con un servizio esterno: stems, fotogrammi e tratti uscirebbero dal
    Mac. Vale qualunque sia l'ambiente (HOME, USERPROFILE, YT_*, XDG_*), la cartella corrente, i link e la forma
    Unicode del percorso: vedi refused_roots, _in_root, _cloud_path e _obsidian_vault."""
    if _cloud_path(p):
        raise UsageError(f"{what} {p} è in una cartella sincronizzata (Library/Mobile Documents o Library/CloudStorage): "
                         "yt-reverse non scrive dove un servizio esterno copierebbe stems e fotogrammi; sposta "
                         "studio_dir fuori da iCloud e CloudStorage")
    for root, kind in refused_roots():
        if _in_root(p, root):
            if kind == "vault":
                raise UsageError(f"{what} {p} è nel vault ({root}): i pacchetti di yt-reverse restano nello studio, "
                                 "fuori dal vault")
            raise UsageError(f"{what} {p} è in una cartella sincronizzata ({root}): yt-reverse non scrive dove un "
                             "servizio esterno copierebbe stems e fotogrammi; sposta studio_dir fuori da iCloud e "
                             "CloudStorage")
    v = _obsidian_vault(p)
    if v is not None:
        raise UsageError(f"{what} {p} è nel vault di Obsidian {v} (ha .obsidian/): i pacchetti di yt-reverse restano "
                         "nello studio, fuori dal vault")


# ── Contenimento (macOS): sandbox del sistema per yt-reverse e i suoi processi ──
SANDBOX_LIB = "/usr/lib/libsandbox.1.dylib"
F_GETPATH = 50                                    # fcntl di macOS: il percorso di un file aperto, come lo vede il kernel
MDNS_SOCKET = "/private/var/run/mDNSResponder"    # la risoluzione dei nomi passa da qui


def kernel_path(p: Path) -> str:
    """Il percorso come lo confronta la sandbox: la parte che esiste presa dal kernel (F_GETPATH: symlink risolti,
    /tmp → /private/tmp, firmlink, maiuscole e forma Unicode del disco), il resto aggiunto così com'è."""
    a = Path(os.path.abspath(p))
    rest: list[str] = []
    while not os.path.exists(a) and a.parent != a:
        rest.insert(0, a.name)
        a = a.parent
    base = os.path.realpath(a)
    try:
        import fcntl  # noqa: PLC0415  (solo POSIX)
        fd = os.open(str(a), os.O_RDONLY)
        try:
            raw = fcntl.fcntl(fd, F_GETPATH, b"\0" * 1024)
        finally:
            os.close(fd)
        base = os.fsdecode(raw.split(b"\0", 1)[0]) or base
    except (OSError, ImportError, ValueError):
        pass
    return os.path.join(base, *rest) if rest else base


def _sb_str(s: str) -> str:
    if any(ord(c) < 32 for c in s):
        raise SetupError(f"percorso con caratteri di controllo ({s!r}): yt-reverse non sa chiuderlo nella sandbox")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sb_paths(dirs: list[Path]) -> list[str]:
    paths: list[str] = []
    for r in dirs:
        k = kernel_path(r)
        for v in (k, unicodedata.normalize("NFC", k), unicodedata.normalize("NFD", k)):
            if v not in paths:
                paths.append(v)
    return paths


def sandbox_profile(roots: list[Path], rewritable: list[Path] | None = None) -> str:
    """Profilo SBPL: tutto come prima, tranne scritture sotto le radici vietate (in ogni forma: kernel_path in NFC e
    NFD) e rete IP o risoluzione dei nomi. Con rewritable (anche vuota: i sottocomandi che scrivono) file-write-data è
    negato ovunque tranne /dev e quelle cartelle (rea-home, dove rea aggiunge righe a un file): si creano file nuovi e
    si scrive in quelli (anche ffmpeg), si rinomina e si cancella, ma nessun processo apre in scrittura un file che c'era
    già. Un hard link messo in -o da altri (un secondo nome di una nota del vault: la sandbox vede solo il nome in -o),
    anche dietro una cartella di -o diventata un symlink, non si può quindi né troncare né riscrivere."""
    paths = _sb_paths(roots)
    rules = ["(version 1)", "(allow default)"]
    if paths:
        rules.append("(deny file-write* " + " ".join(f"(subpath {_sb_str(p)})" for p in paths) + ")")
    if rewritable is not None:
        keep = " ".join(f"(subpath {_sb_str(p)})" for p in ["/dev", *_sb_paths(rewritable)])
        rules.append(f"(deny file-write-data (require-not (require-any {keep})))")
    rules += ["(deny network-outbound (remote ip))",
              f"(deny network-outbound (remote unix-socket (path-literal {_sb_str(MDNS_SOCKET)})))",
              "(deny network-bind (local ip))"]
    return "\n".join(rules) + "\n"


def _sandbox_lib():
    import ctypes  # noqa: PLC0415
    lib = ctypes.CDLL(SANDBOX_LIB)
    lib.sandbox_init.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
    lib.sandbox_init.restype = ctypes.c_int
    lib.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.sandbox_check.restype = ctypes.c_int
    return ctypes, lib


def already_sandboxed() -> bool:
    """Il processo gira già in una sandbox di macOS (Codex, sandbox di Claude Code, sandbox-exec)."""
    if sys.platform != "darwin":
        return False
    try:
        _, lib = _sandbox_lib()
        return lib.sandbox_check(os.getpid(), None, 0) == 1
    except (OSError, AttributeError):
        return False


# sandbox_check(pid, operazione, SANDBOX_FILTER_PATH | SANDBOX_CHECK_NO_REPORT, percorso) chiede al kernel se questo
# processo può fare un'operazione su un percorso, senza farla e senza registrare il rifiuto. Il percorso è un argomento
# variadico: ctypes lo passa come tale (anche su arm64, dove i variadici vanno sullo stack) perché argtypes ne dichiara
# tre. Risposte: 0 consentito, 1 negato. Un percorso che non esiste dà sempre 1 (anche fuori da ogni sandbox): si
# chiede per la cartella esistente più vicina.
SANDBOX_FILTER_PATH = 1                           # enum sandbox_filter_type di libsandbox
OUTER_WRITE_OPS = (b"file-write-create", b"file-write-data")


class OuterCheckError(Exception):
    """sandbox_check non risponde come dovrebbe: non si sa che cosa la sandbox esterna lascia scrivere."""


def _existing(p: Path) -> Path:
    """p, o la cartella esistente più vicina sopra p."""
    a = Path(os.path.abspath(p))
    while not os.path.lexists(a) and a.parent != a:
        a = a.parent
    return a


def outer_write_checker():
    """→ funzione percorso esistente → True se questo processo, nella sandbox in cui gira, può crearvi o riscrivervi
    file (file-write-create o file-write-data consentiti dal kernel), False se no. OuterCheckError se sandbox_check
    manca, dà una risposta diversa da 0 e 1, o sbaglia il controllo positivo: /dev/null resta scrivibile in ogni
    sandbox che lascia lavorare un programma, e una chiamata guasta (percorso non passato, sempre «negato») lo darebbe
    negato."""
    try:
        ctypes, lib = _sandbox_lib()
        flags = SANDBOX_FILTER_PATH | ctypes.c_int.in_dll(lib, "SANDBOX_CHECK_NO_REPORT").value
    except (OSError, AttributeError, ValueError) as exc:
        raise OuterCheckError(f"sandbox_check non disponibile ({exc})")
    pid = os.getpid()

    def ask(op: bytes, path: str) -> bool:
        rc = lib.sandbox_check(pid, op, flags, os.fsencode(path))
        if rc not in (0, 1):
            raise OuterCheckError(f"sandbox_check ha risposto {rc} per {path}")
        return rc == 0

    if not ask(b"file-write-data", os.devnull):
        raise OuterCheckError(f"il controllo positivo su {os.devnull} è risultato negato")

    def may_write(path: str) -> bool:
        return any(ask(op, path) for op in OUTER_WRITE_OPS)
    return may_write


def _probe_forms(p: Path) -> list[str]:
    """Il percorso (che esiste) come lo scrive la configurazione e come lo vede il kernel, in NFC e NFD."""
    forms = [os.path.abspath(p)]
    for v in _sb_paths([p]):
        if v not in forms and os.path.lexists(v):
            forms.append(v)
    return forms


def vault_inner_dirs(vaults: list[Path]) -> list[tuple[Path, Path]]:
    """(cartella, vault): le cartelle vault.deliverables dei profili canale, relative a ogni vault. In Codex la
    configurazione consigliata le mette tra le cartelle scrivibili (writable_roots): sono scrivibili anche se il vault
    no. Un profilo illeggibile ferma il controllo (OuterCheckError)."""
    try:
        s = _config.settings()
        rels = [_config.profile_meta(prof).get("vault.deliverables") for prof in _config.list_channels(s).values()]
    except Exception as exc:  # noqa: BLE001 — qualunque errore: non si sa quali cartelle del vault sono aperte
        raise OuterCheckError(f"profili canale illeggibili ({exc})")
    out: list[tuple[Path, Path]] = []
    for v in vaults:
        for rel in rels:
            folder = _config._vault_folder(v, rel)
            if folder is not None and (folder, v) not in out:
                out.append((folder, v))
    return out


def outer_open_roots(roots: list[Path], may_write=None, inner: list[tuple[Path, Path]] = ()) -> list[str]:
    """In una sandbox esterna (Codex, sandbox di Claude Code, sandbox-exec), dove yt-reverse non può aggiungere la
    sua: le radici vietate (vault configurati, Library/Mobile Documents e Library/CloudStorage delle due home) in cui
    questo processo potrebbe scrivere, ognuna con il motivo; vuota se nessuna. Una radice che non esiste si giudica
    dalla cartella esistente più vicina (se lì si può creare, si può creare anche la radice durante il lancio). Si
    guardano anche inner (le cartelle vault.deliverables dei profili: vault_inner_dirs), la cartella corrente e TMPDIR
    (le sandbox di solito le lasciano scrivere: dentro una radice vietata o in un vault di Obsidian con .obsidian/, e
    scrivibili, contano come quella radice). Non si vede un'altra sottocartella scrivibile dentro una radice negata
    (limite documentato). OuterCheckError se il controllo non si fa."""
    may_write = may_write or outer_write_checker()
    found: list[str] = []
    for root in roots:
        e = _existing(root)
        if any(may_write(f) for f in _probe_forms(e)):
            if _key_parts(e) == _key_parts(Path(os.path.abspath(root))):
                found.append(f"{root} è scrivibile")
            else:
                found.append(f"{root} non esiste ma la cartella {e} è scrivibile (la si potrebbe creare)")
    for folder, root in inner:
        e = _existing(folder)
        if _in_root(e, root) and any(may_write(f) for f in _probe_forms(e)):
            found.append(f"{e} (dentro {root}) è scrivibile")
    places = [Path(os.getcwd())] if os.path.isdir(os.getcwd()) else []
    if os.environ.get("TMPDIR"):
        places.append(Path(os.environ["TMPDIR"]))
    for place in places:
        if not os.path.isdir(place):
            continue
        inside = [str(r) for r in roots if _in_root(place, r)]
        v = _obsidian_vault(place)
        if v is not None:
            inside.append(f"vault di Obsidian {v}")
        if inside and any(may_write(f) for f in _probe_forms(place)):
            found.append(f"{place} (dentro {inside[0]}) è scrivibile")
    return list(dict.fromkeys(found))


def check_outer(roots: list[Path], vaults: list[Path] | None = None) -> None:
    """UsageError (exit 2) se la sandbox esterna lascia scrivere in una radice vietata (o in una cartella deliverable
    di un vault), o se non si sa."""
    where = "yt-reverse gira dentro un'altra sandbox (Codex, sandbox di Claude Code…), che non lascia aggiungere la sua"
    outside = ("Lancialo fuori da quella sandbox (dal Terminale, con la sandbox di Claude Code spenta o, in Codex, "
               "approvandolo fuori dalla sandbox): lì yt-reverse si chiude nella sua")
    try:
        open_roots = outer_open_roots(roots, inner=vault_inner_dirs(vaults or []))
    except OuterCheckError as exc:
        raise UsageError(f"{where}, e non riesce a chiedere al sistema che cosa quella sandbox lascia scrivere "
                         f"({exc}): non parte, perché un link in -o porterebbe i file di rea nel vault. {outside}")
    if open_roots:
        raise UsageError(f"{where}, e quella sandbox lascia scrivere nel vault o nelle cartelle sincronizzate: "
                         + "; ".join(open_roots[:4]) + (" …" if len(open_roots) > 4 else "")
                         + f". Un link in -o porterebbe lì i file di rea, quindi yt-reverse non parte. {outside}, "
                         "oppure restringi le cartelle scrivibili di quella sandbox (in Codex: conversazione aperta "
                         "nello studio, non nella home né nel vault, e senza cartelle del vault tra le writable_roots)")


def contain(rewritable: list[Path] | None = None) -> str:
    """Chiude yt-reverse e tutti i processi che lancia (ffprobe, ffmpeg, rea e i suoi ffmpeg) in una sandbox di macOS
    (sandbox_init, irreversibile): niente scritture nei vault configurati e nelle cartelle sincronizzate delle due home
    (refused_roots), niente rete IP né risoluzione dei nomi; con rewritable (rewritable_dirs: i sottocomandi che
    scrivono) solo file nuovi, mai un file esistente aperto in scrittura, tranne /dev e rea-home. Va chiamata prima di
    leggere il video o di scrivere qualcosa: un symlink o un hard link comparso in -o durante il lancio, un
    ffprobe/ffmpeg diverso o codice alterato non arrivano al vault né agli originali.
    "sandbox" se applicata; "outer" se il processo è già in un'altra sandbox (macOS non ne accetta una seconda) e
    quella non lascia scrivere in nessuna radice vietata (check_outer, chiesto al kernel con sandbox_check: valgono
    quella, le scritture del runner sempre su file nuovi e i controlli prima e dopo il lancio; status non scrive e non
    si controlla); UsageError (exit 2) se la sandbox esterna lascia scrivere in una radice vietata o non si riesce a
    chiederlo; "none" fuori da macOS. SetupError se non si applica per altri motivi (yt-reverse non parte)."""
    if sys.platform != "darwin":
        return "none"
    profile = sandbox_profile([r for r, _ in refused_roots()], rewritable)
    sys.stderr.flush()
    saved = os.dup(2)                             # libsandbox scrive su stderr il suo errore inglese: c'è il nostro
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 2)
        os.close(null)
        ctypes, lib = _sandbox_lib()
        err = ctypes.c_char_p()
        rc = lib.sandbox_init(profile.encode("utf-8"), 0, ctypes.byref(err))
    except (OSError, AttributeError) as exc:
        raise SetupError(f"sandbox di macOS non disponibile ({exc}): yt-reverse non parte senza")
    finally:
        os.dup2(saved, 2)
        os.close(saved)
    if rc == 0:
        return "sandbox"
    why = err.value.decode("utf-8", "replace") if err.value else "?"
    if already_sandboxed():
        if rewritable is None:                    # status: non scrive niente
            log("yt-reverse: gira già in una sandbox (Codex, sandbox di Claude Code…) e macOS non ne aggiunge una "
                "seconda")
            return "outer"
        rr = refused_roots()
        vaults = [r for r, k in rr if k == "vault"]
        check_outer(vaults + [r for r, k in rr if k != "vault"], vaults)       # i vault per primi
        log("yt-reverse: gira già in una sandbox (Codex, sandbox di Claude Code…) e macOS non ne aggiunge una seconda: "
            "quella non lascia scrivere nei vault né nelle cartelle sincronizzate (chiesto al sistema); yt-reverse "
            "ricontrolla le cartelle prima e dopo il lancio")
        return "outer"
    raise SetupError(f"sandbox di yt-reverse non applicata ({why[:200]}): yt-reverse non parte senza")


def rewritable_dirs(plan: "Plan") -> list[Path] | None:
    """Dove, per contain, un file che c'era si può ancora aprire in scrittura: solo rea-home (rea vi aggiunge righe a
    un file; il runner rifiuta comunque un file con più nomi). None per status, che non scrive: nessuna regola."""
    if plan.sub == "status":
        return None
    return [REA_HOME]


def check_write_roots() -> None:
    """Le cartelle in cui scrivono il wrapper e rea oltre a -o e CARTELLA (controllate da out_dir e package_dir): la
    cartella temporanea dello studio (HOME, TMPDIR e cartella corrente di rea), rea-home (sources.json) e i modelli."""
    _no_sync(_studio() / "tmp", "studio_dir")
    _no_sync(REA_HOME, "rea-home (stato di rea nella data dir)")
    _no_sync(MODELS, "modelli di rea (data dir)")


def research_dir(p: Path) -> bool:
    """La cartella sta in <studio_dir>/cache/research/reverse/ (teardown di ricerca)."""
    studio = _studio()
    return _within(p, studio) and _nfc(p).relative_to(_nfc(studio)).parts[:3] == RESEARCH_PARTS


def local_video(arg: str, what: str = "VIDEO") -> Path:
    """Un file video locale che esiste: niente URL, protocolli di ffmpeg o stdin."""
    a = arg.strip()
    if a in ("-", ""):
        raise UsageError(f"{what}: serve un file locale (niente «-»/stdin)")
    if "://" in a or a.startswith("//") or a.startswith("\\\\"):
        raise UsageError(f"{what} è un URL ({a}): yt-reverse lavora solo su file locali")
    if URL_SCHEME_RE.match(a) and not WIN_DRIVE_RE.match(a):
        raise UsageError(f"{what} «{a}» sembra un protocollo di ffmpeg o un URL: serve il percorso di un file locale "
                         "(rinomina il file o usa ./…)")
    p = _resolve(a)
    if not p.exists():
        raise UsageError(f"{what} non trovato: {p}")
    if not p.is_file():
        raise UsageError(f"{what} non è un file normale: {p}")
    return p


def out_dir(arg: str | None, sub: str) -> Path:
    if not arg:
        raise UsageError(f"{sub}: -o CARTELLA è obbligatorio (dentro {_studio()})")
    p = _resolve(arg)
    studio = _studio()
    if not _inside(p, studio):
        raise UsageError(f"-o {p} è fuori da studio_dir ({studio}): i risultati restano nello studio "
                         f"(consigliato {studio}/work/<canale>/<episodio>/reverse/<nome>/ o "
                         f"{studio}/cache/research/reverse/<nome>/)")
    _no_src(p, "-o")
    _no_sync(p, "-o")
    if p.exists() and not p.is_dir():
        raise UsageError(f"-o {p} esiste e non è una cartella")
    return p


def package_dir(arg: str, sub: str, *, need_breakdown: bool = True) -> Path:
    """CARTELLA di un pacchetto di decompose dentro studio_dir (anche CARTELLA/breakdown.json per summary)."""
    p = _resolve(arg)
    if sub == "summary" and p.name == "breakdown.json":
        p = p.parent
    studio = _studio()
    if not _inside(p, studio):
        raise UsageError(f"{sub}: {p} è fuori da studio_dir ({studio})")
    _no_src(p, sub)
    _no_sync(p, sub)
    if not p.is_dir():
        raise UsageError(f"{sub}: cartella non trovata: {p}")
    if need_breakdown and not (p / "breakdown.json").is_file():
        raise UsageError(f"{sub}: {p} non è un pacchetto di decompose (manca breakdown.json)")
    return p


def no_links(top: Path, what: str) -> None:
    """Nessun symlink e nessun file con più nomi (hard link) nella cartella in cui rea e il wrapper scrivono: rea usa
    nomi fissi (report.html, stems/, shots/, _clip.tmp.mp4…) e un link li porterebbe sugli originali o nel vault. rea
    non ne crea: se ci sono, li ha messi qualcun altro."""
    if not top.exists():
        return
    for root, dirs, files in os.walk(top, followlinks=False):
        for name in dirs + files:
            p = Path(root) / name
            try:
                st = p.lstat()
            except OSError:
                continue
            if p.is_symlink():
                raise UsageError(f"{what}: {p} è un symlink: yt-reverse non scrive in cartelle con link (porterebbero i "
                                 "file di rea fuori dallo studio). Toglilo o usa una cartella nuova")
            if not p.is_dir() and st.st_nlink > 1:
                raise UsageError(f"{what}: {p} ha più nomi (hard link): rea lo sovrascriverebbe anche altrove. "
                                 "Toglilo o usa una cartella nuova")


def package_source(pkg: Path, sub: str, *, required: bool = True) -> Path | None:
    """Il video sorgente di un pacchetto, cercato come fa rea (util._local_breakdown: il primo candidato che esiste):
    breakdown.json tiene solo il nome del file; il percorso locale sta in <data>/rea-home/sources.json (chiave
    sha256_head) o il video è accanto al pacchetto (CARTELLA/_clip.mp4 dei tagli). Deve essere un file locale con lo
    stesso sha256 della testa che breakdown.json ricorda: rea non lo controlla e leggerebbe un altro video."""
    try:
        src = json.loads((pkg / "breakdown.json").read_text(encoding="utf-8"))["source"]
        name = str(src.get("path") or src.get("filename") or "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UsageError(f"{sub}: breakdown.json illeggibile o senza source ({exc})")
    if not name or "://" in name or name.startswith("//") or (URL_SCHEME_RE.match(name) and not WIN_DRIVE_RE.match(name)):
        raise UsageError(f"{sub}: il sorgente del pacchetto non è un file locale ({name or 'vuoto'})")
    cands: list[Path] = []
    if Path(name).is_absolute():
        cands.append(Path(name))
    else:
        key = str(src.get("sha256_head") or f"{src.get('filename')}:{src.get('duration')}")
        try:
            known = json.loads((REA_HOME / "sources.json").read_text(encoding="utf-8")).get(key)
            if known:
                cands.append(Path(known))
        except (OSError, ValueError, AttributeError):
            pass
        cands += [pkg / name, pkg.parent / name, pkg.parent / "videos" / name, pkg.parent.parent / name]
    found = next((c for c in cands if c.is_file()), None)       # come rea: il primo che esiste, senza saltarne
    if found is not None:
        s = str(found)
        if "://" in s or (URL_SCHEME_RE.match(s) and not WIN_DRIVE_RE.match(s)):
            raise UsageError(f"{sub}: il sorgente del pacchetto non è un file locale ({s})")
        want = src.get("sha256_head")
        if want and sha256_head(found) != want:
            raise UsageError(f"{sub}: {found} non è il video di questo pacchetto (sha256 della testa diverso da "
                             "breakdown.json): rea leggerebbe un altro video. Rimetti il file giusto o rifai decompose "
                             "in una cartella nuova")
        return found
    if not required:
        return None
    raise UsageError(f"{sub}: il video sorgente del pacchetto ({name}) non si trova: rimettilo dov'era o accanto al "
                     "pacchetto, oppure rifai decompose con --clip (il tratto resta nel pacchetto; serve anche quando "
                     f"{REA_HOME} non è scrivibile, come nella sandbox di Codex)")


# ── Argomenti ───────────────────────────────────────────────────────────────
class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # noqa: D401 — argparse userebbe sys.exit(2) con un messaggio inglese
        raise UsageError(f"argomenti non validi per «{self.prog.split()[-1]}»: {message}")


def _workers(v: str) -> int:
    n = int(v)
    if not 1 <= n <= 16:
        raise argparse.ArgumentTypeError("--workers tra 1 e 16")
    return n


def _parser(sub: str) -> _Parser:
    p = _Parser(prog=f"yt-reverse {sub}", add_help=False, allow_abbrev=False)
    if sub in ("survey", "decompose", "stems", "probe"):
        p.add_argument("video")
    else:
        p.add_argument("dir")
    if sub in ("survey", "decompose", "stems"):
        p.add_argument("-o", "--out")
    if sub in ("survey", "decompose"):
        p.add_argument("--clip")
        p.add_argument("--workers", type=_workers)
        p.add_argument("--lang", choices=LANGS)
    if sub == "survey":
        p.add_argument("--no-detail", action="store_true")
    if sub == "decompose":
        p.add_argument("--ocr-lang", choices=LANGS)
        for f in ("--no-stems", "--no-moments", "--no-packaging", "--no-ocr"):
            p.add_argument(f, action="store_true")
    if sub == "probe":
        p.add_argument("--tags", action="store_true")
    if sub == "review":
        p.add_argument("--force", action="store_true")
    if sub == "apply-review":
        p.add_argument("answers", nargs="?")
        p.add_argument("--lang", choices=LANGS)
        p.add_argument("--by", choices=(REVIEWER,))     # il suggerimento di rea: solo la firma del wrapper
    if sub == "moments":
        p.add_argument("--redo", action="store_true")
    if sub == "tiles":
        p.add_argument("--start", type=float, default=0.0)
        p.add_argument("--end", type=float)
        p.add_argument("--every", type=float, default=0.5)
        p.add_argument("--cols", type=int, default=6)
        p.add_argument("--cell", type=int, default=320)
        p.add_argument("--max", type=int, default=48)
        p.add_argument("--focus")
        p.add_argument("--grid", action="store_true")
        p.add_argument("-o", "--out", default="tiles.jpg")
    if sub == "frames":
        p.add_argument("--every", type=float, default=0.25)
        p.add_argument("--points", type=int, default=4000)
        p.add_argument("--all", action="store_true")
    if sub == "videomd":
        p.add_argument("--check", action="store_true")
    return p


def _option_names(p: argparse.ArgumentParser) -> set[str]:
    return {o for a in p._actions for o in a.option_strings}


def forbidden_flag(tok: str) -> str | None:
    """La flag vietata che tok nomina, anche abbreviata (--vl → --vlm, --env → --env-file); None se non lo è."""
    if not tok.startswith("--"):
        return None
    name = tok.split("=", 1)[0]
    if name in FORBIDDEN:
        return name
    if len(name) > 2:
        hits = [f for f in FORBIDDEN if f.startswith(name)]
        if hits:
            return hits[0]
    return None


def _screen(tokens: list[str], allowed: set[str], where: str) -> None:
    prev = None
    for t in tokens:
        if prev == "--clip" and t.startswith("-"):
            raise UsageError(f"--clip «{t}»: l'inizio non può essere negativo; scrivi INIZIO-FINE in secondi o mm:ss "
                             "(es. 0-90, 1:05-2:30)")
        prev = t
        if t == "--":
            raise UsageError(f"«--» non serve con yt-reverse ({where}): per un file che inizia con «-» usa ./nome")
        if not t.startswith("-") or t == "-" or re.fullmatch(r"-\d+(\.\d+)?", t):
            continue
        bad = forbidden_flag(t)
        if bad and t.split("=", 1)[0] not in allowed:
            why = FORBIDDEN_WHY.get(bad, "")
            raise UsageError(f"opzione vietata {t.split('=', 1)[0]}" + (f" (= {bad})" if t.split('=', 1)[0] != bad else "")
                             + f": {why}. yt-reverse lavora senza rete, senza VLM e senza remake")
        name = t.split("=", 1)[0]
        if not t.startswith("--") and len(t) > 2:
            raise UsageError(f"opzione non consentita per {where}: {t} (scrivi le opzioni corte staccate, es. -o CARTELLA)")
        if name not in allowed:
            raise UsageError(f"opzione non consentita per {where}: {name} (consentite: "
                             f"{', '.join(sorted(o for o in allowed if o.startswith('--') or o == '-o')) or 'nessuna'})")


def parse_time(text: str) -> float:
    """Secondi, mm:ss o h:mm:ss (virgola o punto per i decimali): al massimo tre campi, minuti e secondi sotto 60."""
    parts = text.strip().replace(",", ".").split(":")
    if not 1 <= len(parts) <= 3 or any(not re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        raise ValueError(text)
    if any("." in p for p in parts[:-1]):
        raise ValueError(text)                 # decimali solo nell'ultimo campo
    vals = [float(p) for p in parts]
    if any(v >= 60 for v in vals[1:]):
        raise ValueError(text)                 # 4:61 non è un tempo
    total = 0.0
    for v in vals:
        total = total * 60 + v
    return total


def parse_clip(text: str) -> tuple[float, float]:
    raw = (text or "").strip()
    if raw.startswith("-"):
        raise UsageError(f"--clip «{text}»: l'inizio non può essere negativo; scrivi INIZIO-FINE in secondi o mm:ss "
                         "(es. 0-90, 1:05-2:30)")
    m = re.fullmatch(r"([0-9:.,]+)\s*-\s*([0-9:.,]+)", raw)
    if not m:
        raise UsageError(f"--clip «{text}»: scrivi INIZIO-FINE in secondi o mm:ss (es. 0-90, 1:05-2:30)")
    try:
        a, b = parse_time(m.group(1)), parse_time(m.group(2))
    except ValueError:
        raise UsageError(f"--clip «{text}»: tempi non validi (secondi, mm:ss o h:mm:ss, con minuti e secondi sotto 60)")
    if b <= a:
        raise UsageError(f"--clip «{text}»: la fine deve venire dopo l'inizio")
    if b - a < MIN_CLIP - 1e-6:
        raise UsageError(f"--clip «{text}»: {b - a:.2f} s, il tratto deve durare almeno {MIN_CLIP:.0f} s")
    if b - a > MAX_SECONDS + 1e-6:
        raise UsageError(f"--clip «{text}»: {b - a:.0f} s, il tratto può durare al massimo {MAX_SECONDS:.0f} s")
    return a, b


class Plan:
    """Cosa lanciare: argv di rea (percorsi assoluti), cartella del report, eventuale taglio."""

    def __init__(self, sub: str):
        self.sub = sub
        self.argv: list[str] = [sub]
        self.lang = "en"
        self.out: Path | None = None           # cartella con report.html da ripulire / cartella di -o
        self.pkg: Path | None = None           # pacchetto di decompose (sottocomandi su CARTELLA)
        self.video: Path | None = None
        self.clip: tuple[float, float] | None = None
        self.needs_models: list[str] = []      # file dei modelli da avere prima di partire
        self.marker: dict | None = None        # segno della -o (check_input), scritto da run()
        self.help = False


def build_plan(argv: list[str]) -> Plan:
    if not argv:
        raise UsageError("manca il sottocomando: " + ", ".join(WRAPPER_COMMANDS + SUBCOMMANDS) + " (yt-reverse --help)")
    i = 0
    while i < len(argv) and argv[i].startswith("-") and argv[i] != "-":
        t = argv[i]
        if t in ("-h", "--help"):
            plan = Plan("help")
            plan.help = True
            return plan
        bad = forbidden_flag(t)
        if bad:
            raise UsageError(f"opzione vietata {t.split('=', 1)[0]}" + (f" (= {bad})" if t.split('=', 1)[0] != bad else "")
                             + f" prima del sottocomando: {FORBIDDEN_WHY.get(bad, '')}")
        raise UsageError(f"opzione {t} prima del sottocomando: yt-reverse non ha opzioni generali; mettila dopo il "
                         "sottocomando, se è consentita")
    sub, rest = argv[i], argv[i + 1:]
    if sub in BLOCKED:
        raise UsageError(f"sottocomando non consentito: {sub} — {BLOCKED[sub]}. yt-reverse usa solo: "
                         + ", ".join(SUBCOMMANDS + WRAPPER_COMMANDS))
    if sub not in SUBCOMMANDS + WRAPPER_COMMANDS:
        raise UsageError(f"sottocomando non consentito o sconosciuto: {sub} (consentiti: "
                         + ", ".join(SUBCOMMANDS + WRAPPER_COMMANDS) + ")")
    if any(t in ("-h", "--help") for t in rest):
        plan = Plan("help")
        plan.help = True
        return plan
    if sub == "status":
        _screen(rest, set(), "status")
        if rest:
            raise UsageError("status non prende argomenti")
        return Plan("status")
    p = _parser(sub)
    _screen(rest, _option_names(p), sub)
    a = p.parse_args(rest)
    plan = Plan(sub)

    def models_for(roles: list[str]) -> None:
        """File dei modelli per ruolo (role in setup/rea-pins.json): stems, faces, ocr-en."""
        models = load_pins()["models"]
        for role in roles:
            files = [m["file"] for m in models if m.get("role") == role]
            if not files:
                raise SetupError(f"setup/rea-pins.json non ha modelli per «{role}»: plugin incompleto, reinstallalo")
            plan.needs_models += files

    if sub in ("survey", "decompose", "stems", "probe"):
        plan.video = local_video(a.video)
    if sub in ("survey", "decompose", "stems"):
        plan.out = out_dir(a.out, sub)
        if _within(plan.video, plan.out):
            raise UsageError(f"{sub}: il video {plan.video} sta dentro -o ({plan.out}): usa il file originale (con lo "
                             "stesso --clip) o una cartella nuova; un pacchetto non si rianalizza da sé")
    if sub in ("survey", "decompose"):
        plan.lang = a.lang or "en"
        if a.clip is not None:
            plan.clip = parse_clip(a.clip)
    if sub == "survey":
        plan.argv += [str(plan.video), "-o", str(plan.out), "--no-vlm"]
        if a.no_detail:
            plan.argv.append("--no-detail")
        if a.workers:
            plan.argv += ["--workers", str(a.workers)]
    elif sub == "decompose":
        ocr = a.ocr_lang or "en"
        plan.argv += [str(plan.video), "-o", str(plan.out), "--no-vlm", "--no-asr", "--no-speakers",
                      "--lang", plan.lang, "--ocr-lang", ocr]
        for flag in ("no_stems", "no_moments", "no_packaging", "no_ocr"):
            if getattr(a, flag):
                plan.argv.append("--" + flag.replace("_", "-"))
        if a.workers:
            plan.argv += ["--workers", str(a.workers)]
        need = ["faces"]
        if not a.no_stems:
            need.append("stems")
        if not a.no_ocr and ocr == "en":
            need.append("ocr-en")
        models_for(need)
    elif sub == "stems":
        plan.argv += [str(plan.video), "-o", str(plan.out)]
        models_for(["stems"])
    elif sub == "probe":
        plan.argv.append(str(plan.video))
        if a.tags:
            plan.argv.append("--tags")
    elif sub == "summary":
        pkg = plan.pkg = package_dir(a.dir, sub)
        plan.argv.append(str(pkg / "breakdown.json"))
    elif sub == "review":
        pkg = plan.pkg = package_dir(a.dir, sub)
        plan.argv.append(str(pkg))
        if a.force:
            plan.argv.append("--force")
    elif sub == "apply-review":
        pkg = plan.pkg = package_dir(a.dir, sub)
        plan.out = pkg
        plan.argv.append(str(pkg))
        if a.answers:
            ans = _resolve(a.answers)
            if not _inside(ans, pkg):
                raise UsageError(f"apply-review: il file delle risposte deve stare nel pacchetto ({pkg}), non in {ans}")
            if not ans.is_file():
                raise UsageError(f"apply-review: file delle risposte non trovato: {ans}")
            plan.argv.append(str(ans))
        plan.argv += ["--by", REVIEWER]
        if a.lang:
            plan.lang = a.lang
            plan.argv += ["--lang", a.lang]
    elif sub == "moments":
        pkg = plan.pkg = package_dir(a.dir, sub)
        plan.out = pkg
        plan.argv += [str(pkg), "--no-vlm"]
        if a.redo:
            plan.argv.append("--redo")
    elif sub == "tiles":
        pkg = plan.pkg = package_dir(a.dir, sub)
        out = _resolve(a.out, pkg)
        if not _inside(out, pkg):
            raise UsageError(f"tiles -o {a.out}: deve restare dentro il pacchetto ({pkg}), risolto in {out}")
        if out.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            raise UsageError(f"tiles -o {a.out}: serve un file .jpg o .png")
        plan.argv += [str(pkg), "--start", repr(a.start), "--every", repr(a.every), "--cols", str(a.cols),
                      "--cell", str(a.cell), "--max", str(a.max), "-o", str(out)]
        if a.end is not None:
            plan.argv += ["--end", repr(a.end)]
        if a.focus:
            if not re.fullmatch(r"[0-9.,\s]+", a.focus):
                raise UsageError(f"tiles --focus {a.focus}: scrivi x0,y0,x1,y1 tra 0 e 1")
            plan.argv += ["--focus", a.focus]
        if a.grid:
            plan.argv.append("--grid")
    elif sub == "frames":
        pkg = plan.pkg = package_dir(a.dir, sub)
        plan.argv += [str(pkg), "--every", repr(a.every), "--points", str(a.points)]
        if a.all:
            plan.argv.append("--all")
    elif sub == "videomd":
        pkg = plan.pkg = package_dir(a.dir, sub, need_breakdown=not a.check)
        plan.argv.append(str(pkg))
        if a.check:
            plan.argv.append("--check")
    return plan


# ── Taglio (--clip) ─────────────────────────────────────────────────────────
# Formati che rimandano ad altri file o URL (playlist, elenchi, descrittori di stream): mai come input.
INDIRECT_FORMATS = {"hls", "applehttp", "concat", "sdp", "rtp", "rtsp", "dash", "ffmetadata", "tee", "lavfi"}


def media_info(path: Path) -> tuple[float | None, str]:
    """(durata, format_name) con l'ffprobe del toolkit, solo protocollo file: una playlist locale (.m3u8, .ffconcat,
    .sdp) che punta a URL non passa, perché i processi ffmpeg di rea sono fuori dall'hook di audit."""
    if not ytcore.which(ytcore.FFPROBE):
        raise SetupError(f"{ytcore.FFPROBE} non trovato: {ytcore.SETUP_HINT}")
    p = subprocess.run([ytcore.FFPROBE, "-v", "error", "-protocol_whitelist", "file", "-show_entries",
                        "format=duration,format_name", "-of", "json", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=tool_env())
    why = (p.stderr or "").strip().splitlines()[-1:] or [f"exit {p.returncode}"]
    try:
        fmt = json.loads(p.stdout or "{}").get("format") or {}
    except ValueError:
        fmt = {}
    if p.returncode != 0 or not fmt.get("format_name"):
        raise UsageError(f"{path.name}: non è un file multimediale leggibile in locale (ffprobe con il solo protocollo "
                         f"file: {why[0][:160]})")
    names = set(str(fmt["format_name"]).split(","))
    if names & INDIRECT_FORMATS:
        raise UsageError(f"{path.name}: formato {fmt['format_name']} (playlist o elenco che rimanda ad altri file o URL): "
                         "serve un file video vero")
    try:
        dur = float(fmt["duration"])
    except (KeyError, TypeError, ValueError):
        dur = None
    return dur, str(fmt["format_name"])


def media_seconds(path: Path) -> float:
    dur, _ = media_info(path)
    if dur is None:
        raise UsageError(f"durata non leggibile con ffprobe ({path}): è un video?")
    return dur


def cut_clip(src: Path, out: Path, start: float, end: float) -> tuple[Path, dict]:
    """CARTELLA/_clip.mp4: copia dei flussi se il tratto parte da 0, altrimenti ricodifica (taglio preciso).
    Riusato se _clip.json dice che è lo stesso tratto dello stesso file. _clip.json tiene solo il nome del file (come
    breakdown.json di rea: un pacchetto non dice dove sta il video su questo Mac)."""
    out.mkdir(parents=True, exist_ok=True)
    clip, meta_p = out / "_clip.mp4", out / "_clip.json"
    st = src.stat()
    want = {"source": src.name, "source_bytes": st.st_size, "source_mtime": int(st.st_mtime),
            "start": round(start, 3), "end": round(end, 3)}
    try:
        old = json.loads(meta_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    if clip.is_file() and not clip.is_symlink() and isinstance(old, dict) and all(old.get(k) == v for k, v in want.items()):
        log(f"yt-reverse: riuso {clip} ({old.get('mode')})")
        return clip, old
    dur = end - start
    tmp = out / "_clip.tmp.mp4"
    _no_sync(tmp, "file temporaneo del taglio")
    # -n, mai -y: il nome si toglie prima e ffmpeg crea un file nuovo; un nome rimesso lì nel frattempo (un hard link
    # verso il vault) lo fa uscire senza scrivere (con 0 su ffmpeg 9: lo dice il controllo prima del rename). Con la
    # sandbox di yt-reverse aprire in scrittura un file che c'era è comunque negato
    common = [ytcore.FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-n"]
    mode = None
    if start < 0.001:
        tmp.unlink(missing_ok=True)            # un link messo lì da altri non viene seguito: ffmpeg scrive un file nuovo
        cmd = common + ["-i", str(src), "-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                        "-movflags", "+faststart", str(tmp)]
        if subprocess.run(cmd, env=tool_env()).returncode == 0 and tmp.is_file():
            mode = "copia dei flussi"
    if mode is None:
        tmp.unlink(missing_ok=True)
        cmd = common + ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0?",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
        r = subprocess.run(cmd, env=tool_env())
        if r.returncode != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"taglio con ffmpeg non riuscito (exit {r.returncode})")
        mode = "ricodifica libx264 crf 16"
        log("yt-reverse: tratto ricodificato (taglio preciso): le prove su rumore e compressione valgono meno")
    st = tmp.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise UsageError(f"{tmp} ha più nomi o è un link (comparso durante il taglio): un altro processo lavora in "
                         f"{out}. Controlla dove è finito il taglio e usa una cartella nuova")
    os.replace(tmp, clip)
    meta = {**want, "mode": mode, "made": _dt.datetime.now().isoformat(timespec="seconds")}
    ytcore.write_json(meta_p, meta)
    return clip, meta


# ── Una cartella, un video, un tratto ───────────────────────────────────────
def source_marker(video: Path, clip: tuple[float, float] | None) -> dict:
    st = video.stat()
    return {"source": video.name, "source_bytes": st.st_size, "source_sha256_head": sha256_head(video),
            "clip": [round(clip[0], 3), round(clip[1], 3)] if clip else None}


def check_out_reuse(out: Path, want: dict) -> None:
    """Una -o già usata per un altro video o un altro tratto si rifiuta: rea riconosce il proprio survey e le risposte
    vecchie da nome, durata, dimensione e fps del file su cui lavora (sempre _clip.mp4 con --clip) e le riuserebbe in
    silenzio su un tratto diverso. Non si cancella mai niente: lo decide l'operatore."""
    if not out.is_dir():
        return
    keys = ("source_bytes", "source_sha256_head", "clip")
    try:
        old = json.loads((out / MARKER).read_text(encoding="utf-8"))
    except FileNotFoundError:
        old = None
    except (OSError, ValueError):
        old = {}
    if old is None:
        used = [n for n in REA_ARTIFACTS if (out / n).exists()]
        if used:
            raise UsageError(f"-o {out} è già stata usata ({', '.join(used[:3])}) senza il segno di yt-reverse: non si "
                             "sa per quale video né per quale tratto. Usa una cartella nuova o cancellala")
        return
    if not isinstance(old, dict) or any(old.get(k) != want[k] for k in keys):
        def seg(m):
            c = m.get("clip") if isinstance(m, dict) else None
            return f"{c[0]:g}-{c[1]:g} s" if c else "tutto il file"
        raise UsageError(f"-o {out} è già il pacchetto di un altro video o di un altro tratto ({old.get('source', '?') if isinstance(old, dict) else '?'}, "
                         f"{seg(old)}; ora {want['source']}, {seg(want)}): rea riuserebbe in silenzio survey e risposte "
                         "vecchie. Una cartella per tratto: usa una cartella nuova o cancellala")


def prune_sources() -> None:
    """<data>/rea-home/sources.json (sha256 della testa → percorso del video): via le voci dei file che non esistono
    più, così i percorsi dei pacchetti cancellati (teardown di ricerca compresi) non restano nella data dir."""
    f = REA_HOME / "sources.json"
    try:
        known = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(known, dict):
        return
    keep = {k: v for k, v in known.items() if isinstance(v, str) and Path(v).is_file()}
    if keep != known:
        try:
            ytcore.write_json(f, keep)
            log(f"yt-reverse: {len(known) - len(keep)} voci di video spariti tolte da {f}")
        except OSError:
            pass


# ── report.html ─────────────────────────────────────────────────────────────
_URL_ATTRS = {"src", "poster", "data", "background", "lowsrc", "dynsrc", "action", "formaction", "ping", "manifest",
              "longdesc", "codebase", "archive", "profile", "icon"}
_HREF_ATTRS = {"href", "xlink:href"}
_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9:-]*)(\s[^<>]*?)?(/?)>", re.S)
_ATTR_RE = re.compile(r"(\s+)([^\s=/>\"']+)(?:(\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s\"'=<>`]+))?", re.S)
_STYLE_RE = re.compile(r"(<style\b[^>]*>)(.*?)(</style\s*>)", re.S | re.I)
_CSS_ESC_RE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?|\\(.)", re.S)
# la CSP rigida, già messa da rea_runner (davanti a quella di rea) o da sanitize_html
_CSP_META_RE = re.compile(r"<meta\s+http-equiv=[\"']Content-Security-Policy[\"']\s+content=[\"']" + re.escape(CSP), re.I)


def remote_url(value: str) -> bool:
    """URL che il browser andrebbe a prendere fuori dal computer: http(s)://, //host, o un altro schema che non sia
    data:, file: o about:. I percorsi relativi (i file del pacchetto) restano."""
    v = html.unescape(value)
    v = re.sub(r"[\x00-\x20\x7f]", "", v).replace("\\", "/")
    if v.startswith("//"):
        return True
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", v)
    return bool(m) and m.group(1).lower() not in ("data", "file", "about")


def _css_unescape(s: str) -> str:
    def rep(m: re.Match) -> str:
        if m.group(1):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return ""
        return m.group(2)
    return _CSS_ESC_RE.sub(rep, s)


def sanitize_css(css: str) -> tuple[str, int]:
    """Stringhe CSS e url(...) remote → vuote. Scansione in ordine: l'url("data:…xmlns='http://…'…") della filigrana
    resta intero (la stringa esterna inizia con data:)."""
    out, i, n, removed = [], 0, len(css), 0
    low = css.lower()
    while i < n:
        c = css[i]
        if css.startswith("/*", i):
            j = css.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(css[i:j])
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and css[j] != c:
                j += 2 if css[j] == "\\" else 1
            body = css[i + 1:min(j, n)]
            if remote_url(_css_unescape(body)):
                out.append(c + c)
                removed += 1
            else:
                out.append(css[i:j + 1])
            i = j + 1
        elif low.startswith("url(", i):
            j = i + 4
            while j < n and css[j] in " \t\r\n\f":
                j += 1
            if j < n and css[j] in "\"'":
                out.append(css[i:j])                  # url( + spazi: la stringa la gestisce il ramo sopra
                i = j
            else:
                k = css.find(")", j)
                k = n if k < 0 else k
                body = css[j:k]
                if remote_url(_css_unescape(body.strip())):
                    out.append('url("")')
                    removed += 1
                else:
                    out.append(css[i:k + 1])
                i = k + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), removed


def _attr_value(raw: str) -> tuple[str, str]:
    """(valore senza virgolette, virgoletta usata)."""
    if raw[:1] in "\"'":
        return raw[1:-1], raw[0]
    return raw, '"'


def _sanitize_tag(m: re.Match, counter: list) -> str:
    name, attrs, slash = m.group(1), m.group(2) or "", m.group(3)
    tag = name.lower()
    if tag == "meta" and re.search(r"http-equiv\s*=\s*[\"']?\s*refresh", attrs, re.I):
        counter[0] += 1
        return ""                                   # niente meta refresh (navigazione automatica)

    def fix(am: re.Match) -> str:
        sp, an, eq, raw = am.group(1), am.group(2), am.group(3), am.group(4)
        if raw is None:
            return am.group(0)
        key = an.lower()
        val, q = _attr_value(raw)
        if key in _URL_ATTRS or (key in _HREF_ATTRS and tag != "a"):
            if remote_url(val):
                counter[0] += 1
                return f'{sp}{an}{eq}""'
        elif key in ("srcset", "imagesrcset"):
            cands = [c.strip() for c in html.unescape(val).split(",") if c.strip()]
            keep = [c for c in cands if not remote_url(c.split()[0] if c.split() else c)]
            if len(keep) != len(cands):
                counter[0] += len(cands) - len(keep)
                return f'{sp}{an}{eq}"{html.escape(", ".join(keep), quote=True)}"'
        elif key == "style":
            css, n = sanitize_css(html.unescape(val))
            if n:
                counter[0] += n
                return f'{sp}{an}{eq}"{html.escape(css, quote=True)}"'
        return am.group(0)

    new_attrs = _ATTR_RE.sub(fix, attrs)
    return f"<{name}{new_attrs}{slash}>"


def sanitize_html(text: str) -> tuple[str, int, bool]:
    """(html ripulito, riferimenti remoti tolti, CSP aggiunta?). Idempotente."""
    counter = [0]

    # prima i blocchi <style> (testo CSS), poi gli attributi dei tag fuori dagli <style>
    parts, pos = [], 0
    for m in _STYLE_RE.finditer(text):
        parts.append(("html", text[pos:m.start()]))
        parts.append(("style", m))
        pos = m.end()
    parts.append(("html", text[pos:]))
    out = []
    for kind, piece in parts:
        if kind == "style":
            open_tag = _TAG_RE.sub(lambda mm: _sanitize_tag(mm, counter), piece.group(1))
            css, n = sanitize_css(piece.group(2))
            counter[0] += n
            out.append(open_tag + css + piece.group(3))
        else:
            out.append(_TAG_RE.sub(lambda mm: _sanitize_tag(mm, counter), piece))
    text = "".join(out)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
    added = False
    if not _CSP_META_RE.search(text):
        m = re.search(r"<meta\s+charset[^>]*>", text, re.I) or re.search(r"<head\b[^>]*>", text, re.I)
        if m:
            text = text[:m.end()] + meta + text[m.end():]
        else:
            text = meta + text
        added = True
    return text, counter[0], added


def sanitize_report(path: Path) -> dict | None:
    if not path.is_file() or path.is_symlink():
        return None
    raw = path.read_text(encoding="utf-8", errors="surrogateescape")
    new, removed, added = sanitize_html(raw)
    if new != raw:
        # file temporaneo nuovo (mkstemp: O_EXCL, nome casuale), poi rename: un nome fisso messo lì da altri (un hard
        # link verso il vault) non verrebbe mai aperto
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".yt-reverse.tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
                fh.write(new)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return {"file": str(path), "remote_removed": removed, "csp_added": added}


# ── Lancio ──────────────────────────────────────────────────────────────────
def preflight(plan: Plan) -> None:
    py = venv_python()
    if not (py.is_file() and os.access(py, os.X_OK)):
        raise SetupError(f"rea-video non installato (manca {py}): {INSTALL_HINT}")
    if not RUNNER.is_file():
        raise SetupError(f"manca {RUNNER}: plugin incompleto, reinstallalo")
    envs = site_env_files()
    if envs:
        raise SetupError(f"c'è un file .env accanto al pacchetto di rea ({envs[0]}): rea lo caricherebbe con le sue "
                         "chiavi. yt-reverse non parte finché non lo togli tu")
    hooks = site_hooks()
    if hooks:
        raise SetupError(f"codice di avvio estraneo nella venv di rea ({', '.join(str(p) for p in hooks[:3])}): "
                         f"qualcuno ha messo mano a venv-rea. yt-reverse non parte: {INSTALL_HINT}, con --force")
    files = rea_file_problems()
    if files:
        raise SetupError(f"{'; '.join(files)}: qualcuno ha messo mano a venv-rea e yt-reverse non parte (il codice "
                         f"alterato girerebbe nel runner). {INSTALL_HINT}, con --force")
    for b in (ytcore.FFMPEG, ytcore.FFPROBE):
        if not ytcore.which(b):
            raise SetupError(f"{b} non trovato: {ytcore.SETUP_HINT}")
    if plan.needs_models:
        bad = [m for m in model_status() if m["file"] in plan.needs_models and m["status"] != "ok"]
        if bad:
            raise SetupError("modelli di rea mancanti o alterati in " + str(MODELS) + ": "
                             + ", ".join(f"{m['file']} ({m['status']})" for m in bad)
                             + f" — {INSTALL_HINT} (rea senza modelli andrebbe in rete, che qui è chiusa)")


def check_input(plan: Plan) -> None:
    """Prima del controllo del setup (un rifiuto è un rifiuto, exit 2, anche se rea non c'è):
    - VIDEO: file multimediale locale (niente playlist), al massimo 300 s senza --clip (survey, decompose, stems),
      tratto di --clip dentro il video, -o senza link e mai già usata per un altro video o tratto;
    - CARTELLA: senza link; il video sorgente, se serve, è il file giusto (sha256 della testa) e multimediale;
    - mai nel vault né in cartelle sincronizzate: -o e CARTELLA (out_dir, package_dir), la cartella temporanea dello
      studio, rea-home e i modelli (check_write_roots)."""
    check_write_roots()
    if plan.pkg is not None:
        no_links(plan.pkg, plan.sub)
        if plan.sub in PACKAGE_SOURCE_NEEDED + PACKAGE_SOURCE_OPTIONAL:
            src = package_source(plan.pkg, plan.sub, required=plan.sub in PACKAGE_SOURCE_NEEDED)
            if src is not None:
                media_info(src)
    if plan.video is None:
        return
    dur, _ = media_info(plan.video)
    if plan.sub not in ("survey", "decompose", "stems"):
        return
    if dur is None:
        raise UsageError(f"durata non leggibile con ffprobe ({plan.video}): è un video?")
    if plan.clip:
        a, b = plan.clip
        if a >= dur:
            raise UsageError(f"--clip parte a {a:.1f} s ma il video dura {dur:.1f} s")
        b = min(b, dur)
        if b - a < MIN_CLIP - 1e-6:
            raise UsageError(f"--clip: restano {b - a:.2f} s prima della fine del video, il tratto deve durare almeno "
                             f"{MIN_CLIP:.0f} s")
        plan.clip = (a, b)
    elif dur > MAX_SECONDS + 0.5:
        if plan.sub == "stems":
            raise UsageError(f"video di {dur:.0f} s: stems lavora su al massimo {MAX_SECONDS:.0f} s. Per un tratto usa "
                             "decompose --clip INIZIO-FINE (scrive già CARTELLA/stems/), oppure stems sul suo "
                             "CARTELLA/_clip.mp4 con un'altra -o")
        raise UsageError(f"video di {dur:.0f} s: {plan.sub} lavora su al massimo {MAX_SECONDS:.0f} s. Scegli un tratto "
                         f"con --clip INIZIO-FINE (secondi o mm:ss, al massimo {MAX_SECONDS:.0f} s), es. --clip 0-120")
    whole = plan.clip is None or (plan.clip[0] < 0.5 and plan.clip[1] >= dur - 0.5)
    if whole and plan.out is not None and research_dir(plan.out):
        log(f"yt-reverse: ATTENZIONE: il tratto copre tutto il video ({dur:.0f} s). Se il video non è del canale (file "
            "di terzi o di provenienza ignota) si analizza solo l'apertura, mai il video intero: ferma qui, cancella "
            "la cartella e rilancia con --clip 0-FINE, FINE al massimo metà della durata e 60 s (14 §3)")
    no_links(plan.out, f"-o {plan.out}")
    plan.marker = source_marker(plan.video, plan.clip)
    check_out_reuse(plan.out, plan.marker)


class _Stop(Exception):
    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _raise_stop(signum, _frame):
    raise _Stop(signum)


def run(plan: Plan) -> int:
    studio = _studio()
    if plan.out is not None:
        plan.out.mkdir(parents=True, exist_ok=True)
        if plan.marker is not None:
            ytcore.write_json(plan.out / MARKER, {**plan.marker, "made": _dt.datetime.now().isoformat(timespec="seconds")})
    if plan.clip and plan.video is not None:
        a, b = plan.clip
        clip, meta = cut_clip(plan.video, plan.out, a, b)
        log(f"yt-reverse: tratto {a:.2f}-{b:.2f} s di {plan.video.name} → {clip} ({meta.get('mode')})")
        plan.argv[1] = str(clip)
    try:
        REA_HOME.mkdir(parents=True, exist_ok=True)
        prune_sources()
    except OSError as exc:   # data dir non scrivibile (sandbox di Codex): rea perde solo sources.json
        log(f"yt-reverse: {REA_HOME} non scrivibile ({exc}): rea non potrà ricordare dove sta il video")
    tmp_root = studio / "tmp"
    _no_sync(tmp_root, "studio_dir")              # già in check_input; di nuovo prima di creare qualcosa
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="yt-reverse-", dir=str(tmp_root)))
    rc = 1
    proc = None
    # SIGTERM/SIGHUP al wrapper (timeout, terminale chiuso): fermare rea e ripulire comunque report.html e la cartella
    # temporanea (senza gestore Python uscirebbe senza eseguire il finally e rea continuerebbe da orfano).
    old_handlers = {}
    for name in ("SIGTERM", "SIGHUP"):
        s = getattr(signal, name, None)
        if s is not None:
            try:
                old_handlers[s] = signal.signal(s, _raise_stop)
            except (ValueError, OSError):
                pass
    try:
        cmd = runner_command(plan.argv, tmp / "pyc")
        log("$ rea-video " + " ".join(ytcore._q(a) for a in plan.argv) + "   (venv-rea, rete chiusa)")
        sys.stdout.flush()
        sys.stderr.flush()
        proc = subprocess.Popen(cmd, env=rea_env(tmp, plan.lang), cwd=str(tmp))
        rc = proc.wait()
    except _Stop as exc:
        rc = 128 + exc.signum
        log(f"yt-reverse: interrotto (segnale {exc.signum}): fermo rea e ripulisco")
    finally:
        for s in old_handlers:                 # un secondo segnale non interrompe la pulizia (al massimo ~30 s)
            try:
                signal.signal(s, signal.SIG_IGN)
            except (ValueError, OSError):
                pass
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        try:                                   # anche la cartella del lancio (fotogrammi temporanei di ffmpeg)
            no_links(tmp, "cartella temporanea del lancio")
            late_tmp = None
        except UsageError as exc:
            late_tmp = str(exc)
        except OSError:
            late_tmp = None
        shutil.rmtree(tmp, ignore_errors=True)
        if plan.sub in SANITIZE_AFTER and plan.out is not None:
            try:
                res = sanitize_report(plan.out / "report.html")
                if res:
                    log(f"yt-reverse: report.html ripulito ({res['remote_removed']} riferimenti remoti tolti"
                        + (", CSP aggiunta" if res["csp_added"] else "") + ")")
            except OSError as exc:
                log(f"yt-reverse: report.html non ripulito ({exc}): non aprirlo nel browser")
        late = links_after(plan) or late_tmp
        if late:
            log(f"yt-reverse: ATTENZIONE: {late} — comparso durante il lancio: controlla dove sono finiti i file di "
                "rea e cancella la cartella")
            rc = rc or 2
        for s, h in old_handlers.items():
            try:
                signal.signal(s, h)
            except (ValueError, OSError):
                pass
    return rc


def links_after(plan: Plan) -> str | None:
    """Dopo il lancio: la cartella in cui rea ha scritto (-o o CARTELLA) non ha link né percorsi cambiati. Con la
    sandbox di yt-reverse un link comparso intanto non porta comunque nel vault né nelle cartelle sincronizzate (un
    symlink lo risolve il kernel, un hard link non si apre in scrittura); senza (sandbox esterna, Windows) rea scrive
    comunque file nuovi e questo è l'ultimo controllo, che segnala anche un hard link riscritto da ffmpeg nei pochi
    microsecondi tra il suo controllo -n e l'apertura. Il motivo, o None."""
    top = plan.out or plan.pkg
    if top is None:
        return None
    try:
        if top.is_symlink() or os.path.realpath(top) != str(top):
            return f"{top} è diventata un link (o un link è comparso nel suo percorso)"
        no_links(top, str(top))
    except UsageError as exc:
        return str(exc)
    except OSError:
        return None
    return None


def usage_text() -> str:
    return __doc__


def main(argv: list[str] | None = None, *, sandbox: bool = False) -> int:
    """sandbox=True (il comando yt-reverse vero, da __main__): contain() prima di leggere il video o scrivere. I test
    chiamano main() nello stesso processo e senza sandbox (sandbox_init non si toglie più)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        plan = build_plan(argv)
        if plan.help:
            print(usage_text())
            return 0
        if sandbox:
            contain(rewritable_dirs(plan))
        if plan.sub == "status":
            emit(True, **rea_status(deep=True))
            return 0
        check_input(plan)
        preflight(plan)
        return run(plan)
    except UsageError as exc:
        emit(False, error=str(exc))
        log(f"yt-reverse: {exc}")
        return 2
    except SetupError as exc:
        emit(False, error=str(exc), hint=INSTALL_HINT)
        log(f"yt-reverse: {exc}")
        return 3
    except (RuntimeError, OSError) as exc:
        emit(False, error=f"{type(exc).__name__}: {exc}" if isinstance(exc, OSError) else str(exc))
        log(f"yt-reverse: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sandbox=True))
