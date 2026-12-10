"""rea_runner — avvia rea-video (rea_video.cli.main) nella sua venv con la rete chiusa.

Non è un comando: lo lancia solo yt-reverse (lib/reverse.py), con argomenti già validati, come
  <data>/venv-rea/bin/python -I -S -B -X utf8 rea_runner.py <sottocomando> <argomenti>
  (<data>\\venv-rea\\Scripts\\python.exe su Windows)
in un ambiente ricostruito da zero (niente chiavi, REA_VIDEO_HOME e REA_VIDEO_MODELS nella data dir del plugin,
ORT_DISABLE_TELEMETRY=1, YT_REVERSE_TOOLS = percorsi esatti di ffmpeg e ffprobe del toolkit). Prima di importare
qualsiasi cosa dalla venv:
  1. sys.addaudithook: niente rete (risoluzione dei nomi, connessioni e invii fuori da AF_UNIX: negati, fail closed;
     i modelli sono già in <data>/models/rea) e niente processi oltre ffmpeg e ffprobe del toolkit (percorsi esatti di
     YT_REVERSE_TOOLS) e sysctl e dot_clean di sistema (quelli che rea lancia);
  2. solo dopo l'hook il site-packages della venv entra in sys.path, senza leggere i file .pth (-S: niente modulo site,
     quindi nessun .pth né sitecustomize gira prima dell'hook);
  3. onnxruntime.disable_telemetry_events() se c'è (su Windows la telemetria passa da ETW; su macOS la ferma
     ORT_DISABLE_TELEMETRY=1, che il wrapper mette nell'ambiente);
  4. rea_video.vlm.make_client → None e rea_video.gemini.configured → False, PRIMA che rea_video.pipeline li
     importi per nome (`from .vlm import make_client`); rea_video.cli._env → non carica nessun .env;
  5. rea_video.report._CSP: la politica rigida del wrapper davanti a quella di rea, così report.html non carica nulla
     dalla rete fin da quando viene scritto (anche se il wrapper viene interrotto prima di ripulirlo);
  6. scritture mai dentro un file che esiste già (guard_writes): open/io.open/os.open in scrittura con troncamento
     tolgono il nome e creano un file nuovo (O_CREAT|O_EXCL|O_NOFOLLOW); append e r+ aprono senza seguire symlink e
     rifiutano un file con più nomi. Un hard link messo in -o mentre rea lavora (verso una nota del vault, un
     originale) resta com'era: rea scrive un file suo. ffmpeg (ffmpeg_args): -n al posto di -y, il file d'uscita tolto
     prima del lancio; sequenze di immagini (JPEG, PNG) e -update 1 tornano da stdout (-f image2pipe) e il runner le
     scrive con la stessa regola (senza pipe, -atomic_writing 1 accanto a -update 1);
poi rea_video.cli.main(argv). rea-video resta il wheel originale, non modificato (vendor/rea-video/README.md).

Gira con -I -S (niente cartella dello script, PYTHONPATH né site): solo stdlib, nessun modulo del toolkit.
"""
from __future__ import annotations

import builtins
import errno
import io
import os
import socket
import stat
import subprocess
import sys

# Processi di sistema che rea lancia (util.py: sysctl per i core; videomd.py: dot_clean su macOS), per percorso esatto.
SYSTEM_TOOLS = ("/usr/sbin/sysctl", "/usr/sbin/dot_clean") if sys.platform == "darwin" else ()
# Eventi di audit della rete: risoluzione dei nomi sempre negata; connect/sendto/sendmsg/bind solo su AF_UNIX.
DNS_EVENTS = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"})
SOCK_EVENTS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg", "socket.bind"})
EXEC_EVENTS = frozenset({"os.system", "os.exec", "os.spawn", "os.startfile"})
# Chiavi e configurazioni che non devono mai arrivare a rea (il wrapper parte già da un ambiente vuoto: qui è la
# seconda rete di sicurezza).
SECRET_PREFIXES = ("GEMINI_", "REA_VLM_", "CAPSULE_CINEMA_", "HF_", "HUGGINGFACE_")
SECRET_NAMES = frozenset({"GOOGLE_API_KEY", "REA_GEMINI_MODEL", "REA_VIDEO_ENGINE_ROUTES", "REA_CHROME"})
# Stessa stringa di lib/reverse.py CSP (lo controlla tests/test_reverse.py).
CSP = "default-src 'none'; img-src 'self' data: file:; style-src 'unsafe-inline'; media-src 'self' file:"

_REPORTED: set = set()
ALLOWED: frozenset = frozenset()          # percorsi reali dei programmi consentiti (allowed_tools, in harden)


class NetworkBlocked(PermissionError):
    """Operazione negata dal runner di yt-reverse (sottoclasse di OSError: rea la tratta come un errore di rete)."""


def _say(msg: str) -> None:
    if msg not in _REPORTED:
        _REPORTED.add(msg)
        try:
            print(f"yt-reverse (rea_runner): {msg}", file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001 — stderr chiuso: il blocco vale comunque
            pass


def _text(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return os.fsdecode(bytes(value))
    return str(value)


def resolve_exe(exe, env=None) -> str | None:
    """Il file che il sistema eseguirebbe: un nome nudo si cerca nel PATH (quello di env, se il chiamante ne passa
    uno, come fa subprocess), un percorso si prende com'è. Percorso reale (symlink risolti) o None."""
    name = _text(exe)
    if not name:
        return None
    if os.path.dirname(name):
        return os.path.realpath(name)
    exts = ("", ".exe") if os.name == "nt" else ("",)
    try:
        dirs = os.get_exec_path(env)
    except Exception:  # noqa: BLE001 — env strano: nessuna risoluzione, quindi negato
        return None
    for d in dirs:
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return os.path.realpath(cand)
    return None


def allowed_tools() -> frozenset:
    """ffmpeg e ffprobe del toolkit (YT_REVERSE_TOOLS, messo dal wrapper; senza, quelli del PATH di partenza) più
    sysctl e dot_clean di sistema: percorsi reali."""
    paths = [p for p in os.environ.get("YT_REVERSE_TOOLS", "").split(os.pathsep) if p]
    if not paths:
        paths = [resolve_exe(n) for n in ("ffmpeg", "ffprobe")]
    paths += [p for p in SYSTEM_TOOLS if os.path.isfile(p)]
    return frozenset(os.path.realpath(p) for p in paths if p)


def _sock_family(sock) -> int | None:
    try:
        return sock.family
    except Exception:  # noqa: BLE001
        return None


def audit(event: str, args: tuple) -> None:
    """Hook di audit (PEP 578): solleva NetworkBlocked per rete e processi non previsti."""
    if event in DNS_EVENTS:
        host = args[0] if args else "?"
        _say(f"risoluzione di {host!r} negata (rete chiusa)")
        raise NetworkBlocked(f"yt-reverse: rete chiusa ({event} {host!r})")
    if event in SOCK_EVENTS:
        sock = args[0] if args else None
        if _sock_family(sock) == getattr(socket, "AF_UNIX", object()):
            return
        target = args[1] if len(args) > 1 else "?"
        _say(f"{event} verso {target!r} negato (rete chiusa)")
        raise NetworkBlocked(f"yt-reverse: rete chiusa ({event} {target!r})")
    if event == "urllib.Request":
        url = args[0] if args else None                      # (url, data, headers, method)
        url = getattr(url, "full_url", url)
        _say(f"richiesta HTTP {url or '?'} negata (rete chiusa)")
        raise NetworkBlocked(f"yt-reverse: rete chiusa (urllib {url})")
    if event == "subprocess.Popen" or event == "os.posix_spawn":
        # subprocess.Popen: (executable, args, cwd, env); os.posix_spawn: (path, argv, env)
        exe = args[0] if args else None
        argv = args[1] if len(args) > 1 else None
        env = args[3] if event == "subprocess.Popen" and len(args) > 3 else (args[2] if len(args) > 2 else None)
        if not exe:
            if isinstance(argv, (list, tuple)) and argv:
                exe = argv[0]
            elif isinstance(argv, (str, bytes)):
                exe = argv.split()[0] if argv.split() else ""
        real = resolve_exe(exe or "", env if isinstance(env, dict) else None)
        if real is None or real not in ALLOWED:
            name = os.path.basename(_text(exe or "?"))
            _say(f"processo {name} negato (consentiti solo ffmpeg e ffprobe del toolkit, sysctl e dot_clean di "
                 f"sistema: {real or 'non trovato'})")
            raise NetworkBlocked(f"yt-reverse: processo non consentito ({name})")
        return
    if event in EXEC_EVENTS:
        _say(f"{event} negato")
        raise NetworkBlocked(f"yt-reverse: {event} non consentito")


# ── Scritture: un file nuovo, mai dentro uno che esiste ─────────────────────
# Un hard link (stesso file sotto due nomi) messo in -o da un altro processo mentre rea lavora porterebbe una scrittura
# con troncamento («w») dentro il file vero, per esempio una nota del vault: i controlli sui percorsi (anche la sandbox
# di macOS) vedono solo il nome in -o. Qui ogni scrittura con troncamento toglie quel nome e crea un file nuovo con
# O_EXCL (che non segue symlink e non apre mai un file esistente): il file con l'altro nome resta com'era. Append, r+
# e O_WRONLY senza troncamento aprono senza seguire symlink e rifiutano un file con più nomi.
_OS_OPEN = os.open
_OPEN = builtins.open                     # == io.open
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR
_PASS_THROUGH = object()


def _target_kind(path, dir_fd=None):
    """«none» (non c'è), «file» (regolare, o symlink verso un file regolare o verso niente) o _PASS_THROUGH (cartella,
    dispositivo come /dev/null, fifo, socket, symlink verso uno di questi: si apre come prima)."""
    try:
        st = os.lstat(path, dir_fd=dir_fd)
    except FileNotFoundError:
        return "none"
    except OSError:
        return _PASS_THROUGH
    if stat.S_ISREG(st.st_mode):
        return "file"
    if not stat.S_ISLNK(st.st_mode):
        return _PASS_THROUGH
    try:
        tgt = os.stat(path, dir_fd=dir_fd)
    except OSError:
        return "file"                     # symlink rotto: lo si sostituisce
    return "file" if stat.S_ISREG(tgt.st_mode) else _PASS_THROUGH


def _checked_fd(path, flags, mode, raw_open, truncate=False):
    """Apertura senza seguire symlink e senza troncare, poi il controllo sul file aperto: mai un file con più nomi."""
    try:
        fd = raw_open(path, (flags & ~os.O_TRUNC) | _NOFOLLOW, mode)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(errno.EPERM, "yt-reverse: è un symlink, rea non ci scrive", os.fspath(path)) from None
        raise
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            raise PermissionError(errno.EPERM, "yt-reverse: il file ha più nomi (hard link), rea non ci scrive",
                                  os.fspath(path))
        if truncate:
            os.ftruncate(fd, 0)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _guarded_fd(path, flags, mode, raw_open, dir_fd=None):
    """La politica di scrittura su un percorso (flags come os.open). raw_open(path, flags, mode) apre davvero. Ogni
    giro guarda di nuovo che cosa c'è al percorso: un nome che cambia tra lstat e open (un symlink verso /dev/null al
    posto di un hard link verso una nota, una cartella e poi un file) non porta mai a troncare o a creare un file
    attraverso un link."""
    if isinstance(path, int) or not (flags & _WRITE_FLAGS):
        return raw_open(path, flags, mode)
    if flags & os.O_CREAT and flags & os.O_EXCL:          # «x», mkstemp: un file nuovo o niente
        return raw_open(path, flags | _NOFOLLOW, mode)
    for _ in range(32):
        kind = _target_kind(path, dir_fd)
        if kind == "none" and not flags & os.O_CREAT:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), os.fspath(path))
        if kind is _PASS_THROUGH:
            # dispositivo (/dev/null, /dev/stdout), fifo, cartella: si apre senza troncare e senza creare, poi si guarda
            # che cosa si è aperto; un file regolare (il percorso è cambiato) torna alla politica qui sotto
            try:
                fd = raw_open(path, flags & ~(os.O_TRUNC | os.O_CREAT), mode)
            except FileNotFoundError:
                continue
            try:
                regular = stat.S_ISREG(os.fstat(fd).st_mode)
            except BaseException:
                os.close(fd)
                raise
            if not regular:
                return fd
            os.close(fd)
            continue
        if not flags & os.O_TRUNC:                        # append, r+, touch
            return _checked_fd(path, flags, mode, raw_open)
        try:
            os.unlink(path, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        except PermissionError:           # cartella non scrivibile: niente sostituzione, il file aperto si controlla
            return _checked_fd(path, flags, mode, raw_open, truncate=True)
        try:
            return raw_open(path, (flags & ~os.O_TRUNC) | os.O_CREAT | os.O_EXCL | _NOFOLLOW, mode)
        except FileExistsError:           # qualcuno ha rimesso un nome lì in mezzo: di nuovo
            continue
    raise PermissionError(errno.EPERM, "yt-reverse: un altro processo cambia di continuo il file al posto di quello "
                          "di rea", os.fspath(path))


def _writes(mode) -> bool:
    return isinstance(mode, str) and any(c in mode for c in "wax+")


def guarded_open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
    """builtins.open / io.open: in scrittura su un percorso passa da _guarded_fd. Con un opener di chi chiama (tempfile
    ne usa uno che apre un altro file, non file) si lascia il suo: le aperture che fa passano da os.open, che ha la
    stessa politica."""
    if opener is None and _writes(mode) and not isinstance(file, int):
        def opener(p, f):
            return _guarded_fd(p, f, 0o666, _OS_OPEN)
    return _OPEN(file, mode, buffering, encoding, errors, newline, closefd, opener)


def guarded_os_open(path, flags, mode=0o777, *, dir_fd=None):
    """os.open con la stessa politica (tempfile, Path.touch, numpy…)."""
    return _guarded_fd(path, flags, mode, lambda p, f, m: _OS_OPEN(p, f, m, dir_fd=dir_fd), dir_fd)


# ── ffmpeg lanciato da rea ──────────────────────────────────────────────────
_POPEN = subprocess.Popen
_FFMPEG_NAMES = ("ffmpeg", "ffmpeg.exe")
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def split_jpegs(data: bytes) -> list[bytes]:
    """Le immagini JPEG di fila che ffmpeg scrive con -f image2pipe -c:v mjpeg (gli stessi byte che image2 metterebbe in
    un file per fotogramma): da SOI a EOI, saltando i segmenti per lunghezza e i dati compressi (FF00, RSTn). Un'ultima
    immagine troncata (ffmpeg fermato a metà) si lascia fuori, come i byte che non sono JPEG."""
    out: list[bytes] = []
    n, i = len(data), 0
    while True:
        s = data.find(b"\xff\xd8", i)
        if s < 0:
            return out
        j = s + 2
        while True:
            if j + 1 >= n or data[j] != 0xFF:
                return out
            while j + 2 < n and data[j + 1] == 0xFF:          # byte di riempimento
                j += 1
            m = data[j + 1]
            if m == 0xD9:                                     # EOI
                j += 2
                break
            if 0xD0 <= m <= 0xD7 or m == 0x01:
                j += 2
                continue
            if j + 3 >= n:
                return out
            j += 2 + int.from_bytes(data[j + 2:j + 4], "big")
            if m == 0xDA:                                     # SOS: dati compressi fino al prossimo marcatore
                while True:
                    k = data.find(b"\xff", j)
                    if k < 0 or k + 1 >= n:
                        return out
                    if data[k + 1] == 0x00 or 0xD0 <= data[k + 1] <= 0xD7:
                        j = k + 2
                        continue
                    j = k
                    break
        out.append(data[s:j])
        i = j


def split_pngs(data: bytes) -> list[bytes]:
    """Le immagini PNG di fila di -f image2pipe -c:v png (gli stessi byte dei file di image2): dalla firma a IEND,
    pezzo per pezzo (lunghezza, tipo, dati, CRC). Un'ultima immagine troncata si lascia fuori."""
    out: list[bytes] = []
    n, i = len(data), 0
    while True:
        s = data.find(_PNG_SIG, i)
        if s < 0:
            return out
        j = s + len(_PNG_SIG)
        while True:
            if j + 8 > n:
                return out
            size = int.from_bytes(data[j:j + 4], "big")
            kind = data[j + 4:j + 8]
            j += 12 + size
            if j > n:
                return out
            if kind == b"IEND":
                break
        out.append(data[s:j])
        i = j


# immagini che ffmpeg può mandare su stdout al posto di image2: estensione → (codec, come si separano)
_SPOOL_FORMATS = {".jpg": ("mjpeg", split_jpegs), ".jpeg": ("mjpeg", split_jpegs), ".png": ("png", split_pngs)}


def ffmpeg_args(argv: list, cwd=None, pipe_ok: bool = False) -> tuple[list, tuple | None]:
    """(argv di ffmpeg come lo vuole il runner, spool). L'uscita di rea è sempre l'ultimo argomento (un file, «-» o
    pipe:).
    - Un file: se esiste (rea riscrive i suoi file in una -o già usata, o qualcuno ci ha messo un link) si toglie il nome
      prima del lancio e ffmpeg ne crea uno nuovo; -n al posto di -y: un nome rimesso lì nel frattempo fa uscire
      ffmpeg senza scrivere (con 0 su ffmpeg 9: il link resta in -o e il controllo di fine lancio lo segnala).
      Resta lo spazio di pochi microsecondi tra il controllo di -n e l'apertura: lo chiude solo la sandbox di
      yt-reverse.
    - Più immagini JPEG o PNG (f_%06d.jpg, s_%06d.png) o la stessa riscritta a ogni fotogramma (-update 1): con pipe_ok
      (stdout in una pipe di chi chiama) ffmpeg le manda su stdout (-f image2pipe con lo stesso codec: gli stessi
      byte) e il runner le scrive con open, cioè sempre su file nuovi (spool = («pattern»|«last», percorso, estensione));
      image2 aprirebbe ogni file da sé con troncamento. Senza pipe: -update 1 va con -atomic_writing 1 (un file nuovo
      e un rename a ogni fotogramma).
    Con la sandbox di yt-reverse (file-write-data negato tranne /dev e rea-home) ffmpeg non può comunque aprire in
    scrittura un file che esiste."""
    out = [os.fspath(a) if isinstance(a, os.PathLike) else a for a in argv]
    texts = [_text(a) for a in out]
    if "-y" in texts or "-n" not in texts:
        out = [a for a, t in zip(out, texts) if t != "-y"]
        out.insert(1, "-n")
        texts = [_text(a) for a in out]
    last = texts[-1] if len(out) > 1 else ""
    is_file = bool(last) and not last.startswith("-") and (os.path.isabs(last) or ":" not in last.split("/", 1)[0])
    if not is_file:
        return out, None
    target = last if os.path.isabs(last) else os.path.join(_text(cwd) if cwd else os.getcwd(), last)
    upd = next((i for i, t in enumerate(texts[:-2]) if t == "-update" and texts[i + 1] in ("1", "true")), None)
    many = "%" in os.path.basename(last)
    ext = os.path.splitext(target)[1].lower()
    if pipe_ok and ext in _SPOOL_FORMATS and (many or upd is not None):
        if upd is not None:
            del out[upd:upd + 2]
        out[-1:] = ["-f", "image2pipe", "-c:v", _SPOOL_FORMATS[ext][0], "pipe:1"]
        return out, ("pattern" if many else "last", target, ext)
    if upd is not None and "-atomic_writing" not in texts:
        out[upd + 2:upd + 2] = ["-atomic_writing", "1"]
    if not many and _target_kind(target) == "file":
        try:
            os.unlink(target)
        except OSError:
            pass                          # ffmpeg con -n non scriverà: meglio un file mancante che una scrittura dentro
    return out, None


def _spool(spool: tuple, data: bytes) -> None:
    kind, target, ext = spool
    frames = _SPOOL_FORMATS[ext][1](data)
    if kind == "last":
        frames = frames[-1:]
    for k, frame in enumerate(frames, 1):
        path = target % k if kind == "pattern" else target
        with guarded_open(path, "wb") as fh:
            fh.write(frame)


class GuardedPopen(_POPEN):
    """subprocess.Popen del runner: ffmpeg passa da ffmpeg_args (il resto com'è; l'hook di audit decide chi parte).
    Le immagini che ffmpeg manda su stdout al posto di image2 si scrivono in communicate (subprocess.run)."""

    def __init__(self, args, *a, **kw):
        self._yt_spool = None
        exe = kw.get("executable") or (args[0] if isinstance(args, (list, tuple)) and args else None)
        if isinstance(args, (list, tuple)) and len(args) > 1 and exe is not None \
                and os.path.basename(_text(os.fspath(exe) if isinstance(exe, os.PathLike) else exe)) in _FFMPEG_NAMES:
            binary = not any(kw.get(k) for k in ("text", "universal_newlines", "encoding", "errors"))
            pipe_ok = kw.get("stdout") == subprocess.PIPE and binary and not a
            args, self._yt_spool = ffmpeg_args(list(args), kw.get("cwd"), pipe_ok)
        super().__init__(args, *a, **kw)

    def communicate(self, input=None, timeout=None):  # noqa: A002 — firma di subprocess.Popen
        stdout, stderr = super().communicate(input, timeout)
        if self._yt_spool is not None:
            spool, self._yt_spool = self._yt_spool, None
            _spool(spool, stdout or b"")
            stdout = b""
        return stdout, stderr


def guard_writes() -> None:
    """Mette le scritture di rea (e delle sue librerie Python) e i suoi ffmpeg sotto la politica qui sopra."""
    builtins.open = guarded_open
    io.open = guarded_open
    os.open = guarded_os_open
    subprocess.Popen = GuardedPopen


def _no_client(*_args, **_kwargs):
    """rea_video.vlm.make_client: nessun lettore VLM, mai (Gemini, endpoint OpenAI-compatibili)."""
    return None


def _not_configured(*_args, **_kwargs) -> bool:
    """rea_video.gemini.configured: Gemini mai configurato."""
    return False


def _no_env(*_args, **_kwargs) -> None:
    """rea_video.cli._env: nessun .env (né quello accanto al pacchetto né prefs env_file né --env-file)."""
    return None


def scrub_environ() -> list[str]:
    removed = [k for k in list(os.environ) if k.startswith(SECRET_PREFIXES) or k in SECRET_NAMES]
    for k in removed:
        del os.environ[k]
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    return removed


def venv_site_packages() -> list[str]:
    """site-packages della venv di questo Python (bin/python o Scripts\\python.exe, accanto a pyvenv.cfg). Con -S
    sys.prefix è quello del Python di base: la venv si ricava dall'eseguibile non risolto."""
    venv = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
    if not os.path.isfile(os.path.join(venv, "pyvenv.cfg")):
        raise RuntimeError(f"il runner non gira nella venv di rea ({sys.executable}): lancialo solo con yt-reverse")
    if os.name == "nt":
        cands = [os.path.join(venv, "Lib", "site-packages")]
    else:
        cands = [os.path.join(venv, "lib", f"python{sys.version_info[0]}.{sys.version_info[1]}", "site-packages")]
    found = [c for c in cands if os.path.isdir(c)]
    if not found:
        raise RuntimeError(f"site-packages della venv di rea non trovato in {venv}")
    return found


def harden():
    """Chiude rete e processi, spegne telemetria e VLM. Ritorna il modulo rea_video.cli già sistemato."""
    global ALLOWED
    removed = scrub_environ()
    if removed:
        _say(f"variabili tolte dall'ambiente: {', '.join(sorted(removed))}")
    ALLOWED = allowed_tools()
    sys.addaudithook(audit)
    guard_writes()
    if sys.flags.no_site:        # -S (il lancio vero): il site-packages della venv entra ora, senza .pth
        for sp in venv_site_packages():
            if sp not in sys.path:
                sys.path.append(sp)
    try:  # Windows: telemetria ETW; su macOS non basta (vedi ORT_DISABLE_TELEMETRY), ma non fa danni
        import onnxruntime  # noqa: PLC0415

        off = getattr(onnxruntime, "disable_telemetry_events", None)
        if callable(off):
            off()
    except Exception as exc:  # noqa: BLE001 — senza onnxruntime rea non parte comunque: lo dirà lui
        _say(f"onnxruntime non importabile ({type(exc).__name__})")
    if "rea_video.pipeline" in sys.modules:  # nessuno deve averlo importato prima delle sostituzioni
        raise RuntimeError("rea_video.pipeline importato prima delle sostituzioni del runner")
    import rea_video.gemini as gemini  # noqa: PLC0415
    import rea_video.vlm as vlm  # noqa: PLC0415

    orig = {"make_client": vlm.make_client, "configured": gemini.configured}
    vlm.make_client = _no_client
    gemini.configured = _not_configured
    import rea_video.cli as cli  # noqa: PLC0415

    cli._env = _no_env
    import rea_video.report as report  # noqa: PLC0415 — dopo le sostituzioni: importa mezzo rea

    if not isinstance(getattr(report, "_CSP", None), str):
        raise RuntimeError("rea_video.report._CSP non trovato: il runner va aggiornato al nuovo rea-video")
    if not report._CSP.startswith(CSP):
        report._CSP = f"{CSP}; {report._CSP}"
    # chi avesse già legato i nomi originali (from .vlm import make_client) riceve le sostituzioni
    for name, mod in list(sys.modules.items()):
        if not name.startswith("rea_video") or mod is None:
            continue
        if getattr(mod, "make_client", None) is orig["make_client"]:
            mod.make_client = _no_client
        if getattr(mod, "configured", None) is orig["configured"]:
            mod.configured = _not_configured
    if "rea_video.pipeline" in sys.modules and sys.modules["rea_video.pipeline"].make_client is not _no_client:
        raise RuntimeError("rea_video.pipeline.make_client non sostituito")
    return cli


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cli = harden()
    rc = cli.main(argv)
    return int(rc or 0)


if __name__ == "__main__":
    sys.exit(main())
