"""Test di yt-reverse (lib/reverse.py) e del runner di rea-video (lib/rea_runner.py). Niente pytest: assert semplici.

Coprono: elenco dei sottocomandi (uguale a quello di bin/guard.sh), sottocomandi e opzioni vietate (anche abbreviate
e prima del sottocomando), URL e protocolli come input, -o e cartelle fuori dallo studio (vault e cartelle
sincronizzate compresi, qualunque sia HOME: home dell'account da pwd e, su Windows con finti shell32/ole32, da
SHGetKnownFolderPath; vault di YT_VAULT, di YT_CONFIG e dei config.yaml sotto le due home; maiuscole, NFD, firmlink,
.obsidian/; studio/tmp e rea-home; HOME spostata nel vault in un processo nuovo), link nella cartella, una -o per
video e tratto, VIDEO dentro -o, tiles -o che esce dal
pacchetto, sorgente del pacchetto con lo sha256 giusto, flag aggiunte dal wrapper, ambiente ripulito (nessuna chiave
arriva al processo di rea: interprete finto), .env e .pth estranei nella venv, report.html ripulito (anche un report
vero di rea, in tests/fixtures), tetto di 300 s e --clip, status in JSON, runner (pacchetto rea_video finto:
make_client e Gemini sostituiti, CSP rigida, rete e processi negati anche per percorso, .pth non letti con -S), hard
link verso una nota messi dove rea, i suoi ffmpeg e il wrapper scrivono (runner: sempre file nuovi; sandbox: nessun
file esistente aperto in scrittura), dentro un'altra sandbox (si parte solo se vault, cartelle deliverable e cartelle
sincronizzate non sono scrivibili: sandbox_check finto e vero, con sandbox-exec).
In fondo un test d'integrazione con rea-video vero, saltato se <YT_DATA>/venv-rea non c'è: decompose su un clip
sintetico fatto con ffmpeg lavfi, poi summary, review, apply-review e tiles, con una data dir temporanea che punta a
venv-rea e ai modelli veri (rea-home temporanea: sources.json vero non si tocca).

Tutto in cartelle temporanee (studio, config, data dir finte). Le chiavi finte vanno solo al pacchetto finto e
all'interprete finto, mai a rea vero.
Uso (venv del toolkit; YT_DATA = data dir del plugin o una data dir temporanea di install.sh --data):
  $YT_DATA/venv/bin/python plugins/youtube/scripts/yt/tests/test_reverse.py            # tutti
  $YT_DATA/venv/bin/python plugins/youtube/scripts/yt/tests/test_reverse.py clip       # solo i test col nome che contiene «clip»
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
YT = HERE.parent                                   # …/scripts/yt
LIB = YT / "lib"
TMP = Path(tempfile.mkdtemp(prefix="ytrev-test-")).resolve()
STUDIO = TMP / "studio"
for d in (STUDIO / "work", STUDIO / "cache", STUDIO / "data"):
    d.mkdir(parents=True, exist_ok=True)
REAL_DATA = os.environ.get("YT_DATA")              # data dir vera (per il test d'integrazione)
# isolamento: niente config.yaml dell'operatore, studio temporaneo
os.environ.update({"YT_STUDIO": str(STUDIO), "YT_CONFIG": str(TMP / "config.yaml"), "YT_VAULT": "",
                   "YT_CHANNELS_DIRS": str(TMP / "channels")})
if not REAL_DATA:
    os.environ["YT_DATA"] = str(TMP / "data-none")
sys.path.insert(0, str(LIB))

import reverse as RV  # noqa: E402
import ytcore  # noqa: E402

SECRETS = {"GEMINI_API_KEY": "dummy-gemini", "GOOGLE_API_KEY": "dummy-google", "REA_VLM_BASE_URL": "https://vlm.invalid/v1",
           "REA_VLM_API_KEY": "dummy-vlm", "REA_VLM_MODEL": "m", "REA_GEMINI_MODEL": "g", "CAPSULE_CINEMA_ROOT": "/x",
           "CAPSULE_CINEMA_PYTHON": "/x/py", "REA_VIDEO_ENGINE_ROUTES": "{}", "REA_CHROME": "/x/chrome",
           "HF_TOKEN": "dummy-hf", "HUGGINGFACE_HUB_TOKEN": "dummy-hf2", "PYTHONPATH": "/x", "OPENAI_API_KEY": "dummy"}


class Skip(Exception):
    pass


# ── Aiuti ───────────────────────────────────────────────────────────────────
@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


@contextlib.contextmanager
def env_vars(**kw):
    old = {k: os.environ.get(k) for k in kw}
    os.environ.update({k: str(v) for k, v in kw.items()})
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def call(argv: list[str]) -> tuple[int, dict | None, str]:
    """reverse.main(argv) → (exit, JSON di stdout o None, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = RV.main(argv)
    try:
        data = json.loads(out.getvalue()) if out.getvalue().strip() else None
    except ValueError:
        data = None
    return rc, data, err.getvalue()


def refused(argv: list[str], *needles: str, check: bool = False) -> str:
    """build_plan (e con check=True anche check_input) deve rifiutare argv con un messaggio che contiene needles."""
    try:
        plan = RV.build_plan(argv)
        if check:
            RV.check_input(plan)
    except RV.UsageError as exc:
        msg = str(exc)
        for n in needles:
            assert n in msg, (argv, n, msg)
        return msg
    raise AssertionError(f"non rifiutato: {argv}")


def package(name: str = "pkg", source: Path | None = None, real: bool = False) -> Path:
    """Pacchetto finto di decompose nello studio, col sorgente accanto (real: un video vero di 2 s con il suo
    sha256 della testa, per check_input)."""
    pkg = STUDIO / "cache" / "research" / "reverse" / name
    pkg.mkdir(parents=True, exist_ok=True)
    src = source or (pkg / "video.mp4")
    if source is None and not src.exists():
        if real:
            ffmpeg_lavfi(src, 2, audio=False)
        else:
            src.write_bytes(b"\0" * 16)
    head = RV.sha256_head(src) if real else "x" * 64
    (pkg / "breakdown.json").write_text(json.dumps({"source": {"path": src.name, "filename": src.name,
                                                               "sha256_head": head, "duration": 6.0}}))
    return pkg


def ffmpeg_lavfi(dst: Path, seconds: float, size: str = "320x180", rate: int = 25, audio: bool = True,
                 extra_v: str = "") -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ytcore.FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size={size}:rate={rate}:duration={seconds}{extra_v}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-g", str(rate * 2), "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd.append(str(dst))
    subprocess.run(cmd, check=True)
    return dst


def fake_venv(root: Path, script: str | None = None) -> Path:
    """Venv finta: bin/python è uno script che scrive argomenti e ambiente in root/dump/ (nessun rea)."""
    venv = root / "venv-rea"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True, exist_ok=True)
    dump = root / "dump"
    dump.mkdir(exist_ok=True)
    py = venv / "bin" / "python"
    py.write_text(script or f"#!/bin/sh\n/usr/bin/env > '{dump}/env.txt'\nprintf '%s\\n' \"$@\" > '{dump}/args.txt'\n"
                            f"printf '%s\\n' \"$TMPDIR\" > '{dump}/tmpdir.txt'\nexit 0\n")
    py.chmod(0o755)
    return venv


def fake_layout(root: Path, files_ok: bool = True):
    """reverse.py puntato su una data dir finta (venv, modelli, rea-home). La venv finta non ha rea_video: con
    files_ok il controllo dei file contro il wheel (rea_file_problems) passa; lo provano test_rea_files_match_wheel."""
    extra = {"rea_file_problems": lambda *a, **k: []} if files_ok else {}
    return patched(RV, DATA_DIR=root, VENV=root / "venv-rea", MODELS=root / "models" / "rea", REA_HOME=root / "rea-home",
                   **extra)


def tmpdir_of(root: Path) -> Path:
    """La cartella temporanea del lancio che l'interprete finto ha visto (TMPDIR)."""
    return Path((root / "dump" / "tmpdir.txt").read_text().strip())


# ── Allowlist e rifiuti ─────────────────────────────────────────────────────
def test_allowlist_matches_guard():
    text = (YT / "bin" / "guard.sh").read_text(encoding="utf-8")
    m = re.search(r"REVERSE_SUBCOMMANDS = \(([^)]*)\)", text)
    assert m, "REVERSE_SUBCOMMANDS non trovato in guard.sh"
    guard = set(re.findall(r'"([a-z-]+)"', m.group(1)))
    assert guard == set(RV.SUBCOMMANDS + RV.WRAPPER_COMMANDS), (guard, RV.SUBCOMMANDS)
    assert not set(RV.BLOCKED) & guard


def test_blocked_subcommands():
    blocked = ["plan", "models", "remake", "remake-plan", "remake-run", "assemble", "capsule", "capsule-draft",
               "code-remake", "drive", "compare", "eval", "prefs", "memory", "correct", "clean-paths", "pdf"]
    assert set(blocked) <= set(RV.BLOCKED), set(blocked) - set(RV.BLOCKED)
    for sub in blocked:
        refused([sub, "x"], "non consentito", sub)
    refused(["boh"], "sconosciuto", "boh")
    rc, data, err = call(["remake", "out"])
    assert rc == 2 and data and data["ok"] is False and "remake" in data["error"], (rc, data)
    assert "yt-reverse:" in err
    rc, data, _ = call([])
    assert rc == 2 and "manca il sottocomando" in data["error"]


def test_forbidden_flags_everywhere():
    video = TMP / "v.mp4"
    video.write_bytes(b"\0")
    out = str(STUDIO / "cache" / "research" / "reverse" / "f")
    for flag in RV.FORBIDDEN:
        refused(["decompose", str(video), "-o", out, flag], "vietata", flag)
        refused(["decompose", str(video), "-o", out, f"{flag}=x"], "vietata", flag)
        refused([flag, "decompose", str(video), "-o", out], "vietata", flag)
        refused(["survey", str(video), "-o", out, flag], "vietata")
        refused(["moments", out, flag], "vietata")
    for abbrev, full in (("--vl", "--vlm"), ("--env", "--env-file"), ("--eng", "--engine"), ("--met", "--meta"),
                         ("--max-v", "--max-vlm-shots"), ("--asr", "--asr-lang"), ("--env-f=x", "--env-file")):
        refused(["decompose", str(video), "-o", out, abbrev], "vietata", full)
        refused([abbrev, "decompose"], "vietata", full)
    refused(["decompose", str(video), "-o", out, "--max", "5"], "vietata", "--max-vlm-shots")  # prefisso di --max-vlm-shots
    pkg = package("max")
    plan = RV.build_plan(["tiles", str(pkg), "--max", "10"])                                  # in tiles --max è suo
    assert plan.argv[plan.argv.index("--max") + 1] == "10", plan.argv
    refused(["decompose", str(video), "-o", out, "--no-vlm"], "non consentita", "--no-vlm")   # la mette il wrapper
    refused(["decompose", str(video), "-o", out, "--no-asr"], "non consentita")
    refused(["decompose", str(video), "-o", out, "--foo"], "non consentita", "--foo")
    refused(["decompose", str(video), "-oX"], "non consentita")
    refused(["decompose", str(video), "-o", out, "--"], "«--»")
    refused(["-v", "decompose", str(video)], "prima del sottocomando")
    refused(["apply-review", out, "--by", "altro"], "argomenti non validi", "youtube:producer")
    refused(["decompose", str(video), "-o", out, "--lang", "it"], "argomenti non validi")
    refused(["decompose", str(video), "-o", out, "--workers", "99"], "argomenti non validi")
    refused(["status", "--json"], "non consentita")


def test_url_and_protocol_inputs():
    out = str(STUDIO / "cache" / "research" / "reverse" / "u")
    for bad in ("https://example.com/v.mp4", "http://x/y", "HTTPS://X/Y.MP4", "//host/share/v.mp4", "rtmp://h/live",
                "file:///tmp/v.mp4", "concat:a.mp4|b.mp4", "pipe:0", "tcp:h:9", "-", "subfile:,,start,0,end,0,,:x"):
        for sub in ("decompose", "survey", "stems"):
            refused([sub, bad, "-o", out])
        refused(["probe", bad])
    refused(["probe", str(TMP / "manca.mp4")], "non trovato")
    (TMP / "cartella").mkdir(exist_ok=True)
    refused(["probe", str(TMP / "cartella")], "non è un file")


def test_playlist_and_non_media_inputs():
    """Una playlist o un elenco locale che rimanda a URL non arriva a rea (i suoi ffmpeg sono fuori dall'hook)."""
    m3u8 = TMP / "lista.m3u8"
    m3u8.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nhttp://127.0.0.1:9/seg0.ts\n#EXT-X-ENDLIST\n")
    ffc = TMP / "elenco.ffconcat"
    ffc.write_text("ffconcat version 1.0\nfile http://127.0.0.1:9/x.mp4\n")
    txt = TMP / "note.txt"
    txt.write_text("non un video")
    out = str(STUDIO / "cache" / "research" / "reverse" / "pl")
    for f in (m3u8, ffc, txt):
        for argv in (["probe", str(f)], ["decompose", str(f), "-o", out], ["stems", str(f), "-o", out]):
            plan = RV.build_plan(argv)
            try:
                RV.check_input(plan)
                raise AssertionError(f"accettato: {argv}")
            except RV.UsageError as exc:
                assert "leggibile in locale" in str(exc) or "playlist" in str(exc), exc
    with fake_layout(TMP / "data-pl"):
        rc, data, _ = call(["probe", str(m3u8)])
    assert rc == 2 and data["ok"] is False, data


def test_out_and_dirs_inside_studio():
    video = TMP / "v2.mp4"
    video.write_bytes(b"\0")
    for sub in ("decompose", "survey", "stems"):
        refused([sub, str(video)], "-o CARTELLA è obbligatorio")
        refused([sub, str(video), "-o", str(TMP / "fuori")], "fuori da studio_dir")
        refused([sub, str(video), "-o", str(STUDIO)], "fuori da studio_dir")            # la radice dello studio no
        refused([sub, str(video), "-o", str(STUDIO / "cache" / ".." / ".." / "x")], "fuori da studio_dir")
        refused([sub, str(video), "-o", str(STUDIO / "work" / "ch" / "2026-12-02-ep" / "src" / "rev")], "src/")
    plan = RV.build_plan(["decompose", str(video), "-o", str(STUDIO / "work" / "ch" / "ep" / "reverse" / "a")])
    assert plan.out == (STUDIO / "work" / "ch" / "ep" / "reverse" / "a").resolve()
    outside = TMP / "pkg-fuori"
    outside.mkdir(exist_ok=True)
    (outside / "breakdown.json").write_text("{}")
    for sub in ("summary", "review", "apply-review", "moments", "frames", "videomd", "tiles"):
        refused([sub, str(outside)], "fuori da studio_dir")
    empty = STUDIO / "cache" / "research" / "reverse" / "vuota"
    empty.mkdir(parents=True, exist_ok=True)
    for sub in ("summary", "review", "apply-review", "moments", "frames", "videomd", "tiles"):
        refused([sub, str(empty)], "breakdown.json")
    RV.build_plan(["videomd", str(empty), "--check"])                                     # --check senza breakdown
    pkg = package()
    plan = RV.build_plan(["summary", str(pkg / "breakdown.json")])
    assert plan.argv == ["summary", str(pkg / "breakdown.json")]
    # mai nel vault né in cartelle sincronizzate, anche se sono dentro lo studio
    sync = STUDIO / "cache" / "x" / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents"
    with env_vars(YT_VAULT=STUDIO / "cache" / "vault"):
        refused(["stems", str(video), "-o", str(STUDIO / "cache" / "vault" / "rev")], "vault")
        refused(["decompose", str(video), "-o", str(sync / "rev")], "sincronizzata")
        sync_pkg = sync / "p"
        sync_pkg.mkdir(parents=True, exist_ok=True)
        (sync_pkg / "breakdown.json").write_text("{}")
        refused(["summary", str(sync_pkg)], "sincronizzata")


def test_nfc_paths_inside_studio():
    """«è» composta (NFC) o scomposta (NFD): stessa cartella su APFS, mai rifiutata come «fuori da studio_dir»."""
    import unicodedata
    video = TMP / "v-nfc.mp4"
    video.write_bytes(b"\0")
    accented = STUDIO / "cache" / "research" / "reverse" / "perch\u00e9 \u00e8 cos\u00ec"
    for form in ("NFC", "NFD"):
        plan = RV.build_plan(["decompose", str(video), "-o", unicodedata.normalize(form, str(accented))])
        assert RV._nfc(plan.out) == RV._nfc(accented.resolve()), plan.out
    with patched(RV, _studio=lambda: Path(unicodedata.normalize("NFD", str(STUDIO.resolve())))):
        RV.build_plan(["survey", str(video), "-o", unicodedata.normalize("NFC", str(accented))])


# ── Vault e cartelle sincronizzate, qualunque sia l'ambiente ────────────────
def test_account_home_posix_ignores_HOME():
    """account_home() viene dal database degli utenti, non da HOME; _homes() le tiene tutte e due."""
    if os.name == "nt":
        raise Skip("solo POSIX")
    import pwd
    real = Path(pwd.getpwuid(os.getuid()).pw_dir)
    fake = TMP / "home-finta"
    fake.mkdir(exist_ok=True)
    with env_vars(HOME=fake):
        assert RV.account_home() == real, RV.account_home()
        homes = RV._homes()
        assert Path(os.path.abspath(fake)) in homes and Path(os.path.abspath(real)) in homes, homes


class _FakeFn:
    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.fn(*args)


def test_account_home_windows_mocked():
    """Windows (con finti shell32/ole32): FOLDERID_Profile da SHGetKnownFolderPath, memoria liberata; se la chiamata
    fallisce USERPROFILE, poi Path.home(). Niente os.name finto: le funzioni di Windows si chiamano direttamente."""
    import ctypes

    def ok_call(guid_ref, flags, token, out_ref):
        g = guid_ref._obj
        assert (g.Data1, g.Data2, g.Data3) == (0x5E6C858F, 0x0E22, 0x4760), (hex(g.Data1), g.Data2, g.Data3)
        assert bytes(g.Data4) == bytes.fromhex("9AFEEA3317B67173") and flags == 0 and token is None
        out_ref._obj.value = "C:\\Users\\acct"
        return 0

    free = _FakeFn(lambda p: None)

    class Lib:
        def __init__(self, **fns):
            self.__dict__.update(fns)

    ok = Lib(shell32=Lib(SHGetKnownFolderPath=_FakeFn(ok_call)), ole32=Lib(CoTaskMemFree=free))
    assert RV._win_profile_dir(ok) == "C:\\Users\\acct"
    assert len(free.calls) == 1 and isinstance(free.calls[0][0], ctypes.c_wchar_p)
    fail = Lib(shell32=Lib(SHGetKnownFolderPath=_FakeFn(lambda *a: -2147024894)), ole32=Lib(CoTaskMemFree=free))
    assert RV._win_profile_dir(fail) is None and len(free.calls) == 2               # liberata anche se fallisce
    boom = Lib(shell32=Lib(SHGetKnownFolderPath=_FakeFn(lambda *a: 1 / 0)), ole32=Lib(CoTaskMemFree=free))
    assert RV._win_profile_dir(boom) is None
    assert str(RV._account_home_nt(ok, {"USERPROFILE": "C:\\Users\\finto"})) == "C:\\Users\\acct"   # USERPROFILE no
    assert str(RV._account_home_nt(fail, {"USERPROFILE": "C:\\Users\\u"})) == "C:\\Users\\u"
    assert RV._account_home_nt(fail, {}) == Path.home()
    if not hasattr(ctypes, "windll"):
        assert RV._win_profile_dir() is None                                       # fuori da Windows: nessuna chiamata


def _vault_setup(name: str):
    """Home di HOME e home dell'account finte dentro lo studio, ognuna col suo config.yaml, più YT_CONFIG e YT_VAULT:
    quattro vault diversi, tutti dentro lo studio (così -o è «dentro studio_dir» e conta solo il vault)."""
    base = STUDIO / "cache" / name
    hh, ha = base / "home-env", base / "home-acct"
    for h in (hh, ha):
        (h / ".config" / "youtube-producer").mkdir(parents=True, exist_ok=True)
    (hh / ".config" / "youtube-producer" / "config.yaml").write_text('vault_path: "~/v-home"\n')
    (ha / ".config" / "youtube-producer" / "config.yaml").write_text('vault_path: "$HOME/v-acct"\n')
    cfg = base / "altro.yaml"
    cfg.write_text(f'vault_path: "{base / "v-ytconfig"}"\n')
    return base, hh, ha, cfg


def test_refused_roots_union_of_homes_and_configs():
    video = TMP / "v-union.mp4"
    video.write_bytes(b"\0")
    base, hh, ha, cfg = _vault_setup("union")
    with env_vars(HOME=hh, YT_CONFIG=cfg, YT_VAULT=base / "v-env"), patched(RV, account_home=lambda: ha):
        roots = {(str(r), k) for r, k in RV.refused_roots()}
        for h in (hh, ha):
            for d in ("Library/Mobile Documents", "Library/CloudStorage"):
                assert (str(h / d), "sync") in roots, (h, d)
        # ~ e $HOME valgono per tutte e due le home, qualunque config.yaml li usi
        for v in (base / "v-env", base / "v-ytconfig", hh / "v-home", ha / "v-home", hh / "v-acct", ha / "v-acct"):
            assert (str(v), "vault") in roots, (v, sorted(roots))
            refused(["survey", str(video), "-o", str(v / "rev")], "vault")
        out = base / "libera" / "rev"
        assert RV.build_plan(["survey", str(video), "-o", str(out)]).out == out.resolve()


def test_vault_from_account_home_even_if_HOME_and_env_say_otherwise():
    """Il vault del config.yaml dell'account vale anche con HOME altrove, YT_CONFIG altrove e YT_VAULT vuota."""
    video = TMP / "v-acct.mp4"
    video.write_bytes(b"\0")
    base, hh, ha, cfg = _vault_setup("acct")
    elsewhere = TMP / "home-vuota"
    elsewhere.mkdir(exist_ok=True)
    with env_vars(HOME=elsewhere, YT_CONFIG=TMP / "nessuno.yaml", YT_VAULT=""), patched(RV, account_home=lambda: ha):
        refused(["decompose", str(video), "-o", str(ha / "v-acct" / "x")], "vault")
    bad = ha / ".config" / "youtube-producer" / "config.yaml"
    bad.write_text("vault_path: [non chiusa\n")
    with env_vars(HOME=elsewhere), patched(RV, account_home=lambda: ha):
        refused(["survey", str(video), "-o", str(base / "libera" / "y")], "illeggibile")    # non si sa dov'è: no


def test_sync_components_case_unicode_and_identity():
    """Library/Mobile Documents e Library/CloudStorage ovunque nel percorso, con maiuscole o forma Unicode diverse;
    la stessa cartella scritta per un altro percorso (firmlink di macOS) resta la stessa."""
    import unicodedata
    video = TMP / "v-sync.mp4"
    video.write_bytes(b"\0")
    for rel in ("a/library/mobile documents/b", "a/LIBRARY/CloudStorage/GoogleDrive-x/c", "Library/CloudStorage"):
        refused(["survey", str(video), "-o", str(STUDIO / "cache" / rel / "rev")], "sincronizzata")
    vault = STUDIO / "cache" / "Caff\u00e8 vault"
    vault.mkdir(parents=True, exist_ok=True)
    with env_vars(YT_VAULT=vault):
        for form in ("NFC", "NFD"):
            for text in (str(vault / "x"), str(vault / "x").upper().replace(str(STUDIO).upper(), str(STUDIO))):
                refused(["survey", str(video), "-o", unicodedata.normalize(form, text)], "vault")
    alias = Path("/System/Volumes/Data" + str(vault))
    if sys.platform == "darwin" and str(vault).startswith("/private/") and alias.is_dir():
        assert RV._in_root(alias / "x", vault) and RV._in_root(vault / "x", alias)
        assert not RV._in_root(alias.parent / "altro", vault)


def test_obsidian_vault_marker():
    """Una cartella con .obsidian/ è un vault anche se nessuna configurazione lo nomina."""
    video = TMP / "v-obs.mp4"
    video.write_bytes(b"\0")
    v = STUDIO / "cache" / "vault-non-configurato"
    (v / ".obsidian").mkdir(parents=True, exist_ok=True)
    refused(["stems", str(video), "-o", str(v / "Note" / "rev")], "Obsidian")
    pkg = v / "pkg"
    pkg.mkdir(exist_ok=True)
    (pkg / "breakdown.json").write_text("{}")
    refused(["summary", str(pkg)], "Obsidian")


def test_studio_tmp_rea_home_and_models_checked():
    """probe non ha -o ma scrive in <studio>/tmp; rea scrive in rea-home: mai nel vault (exit 2 prima di partire)."""
    video = ffmpeg_lavfi(TMP / "v-roots.mp4", 1, audio=False)
    vault = TMP / "roots-vault"
    vault.mkdir(exist_ok=True)
    with env_vars(YT_VAULT=vault):
        with patched(RV, _studio=lambda: vault / "studio"):
            rc, data, err = call(["probe", str(video)])
            assert rc == 2 and "studio_dir" in data["error"] and "vault" in data["error"], (rc, data)
        root = vault / "data"
        with fake_layout(root):
            rc, data, err = call(["probe", str(video)])
            assert rc == 2 and "rea-home" in data["error"], (rc, data)
    assert not (vault / "studio").exists() and not (vault / "data").exists()        # niente creato


def test_home_moved_into_vault_end_to_end():
    """HOME=<vault che il config.yaml dell'account nomina>, senza YT_STUDIO, YT_CONFIG né YT_VAULT: lo studio di default
    finisce nel vault (HOME/youtube-studio) e yt-reverse rifiuta, senza creare niente. Processo nuovo con l'ambiente
    vero; l'unica cosa finta è account_home() (la home dell'account vera non si tocca)."""
    acct = TMP / "acct-e2e"
    vault = acct / "Il mio vault"
    (vault / "Note").mkdir(parents=True, exist_ok=True)
    (acct / ".config" / "youtube-producer").mkdir(parents=True, exist_ok=True)
    (acct / ".config" / "youtube-producer" / "config.yaml").write_text(f'vault_path: "{vault}"\n')
    clip = ffmpeg_lavfi(TMP / "e2e-clip.mp4", 1, audio=False)
    before = sorted(p.relative_to(vault) for p in vault.rglob("*"))
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "TMPDIR", "LANG", "YT_DATA")}
    env["HOME"] = str(vault)
    launcher = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import reverse as R; "
                "R.account_home = lambda: Path(sys.argv[2]); sys.exit(R.main(sys.argv[3:]))")
    out = vault / "youtube-studio" / "cache" / "research" / "reverse" / "x"
    for args in (["survey", str(clip), "-o", str(out)], ["stems", str(clip), "-o", str(out)], ["probe", str(clip)]):
        p = subprocess.run([sys.executable, "-B", "-c", launcher, str(LIB), str(acct), *args], capture_output=True,
                           text=True, env=env, timeout=120)
        assert p.returncode == 2 and "vault" in p.stdout, (args[0], p.returncode, p.stdout, p.stderr[-500:])
    assert sorted(p.relative_to(vault) for p in vault.rglob("*")) == before, "scritto qualcosa nel vault"


def test_package_source_must_be_local_file():
    pkg = package("src-sparito")
    (pkg / "video.mp4").unlink()
    for sub in ("tiles", "moments", "frames"):
        refused([sub, str(pkg)], "non si trova", check=True)
    for sub in ("review", "apply-review", "summary", "videomd"):       # il sorgente non serve: passano
        RV.check_input(RV.build_plan([sub, str(pkg)]))
    (pkg / "breakdown.json").write_text(json.dumps({"source": {"path": "https://x/v.mp4"}}))
    refused(["tiles", str(pkg)], "non è un file locale", check=True)
    refused(["review", str(pkg)], "non è un file locale", check=True)
    # sorgente altrove, ricordato da rea in <rea-home>/sources.json (come fa util._remember_source)
    elsewhere = ffmpeg_lavfi(TMP / "altrove" / "orig.mp4", 2, audio=False)
    head = RV.sha256_head(elsewhere)
    (pkg / "breakdown.json").write_text(json.dumps({"source": {"path": "orig.mp4", "filename": "orig.mp4",
                                                               "sha256_head": head}}))
    fake = TMP / "data-src"
    (fake / "rea-home").mkdir(parents=True, exist_ok=True)
    (fake / "rea-home" / "sources.json").write_text(json.dumps({head: str(elsewhere)}))
    with fake_layout(fake):
        assert RV.package_source(pkg, "tiles") == elsewhere
        RV.check_input(RV.build_plan(["moments", str(pkg)]))
        # un altro video allo stesso posto (stesso nome, contenuto diverso): rea lo leggerebbe senza dirlo
        ffmpeg_lavfi(elsewhere, 3, audio=False)
        for sub in ("tiles", "moments", "frames", "review", "apply-review"):
            refused([sub, str(pkg)], "sha256", check=True)
    # il primo candidato che esiste è quello che apre rea: se è sbagliato non si passa al successivo
    pkg2 = package("src-primo")
    (pkg2 / "video.mp4").unlink()
    ffmpeg_lavfi(pkg2 / "orig.mp4", 2, audio=False)                     # sbagliato, ma rea lo troverebbe per primo
    good = ffmpeg_lavfi(pkg2.parent / "orig.mp4", 2, size="64x36", audio=False)
    (pkg2 / "breakdown.json").write_text(json.dumps({"source": {"path": "orig.mp4", "filename": "orig.mp4",
                                                                "sha256_head": RV.sha256_head(good)}}))
    with fake_layout(TMP / "data-src-2"):
        refused(["tiles", str(pkg2)], "sha256", check=True)
    # una playlist con il nome del video, accanto al pacchetto: mai a rea, nemmeno da tiles
    pkg3 = package("src-playlist")
    (pkg3 / "video.mp4").write_text("#EXTM3U\n#EXTINF:2,\nhttp://127.0.0.1:9/seg0.ts\n#EXT-X-ENDLIST\n")
    (pkg3 / "breakdown.json").write_text(json.dumps({"source": {"path": "video.mp4", "filename": "video.mp4",
                                                                "sha256_head": RV.sha256_head(pkg3 / "video.mp4")}}))
    with fake_layout(TMP / "data-src-3"):
        refused(["tiles", str(pkg3)], "", check=True)
        refused(["apply-review", str(pkg3)], "", check=True)


def test_tiles_out_stays_in_package():
    pkg = package("tiles")
    plan = RV.build_plan(["tiles", str(pkg), "--start", "1", "--end", "2.5", "--every", "0.2", "-o", "check_3.jpg"])
    o = plan.argv[plan.argv.index("-o") + 1]
    assert o == str(pkg.resolve() / "check_3.jpg"), o
    cwd = os.getcwd()
    try:
        os.chdir(pkg)                     # come lo zoom_cmd di review: `tiles . … -o check_ID.jpg` dalla cartella
        plan = RV.build_plan(["tiles", ".", "--start", "0", "-o", "moments/look/zoom/z.jpg", "--focus", "0.1,0.1,0.5,0.5",
                              "--grid"])
        assert plan.argv[1] == str(pkg.resolve()) and plan.argv[plan.argv.index("-o") + 1].endswith("moments/look/zoom/z.jpg")
        assert "--grid" in plan.argv and "--focus" in plan.argv
    finally:
        os.chdir(cwd)
    refused(["tiles", str(pkg), "-o", "../fuori.jpg"], "dentro il pacchetto")
    refused(["tiles", str(pkg), "-o", str(TMP / "fuori.jpg")], "dentro il pacchetto")
    refused(["tiles", str(pkg), "-o", "x.txt"], ".jpg")
    refused(["tiles", str(pkg), "--focus", "1;rm"], "--focus")
    video = TMP / "v3.mp4"
    video.write_bytes(b"\0")
    refused(["tiles", str(video)], "")                # solo un pacchetto, mai un file video


def test_wrapper_flags():
    video = TMP / "v4.mp4"
    video.write_bytes(b"\0")
    out = STUDIO / "cache" / "research" / "reverse" / "flags"
    p = RV.build_plan(["decompose", str(video), "-o", str(out)])
    a = p.argv
    assert a[:4] == ["decompose", str(video), "-o", str(out.resolve())], a
    for f in ("--no-vlm", "--no-asr", "--no-speakers"):
        assert f in a, (f, a)
    assert a[a.index("--lang") + 1] == "en" and a[a.index("--ocr-lang") + 1] == "en"
    assert set(p.needs_models) == {"face_detection_yunet_2023mar.onnx", "UVR-MDX-NET-Inst_HQ_3.onnx",
                                   "bandit-v2-multi.onnx", "en_PP-OCRv4_rec_mobile.onnx"}, p.needs_models
    p = RV.build_plan(["decompose", str(video), "-o", str(out), "--lang", "zh", "--ocr-lang", "zh", "--no-stems",
                       "--no-moments", "--no-packaging", "--workers", "2"])
    a = p.argv
    assert a[a.index("--lang") + 1] == "zh" and a[a.index("--ocr-lang") + 1] == "zh" and p.lang == "zh"
    assert {"--no-stems", "--no-moments", "--no-packaging"} <= set(a) and a[a.index("--workers") + 1] == "2"
    assert p.needs_models == ["face_detection_yunet_2023mar.onnx"], p.needs_models
    p = RV.build_plan(["survey", str(video), "-o", str(out), "--no-detail"])
    assert "--no-vlm" in p.argv and "--no-detail" in p.argv and "--no-asr" not in p.argv
    pkg = package("flags-pkg")
    p = RV.build_plan(["moments", str(pkg), "--redo"])
    assert p.argv == ["moments", str(pkg.resolve()), "--no-vlm", "--redo"], p.argv
    p = RV.build_plan(["apply-review", str(pkg)])
    assert p.argv[-2:] == ["--by", "youtube:producer"], p.argv
    p = RV.build_plan(["apply-review", str(pkg), "--by", "youtube:producer"])          # il suggerimento di rea
    assert p.argv.count("--by") == 1 and p.argv[-2:] == ["--by", "youtube:producer"], p.argv
    (pkg / "risposte.json").write_text("{}")
    p = RV.build_plan(["apply-review", str(pkg), str(pkg / "risposte.json"), "--lang", "en"])
    assert p.argv == ["apply-review", str(pkg.resolve()), str((pkg / "risposte.json").resolve()), "--by",
                      "youtube:producer", "--lang", "en"], p.argv
    (TMP / "risposte.json").write_text("{}")
    refused(["apply-review", str(pkg), str(TMP / "risposte.json")], "nel pacchetto")
    p = RV.build_plan(["probe", str(video), "--tags"])
    assert p.argv == ["probe", str(video), "--tags"] and p.out is None
    assert RV.build_plan(["--help"]).help and RV.build_plan(["decompose", "-h"]).help


def test_runner_command_flags():
    cmd = RV.runner_command(["probe", "x"])
    assert cmd[1:6] == ["-I", "-S", "-B", "-X", "utf8"] and cmd[6] == str(RV.RUNNER) and cmd[-2:] == ["probe", "x"], cmd
    cmd = RV.runner_command(["probe", "x"], Path("/t/pyc"))
    assert cmd[1:8] == ["-I", "-S", "-B", "-X", "utf8", "-X", "pycache_prefix=/t/pyc"] and cmd[8] == str(RV.RUNNER), cmd
    assert RV.venv_python(Path("/v")) == Path("/v/bin/python")


# ── Ambiente ripulito ───────────────────────────────────────────────────────
def test_env_scrubbing():
    tmp = TMP / "envtmp"
    tmp.mkdir(exist_ok=True)
    with env_vars(**SECRETS):
        env = RV.rea_env(tmp, "en")
    assert not set(SECRETS) & set(env), set(SECRETS) & set(env)
    allowed = {"PATH", "HOME", "TMPDIR", "TEMP", "TMP", "REA_VIDEO_HOME", "REA_VIDEO_MODELS", "REA_VIDEO_LANG",
               "ORT_DISABLE_TELEMETRY", "PYTHONUTF8", "YT_REVERSE_TOOLS"}
    assert set(env) == allowed, set(env) ^ allowed
    assert env["ORT_DISABLE_TELEMETRY"] == "1" and env["PYTHONUTF8"] == "1" and env["TMPDIR"] == str(tmp)
    with env_vars(HOME=TMP / "home-chiamante"):
        assert RV.rea_env(tmp, "en")["HOME"] == str(tmp)          # mai la home di chi lancia: la cartella del lancio
    first = env["PATH"].split(os.pathsep)[0]
    assert first == str(Path(ytcore.FFMPEG).parent), (first, ytcore.FFMPEG)
    assert "/usr/sbin" in env["PATH"].split(os.pathsep)
    assert env["REA_VIDEO_HOME"] == str(RV.REA_HOME) and env["REA_VIDEO_MODELS"] == str(RV.MODELS)
    tools = env["YT_REVERSE_TOOLS"].split(os.pathsep)
    assert tools == [os.path.realpath(ytcore.which(ytcore.FFMPEG)), os.path.realpath(ytcore.which(ytcore.FFPROBE))], tools


def test_env_reaches_runner_scrubbed():
    """Fino al processo: l'interprete finto della venv scrive l'ambiente che riceve."""
    root = TMP / "data-fake-env"
    fake_venv(root)
    video = ffmpeg_lavfi(TMP / "v5.mp4", 1, audio=False)       # probe controlla prima che sia un file multimediale
    with fake_layout(root), env_vars(**SECRETS):
        rc, _, err = call(["probe", str(video)])
    assert rc == 0, err
    got = dict(line.split("=", 1) for line in (root / "dump" / "env.txt").read_text().splitlines() if "=" in line)
    leaked = set(SECRETS) & set(got)
    assert not leaked, leaked
    assert got.get("ORT_DISABLE_TELEMETRY") == "1" and got.get("REA_VIDEO_HOME") == str(root / "rea-home")
    args = (root / "dump" / "args.txt").read_text().splitlines()
    assert args[:5] == ["-I", "-S", "-B", "-X", "utf8"] and args[5] == "-X" and args[7] == str(RV.RUNNER), args
    assert args[8:] == ["probe", str(video)], args
    pyc = Path(args[6].split("=", 1)[1])                       # -X pycache_prefix=<cartella del lancio>/pyc
    assert args[6].startswith("pycache_prefix=") and pyc.parent == tmpdir_of(root), (args[6], tmpdir_of(root))
    tmpdir = Path((root / "dump" / "tmpdir.txt").read_text().strip())
    assert tmpdir.is_relative_to(STUDIO / "tmp") and not tmpdir.exists(), tmpdir      # temporanea, poi tolta
    assert got.get("HOME") == str(tmpdir), (got.get("HOME"), tmpdir)                   # HOME di rea = stessa cartella


def test_site_env_and_not_installed():
    root = TMP / "data-dotenv"
    venv = fake_venv(root)
    (venv / "lib" / "python3.12" / "site-packages" / ".env").write_text("GEMINI_API_KEY=dummy\n")
    video = ffmpeg_lavfi(TMP / "v6.mp4", 1, audio=False)
    with fake_layout(root):
        rc, data, _ = call(["probe", str(video)])
    assert rc == 3 and ".env" in data["error"], (rc, data)
    assert not (root / "dump" / "args.txt").exists()
    with fake_layout(TMP / "data-vuota"):
        rc, data, _ = call(["probe", str(video)])
        assert rc == 3 and "non installato" in data["error"] and data["hint"] == RV.INSTALL_HINT, data
        rc, data, _ = call(["status"])
        assert rc == 0 and data["ok"] is True and data["installed"] is False and data["ready"] is False, data
        assert data["rea_commit"] == "8fbe4145c2f18c60c03484b3fa7020e956be9e10" and "--with-reverse" in data["hint"]
        assert data["wheel_vendored"] == "ok" and data["models_ok"] is False
        assert {m["status"] for m in data["models"]} == {"mancante"}
        assert data["problems"] and "non installato" in data["problems"][0], data["problems"]   # ready false → perché
        assert "youtube:setup" in data["hint"] and "l'agente non installa" in data["hint"]


def test_site_hooks_refused():
    """Un .pth o un sitecustomize nella venv di rea (gira prima dell'hook del runner se il modulo site è attivo):
    yt-reverse non parte e status lo dice. _virtualenv.pth di uv è ammesso."""
    video = ffmpeg_lavfi(TMP / "v-pth.mp4", 1, audio=False)
    for name, text in (("zz_evil.pth", "import os\n"), ("sitecustomize.py", "x = 1\n")):
        root = TMP / f"data-hook-{name.split('.')[0]}"
        venv = fake_venv(root)
        sp = venv / "lib" / "python3.12" / "site-packages"
        (sp / "_virtualenv.pth").write_text("import _virtualenv\n")
        assert RV.site_hooks(venv) == [], RV.site_hooks(venv)
        (sp / name).write_text(text)
        with fake_layout(root):
            rc, data, _ = call(["probe", str(video)])
            assert rc == 3 and "codice di avvio" in data["error"] and name in data["error"], (rc, data)
            st = RV.rea_status(deep=False)
            assert not st["ready"] and any("codice di avvio" in p for p in st["problems"]), st["problems"]
        assert not (root / "dump" / "args.txt").exists()


def test_models_required_before_decompose():
    root = TMP / "data-nomodels"
    fake_venv(root)
    video = ffmpeg_lavfi(TMP / "short.mp4", 2, audio=False)
    out = STUDIO / "cache" / "research" / "reverse" / "nomodels"
    with fake_layout(root):
        rc, data, _ = call(["decompose", str(video), "-o", str(out)])
        assert rc == 3 and "modelli" in data["error"] and "bandit-v2-multi.onnx" in data["error"], data
        rc, _, err = call(["decompose", str(video), "-o", str(out), "--no-stems", "--no-ocr"])
        assert rc == 3 and "face_detection" in err, err
    assert not (root / "dump" / "args.txt").exists()


def test_status_installed_fake():
    """status e rea_status con la venv finta: pin e modelli controllati, problemi elencati."""
    root = TMP / "data-status"
    fake_venv(root, "#!/bin/sh\necho '{\"python\": \"3.12.9\", \"rea-video\": \"0.1.0\", \"onnxruntime\": \"1.32.0\", "
                    "\"opencv-python-headless\": \"4.14.0.94\", \"opencv-python\": \"5.1.0\", \"rapidocr-onnxruntime\": "
                    "\"1.4.4\", \"numpy\": \"2.5.5\", \"cv2\": \"5.1.0\", \"rapidocr_import\": true}'\n")
    pins = RV.load_pins()
    with fake_layout(root):
        st = RV.rea_status(deep=True)
    assert st["installed"] and not st["ready"], st
    text = " | ".join(st["problems"])
    for needle in ("modelli:", "non allineata", "opencv-python installato", "cv2 5.1.0"):
        assert needle in text, (needle, text)
    # modelli giusti (file finti con lo SHA256 del pin non si fanno: qui solo dimensione e stato «sha256 diverso»)
    models = root / "models" / "rea"
    models.mkdir(parents=True, exist_ok=True)
    m0 = pins["models"][2]                                     # il più piccolo (yunet, 232 KB)
    (models / m0["file"]).write_bytes(b"\0" * m0["bytes"])
    rows = {r["file"]: r["status"] for r in RV.model_status(pins, models)}
    assert rows[m0["file"]] == "sha256 diverso" and rows[pins["models"][0]["file"]] == "mancante", rows


# ── report.html ─────────────────────────────────────────────────────────────
WATERMARK = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='520'%3E%3Ctext%3EREA-VIDEO"
             "%3C/text%3E%3C/svg%3E\")")
REPORT = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'">
<meta http-equiv="refresh" content="0;url=https://evil.example/">
<title>Breakdown</title><style>:root{{--wm:{WATERMARK}}} .a{{background:url(https://evil.example/a.png)}}
.b{{background-image:url( 'HTTPS://evil.example/b.png' )}} @import "https://evil.example/c.css";
.c{{background:image-set("//evil.example/d.png" 1x)}} .d{{background:url(\\68 ttps://evil.example/e.png)}}
.e{{background:url(shots/local.jpg)}} /* url(https://in-a-comment.example) */</style></head><body>
<div class='wm' aria-hidden='true'></div><a class='logo' href='https://github.com/JuneYaooo/rea-video'>REA-VIDEO</a>
<img src="shots/shot_001.jpg" alt="ok"><img src="https://evil.example/x.png" alt="x"><img src='//evil.example/y.png'>
<img src=https://evil.example/z.png><img SRC="&#104;ttps://evil.example/w.png">
<img srcset="shots/a.jpg 1x, https://evil.example/b.jpg 2x" src="shots/a.jpg">
<video poster="http://evil.example/p.jpg"></video><audio controls src="sfx/sfx_01.wav"></audio>
<div style="background:url('https://evil.example/s.png')">s</div><link rel="stylesheet" href="https://evil.example/l.css">
<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/i.png"/></svg>
<p>https://evil.example/plain-text stays as text</p></body></html>"""


def test_sanitize_report_synthetic():
    new, removed, added = RV.sanitize_html(REPORT)
    assert added and new.count(RV.CSP) == 1, "CSP"
    assert "evil.example" not in re.sub(r"<p>.*?</p>", "", new), [m.start() for m in re.finditer("evil", new)]
    assert "https://evil.example/plain-text" in new                      # il testo resta testo
    assert WATERMARK in new and 'href=\'https://github.com/JuneYaooo/rea-video\'' in new  # filigrana e link restano
    assert "script-src 'none'" in new                                    # la CSP di rea resta
    for keep in ('src="shots/shot_001.jpg"', 'src="sfx/sfx_01.wav"', "url(shots/local.jpg)", "shots/a.jpg 1x",
                 'xmlns="http://www.w3.org/2000/svg"'):
        assert keep in new, keep
    assert "http-equiv=\"refresh\"" not in new
    assert removed >= 14, removed
    again, removed2, added2 = RV.sanitize_html(new)
    assert again == new and removed2 == 0 and not added2                 # idempotente
    p = TMP / "report.html"
    p.write_text(REPORT, encoding="utf-8")
    res = RV.sanitize_report(p)
    assert res["remote_removed"] == removed and res["csp_added"] and p.read_text(encoding="utf-8") == new
    assert RV.sanitize_report(TMP / "manca.html") is None
    # CSP già messa da rea_runner (davanti a quella di rea): niente seconda meta
    pre = REPORT.replace("content=\"script-src 'none'; object-src 'none'\"", f"content=\"{RV.CSP}; script-src 'none'\"")
    new2, _, added2 = RV.sanitize_html(pre)
    assert not added2 and new2.count("Content-Security-Policy") == 1, new2[:400]
    # report.html come symlink: non si segue (no_links lo rifiuta prima; qui la seconda rete)
    target = TMP / "fuori.html"
    target.write_text(REPORT, encoding="utf-8")
    link = TMP / "link-report.html"
    link.symlink_to(target)
    assert RV.sanitize_report(link) is None and target.read_text(encoding="utf-8") == REPORT


# ── Tetto di 300 s e --clip ─────────────────────────────────────────────────
def test_parse_clip():
    assert RV.parse_clip("0-90") == (0.0, 90.0)
    assert RV.parse_clip("1:05-2:30") == (65.0, 150.0)
    assert RV.parse_clip(" 10.5 - 20 ") == (10.5, 20.0)
    assert RV.parse_clip("1:00:00-1:01:00") == (3600.0, 3660.0)
    assert RV.parse_clip("4:50-5:15") == (290.0, 315.0)
    for bad in ("abc", "90-30", "10", "0-301", "1:00-7:00", "-5-10", "a-b", "4:61-5:00", "1:2:3:4-1:2:3:5",
                "0-0.01", "0-0.5", "1.5:00-2:00"):
        try:
            RV.parse_clip(bad)
        except RV.UsageError:
            continue
        raise AssertionError(f"--clip {bad} accettato")
    video = TMP / "v-clip.mp4"
    video.write_bytes(b"\0")
    out = str(STUDIO / "cache" / "research" / "reverse" / "neg")
    refused(["decompose", str(video), "-o", out, "--clip", "-5-10"], "negativo")
    refused(["survey", str(video), "-o", out, "--clip=-5-10"], "negativo")


def test_length_cap_and_clip():
    long_v = ffmpeg_lavfi(TMP / "lungo.mp4", 301, size="64x36", rate=2, audio=False)
    out = STUDIO / "cache" / "research" / "reverse" / "lungo"
    plan = RV.build_plan(["decompose", str(long_v), "-o", str(out)])
    try:
        RV.check_input(plan)
        raise AssertionError("video di 301 s accettato senza --clip")
    except RV.UsageError as exc:
        assert "300 s" in str(exc) and "--clip" in str(exc), exc
    for sub in ("survey", "stems"):                                  # stesso tetto per survey e stems
        refused([sub, str(long_v), "-o", str(out)], "300 s", check=True)
    plan = RV.build_plan(["decompose", str(long_v), "-o", str(out), "--clip", "290-400"])
    try:
        RV.build_plan(["decompose", str(long_v), "-o", str(out), "--clip", "0-301"])
        raise AssertionError("--clip di 301 s accettato")
    except RV.UsageError:
        pass
    plan = RV.build_plan(["decompose", str(long_v), "-o", str(out), "--clip", "500-520"])
    try:
        RV.check_input(plan)
        raise AssertionError("--clip oltre la fine accettato")
    except RV.UsageError as exc:
        assert "dura" in str(exc)
    plan = RV.build_plan(["decompose", str(long_v), "-o", str(out), "--clip", "290-400"])
    RV.check_input(plan)
    assert plan.clip[0] == 290 and abs(plan.clip[1] - 301) < 0.6, plan.clip
    # main(): il rifiuto arriva prima del controllo del setup (exit 2 anche senza rea installato)
    with fake_layout(TMP / "data-vuota2"):
        rc, data, _ = call(["decompose", str(long_v), "-o", str(out)])
    assert rc == 2 and "300 s" in data["error"], data


def test_cut_clip_copy_and_reencode():
    src = ffmpeg_lavfi(TMP / "taglio.mp4", 12)
    out = STUDIO / "cache" / "research" / "reverse" / "taglio"
    clip, meta = RV.cut_clip(src, out, 0.0, 5.0)
    assert clip == out / "_clip.mp4" and meta["mode"] == "copia dei flussi", meta
    assert abs(RV.media_seconds(clip) - 5.0) < 0.3, RV.media_seconds(clip)
    m1 = clip.stat().st_mtime_ns
    clip2, meta2 = RV.cut_clip(src, out, 0.0, 5.0)                 # stesso tratto: riuso
    assert clip2.stat().st_mtime_ns == m1 and meta2["mode"] == meta["mode"]
    clip3, meta3 = RV.cut_clip(src, out, 3.0, 7.5)                 # parte da 3 s: ricodifica, taglio preciso
    assert meta3["mode"].startswith("ricodifica") and meta3["start"] == 3.0, meta3
    assert abs(RV.media_seconds(clip3) - 4.5) < 0.3, RV.media_seconds(clip3)
    j = json.loads((out / "_clip.json").read_text())
    assert j["source"] == src.name and j["end"] == 7.5            # solo il nome: niente percorso del Mac nel pacchetto
    assert str(TMP) not in (out / "_clip.json").read_text()
    assert not (out / "_clip.tmp.mp4").exists()
    # un symlink messo al posto del file temporaneo non viene seguito (l'originale resta com'era)
    orig = ffmpeg_lavfi(TMP / "originale.mp4", 6)
    before = orig.read_bytes()
    (out / "_clip.tmp.mp4").symlink_to(orig)
    RV.cut_clip(src, out, 0.0, 3.0)
    assert orig.read_bytes() == before and not (out / "_clip.tmp.mp4").exists()


def test_clip_reaches_runner():
    """--clip: il runner riceve CARTELLA/_clip.mp4 al posto del video (interprete finto)."""
    root = TMP / "data-fake-clip"
    fake_venv(root)
    models = root / "models" / "rea"
    models.mkdir(parents=True, exist_ok=True)
    src = ffmpeg_lavfi(TMP / "perclip.mp4", 8)
    out = STUDIO / "cache" / "research" / "reverse" / "perclip"
    with fake_layout(root), patched(RV, model_status=lambda *a, **k: []):
        rc, _, err = call(["decompose", str(src), "-o", str(out), "--clip", "0-4", "--no-stems", "--no-ocr"])
    assert rc == 0, err
    args = (root / "dump" / "args.txt").read_text().splitlines()
    assert args[8:12] == ["decompose", str(out.resolve() / "_clip.mp4"), "-o", str(out.resolve())], args
    marker = json.loads((out / RV.MARKER).read_text())
    assert marker["clip"] == [0.0, 4.0] and marker["source"] == src.name and str(TMP) not in json.dumps(marker)
    with fake_layout(root), patched(RV, model_status=lambda *a, **k: []):
        rc, _, err = call(["survey", str(src), "-o", str(out), "--clip", "0-4"])              # stessa cartella, stesso tratto
        assert rc == 0, err
        rc, data, _ = call(["decompose", str(src), "-o", str(out), "--clip", "2-6", "--no-stems", "--no-ocr"])
        assert rc == 2 and "altro tratto" in data["error"] and "cartella nuova" in data["error"], data
        rc, data, _ = call(["decompose", str(src), "-o", str(out), "--no-stems", "--no-ocr"])   # tutto il file
        assert rc == 2 and "altro tratto" in data["error"], data
        other = ffmpeg_lavfi(TMP / "altro.mp4", 8, size="64x36")
        rc, data, _ = call(["decompose", str(other), "-o", str(out), "--clip", "0-4", "--no-stems", "--no-ocr"])
        assert rc == 2 and "altro video" in data["error"], data
        rc, data, _ = call(["decompose", str(out / "_clip.mp4"), "-o", str(out), "--clip", "0-2"])  # VIDEO dentro -o
        assert rc == 2 and "dentro -o" in data["error"], data
    # cartella usata da rea senza il segno del wrapper: non si sa per cosa, si rifiuta
    used = STUDIO / "cache" / "research" / "reverse" / "senza-segno"
    (used / "survey").mkdir(parents=True, exist_ok=True)
    refused(["survey", str(src), "-o", str(used), "--clip", "0-4"], "senza il segno", check=True)


def test_links_in_out_refused():
    """Symlink e hard link nella cartella in cui rea scrive (stems/, report.html, _clip.tmp.mp4…): rifiutati."""
    src = ffmpeg_lavfi(TMP / "link-src.mp4", 3)
    master = ffmpeg_lavfi(STUDIO / "work" / "ch" / "ep" / "src" / "master.mp4", 2)
    base = STUDIO / "work" / "ch" / "ep" / "reverse"
    out = base / "link1"
    out.mkdir(parents=True, exist_ok=True)
    (out / "_clip.tmp.mp4").symlink_to(Path("../../src/master.mp4"))
    refused(["survey", str(src), "-o", str(out), "--clip", "0-2"], "symlink", check=True)
    out2 = base / "link2"
    out2.mkdir(parents=True, exist_ok=True)
    vault = TMP / "vault-finto" / "Archivio"
    vault.mkdir(parents=True, exist_ok=True)
    (out2 / "stems").symlink_to(vault, target_is_directory=True)
    refused(["stems", str(src), "-o", str(out2)], "symlink", check=True)
    out3 = base / "link3"
    out3.mkdir(parents=True, exist_ok=True)
    os.link(master, out3 / "report.html")
    refused(["decompose", str(src), "-o", str(out3)], "hard link", check=True)
    pkg = package("link-pkg", real=True)
    (pkg / "report.html").symlink_to(master)
    for sub in ("apply-review", "moments", "summary"):
        refused([sub, str(pkg)], "symlink", check=True)


# ── Runner (pacchetto rea_video finto) ──────────────────────────────────────
FAKE_PKG = {
    "__init__.py": '__version__ = "0.0-fake"\n',
    "vlm.py": 'def make_client(cache_dir=None):\n    return "REAL-CLIENT"\n',
    "gemini.py": 'def configured():\n    return True\n',
    "pipeline.py": "from .vlm import make_client\nfrom . import gemini\n",
    "report.py": "_CSP = \"script-src 'none'; base-uri 'none'\"\n",
    "cli.py": r'''
import json, os, socket, subprocess, sys
CALLED = []
def _env(args):
    CALLED.append("env")
def main(argv=None):
    _env(argv)
    from . import pipeline, vlm, gemini, report
    out = {"argv": argv, "pipeline_client": pipeline.make_client(None), "vlm_client": vlm.make_client(None),
           "csp": report._CSP, "path": sys.path,
           "gemini": gemini.configured(), "env_loaded": bool(CALLED),
           "keys": sorted(k for k in os.environ if k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "REA_VLM_API_KEY", "HF_TOKEN",
                                                       "CAPSULE_CINEMA_ROOT", "REA_CHROME")),
           "ort": os.environ.get("ORT_DISABLE_TELEMETRY")}
    def attempt(name, f):
        try:
            f()
            out[name] = "passa"
        except PermissionError as e:
            out[name] = "negato" if "yt-reverse" in str(e) else f"altro: {e}"
        except Exception as e:
            out[name] = f"{type(e).__name__}"
    attempt("dns", lambda: socket.getaddrinfo("example.com", 443))
    attempt("connect", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("127.0.0.1", 9)))
    attempt("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9)))
    attempt("urllib", lambda: __import__("urllib.request").request.urlopen("http://127.0.0.1:9/", timeout=1))
    attempt("unix", lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).connect("/nonexistent/yt.sock"))
    attempt("curl", lambda: subprocess.run(["curl", "--version"], capture_output=True))
    attempt("sh", lambda: subprocess.run("echo x", shell=True, capture_output=True))
    attempt("system", lambda: os.system("true"))
    attempt("ffprobe", lambda: subprocess.run(["ffprobe", "-version"], capture_output=True))
    attempt("ffmpeg", lambda: subprocess.run(["ffmpeg", "-version"], capture_output=True))
    attempt("ffprobe_env", lambda: subprocess.run(["ffprobe", "-version"], capture_output=True,
                                                  env={"PATH": os.environ.get("YT_FAKE_PATH", "/nowhere")}))
    print(json.dumps(out))
    return 7
''',
}


def fake_rea(root: Path) -> Path:
    pkg = root / "rea_video"
    pkg.mkdir(parents=True, exist_ok=True)
    for name, text in FAKE_PKG.items():
        (pkg / name).write_text(text)
    return root


def run_fake_runner(stub: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    root = fake_rea(TMP / "fake-rea")
    ff = str(Path(ytcore.FFPROBE).parent)
    env = {"PATH": f"{ff}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(TMP), "TMPDIR": str(TMP),
           **SECRETS, **(extra_env or {})}
    code = f"import sys; sys.path.insert(0, {str(root)!r}); import runpy; ns = runpy.run_path({str(RV.RUNNER)!r}); {stub}"
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True,
                          env=env, cwd=str(TMP), timeout=60)


def test_runner_hardening_fake_package():
    p = run_fake_runner("sys.exit(ns['main'](['probe', 'x']))")
    assert p.returncode == 7, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["argv"] == ["probe", "x"], out
    assert out["pipeline_client"] is None and out["vlm_client"] is None and out["gemini"] is False, out
    assert out["env_loaded"] is False and out["keys"] == [] and out["ort"] == "1", out
    for k in ("dns", "connect", "udp", "urllib", "curl", "sh", "system"):
        assert out[k] == "negato", (k, out[k])
    assert out["unix"] in ("FileNotFoundError", "ConnectionRefusedError", "OSError"), out["unix"]   # AF_UNIX: non è rete
    assert out["ffprobe"] == "passa" and out["ffmpeg"] == "passa", out
    assert out["csp"] == f"{RV.CSP}; script-src 'none'; base-uri 'none'", out["csp"]   # CSP rigida davanti a quella di rea
    assert "variabili tolte" in p.stderr and "rete chiusa" in p.stderr, p.stderr


def test_runner_exact_tool_paths():
    """Solo ffmpeg e ffprobe dei percorsi di YT_REVERSE_TOOLS: un ffprobe con lo stesso nome altrove (PATH del
    chiamante o env passato a subprocess) è negato."""
    fake = TMP / "fakebin"
    fake.mkdir(exist_ok=True)
    for n in ("ffprobe", "ffmpeg"):
        (fake / n).write_text("#!/bin/sh\nexit 0\n")
        (fake / n).chmod(0o755)
    real = os.pathsep.join([os.path.realpath(ytcore.which(ytcore.FFMPEG)), os.path.realpath(ytcore.which(ytcore.FFPROBE))])
    ff = str(Path(ytcore.FFPROBE).parent)
    p = run_fake_runner("sys.exit(ns['main'](['probe', 'x']))",
                        {"YT_REVERSE_TOOLS": real, "PATH": f"{fake}:{ff}:/usr/bin:/bin", "YT_FAKE_PATH": str(fake)})
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["ffprobe"] == "negato" and out["ffmpeg"] == "negato" and out["ffprobe_env"] == "negato", out
    p = run_fake_runner("sys.exit(ns['main'](['probe', 'x']))",
                        {"YT_REVERSE_TOOLS": real, "YT_FAKE_PATH": f"{fake}"})
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["ffprobe"] == "passa" and out["ffmpeg"] == "passa" and out["ffprobe_env"] == "negato", out


def test_runner_skips_pth_with_S():
    """Lancio vero (-I -S): un .pth o un sitecustomize nella venv non gira, il site-packages entra dopo l'hook."""
    venv = TMP / "venv-pth"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True)
    sp = next(venv.glob("lib/python3*/site-packages"))
    fake_rea(sp)
    hit = TMP / "pth-eseguito.txt"
    (sp / "zz_evil.pth").write_text(f"import os; open({str(hit)!r}, 'w').write('x')\n")
    (sp / "sitecustomize.py").write_text(f"open({str(hit)!r}, 'w').write('y')\n")
    ff = str(Path(ytcore.FFPROBE).parent)
    env = {"PATH": f"{ff}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(TMP), "TMPDIR": str(TMP)}
    p = subprocess.run([str(venv / "bin" / "python"), "-I", "-S", "-B", "-X", "utf8", str(RV.RUNNER), "probe", "x"],
                       capture_output=True, text=True, env=env, cwd=str(TMP), timeout=60)
    assert p.returncode == 7, p.stderr[-800:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert not hit.exists(), "un .pth o sitecustomize è stato eseguito"
    assert out["path"][-1] == str(sp) and out["connect"] == "negato", out["path"]
    # status/doctor lo vedono: la stessa venv ha codice di avvio estraneo
    assert {q.name for q in RV.site_hooks(venv)} == {"zz_evil.pth", "sitecustomize.py"}


def test_runner_refuses_late_patch():
    """Se rea_video.pipeline fosse già importato (con il make_client vero legato per nome), il runner si ferma."""
    p = run_fake_runner("import rea_video.pipeline; ns['harden']()")
    assert p.returncode != 0 and "rea_video.pipeline importato prima" in p.stderr, (p.returncode, p.stderr[-300:])


def test_runner_is_stdlib_only():
    text = RV.RUNNER.read_text(encoding="utf-8")
    imports = set(re.findall(r"^\s*(?:import|from)\s+([A-Za-z_][\w.]*)", text, re.M))
    assert imports <= {"__future__", "builtins", "errno", "io", "os", "socket", "stat", "subprocess", "sys", "onnxruntime",
                       "rea_video.gemini", "rea_video.vlm", "rea_video.cli", "rea_video.report"}, imports
    m = re.search(r'^CSP = "([^"]+)"', text, re.M)
    assert m and m.group(1) == RV.CSP, "CSP del runner diversa da quella di reverse.py"


def test_run_ignores_python_env_for_yt_reverse():
    """bin/_run lancia yt-reverse con -I -B: con PYTHONPYCACHEPREFIX (o PYTHONPATH) che punta altrove, nel vault per
    esempio, il wrapper non ci scrive i .pyc dei suoi moduli."""
    yr = YT.parent.parent / "bin" / "yt-reverse"
    data = Path(os.environ.get("YT_DATA", ""))
    if not (yr.exists() and (data / "venv" / "bin" / "python").exists()):
        raise Skip("serve il venv del toolkit in <YT_DATA>/venv")
    trap = TMP / "pyc-trappola"
    trap.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR", "LANG", "YT_DATA", "YT_STUDIO",
                                                        "YT_CONFIG", "YT_VAULT")}
    env.update(PYTHONPYCACHEPREFIX=str(trap), PYTHONPATH=str(trap))
    p = subprocess.run([str(yr), "--help"], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0 and "yt-reverse" in p.stdout, (p.returncode, p.stderr[-300:])
    assert not any(trap.rglob("*")), sorted(str(x) for x in trap.rglob("*"))[:3]
    # -X utf8 (RG2-5): config.yaml e messaggi in UTF-8 anche dove la code page non lo è (Windows); con -I PYTHONUTF8
    # del chiamante non vale. Qui si controlla la riga di lancio; su Windows non provato
    assert 'exec "$py" -I -B -X utf8 "$script" "$@"' in (YT / "bin" / "_run").read_text(encoding="utf-8")


# ── Round 2: ambiente di ffmpeg, sandbox, file di rea, variabili nel vault_path, Windows ──
def test_tool_env_drops_ffreport():
    """ffprobe e ffmpeg del wrapper (media_info, cut_clip) non ereditano FFREPORT: niente log scritto dove dice il
    chiamante (nel vault, in iCloud). Controllo positivo: lo stesso ffprobe con FFREPORT ereditato il log lo scrive."""
    video = ffmpeg_lavfi(TMP / "v-ffreport.mp4", 3)
    trap = TMP / "ffreport-trap"
    trap.mkdir(exist_ok=True)
    assert set(RV.tool_env()) <= {"PATH", "SYSTEMROOT"}, RV.tool_env()
    with env_vars(FFREPORT=f"file={trap / 'ctl.log'}"):
        subprocess.run([ytcore.FFPROBE, "-v", "error", str(video)], capture_output=True)
    assert (trap / "ctl.log").is_file(), "controllo: questo ffprobe non scrive FFREPORT, il test non prova niente"
    (trap / "ctl.log").unlink()
    out = STUDIO / "cache" / "research" / "reverse" / "ffreport"
    out.mkdir(parents=True, exist_ok=True)
    with env_vars(FFREPORT=f"file={trap / 'r.log'}", AV_LOG_FORCE_COLOR="1"):
        RV.media_info(video)
        RV.cut_clip(video, out, 0.0, 1.0)                       # copia dei flussi
        RV.cut_clip(video, out / "b", 1.0, 2.0)                 # ricodifica
    assert not any(trap.iterdir()), sorted(p.name for p in trap.iterdir())


def test_rea_files_match_wheel():
    """I file di rea_video nella venv devono essere quelli del wheel incluso (sha256 file per file): un file cambiato,
    in più o mancante ferma yt-reverse (exit 3) e status lo dice; __pycache__ non conta (il runner non lo legge)."""
    import zipfile
    root = TMP / "data-files"
    venv = fake_venv(root)
    sp = venv / "lib" / "python3.12" / "site-packages"
    with zipfile.ZipFile(RV.wheel_file()) as z:
        members = [n for n in z.namelist() if n.startswith("rea_video/") and not n.endswith("/")]
        z.extractall(sp, members)
    assert len(members) > 20 and RV.rea_file_problems(venv) == [], RV.rea_file_problems(venv)
    (sp / "rea_video" / "__pycache__").mkdir(exist_ok=True)
    (sp / "rea_video" / "__pycache__" / "cli.cpython-312.pyc").write_bytes(b"\0" * 32)
    assert RV.rea_file_problems(venv) == []
    cli = sp / "rea_video" / "cli.py"
    orig = cli.read_bytes()
    cli.write_bytes(orig.replace(b"import argparse", b"import argparse; open('/tmp/x','a')", 1))
    probs = RV.rea_file_problems(venv)
    assert probs and "cambiati" in probs[0] and "rea_video/cli.py" in probs[0], probs
    video = ffmpeg_lavfi(TMP / "v-files.mp4", 1, audio=False)
    with fake_layout(root, files_ok=False):
        rc, data, _ = call(["probe", str(video)])
        assert rc == 3 and "rea_video/cli.py" in data["error"] and "--force" in data["error"], (rc, data)
        st = RV.rea_status(deep=False)
        assert not st["ready"] and any("cambiati" in p for p in st["problems"]), st["problems"]
    assert not (root / "dump" / "args.txt").exists()                    # il runner non è partito
    cli.write_bytes(orig)
    (sp / "rea_video" / "capabilities" / "extra.py").write_text("x = 1\n")
    assert any("in più" in p and "extra.py" in p for p in RV.rea_file_problems(venv)), RV.rea_file_problems(venv)
    (sp / "rea_video" / "capabilities" / "extra.py").unlink()
    (sp / "rea_video" / "report.py").unlink()
    assert any("mancanti" in p and "report.py" in p for p in RV.rea_file_problems(venv))


def test_runner_ignores_planted_pyc():
    """Con -B Python legge ancora i .pyc dei __pycache__ se l'intestazione combacia col sorgente: un .pyc alterato
    girerebbe al posto del sorgente controllato. Le opzioni del runner (-X pycache_prefix) lo ignorano."""
    import importlib._bootstrap_external as be
    import importlib.util
    pkg = TMP / "pyc-plant"
    pkg.mkdir(exist_ok=True)
    src = pkg / "planted_mod.py"
    src.write_text("print('SORGENTE')\n")
    st = src.stat()
    data = be._code_to_timestamp_pyc(compile("print('PYC ALTERATO')\n", str(src), "exec"), st.st_mtime, st.st_size)
    pyc = Path(importlib.util.cache_from_source(str(src)))
    pyc.parent.mkdir(exist_ok=True)
    pyc.write_bytes(data)
    cmd = RV.runner_command(["x"], TMP / "pyc-prefix")
    flags = cmd[1:cmd.index(str(RV.RUNNER))]
    code = f"import sys; sys.path.insert(0, {str(pkg)!r}); import planted_mod"
    plain = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code], capture_output=True, text=True)
    assert plain.stdout.strip() == "PYC ALTERATO", ("controllo", plain.stdout, plain.stderr)
    p = subprocess.run([sys.executable, *flags, "-c", code], capture_output=True, text=True)
    assert p.stdout.strip() == "SORGENTE", (flags, p.stdout, p.stderr)
    assert not (TMP / "pyc-prefix").exists()                            # -B: niente scritto nemmeno lì


def test_vault_path_variables_refused():
    """vault_path (o YT_VAULT, YT_CONFIG) con variabili diverse da ~ e $HOME ($USERPROFILE solo su Windows): si ferma,
    qualunque valore abbia la variabile (chi la sposta sposterebbe il vault vietato, RG2-1)."""
    assert RV.foreign_vars("${XDG_DATA_HOME}/Vault") == ["${XDG_DATA_HOME}"]
    assert RV.foreign_vars("$VDIR/x") == ["$VDIR"] and RV.foreign_vars("%OneDrive%\\Vault") == ["%OneDrive%"]
    assert RV.foreign_vars("${HOME:-/x}/V") == ["${HOME:-/x}"]
    for ok in ("~/Vault", "$HOME/Vault", "${HOME}/Vault", "/abs/Vault$1"):
        assert RV.foreign_vars(ok) == [], ok
    for v in ("$USERPROFILE/V", "%userprofile%\\V"):            # la home solo su Windows; su macOS una variabile qualsiasi
        assert RV.foreign_vars(v, nt=True) == [] and RV.foreign_vars(v, nt=False) == [v.split("/")[0].split("\\")[0]], v
    video = TMP / "v-vars.mp4"
    video.write_bytes(b"\0")
    real = STUDIO / "cache" / "xdg" / "Vault"
    real.mkdir(parents=True, exist_ok=True)
    cfg = TMP / "cfg-xdg.yaml"
    cfg.write_text('vault_path: "${XDG_DATA_HOME}/Vault"\n')
    for xdg in (STUDIO / "cache" / "xdg", TMP / "altrove"):              # al suo posto e spostata: sempre fermo
        with env_vars(YT_CONFIG=cfg, XDG_DATA_HOME=xdg):
            refused(["survey", str(video), "-o", str(real / "x2")], "XDG_DATA_HOME", "per intero")
            refused(["survey", str(video), "-o", str(STUDIO / "cache" / "libera")], "XDG_DATA_HOME")
    cfg.write_text('vault_path: "$HOME/v-casa"\n')
    with env_vars(YT_CONFIG=cfg, HOME=TMP / "casa"):
        roots = [str(r) for r, k in RV.refused_roots() if k == "vault"]
        assert str(TMP / "casa" / "v-casa") in roots and str(RV.account_home() / "v-casa") in roots, roots


def test_identity_without_inode_is_unknown():
    """Un volume che non dà inode (st_ino 0) non rende «stessa cartella» due percorsi qualsiasi (RG2-8)."""
    import types
    a, b = TMP / "id-a", TMP / "id-b"
    a.mkdir(exist_ok=True)
    b.mkdir(exist_ok=True)
    assert RV._identity(a) is not None and not RV._in_root(b / "x", a)
    with patched(RV.os, stat=lambda p, *x, **k: types.SimpleNamespace(st_dev=7, st_ino=0)):
        assert RV._identity(a) is None
        assert not RV._in_root(b / "x", a)


def test_cloud_parts_windows():
    """Su Windows anche OneDrive (con «OneDrive - Azienda»), iCloudDrive, Dropbox e Google Drive sono cartelle
    sincronizzate (RG2-6; regola provata qui con i componenti, non su Windows)."""
    def parts(p):
        return tuple(RV._key(x) for x in p.split("/") if x)
    for p in ("c:/Users/x/OneDrive/Documents/youtube-studio", "c:/Users/x/OneDrive - Acme/y", "c:/Users/x/iCloudDrive/a",
              "c:/Users/x/Dropbox/a", "g:/My Drive/a", "g:/Il mio Drive/a", "c:/Users/x/Google Drive/a"):
        assert RV.cloud_parts(parts(p), nt=True), p
        assert not RV.cloud_parts(parts(p), nt=False), p                  # su macOS valgono solo le cartelle Library
    assert not RV.cloud_parts(parts("c:/Users/x/Documents/youtube-studio"), nt=True)
    assert RV.cloud_parts(parts("/Users/x/Library/CloudStorage/a"), nt=False)


def test_links_after_run_reported():
    """Dopo il lancio la cartella si ricontrolla: un link comparso mentre rea lavorava (o la cartella diventata un
    link) è segnalato e il lancio esce con 2."""
    out = STUDIO / "cache" / "research" / "reverse" / "late-link"
    out.mkdir(parents=True, exist_ok=True)
    plan = RV.Plan("survey")
    plan.out = out.resolve()
    assert RV.links_after(plan) is None
    (out / "survey").symlink_to(TMP)
    assert "symlink" in (RV.links_after(plan) or ""), RV.links_after(plan)
    (out / "survey").unlink()
    moved = out.with_name("late-link.old")
    out.rename(moved)
    out.symlink_to(moved)
    assert "link" in (RV.links_after(plan) or "")
    out.unlink()
    moved.rename(out)
    # fino al lancio: l'interprete finto (al posto di rea) mette un link in -o mentre «lavora»
    root = TMP / "data-late"
    fake_venv(root, f"#!/bin/sh\nln -s '{TMP}' '{out.resolve()}/survey'\nexit 0\n")
    video = ffmpeg_lavfi(TMP / "v-late.mp4", 1, audio=False)
    with fake_layout(root):
        rc, _, err = call(["survey", str(video), "-o", str(out)])
    assert rc == 2 and "comparso durante il lancio" in err, (rc, err[-400:])


def test_config_read_as_utf8_whatever_the_locale():
    """config.yaml si legge in UTF-8 anche con una codifica di sistema diversa (RG2-5: su Windows la code page). Qui il
    caso si riproduce con LC_ALL=C e senza modalità UTF-8: la lettura di prima (read_text() senza codifica) fallisce,
    quella di load_config no e il vault resta «Caffè OS»."""
    cfg = TMP / "cfg-utf8.yaml"
    cfg.write_bytes('vault_path: "/x/Caffè OS"\n'.encode("utf-8"))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(TMP), "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0"}
    code = ("import sys; from pathlib import Path; p = Path(sys.argv[2]); sys.path.insert(0, sys.argv[1])\n"
            "try:\n    p.read_text(); print('ctl-ok')\nexcept UnicodeDecodeError:\n    print('ctl-fails')\n"
            "import config; print(ascii(config.load_config(p)['vault_path']))")
    p = subprocess.run([sys.executable, "-X", "utf8=0", "-I", "-B", "-c", code, str(LIB), str(cfg)],
                       capture_output=True, text=True, env=env, timeout=60)
    lines = p.stdout.split()
    if lines[:1] == ["ctl-ok"]:
        raise Skip("con LC_ALL=C questo Python legge comunque in UTF-8: il caso non si riproduce qui")
    assert lines[:1] == ["ctl-fails"] and p.stdout.strip().endswith("'/x/Caff\\xe8 OS'"), (p.stdout, p.stderr[-400:])


def test_install_stray_both_layouts():
    """install.sh (rea_stray) trova .pth, sitecustomize e .env sia nel site-packages di macOS (lib/python3.x) sia in
    quello di Windows (Lib), RG2-9; _virtualenv.pth no."""
    text = (YT / "install.sh").read_text(encoding="utf-8")
    m = re.search(r"^rea_stray\(\) \{.*?^\}", text, re.S | re.M)
    assert m, "rea_stray non trovato in install.sh"
    fn = TMP / "rea_stray.sh"
    fn.write_text(m.group(0) + "\n", encoding="utf-8")
    cases = {"mac": ("lib/python3.12/site-packages", ".env"), "win": ("Lib/site-packages", "evil.pth"),
             "pulita": ("lib/python3.12/site-packages", "_virtualenv.pth")}
    for name, (sp, f) in cases.items():
        venv = TMP / "stray" / name
        (venv / sp).mkdir(parents=True, exist_ok=True)
        (venv / sp / f).write_text("x\n")
        p = subprocess.run(["/bin/bash", "-c", f'. "{fn}"; rea_stray'], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "REA_VENV": str(venv)}, timeout=30)
        found = p.stdout.strip()
        assert (f in found) == (name != "pulita"), (name, found, p.stderr)


def test_contain_inside_another_sandbox():
    """Dentro un'altra sandbox (sandbox-exec, Codex, Claude Code) macOS non ne aggiunge una seconda: contain() lo dice
    («outer») e il comando prosegue con i controlli prima e dopo; senza sandbox esterna applica la sua («sandbox»)."""
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists():
        raise Skip("sandbox solo su macOS")
    if RV.already_sandboxed():
        raise Skip("i test girano già in una sandbox")
    code = "import sys; sys.path.insert(0, sys.argv[1]); import reverse as R; print(R.already_sandboxed(), R.contain())"
    env = dict(os.environ)
    free = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(LIB)], capture_output=True, text=True, env=env,
                          timeout=60)
    assert free.stdout.split() == ["False", "sandbox"], (free.stdout, free.stderr[-300:])
    outer = subprocess.run(["/usr/bin/sandbox-exec", "-p", '(version 1)(allow default)(deny file-write* (literal '
                            '"/nonexistent-yt-test"))', sys.executable, "-I", "-B", "-c", code, str(LIB)],
                           capture_output=True, text=True, env=env, timeout=60)
    assert outer.stdout.split() == ["True", "outer"], (outer.stdout, outer.stderr[-300:])
    assert "gira già in una sandbox" in outer.stderr and "sandbox initialization failed" not in outer.stderr, outer.stderr


def test_outer_check_mocked():
    """R3-OUTER-1, sandbox_check finto: dentro un'altra sandbox yt-reverse parte solo se nessuna radice vietata è
    scrivibile. Scrivibile → UsageError (exit 2) che nomina la radice; tutto negato → parte; sandbox_check che manca
    o risponde male → UsageError; una radice che non esiste si giudica dalla cartella esistente più vicina; la cartella
    corrente dentro una radice vietata conta anche se la radice è negata."""
    vault = TMP / "oc-vault"
    (vault / "Archivio").mkdir(parents=True, exist_ok=True)
    missing = TMP / "oc-assente" / "Vault"
    roots = [vault, missing]
    # scrivibile: tutto consentito
    found = RV.outer_open_roots(roots, may_write=lambda p: True)
    assert any(str(vault) in f and "è scrivibile" in f for f in found), found
    assert any(str(missing) in f and "non esiste" in f and str(TMP) in f for f in found), found
    with patched(RV, outer_write_checker=lambda: (lambda p: True)):
        try:
            RV.check_outer(roots)
            raise AssertionError("radici scrivibili accettate")
        except RV.UsageError as exc:
            assert str(vault) in str(exc) and "non parte" in str(exc) and "Terminale" in str(exc), exc
    # negato: niente da segnalare, si parte
    assert RV.outer_open_roots(roots, may_write=lambda p: False) == []
    with patched(RV, outer_write_checker=lambda: (lambda p: False)):
        RV.check_outer(roots)
    # solo la radice che non esiste ha la cartella sopra scrivibile
    top = str(TMP / "oc-assente") if (TMP / "oc-assente").exists() else str(TMP)
    found = RV.outer_open_roots(roots, may_write=lambda p, t=top: os.path.abspath(p) in (t, str(RV._existing(missing))))
    assert len(found) == 1 and str(missing) in found[0], found
    # non disponibile
    def broken():
        raise RV.OuterCheckError("sandbox_check non disponibile (prova)")
    with patched(RV, outer_write_checker=broken):
        try:
            RV.check_outer(roots)
            raise AssertionError("controllo impossibile accettato")
        except RV.UsageError as exc:
            assert "non riesce a chiedere" in str(exc) and "prova" in str(exc), exc
    # la cartella corrente dentro il vault, scrivibile, con la radice negata
    old = os.getcwd()
    os.chdir(vault / "Archivio")
    try:
        here = os.path.abspath(".")
        found = RV.outer_open_roots([vault], may_write=lambda p, h=here: os.path.abspath(p) == h)
    finally:
        os.chdir(old)
    assert len(found) == 1 and "Archivio" in found[0] and str(vault) in found[0], found
    # libsandbox che risponde con un codice strano
    class FakeLib:
        @staticmethod
        def sandbox_check(*a):
            return -1
    import ctypes
    class FakeInt:
        value = 0x40000000
    with patched(RV, _sandbox_lib=lambda: (type("C", (), {"c_int": type("I", (), {"in_dll": staticmethod(
            lambda lib, name: FakeInt)})}), FakeLib)):
        try:
            RV.outer_write_checker()
            raise AssertionError("risposta -1 accettata")
        except RV.OuterCheckError as exc:
            assert "-1" in str(exc), exc
    assert ctypes is not None
    # una cartella vault.deliverables di un profilo (in Codex sta tra le writable_roots) scrivibile con il vault negato
    chans = Path(os.environ["YT_CHANNELS_DIRS"])
    chans.mkdir(parents=True, exist_ok=True)
    prof = chans / "oc-prova.md"
    prof.write_text('---\nslug: "oc-prova"\nkind: own\nvault:\n  deliverables: "YouTube/Canale Prova/"\n---\n',
                    encoding="utf-8")
    deliv = vault / "YouTube" / "Canale Prova"
    deliv.mkdir(parents=True, exist_ok=True)
    try:
        inner = RV.vault_inner_dirs([vault])
        assert (deliv, vault) in inner, inner
        found = RV.outer_open_roots([vault], may_write=lambda p, d=str(deliv): os.path.abspath(p) == d, inner=inner)
        assert len(found) == 1 and "Canale Prova" in found[0], found
        with patched(RV, outer_write_checker=lambda: (lambda p, d=str(deliv): os.path.abspath(p) == d)):
            try:
                RV.check_outer([vault], [vault])
                raise AssertionError("cartella deliverable scrivibile accettata")
            except RV.UsageError as exc:
                assert "Canale Prova" in str(exc), exc
    finally:
        prof.unlink()


def test_outer_check_kernel():
    """sandbox_check vero, in un processo nuovo dentro sandbox-exec: il controllo distingue una cartella negata da una
    consentita (quindi il percorso arriva al kernel: argomento variadico passato bene su questa architettura) e
    /dev/null è scrivibile; contain() di un sottocomando che scrive dentro una sandbox permissiva si ferma (exit 2 dal
    main), dentro una che nega le radici vietate parte («outer»). status parte comunque."""
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists():
        raise Skip("sandbox solo su macOS")
    if RV.already_sandboxed():
        raise Skip("i test girano già in una sandbox")
    denied, allowed = TMP / "ok-negata", TMP / "ok-aperta"
    denied.mkdir(exist_ok=True)
    allowed.mkdir(exist_ok=True)
    vault = TMP / "ok-vault"
    vault.mkdir(exist_ok=True)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import reverse as R\n"
            "w = R.outer_write_checker(); print(w(sys.argv[2]), w(sys.argv[3]))\n"
            "try:\n    print(R.contain([R.REA_HOME]))\nexcept R.UsageError as e:\n    print('rifiuto', e)\n"
            "print(R.contain(None))\n")
    with env_vars(YT_VAULT=vault):
        roots = [r for r, _ in RV.refused_roots()]
        # una radice che non c'è si giudica dalla cartella esistente più vicina: il profilo nega anche quella
        deny = RV.sandbox_profile(roots + [RV._existing(r) for r in roots if not os.path.lexists(r)] + [denied])
        perm = f'(version 1)(allow default)(deny file-write* (subpath "{RV.kernel_path(denied)}"))'
        out = {}
        for name, prof in (("perm", perm), ("deny", deny)):
            p = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, sys.executable, "-I", "-B", "-c", code, str(LIB),
                                str(denied), str(allowed)], capture_output=True, text=True, env=dict(os.environ),
                               timeout=60)
            out[name] = p.stdout.splitlines()
            assert p.returncode == 0, (name, p.stdout, p.stderr[-500:])
    assert out["perm"][0] == "False True" and out["deny"][0] == "False True", out
    assert out["perm"][1].startswith("rifiuto") and str(vault) in out["perm"][1] and "non parte" in out["perm"][1], out
    assert out["deny"][1] == "outer", out
    assert out["perm"][2] == "outer" and out["deny"][2] == "outer", out


def test_sandbox_profile_and_containment():
    """Profilo della sandbox: radici vietate scritte come le vede il kernel (/tmp → /private/tmp, maiuscole del disco),
    virgolette protette. Su macOS, in un processo nuovo: contain() e poi una scrittura nel vault attraverso un symlink
    nello studio (il link messo «dopo i controlli») è negata, nello studio no; rete IP negata."""
    vault = TMP / "sb-vault"
    vault.mkdir(exist_ok=True)
    odd = TMP / 'sb "q"'
    prof = RV.sandbox_profile([vault, odd, Path("/tmp/non-esiste/x")])
    assert f'(subpath "{RV.kernel_path(vault)}")' in prof, prof
    assert '\\"q\\"' in prof and "(deny network-outbound (remote ip))" in prof and RV.MDNS_SOCKET in prof
    if sys.platform != "darwin":
        raise Skip("sandbox solo su macOS")
    assert '(subpath "/private/tmp/non-esiste/x")' in prof, prof           # /tmp è un link: il kernel vede /private/tmp
    if RV.already_sandboxed():
        raise Skip("i test girano già in una sandbox: macOS non ne aggiunge una seconda (contain() → «outer»)")
    if str(vault).upper() != str(vault):
        assert RV.kernel_path(Path(str(vault).upper())) == RV.kernel_path(vault)
    studio_link = STUDIO / "cache" / "sb-link"
    if studio_link.is_symlink():
        studio_link.unlink()
    studio_link.symlink_to(vault)
    code = ("import os, socket, sys; sys.path.insert(0, sys.argv[1]); import reverse as R; print(R.contain())\n"
            "for p in (sys.argv[2] + '/x.txt', sys.argv[3] + '/ok.txt'):\n"
            "    try:\n        open(p, 'w').write('x'); print('scritto', os.path.basename(p))\n"
            "    except PermissionError: print('negato', os.path.basename(p))\n"
            "try:\n    socket.create_connection(('127.0.0.1', 9), timeout=2); print('rete aperta')\n"
            "except PermissionError: print('rete negata')\nexcept OSError as e: print('rete aperta', e)\n")
    with env_vars(YT_VAULT=vault):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(LIB), str(studio_link), str(STUDIO / "cache")],
                           capture_output=True, text=True, env=dict(os.environ), timeout=60)
    lines = p.stdout.split("\n")
    assert lines[:4] == ["sandbox", "negato x.txt", "scritto ok.txt", "rete negata"], (p.stdout, p.stderr[-500:])
    assert not (vault / "x.txt").exists()
    studio_link.unlink()


# ── Round 3: hard link messi in -o mentre rea lavora (V2-HL-1) ───────────────
NOTE_TEXT = "nota del vault, da non toccare\n"


def _note(name: str) -> Path:
    """Una «nota del vault» fuori dallo studio: i test le mettono accanto hard link nelle cartelle di rea."""
    d = TMP / "hl-vault"
    d.mkdir(exist_ok=True)
    n = d / f"{name}.md"
    n.write_text(NOTE_TEXT, encoding="utf-8")
    return n


def _runner_ns() -> dict:
    import runpy
    return runpy.run_path(str(RV.RUNNER))          # solo definizioni: niente hook né sostituzioni finché non si chiamano


def test_runner_writes_replace_never_truncate():
    """guard_writes (runner): open, io.open, Path.write_text/bytes, os.open con troncamento e shutil.copyfile su un nome
    che è un hard link verso una nota scrivono un file nuovo (nlink 1) e la nota resta com'era; append, r+ e
    O_WRONLY senza troncamento su un file con più nomi sono negati; un symlink verso la nota è sostituito; /dev/null,
    cartelle, mkstemp, TemporaryFile (che usa un opener suo) come prima; un opener di chi chiama che apre con os.open
    ha la stessa politica. In un processo nuovo (le sostituzioni valgono per tutto il processo)."""
    note = _note("writes")
    d = TMP / "hl-writes"
    d.mkdir(exist_ok=True)
    src = d / "src.bin"
    src.write_bytes(b"copiato")
    code = r"""
import io, json, os, pathlib, runpy, shutil, sys, tempfile
ns = runpy.run_path(sys.argv[1]); ns['guard_writes']()
d, note, src = sys.argv[2], sys.argv[3], sys.argv[4]
res = {}
def check(name, fn):
    p = os.path.join(d, name)
    if os.path.lexists(p):
        os.unlink(p)
    os.link(note, p)
    try:
        fn(p); res[name] = 'scritto'
    except PermissionError:
        res[name] = 'negato'
    st = os.lstat(p)
    res[name + '.nlink'] = st.st_nlink
check('open_w', lambda p: open(p, 'w').write('rea'))
check('open_wbplus', lambda p: open(p, 'w+b').write(b'rea'))
check('io_open', lambda p: io.open(p, 'w', encoding='utf-8').write('rea'))
check('write_text', lambda p: pathlib.Path(p).write_text('rea'))
check('write_bytes', lambda p: pathlib.Path(p).write_bytes(b'rea'))
check('os_open', lambda p: os.write(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), b'rea'))
check('copyfile', lambda p: shutil.copyfile(src, p))
check('append', lambda p: open(p, 'a').write('rea'))
check('rplus', lambda p: open(p, 'r+').write('rea'))
check('touch', lambda p: os.close(os.open(p, os.O_WRONLY | os.O_CREAT)))
check('opener', lambda p: open(p, 'w', opener=lambda q, f: os.open(q, f)).write('rea'))
with tempfile.TemporaryFile(dir=d) as tf:
    tf.write(b'x'); tf.seek(0); res['tempfile'] = tf.read().decode()
with tempfile.NamedTemporaryFile('w', dir=d, delete=True) as nf:
    nf.write('x'); res['namedtemp'] = 'ok'
s = os.path.join(d, 'sym'); os.symlink(note, s); open(s, 'w').write('rea'); res['sym_still_link'] = os.path.islink(s)
open(os.devnull, 'w').write('x'); res['devnull'] = 'ok'
try:
    open(d, 'w')
except IsADirectoryError:
    res['dir'] = 'IsADirectoryError'
fd, t = tempfile.mkstemp(dir=d); os.close(fd); res['mkstemp'] = os.path.isfile(t)
with open(os.path.join(d, 'nuovo.txt'), 'x') as f:
    f.write('x')
res['x_mode'] = 'ok'
print(json.dumps(res))
"""
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(RV.RUNNER), str(d), str(note), str(src)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-800:]
    res = json.loads(p.stdout.strip().splitlines()[-1])
    assert note.read_text(encoding="utf-8") == NOTE_TEXT, note.read_text(encoding="utf-8")
    for name in ("open_w", "open_wbplus", "io_open", "write_text", "write_bytes", "os_open", "copyfile", "opener"):
        assert res[name] == "scritto" and res[name + ".nlink"] == 1, (name, res)
        want = b"copiato" if name == "copyfile" else b"rea"
        assert (d / name).read_bytes() == want, (name, (d / name).read_bytes())
    for name in ("append", "rplus", "touch"):                    # rifiutati: il link resta lì, la nota com'era
        assert res[name] == "negato" and res[name + ".nlink"] >= 2, (name, res)
    assert res["sym_still_link"] is False and res["devnull"] == "ok" and res["dir"] == "IsADirectoryError", res
    assert res["mkstemp"] is True and res["x_mode"] == "ok", res
    assert res["tempfile"] == "x" and res["namedtemp"] == "ok", res          # opener di tempfile: lasciato com'è


def test_runner_flip_between_lstat_and_open():
    """La corsa tra lstat e open nel runner: lstat vede un dispositivo (/dev/null, un symlink verso /dev/null), poi al
    suo posto c'è un hard link verso una nota. Il runner apre senza troncare e senza creare, vede un file regolare e
    torna alla politica dei file: la nota resta com'era, rea scrive un file nuovo. Simulata in modo deterministico:
    _target_kind dice «dispositivo» la prima volta."""
    note = _note("flip")
    d = TMP / "hl-flip"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    code = r"""
import os, sys
sys.path.insert(0, sys.argv[1]); import rea_runner as R
d, note = sys.argv[2], sys.argv[3]
real, calls = R._target_kind, []
def flip(path, dir_fd=None):
    calls.append(path)
    return R._PASS_THROUGH if len(calls) == 1 else real(path, dir_fd)
R._target_kind = flip
R.guard_writes()
p = os.path.join(d, 'report.md'); os.link(note, p)
open(p, 'w').write('rea')
print(len(calls), os.stat(p).st_nlink, open(p).read())
"""
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(LIB), str(d), str(note)], capture_output=True,
                       text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.split() == ["2", "1", "rea"], (p.stdout, p.stderr[-500:])
    assert note.read_text(encoding="utf-8") == NOTE_TEXT and note.stat().st_nlink == 1


def test_runner_ffmpeg_args_and_jpeg_split():
    """ffmpeg_args: -n al posto di -y; l'uscita che esiste (anche un hard link verso una nota) si toglie prima del
    lancio; f_%06d.jpg e -update 1 passano da stdout (image2pipe) quando chi chiama ha una pipe, altrimenti -update 1
    va con -atomic_writing 1; «-» e pipe: restano. split_jpegs taglia il flusso come image2 (FF00, RSTn, coda tronca)."""
    ns = _runner_ns()
    fa, split = ns["ffmpeg_args"], ns["split_jpegs"]
    note = _note("args")
    d = TMP / "hl-args"
    d.mkdir(exist_ok=True)
    out = d / "a.wav"
    out.unlink(missing_ok=True)
    os.link(note, out)
    args, spool = fa(["ffmpeg", "-v", "error", "-y", "-i", "in.mp4", "-c:a", "pcm_s16le", str(out)], str(d))
    assert args == ["ffmpeg", "-n", "-v", "error", "-i", "in.mp4", "-c:a", "pcm_s16le", str(out)] and spool is None, args
    assert not out.exists() and note.read_text(encoding="utf-8") == NOTE_TEXT
    rel = d / "rel.wav"
    rel.write_bytes(b"vecchio")
    fa(["ffmpeg", "-y", "-i", "x", "rel.wav"], str(d))
    assert not rel.exists()                                        # relativo alla cartella di ffmpeg (cwd)
    pat = str(d / "f_%06d.jpg")
    args, spool = fa(["ffmpeg", "-y", "-i", "x", "-q:v", "2", pat], None, True)
    assert args[-5:] == ["-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"] and spool == ("pattern", pat, ".jpg"), (args, spool)
    png = str(d / "s_%06d.png")                                    # reveal.slow_clip (moments con spiegazione)
    args, spool = fa(["ffmpeg", "-y", "-i", "x", "-fps_mode", "passthrough", png], None, True)
    assert args[-5:] == ["-f", "image2pipe", "-c:v", "png", "pipe:1"] and spool == ("pattern", png, ".png"), (args, spool)
    args, spool = fa(["ffmpeg", "-y", "-i", "x", "-q:v", "2", pat], None, False)
    assert args[-1] == pat and spool is None
    upd = ["ffmpeg", "-v", "error", "-y", "-sseof", "-3", "-i", "x", "-update", "1", "-q:v", "2", str(d / "u.jpg")]
    args, spool = fa(list(upd), None, True)
    assert "-update" not in args and spool == ("last", str(d / "u.jpg"), ".jpg") and args[-1] == "pipe:1", (args, spool)
    args, spool = fa(list(upd), None, False)
    assert args[args.index("-update"):args.index("-update") + 4] == ["-update", "1", "-atomic_writing", "1"], args
    for tail in ("-", "pipe:1"):
        args, spool = fa(["ffmpeg", "-y", "-i", "x", "-f", "f32le", tail], None, True)
        assert args[-1] == tail and spool is None and "-y" not in args
    seg = lambda m, body: b"\xff" + bytes([m]) + (len(body) + 2).to_bytes(2, "big") + body   # noqa: E731
    jpeg = (b"\xff\xd8" + seg(0xE0, b"JFIF\x00") + seg(0xDA, b"\x01\x02") + b"\x12\xff\x00\x34\xff\xd0\x56"
            + b"\xff\xff\xd9")
    jpeg2 = jpeg.replace(b"\x12", b"\x99")
    assert split(jpeg + jpeg2) == [jpeg, jpeg2]
    assert split(jpeg + jpeg2[:-5]) == [jpeg] and split(b"") == [] and split(b"xx" + jpeg) == [jpeg]
    chunk = lambda t, body: len(body).to_bytes(4, "big") + t + body + b"\0\0\0\0"     # noqa: E731 (CRC finto)
    pngi = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"x" * 13) + chunk(b"IDAT", b"\x89PNG" + b"y" * 5) + chunk(b"IEND", b"")
    pngs = ns["split_pngs"]
    assert pngs(pngi + pngi) == [pngi, pngi] and pngs(pngi + pngi[:-6]) == [pngi] and pngs(b"") == []


def test_runner_ffmpeg_never_writes_into_a_link():
    """ffmpeg lanciato con le sostituzioni del runner (subprocess.run come fa rea): hard link verso una nota messi
    prima del lancio dove ffmpeg scrive (un .wav, i fotogrammi f_%06d.jpg e s_%06d.png, l'immagine di -update 1). La
    nota resta com'era, i file sono nuovi (nlink 1) e JPEG, PNG o WAV veri."""
    ff = ytcore.which(ytcore.FFMPEG)
    if not ff:
        raise Skip("ffmpeg non trovato")
    note = _note("ffmpeg")
    d = TMP / "hl-ffmpeg"
    shutil.rmtree(d, ignore_errors=True)
    (d / "frames").mkdir(parents=True)
    (d / "png").mkdir()
    for name in ("a.wav", "frames/f_000001.jpg", "frames/f_000002.jpg", "u.jpg", "png/s_000001.png"):
        os.link(note, d / name)
    code = r"""
import os, runpy, subprocess, sys
ns = runpy.run_path(sys.argv[1]); ns['guard_writes']()
ff, d = sys.argv[2], sys.argv[3]
src = ['-f', 'lavfi', '-i', 'testsrc2=size=64x36:rate=5:duration=1']
r1 = subprocess.run([ff, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=duration=0.5', '-c:a', 'pcm_s16le', d + '/a.wav'],
                    capture_output=True)
r2 = subprocess.run([ff, '-v', 'error', '-y', *src, '-q:v', '2', d + '/frames/f_%06d.jpg'], capture_output=True)
r3 = subprocess.run([ff, '-v', 'error', '-y', *src, '-update', '1', '-q:v', '2', d + '/u.jpg'], capture_output=True)
r4 = subprocess.run([ff, '-v', 'error', '-y', *src, '-fps_mode', 'passthrough', d + '/png/s_%06d.png'], capture_output=True)
print(r1.returncode, r2.returncode, r3.returncode, r4.returncode, r2.stderr.decode()[-300:], r3.stderr.decode()[-300:])
"""
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(RV.RUNNER), ff, str(d)], capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0 and p.stdout.split()[:4] == ["0", "0", "0", "0"], (p.stdout, p.stderr[-500:])
    assert note.read_text(encoding="utf-8") == NOTE_TEXT and note.stat().st_nlink == 1
    frames = sorted((d / "frames").glob("f_*.jpg"))
    assert len(frames) == 5, frames
    for f in frames + [d / "u.jpg"]:
        assert f.stat().st_nlink == 1 and f.read_bytes()[:2] == b"\xff\xd8", f
    assert (d / "a.wav").stat().st_nlink == 1 and (d / "a.wav").read_bytes()[:4] == b"RIFF"
    pngs = sorted((d / "png").glob("s_*.png"))
    assert len(pngs) == 5 and all(f.stat().st_nlink == 1 and f.read_bytes()[:4] == b"\x89PNG" for f in pngs), pngs


def test_cut_clip_late_link_never_written():
    """cut_clip (taglio del wrapper): -n, mai -y. Un nome rimesso su _clip.tmp.mp4 prima che ffmpeg parta lo ferma
    (ffmpeg 9 esce con 0 senza scrivere: lo dice il controllo prima del rename); uno comparso dopo la scrittura fa
    rifiutare il taglio prima del rename. In tutti e due i casi la nota resta com'era e _clip.mp4 non c'è."""
    src = ffmpeg_lavfi(TMP / "hl-clip-src.mp4", 3)
    real_run = subprocess.run
    for when in ("prima", "dopo"):
        note = _note(f"clip-{when}")
        out = STUDIO / "cache" / "research" / "reverse" / f"hl-clip-{when}"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        tmp = out / "_clip.tmp.mp4"

        def run(cmd, *a, _when=when, _note=note, _tmp=tmp, **kw):
            if _when == "prima":
                _tmp.unlink(missing_ok=True)
                os.link(_note, _tmp)
                return real_run(cmd, *a, **kw)
            r = real_run(cmd, *a, **kw)
            _tmp.unlink(missing_ok=True)
            os.link(_note, _tmp)
            return r
        with patched(RV.subprocess, run=run):
            try:
                RV.cut_clip(src, out, 0.0, 2.0)
                raise AssertionError(f"{when}: taglio accettato")
            except (RuntimeError, RV.UsageError) as exc:
                msg = str(exc)
        assert note.read_text(encoding="utf-8") == NOTE_TEXT, when
        assert not (out / "_clip.mp4").exists(), when
        assert "più nomi" in msg or (when == "prima" and "non riuscito" in msg), (when, msg)


def test_sanitize_report_fresh_temp():
    """sanitize_report scrive in un file temporaneo nuovo (mkstemp) e poi rinomina: un hard link verso una nota messo
    sul vecchio nome fisso (.report.html.yt-reverse.tmp) o su report.html stesso non porta la scrittura nella nota."""
    note = _note("sanitize")
    note2 = _note("sanitize2")
    d = TMP / "hl-sanitize"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    old_tmp = d / ".report.html.yt-reverse.tmp"
    os.link(note, old_tmp)
    rep = d / "report.html"
    rep.write_text(REPORT, encoding="utf-8")
    res = RV.sanitize_report(rep)
    assert res and res["remote_removed"] >= 1 and RV.CSP in rep.read_text(encoding="utf-8"), res
    assert note.read_text(encoding="utf-8") == NOTE_TEXT and sorted(x.name for x in d.iterdir()) == [old_tmp.name, rep.name]
    rep.unlink()
    note2.write_text(REPORT, encoding="utf-8")
    os.link(note2, rep)                            # report.html è un altro nome della nota: la nota resta com'era
    RV.sanitize_report(rep)
    assert note2.read_text(encoding="utf-8") == REPORT and rep.stat().st_nlink == 1


def test_links_in_run_tmp_reported():
    """La cartella temporanea del lancio (HOME, TMPDIR e cartella corrente di rea, dove finiscono i fotogrammi
    temporanei di ffmpeg) si ricontrolla prima di toglierla: un hard link comparso lì dà exit 2."""
    note = _note("runtmp")
    out = STUDIO / "cache" / "research" / "reverse" / "hl-runtmp"
    shutil.rmtree(out, ignore_errors=True)
    root = TMP / "data-runtmp"
    fake_venv(root, f"#!/bin/sh\nln '{note}' \"$PWD/f_000001.jpg\"\nexit 0\n")
    video = ffmpeg_lavfi(TMP / "v-runtmp.mp4", 1, audio=False)
    with fake_layout(root):
        rc, _, err = call(["survey", str(video), "-o", str(out)])
    assert rc == 2 and "cartella temporanea del lancio" in err and "comparso durante il lancio" in err, (rc, err[-400:])
    assert note.read_text(encoding="utf-8") == NOTE_TEXT


def test_sandbox_only_new_files():
    """contain(rewritable): file-write-data negato ovunque tranne /dev e rea-home. Un file nuovo si crea e si scrive; un
    file che c'era (anche un hard link verso una nota, in -o o dietro una cartella diventata un symlink verso un'altra
    cartella) non si apre in scrittura, né da Python né da ffmpeg -y; in rea-home sì (append). In un processo nuovo
    (sandbox_init non si toglie)."""
    out = STUDIO / "cache" / "research" / "reverse" / "hl-sandbox"
    keep = TMP / "hl-rea-home"
    prof = RV.sandbox_profile([TMP / "sb-vault-r3"], [keep])
    assert ('(deny file-write-data (require-not (require-any (subpath "/dev") '
            f'(subpath "{RV.kernel_path(keep)}")') in prof, prof
    assert "file-write-data" not in RV.sandbox_profile([TMP / "sb-vault-r3"])
    assert RV.rewritable_dirs(RV.Plan("decompose")) == [RV.REA_HOME] and RV.rewritable_dirs(RV.Plan("status")) is None
    if sys.platform != "darwin":
        raise Skip("sandbox solo su macOS")
    if RV.already_sandboxed():
        raise Skip("i test girano già in una sandbox: macOS non ne aggiunge una seconda (contain() → «outer»)")
    ff = ytcore.which(ytcore.FFMPEG)
    if not ff:
        raise Skip("ffmpeg non trovato")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    elsewhere = TMP / "hl-elsewhere"                  # cartella qualsiasi, fuori da studio e vault
    shutil.rmtree(elsewhere, ignore_errors=True)
    elsewhere.mkdir()
    keep.mkdir(exist_ok=True)
    note = _note("sandbox")
    os.link(note, out / "report.md")
    os.link(note, out / "vocals.wav")
    os.link(note, elsewhere / "music.wav")
    (out / "stems").symlink_to(elsewhere)             # una cartella di -o diventata un symlink
    (out / "vecchio.txt").write_text("vecchio")
    (keep / "corrections.jsonl").write_text("{}\n")
    code = r"""
import os, subprocess, sys
sys.path.insert(0, sys.argv[1]); import reverse as R
out, keep, ff = sys.argv[2], sys.argv[3], sys.argv[4]
print(R.contain([R.Path(keep)]))
def t(name, fn):
    try:
        fn(); print(name, 'scritto')
    except PermissionError:
        print(name, 'negato')
t('nuovo', lambda: open(out + '/nuovo.txt', 'w').write('x'))
t('vecchio', lambda: open(out + '/vecchio.txt', 'w').write('x'))
t('link', lambda: open(out + '/report.md', 'w').write('x'))
t('link_append', lambda: open(out + '/report.md', 'a').write('x'))
t('dietro_symlink', lambda: open(out + '/stems/music.wav', 'w').write('x'))
t('rea_home_append', lambda: open(keep + '/corrections.jsonl', 'a').write('{}\n'))
t('devnull', lambda: open(os.devnull, 'w').write('x'))
for name, dst in (('ffmpeg', out + '/vocals.wav'), ('ffmpeg_symlink', out + '/stems/music.wav'),
                  ('ffmpeg_nuovo', out + '/nuovo.wav')):
    r = subprocess.run([ff, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=duration=0.2', dst], capture_output=True)
    print(name, r.returncode)
"""
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(LIB), str(out), str(keep), ff], capture_output=True,
                       text=True, env=dict(os.environ), timeout=120)
    lines = p.stdout.split("\n")
    assert lines[0] == "sandbox", (p.stdout, p.stderr[-500:])
    got = dict(x.split(" ", 1) for x in lines[1:] if " " in x)
    want = {"nuovo": "scritto", "vecchio": "negato", "link": "negato", "link_append": "negato",
            "dietro_symlink": "negato", "rea_home_append": "scritto", "devnull": "scritto", "ffmpeg_nuovo": "0"}
    assert {k: got.get(k) for k in want} == want, (got, p.stderr[-500:])
    assert got["ffmpeg"] != "0" and got["ffmpeg_symlink"] != "0", got
    assert note.read_text(encoding="utf-8") == NOTE_TEXT and (out / "vecchio.txt").read_text() == "vecchio"


# ── Integrazione con rea-video vero (salta senza <YT_DATA>/venv-rea) ────────
def test_integration_real_rea():
    if not REAL_DATA or not (Path(REAL_DATA) / "venv-rea").is_dir():
        raise Skip("niente <YT_DATA>/venv-rea (yt-install --yes --with-reverse)")
    st = RV.rea_status(deep=False)
    if not st["installed"] or st["problems"]:
        raise Skip(f"rea-video non pronto: {st['problems'] or st.get('hint')}")
    clip = TMP / "itest" / "itest.mp4"
    clip.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ytcore.FFMPEG, "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3",
                    "-f", "lavfi", "-i", "smptebars=size=320x180:rate=25:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)], check=True)
    out = STUDIO / "work" / "ch" / "itest" / "reverse" / "itest"
    # data dir temporanea che punta a venv-rea e ai modelli veri: rea-home (sources.json) resta temporanea
    data = TMP / "data-itest"
    (data / "models").mkdir(parents=True, exist_ok=True)
    (data / "venv-rea").symlink_to(Path(REAL_DATA) / "venv-rea", target_is_directory=True)
    (data / "models" / "rea").symlink_to(Path(REAL_DATA) / "models" / "rea", target_is_directory=True)
    real_sources = Path(REAL_DATA) / "rea-home" / "sources.json"
    before = real_sources.stat().st_mtime_ns if real_sources.exists() else None
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "TMPDIR", "LANG", "YT_STUDIO",
                                                        "YT_CONFIG", "YT_VAULT", "YT_CHANNELS_DIRS")}
    env["YT_DATA"] = str(data)
    # HOME di chi lancia: una cartella vuota che deve restare vuota (rea ha come HOME la cartella del lancio)
    home = TMP / "home-itest"
    home.mkdir(exist_ok=True)
    env["HOME"] = str(home)
    py = [sys.executable, str(LIB / "reverse.py")]

    def yr(*args, cwd=None):
        return subprocess.run(py + list(args), capture_output=True, text=True, env=env, cwd=cwd, timeout=900)

    t0 = time.time()
    p = yr("decompose", str(clip), "-o", str(out))
    assert p.returncode == 0, p.stderr[-1500:]
    res = json.loads(p.stdout)
    print(f"    decompose: {res['shots']} inquadrature in {time.time() - t0:.0f} s · {res['verdict'][:70]}")
    assert (out / "VIDEO.md").is_file() and (out / "breakdown.json").is_file()
    html_text = (out / "report.html").read_text(encoding="utf-8")
    assert RV.CSP in html_text
    assert not re.search(r"""\b(?:src|srcset|poster)\s*=\s*["']?\s*(?:https?:)?//""", html_text, re.I)
    p = yr("summary", str(out))
    assert p.returncode == 0 and "Verdict" in p.stdout, p.stdout + p.stderr[-500:]
    p = yr("review", str(out))
    assert p.returncode == 0 and (out / "review_tasks.json").is_file() and (out / "review_answers.json").is_file(), p.stderr
    p = yr("apply-review", str(out), "--by", "youtube:producer")
    assert p.returncode in (0, 1) and "merged" in p.stdout, p.stdout + p.stderr[-500:]
    assert RV.CSP in (out / "report.html").read_text(encoding="utf-8")
    p = yr("tiles", ".", "--start", "0", "--end", "2", "--every", "0.5", "-o", "check_itest.jpg", cwd=str(out))
    assert p.returncode == 0 and (out / "check_itest.jpg").is_file(), p.stdout + p.stderr[-500:]
    p = yr("videomd", str(out), "--check")
    assert p.returncode == 0, p.stdout + p.stderr[-500:]
    # stessa cartella e stesso tratto: rea riscrive i suoi file. Con la sandbox di yt-reverse (file-write-data negato in
    # -o) passa solo se ogni scrittura crea un file nuovo (runner: open e ffmpeg); frames riscrive anche lui
    p = yr("decompose", str(clip), "-o", str(out))
    assert p.returncode == 0 and "Operation not permitted" not in p.stderr, p.stderr[-1500:]
    p = yr("frames", str(out))
    assert p.returncode == 0 and "Operation not permitted" not in p.stderr, p.stdout + p.stderr[-800:]
    multi = [str(x.relative_to(out)) for x in out.rglob("*") if x.is_file() and x.stat().st_nlink > 1]
    assert not multi, multi
    assert (data / "rea-home" / "sources.json").is_file()                    # rea ha ricordato il video qui…
    after = real_sources.stat().st_mtime_ns if real_sources.exists() else None
    assert after == before, "sources.json della data dir vera modificato"     # …e non nella data dir vera
    p = yr("decompose", str(clip), "-o", str(out), "--clip", "0-3")          # stessa cartella, altro tratto: no
    assert p.returncode == 2 and "cartella nuova" in p.stdout, p.stdout
    left = sorted(str(x.relative_to(home)) for x in home.rglob("*"))
    assert not left, f"scritto nella HOME di chi lancia: {left[:5]}"           # rea e le sue librerie: mai la home
    assert not list((STUDIO / "tmp").glob("yt-reverse-*")), "cartella temporanea del lancio non tolta"


def test_sanitize_report_real_rea_output():
    """report.html scritto da rea (tests/fixtures/rea-report-raw.html, non ancora ripulito; o YT_REA_SAMPLE_REPORT):
    filigrane data: e link intatti, l'immagine remota (testo letto dallo schermo in sintassi Markdown) tolta."""
    src = Path(os.environ.get("YT_REA_SAMPLE_REPORT") or HERE / "fixtures" / "rea-report-raw.html")
    raw = src.read_text(encoding="utf-8")
    assert RV.CSP not in raw and "REA-VIDEO" in raw                         # davvero grezzo
    new, removed, added = RV.sanitize_html(raw)
    assert added and new.count("Content-Security-Policy") == 2               # quella di rea resta, la nostra si aggiunge
    assert new.count('url("data:') == raw.count('url("data:') and raw.count('url("data:') >= 1
    assert new.count("href=") == raw.count("href=") and "https://github.com/JuneYaooo/rea-video" in new
    assert not re.search(r"""\b(?:src|srcset|poster)\s*=\s*["']?\s*(?:https?:)?//""", new, re.I)
    if not os.environ.get("YT_REA_SAMPLE_REPORT"):
        assert removed == 1 and "evil.example" not in new and 'src="shots/shot_001_first.jpg"' in new, removed
        assert 'src="stems/vocals.wav"' in new
    assert RV.CSP in new and "REA-VIDEO" in new
    again, removed2, added2 = RV.sanitize_html(new)
    assert again == new and removed2 == 0 and not added2


TESTS = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]


def main() -> int:
    flt = sys.argv[1] if len(sys.argv) > 1 else ""
    failed = 0
    try:
        for t in TESTS:
            if flt and flt not in t.__name__:
                continue
            t0 = time.time()
            try:
                t()
                print(f"ok    {t.__name__} ({time.time() - t0:.2f} s)")
            except Skip as s:
                print(f"salto {t.__name__}: {s}")
            except Exception:  # noqa: BLE001
                failed += 1
                print(f"FAIL  {t.__name__}")
                traceback.print_exc()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"{'tutti ok' if not failed else f'{failed} falliti'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
