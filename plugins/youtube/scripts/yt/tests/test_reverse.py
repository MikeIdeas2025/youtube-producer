"""Test di yt-reverse (lib/reverse.py) e del runner di rea-video (lib/rea_runner.py). Niente pytest: assert semplici.

Coprono: elenco dei sottocomandi (uguale a quello di bin/guard.sh), sottocomandi e opzioni vietate (anche abbreviate
e prima del sottocomando), URL e protocolli come input, -o e cartelle fuori dallo studio (vault e cartelle
sincronizzate compresi), link nella cartella, una -o per video e tratto, VIDEO dentro -o, tiles -o che esce dal
pacchetto, sorgente del pacchetto con lo sha256 giusto, flag aggiunte dal wrapper, ambiente ripulito (nessuna chiave
arriva al processo di rea: interprete finto), .env e .pth estranei nella venv, report.html ripulito (anche un report
vero di rea, in tests/fixtures), tetto di 300 s e --clip, status in JSON, runner (pacchetto rea_video finto:
make_client e Gemini sostituiti, CSP rigida, rete e processi negati anche per percorso, .pth non letti con -S).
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


def fake_layout(root: Path):
    """reverse.py puntato su una data dir finta (venv, modelli, rea-home)."""
    return patched(RV, DATA_DIR=root, VENV=root / "venv-rea", MODELS=root / "models" / "rea", REA_HOME=root / "rea-home")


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
    sync = STUDIO / "cache" / "sync"
    with patched(ytcore, VAULT=STUDIO / "cache" / "vault"), patched(RV, CLOUD_DIRS=(sync,)):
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
    assert args[:5] == ["-I", "-S", "-B", "-X", "utf8"] and args[5] == str(RV.RUNNER) and args[6:] == ["probe", str(video)], args
    tmpdir = Path((root / "dump" / "tmpdir.txt").read_text().strip())
    assert tmpdir.is_relative_to(STUDIO / "tmp") and not tmpdir.exists(), tmpdir      # temporanea, poi tolta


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
    assert args[6:10] == ["decompose", str(out.resolve() / "_clip.mp4"), "-o", str(out.resolve())], args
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
    assert imports <= {"__future__", "os", "socket", "sys", "onnxruntime", "rea_video.gemini", "rea_video.vlm",
                       "rea_video.cli", "rea_video.report"}, imports
    m = re.search(r'^CSP = "([^"]+)"', text, re.M)
    assert m and m.group(1) == RV.CSP, "CSP del runner diversa da quella di reverse.py"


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
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR", "LANG", "YT_STUDIO",
                                                        "YT_CONFIG", "YT_VAULT", "YT_CHANNELS_DIRS")}
    env["YT_DATA"] = str(data)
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
    assert (data / "rea-home" / "sources.json").is_file()                    # rea ha ricordato il video qui…
    after = real_sources.stat().st_mtime_ns if real_sources.exists() else None
    assert after == before, "sources.json della data dir vera modificato"     # …e non nella data dir vera
    p = yr("decompose", str(clip), "-o", str(out), "--clip", "0-3")          # stessa cartella, altro tratto: no
    assert p.returncode == 2 and "cartella nuova" in p.stdout, p.stdout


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
