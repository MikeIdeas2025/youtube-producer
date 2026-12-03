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
poi rea_video.cli.main(argv). rea-video resta il wheel originale, non modificato (vendor/rea-video/README.md).

Gira con -I -S (niente cartella dello script, PYTHONPATH né site): solo stdlib, nessun modulo del toolkit.
"""
from __future__ import annotations

import os
import socket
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
