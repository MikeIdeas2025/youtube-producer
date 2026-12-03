# Third-party notices

YouTube Producer includes or downloads software, models, fonts and data made by others. This file lists what the repository **redistributes** and what the installer **downloads** onto the operator's Mac, with the licence of each. The detailed register (what is installed live, what is copied, what is only an idea rewritten in our words, update rules) is `plugins/youtube/docs/yt/vendor/NOTICE.md`.

Last reviewed: 2026-12-02. Licences were read from the upstream LICENSE files, release pages and model cards on that date. Where a licence could not be established, this file says so instead of guessing.

---

## 1. rea-video (redistributed, unmodified)

| | |
|---|---|
| Project | rea-video — https://github.com/JuneYaooo/rea-video |
| Licence | Apache License 2.0 |
| Copyright | Copyright 2026 JuneYaooo |
| Pinned commit | `8fbe4145c2f18c60c03484b3fa7020e956be9e10` |
| What this repository contains | `plugins/youtube/scripts/yt/vendor/rea-video/`: the Python wheel `rea_video-0.1.0-py3-none-any.whl` built from that commit, **unmodified**, with upstream `LICENSE` and `NOTICE` next to it. Its SHA-256 is recorded in `plugins/youtube/scripts/yt/setup/rea-pins.json`; how it was built and how to rebuild it are in that folder's `README.md`. Also `plugins/youtube/scripts/yt/tests/fixtures/rea-report-raw.html`, a test fixture: a trimmed `report.html` written by rea-video for a synthetic clip, which carries rea's report CSS and watermark verbatim (Apache-2.0, same notice) |
| How it is used | Only through the toolkit command `yt-reverse`, in its own Python environment, installed with `install.sh --with-reverse`. The wrapper changes behaviour at runtime only: scrubbed environment, Python started without `site` (no `.pth` code), network denied inside the process, only the toolkit's ffmpeg and ffprobe allowed as subprocesses, onnxruntime telemetry off, VLM and Gemini clients replaced by stubs, a strict content policy in `report.html` from the moment it is written, an allowlist of subcommands, remote images removed from `report.html`. rea's own reports keep its «REA-VIDEO» watermark and links |
| Not in this repository | rea's agent skill and its installer (`install_skill.sh`), demo media |
| In the wheel but never used | The wheel is unmodified, so it still contains rea's remake and generation code (Capsule Cinema integration, `remake`, `plan`, `drive`, `code-remake`, `capabilities/`) and, in its `METADATA`, upstream's README with its sponsor section. `yt-reverse` never runs that code (blocked subcommands, `guard.sh` rule 9) and nothing in the plugin reads or shows that text |

Upstream NOTICE, reproduced as required by Apache-2.0 §4(d):

```
rea-video
Copyright 2026 JuneYaooo

Licensed under the Apache License, Version 2.0.
```

**Adapted documentation.** `plugins/youtube/docs/yt/knowledge/14-reverse-engineering.md` translates, abridges and adapts parts of rea-video's skill (`skills/rea-video/SKILL.md`) and references (`review.md`, `taxonomy.md`, `materials.md`, `audio.md`, `output-template.md`). The statement of changes is at the top of that file: translated from Chinese and shortened, commands rewritten for `yt-reverse`, VLM setup, remake and generation, sponsor and installer material removed, this plugin's compliance rules added.

---

## 2. Models downloaded by `install.sh --with-reverse` (not in this repository)

The installer downloads these files from the URLs pinned in `plugins/youtube/scripts/yt/setup/rea-pins.json`, checks each SHA-256 and stores them in the plugin's data folder (`<data_dir>/models/rea/`). They are not committed, not redistributed and not modified; they are used for local analysis only.

| Model file | Used for | Source | Licence |
|---|---|---|---|
| `UVR-MDX-NET-Inst_HQ_3.onnx` | separating voice from music | release `all_public_uvr_models` of https://github.com/TRvlvr/model_repo | **No licence stated by the publisher** (checked 2026-12-02). The Ultimate Vocal Remover GUI code (https://github.com/Anjok07/ultimatevocalremovergui) is MIT and asks for credit; whether that covers the model is unknown |
| `bandit-v2-multi.onnx` | separating dialogue, music and effects | ONNX conversion with unchanged weights, release `separator-models-v1` of https://github.com/xuankhanh/MediaDownloader, converted from BandIt v2 commit `d5563d9` (https://github.com/kwatcharasupat/bandit-v2, code Apache-2.0) | **CC BY-SA 4.0** (https://creativecommons.org/licenses/by-sa/4.0/; weights: https://zenodo.org/records/12701995). Attribution, as upstream states it in rea-video's `effects.py`: BandIt v2, Watcharasupat, Wu and Orife, "Remastering Divide and Remaster", arXiv:2407.07275; the ONNX file is, per the same source, a conversion with unchanged weights |
| `face_detection_yunet_2023mar.onnx` | finding faces (never identifying them) | https://github.com/opencv/opencv_zoo (models/face_detection_yunet) | MIT |
| `en_PP-OCRv4_rec_mobile.onnx` | reading on-screen text in Latin script | RapidOCR v3.10.0 (https://github.com/RapidAI/RapidOCR), downloaded from modelscope.cn | Apache-2.0 |

The Chinese text detector, classifier and recogniser bundled inside the `rapidocr-onnxruntime` wheel (installed from PyPI) are Apache-2.0.

rea-video can also download speech recognition and speaker models (SenseVoice, Silero VAD, pyannote segmentation, 3D-Speaker). This plugin turns those stages off and never installs or downloads them.

---

## 3. Python packages of the rea-video environment (installed from PyPI)

`install.sh --with-reverse` installs the packages listed, with exact versions and hashes, in `plugins/youtube/scripts/yt/setup/rea-requirements-macos-arm64.txt` (onnxruntime, opencv-python-headless, rapidocr-onnxruntime, numpy, pillow, PyYAML, videomd, shapely, pyclipper and their dependencies). They are installed from PyPI, not redistributed by this repository; each keeps the licence declared in its own package metadata. Licences checked during the audit: onnxruntime MIT; opencv-python-headless, rapidocr-onnxruntime and videomd Apache-2.0; numpy, shapely, pyclipper and pillow BSD or MIT. The remaining dependencies were not reviewed one by one.

---

## 4. Other third-party material in this repository

Listed in full, with sources and obligations, in `plugins/youtube/docs/yt/vendor/NOTICE.md`. In short:

| Material | Where | Licence |
|---|---|---|
| video-use helpers (`pack_transcripts.py`, `timeline_view.py`, `render.py`, `grade.py`), modified with a header in each file | `plugins/youtube/scripts/yt/vendor/video_use/` | MIT, Copyright (c) 2026 Browser Use (`LICENSE` in the same folder; details in `docs/yt/vendor/video_use_NOTICE.md`) |
| Fonts Anton and Inter | `plugins/youtube/scripts/yt/assets/fonts/`, `assets/ass/fonts/`, `remotion/public/fonts/` | SIL Open Font License 1.1 (`OFL-*.txt` next to the files) |
| YouTube thumbnail surface geometry | `plugins/youtube/scripts/yt/data/surfaces.json` | CC BY 4.0, Engaged Views (attribution block in the file) |
| Methods adapted from MIT and Apache-2.0 skill repositories | knowledge pack and skills, rewritten in our words | attributions in `docs/yt/vendor/NOTICE.md` §3 |

Tools and models installed by `install.sh` or as separate plugins (ffmpeg-full, whisper.cpp and its models, Parakeet, Senko, rembg with BiRefNet, MediaPipe, auto-editor, Playwright, Remotion, HyperFrames, `/watch`) are not redistributed here; their licences and our usage rules are in `docs/yt/vendor/NOTICE.md` and `docs/yt/vendor/REMOTION_LICENSE_NOTE.md`. Transcription may use NVIDIA Parakeet TDT 0.6B v3, licensed CC BY 4.0, https://creativecommons.org/licenses/by/4.0/.
