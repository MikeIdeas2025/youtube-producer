# rea-video (vendored, unmodified)

[rea-video](https://github.com/JuneYaooo/rea-video) reverse-engineers a video shot by shot: cuts and transitions,
live action / AI-generated / rendered, on-screen text, rhythm, separated voice and music. YouTube Producer runs it
only through `yt-reverse` (`lib/reverse.py`), locally and with the network closed.

| | |
|---|---|
| Source | https://github.com/JuneYaooo/rea-video |
| Commit | `8fbe4145c2f18c60c03484b3fa7020e956be9e10` (version 0.1.0) |
| Licence | Apache-2.0, `LICENSE` and `NOTICE` here (copied unchanged from the repository root; identical to the copies in the wheel's `dist-info/licenses/`) |
| Wheel | `rea_video-0.1.0-py3-none-any.whl`, 679,801 bytes, sha256 `ec97d24346d878cae9e5a5ee6499c7188e826e8ba45c408eb985db7bbf25aa61` |

The pins (commit, wheel sha256, model URLs and sha256, package versions) live in one place,
`scripts/yt/setup/rea-pins.json`, read by `install.sh --with-reverse`, `yt-reverse status` and `yt-doctor`.

## How it is installed

`install.sh --with-reverse` creates `<data>/venv-rea` with uv and Python 3.12, then:

1. `uv pip sync --require-hashes setup/rea-requirements-macos-arm64.txt` (the full hash-pinned closure of rea's core
   dependencies plus the `[ocr]` extra, not `[asr]`; installed exactly as listed, without resolving dependencies,
   because `setup/rea-overrides.txt` drops `opencv-python`, which `rapidocr-onnxruntime` declares and which would
   overwrite the `cv2` of `opencv-python-headless` with OpenCV 5; `sync` also removes what the lock does not list, so a
   pin bump leaves nothing behind);
2. checks this wheel's sha256 against the pin and installs it with `--no-deps`;
3. downloads the models `decompose --no-asr --no-speakers --ocr-lang en` needs into `<data>/models/rea` from their
   pinned URLs, verifying each sha256 (see the table below);
4. verifies `cv2` < 5, no `opencv-python`, `rapidocr_onnxruntime` imports, no `.env` next to the package.

`setup/rea-requirements-windows-x64.txt` is the same lock for `x86_64-pc-windows-msvc`, unused until the Windows port.

Nothing else from the upstream repository is used: not `scripts/install_skill.sh`, not the skill or its references
(VLM keys, remake, Capsule Cinema, ChatCut), not the `pdf` command.

## Runtime behaviour changed without modifying the package

`lib/rea_runner.py` starts `rea_video.cli.main(argv)` in `<data>/venv-rea` with `python -I -S -B -X utf8 -X
pycache_prefix=<empty run folder>` (`-S`: no `site` module, so no `.pth` file or `sitecustomize` of the environment
runs; the prefix: no `.pyc` from the environment's `__pycache__` folders is read, the code comes from the sources).
Before each run `lib/reverse.py` checks every file of the installed `rea_video` package against the vendored wheel
(SHA-256 file by file; changed, extra or missing files stop the run), and on macOS closes itself and every process it
starts in a system sandbox (`sandbox_init`): no writes under configured vaults or synced folders, no network. When it
already runs inside another sandbox (Codex, Claude Code's sandbox mode), where macOS allows no second one, it asks the
kernel (`sandbox_check`) whether that sandbox lets it write in a configured vault, a profile's `vault.deliverables`
folder or `Library/Mobile Documents` / `Library/CloudStorage` of either home, and stops with exit 2 if it does or if
the question cannot be asked (`status` excepted). The runner runs in an environment rebuilt from scratch by
`lib/reverse.py` (PATH with the toolkit's ffmpeg first, HOME and TMPDIR/TEMP both set to the run's own temporary
folder, deleted afterwards, so nothing lands in a real home; `REA_VIDEO_HOME=<data>/rea-home`,
`REA_VIDEO_MODELS=<data>/models/rea`, `REA_VIDEO_LANG`, `ORT_DISABLE_TELEMETRY=1`, `PYTHONUTF8=1`, `YT_REVERSE_TOOLS`
with the exact paths of the toolkit's ffmpeg and ffprobe; no API keys). Before importing anything from the
environment the runner:

- installs a `sys.addaudithook` that denies name resolution and any non-`AF_UNIX` `socket.connect` / `sendto` /
  `sendmsg` / `bind` and `urllib` requests (fail closed: the models are pre-seeded), and any process other than the
  toolkit's `ffmpeg` and `ffprobe` (resolved like `subprocess` does, compared by real path) and the system's `sysctl`
  and `dot_clean`;
- only then appends the environment's `site-packages` to `sys.path` (found from the unresolved interpreter path, next to
  `pyvenv.cfg`);
- calls `onnxruntime.disable_telemetry_events()` when available (on macOS the 1DS telemetry of the PyPI wheel only
  stops with `ORT_DISABLE_TELEMETRY=1`, which `bin/_run` exports for every `yt-*` command);
- removes `GEMINI_*`, `GOOGLE_API_KEY`, `REA_VLM_*`, `REA_GEMINI_MODEL`, `CAPSULE_CINEMA_*`, `REA_VIDEO_ENGINE_ROUTES`,
  `REA_CHROME`, `HF_*`, `HUGGINGFACE_*` from its own environment, if any got there;
- replaces `rea_video.vlm.make_client` with a function returning `None` and `rea_video.gemini.configured` with one
  returning `False` (before `rea_video.pipeline` binds `make_client` by name), and `rea_video.cli._env` with a no-op
  (no `.env` file is ever loaded);
- puts the wrapper's strict content policy (`default-src 'none'; img-src 'self' data: file:; style-src
  'unsafe-inline'; media-src 'self' file:`) in front of `rea_video.report._CSP`, so every `report.html` rea writes
  fetches nothing from the network from the start (the runner stops if `_CSP` is missing: a new rea needs a new
  runner);
- makes every write create a new file: `open`, `io.open` and `os.open` calls that would truncate an existing file
  remove that name and create a new one (`O_CREAT|O_EXCL|O_NOFOLLOW`: a symbolic link is not followed when it is the last
part of the name, links in the folders above are), and appending to or editing a file with more
  than one name is refused; rea's `ffmpeg` runs with `-n` instead of `-y` after its output name is removed, and image
  sequences and `-update` frames come back through a pipe (`-f image2pipe`, the same bytes) and are written the same
  way. A hard link planted in the output folder does not carry rea's output into the file it points to; without the
  `yt-reverse` sandbox (inside another sandbox, or on Windows) one gap is left, the few microseconds between ffmpeg's
  `-n` check and its open. On macOS the system sandbox of `yt-reverse` also denies opening an existing file for writing
  anywhere except `/dev` and `<data>/rea-home`, which closes that gap. Only file contents are covered: metadata of a
  file that also has a name in the output folder can still change.

`yt-reverse` also allows only the local subcommands (`survey`, `decompose`, `summary`, `review`, `apply-review`,
`moments`, `tiles`, `frames`, `videomd`, `stems`, `probe`), always adds `--no-vlm` (and `--no-asr --no-speakers` to
`decompose`), rejects `--vlm`, `--env-file`, `--meta`, `--engine`, `--max-vlm-shots`, `--asr-lang`, keeps inputs and
outputs local and inside the studio (never in the vault, in synced folders or in folders with links), keeps one
output folder per video and segment, checks that a package's source is the file `breakdown.json` names (SHA-256 of
the first 64 MiB), and strips remote references from `report.html` (adding the strict CSP if it is missing).
The REA-VIDEO watermark and links in rea's own `report.html` stay as attribution.

## Models

| File | Bytes | Licence |
|---|---|---|
| `UVR-MDX-NET-Inst_HQ_3.onnx` (stems) | 66,759,214 | no licence stated on the release page (UVR GUI code: MIT) |
| `bandit-v2-multi.onnx` (speech / music / effects) | 149,188,142 | CC BY-SA 4.0 (BandIt v2, Zenodo 12701995) |
| `face_detection_yunet_2023mar.onnx` (faces) | 232,589 | MIT (opencv_zoo) |
| `en_PP-OCRv4_rec_mobile.onnx` (OCR, `--ocr-lang en`) | 7,653,044 | Apache-2.0 (RapidOCR) |

URLs and sha256 are in `setup/rea-pins.json`. The Chinese/English OCR models are bundled in the
`rapidocr-onnxruntime` wheel (Apache-2.0).

## Rebuilding or bumping

1. Download the source at the new commit (`gh api repos/JuneYaooo/rea-video/tarball/<commit> > rea.tgz`) and read the
   diff since the pinned commit: network code (`util.fetch`, `vlm.py`, `gemini.py`), new subcommands, new model URLs,
   `cli._env`, `make_client`. The tarball of the current commit has sha256
   `516f2245829c439ea968c94a7dd2b4d6985c671a365fc4062fd578f35ac0807b`.
2. Build: in the extracted folder, `uv build --wheel --build-constraint <file with setuptools==84.2.1> --out-dir <dir> .`
   A rebuild of the current commit gives the same `rea_video/` and `dist-info/` trees (`diff -r`), not a
   byte-identical zip (timestamps): compare the trees with the vendored wheel, then pin the new file's sha256.
3. Replace the wheel, `LICENSE` and `NOTICE` here; update `setup/rea-pins.json` (commit, version, wheel path, sha256,
   bytes; models if rea changed them).
4. If rea's dependencies changed, edit `setup/rea-requirements-input.txt` and regenerate both locks from
   `scripts/yt/setup/` (choose an `--exclude-newer` date at least two weeks back):

   ```
   MACOSX_DEPLOYMENT_TARGET=14.0 uv pip compile rea-requirements-input.txt --python-platform aarch64-apple-darwin \
     --python-version 3.12 --only-binary :all: --override rea-overrides.txt --exclude-newer 2026-11-18T00:00:00Z \
     --generate-hashes -o rea-requirements-macos-arm64.txt
   uv pip compile rea-requirements-input.txt --python-platform x86_64-pc-windows-msvc --python-version 3.12 \
     --only-binary :all: --override rea-overrides.txt --exclude-newer 2026-11-18T00:00:00Z --generate-hashes \
     -o rea-requirements-windows-x64.txt
   ```

   and update `packages` in `setup/rea-pins.json`.
5. `install.sh --yes --with-reverse` (every pin change forces a reinstall of the venv), `yt-reverse status`,
   `tests/test_reverse.py`, `bin/guard.sh --selftest`.
