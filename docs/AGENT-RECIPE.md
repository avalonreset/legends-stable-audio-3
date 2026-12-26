# Legends Stable Audio 3 Agent Recipe

Deterministic operator procedure for `legends-stable-audio-3` (`v0.2.1`). Loaded by `cto-legends handoff legends-stable-audio-3`. Do not register a separate per-module skill.

Machine-readable route catalog with credit/cost tags: [routes.json](../routes.json).

## 1. Readiness & Diagnostics

Verify local package readiness and hardware/backend capabilities before planning or generating audio:

```bash
legends-sa3 doctor --offline
```

- `legends-sa3 doctor` (and `legends-sa3 doctor --offline`) inspects local Python, `ffmpeg`, `ffprobe`, PyTorch, CUDA/MPS availability, the optional `stable_audio_3` runtime, and VRAM capacity without requiring network access, model weights, or API keys.
- Validate the bundled portable recipe reference library at any time with:

```bash
legends-sa3 skill validate
```

- Inspect all allowlisted Hugging Face models, pinned 40-char commit SHAs, gated status, license terms, and size guidance offline with:

```bash
legends-sa3 download-model --list-models --json
```

## 2. Complete CLI Command Surface

| Command | Purpose | Mutates Local State / Network |
| --- | --- | --- |
| `legends-sa3 doctor [--offline] [--json \| --text]` | Inspect platform, Python, `ffmpeg`/`ffprobe`, PyTorch, CUDA/MPS, `stable_audio_3` runtime, and VRAM | Read-only |
| `legends-sa3 prompt [--style "<prompt>" \| --prompt "<prompt>"] [--recipe lofi-study\|trip-hop-trance \| --genre lofi-study\|trip-hop-trance] [--bpm <n> \| --omit-bpm] [--allow-vocals] [--negative-prompt "<text>"] [--custom-style "<text>"] [--count <n>]` | Preview expanded metadata-plus-prose Stable Audio 3 prompts and negative-prompt status | Read-only |
| `legends-sa3 plan [--hours <n>] [--minutes <n>] [--vram-gb <n>] [--track-seconds auto\|<n>] [--crossfade <sec>]` | Calculate VRAM-aware segment duration, track count, and total assembled mix duration | Read-only |
| `legends-sa3 production-plan --minutes <n> [--song-seconds 380] [--overlap-estimate 12] [--runtime-intent approximate\|minimum\|exact] [--credits-per-job 26]` | Plan full-length hosted Large songs, set runtime, and estimated credit cost (defaults to conservative 26-credit ceiling; also reports live published 8-credit total) | Read-only |
| `legends-sa3 arrange --plan <arrangement.json> --output <out.wav> [--overwrite] [--allow-external-sources]` | Render explicit per-pair musical cues, independent fades, and float WAV master | Writes WAV + receipt JSON |
| `legends-sa3 download-model --list-models [--json]` | List all six allowlisted Stability AI Hugging Face models with pinned 40-char SHAs, license notes, and download size guidance | Read-only |
| `legends-sa3 download-model [--model <key\|alias>] --output <dir> [--revision <40-hex-sha>]` | Download allowlisted Stability AI weights at an immutable 40-char commit SHA (excludes pickle checkpoints and native shared libraries) | Downloads model weights |
| `legends-sa3 generate --model-dir <dir> [--stable-audio-repo <dir>] [--style "<prompt>" \| --prompt "<prompt>"] [--recipe lofi-study\|trip-hop-trance \| --genre lofi-study\|trip-hop-trance] [--bpm <n> \| --omit-bpm] [--allow-vocals] [--negative-prompt "<text>"] [--hours <n>] [--minutes <n>] [--vram-gb <n>] [--track-seconds auto\|<n>] [--crossfade 12] [--steps 8] [--cfg-scale 2.0] [--seed-base 60470000] [--bitrate 320k] [--custom-style "<text>"] [--lora-ckpt-path <path.safetensors>] [--lora-strength <f>] [--mix-policy active-cue\|strict] [--quality-gate warn\|fail\|off] [--cue-threshold-db -50.0] [--silence-threshold-db -80.0] [--cue-padding-seconds 0.25] [--overwrite] --output <dir>` | Generate single tracks or resumable multi-track batches locally on Stable Audio 3 Medium (instrumental runs default to `--cfg-scale 2.0` so negative prompts apply; `--allow-vocals` defaults to `1.0`; explicit `--cfg-scale 1.0` warns that negative prompts are bypassed) | Writes audio + manifest |
| `legends-sa3 analyze --input-dir <dir> [--pattern "*.mp3"] [--max-tracks 500] [--sample-rate 44100] [--channels 2] [--cue-threshold-db -50.0] [--silence-threshold-db -80.0] [--cue-padding-seconds 0.25] [--json-output <file>] [--overwrite]` | Analyze source tracks for near-silent heads/tails and active cue starts | Read-only (writes optional JSON) |
| `legends-sa3 mix --input-dir <dir> --output <master.mp3> [--pattern "*.mp3"] [--max-tracks 500] [--crossfade 12] [--sample-rate 44100] [--bitrate 320k] [--mix-policy active-cue\|strict] [--quality-gate warn\|fail\|off] [--cue-threshold-db -50.0] [--silence-threshold-db -80.0] [--cue-padding-seconds 0.25] [--overwrite]` | Stream-crossfade multiple tracks into a continuous MP3 master and verify with `ffprobe` | Writes MP3 + `.manifest.json` |
| `legends-sa3 large plan [--operation text-to-audio\|audio-to-audio\|inpaint] --prompt "<prompt>" [--duration 380] [--seed 0] [--steps 8] [--cfg-scale 1.0] [--output-format wav\|mp3] [--audio <file>] [--strength 1.0] [--mask-start 30] [--mask-end <sec>] [--credits-per-job <n>]` | Preview a hosted Stable Audio 3 Large REST request offline without spending credits, including the 8-vs-26 credit warning | Read-only |
| `legends-sa3 large generate [--operation text-to-audio\|audio-to-audio\|inpaint] --prompt "<prompt>" [--duration 380] [--seed 0] [--steps 8] [--cfg-scale 1.0] [--output-format wav\|mp3] [--audio <file>] [--strength 1.0] [--mask-start 30] [--mask-end <sec>] --output <file> [--receipt <path>] --confirmed-live-credits <n> --confirm-paid [--poll-interval 10] [--request-timeout 120] [--result-timeout 1800] [--max-result-retries 5] [--overwrite]` | Submit, poll, validate, and download one paid Stable Audio 3 Large job with atomic receipts and billed-credit header reporting | Paid network call + writes audio |
| `legends-sa3 large result --generation-id <id> --output <file> [--output-format wav\|mp3] [--receipt <path>] [--poll-interval 10] [--result-timeout 1800] [--max-result-retries 5] [--overwrite]` | Resume polling and download an existing paid Large job without re-submitting and print any returned billed-credit headers | Network GET + writes audio |
| `legends-sa3 lora-studio status [--root <dir>] [--adapters-dir <dir>]` | Inspect Underfit LoRA Studio installation and local adapter registry | Read-only |
| `legends-sa3 lora-studio install [--root <dir>] [--update] [--run-underfit-install] [--with-setup] [--backend sa3\|sat]` | Clone or update the pinned Underfit LoRA Studio repository | Writes `.legends/lora-studio` |
| `legends-sa3 lora-studio start [--root <dir>] [--host 127.0.0.1] [--port 8787] [--state-dir <dir>] [--models-dir <dir>]` | Run the Underfit LoRA Studio dashboard in the foreground | Foreground local server |
| `legends-sa3 lora-studio import <source.safetensors> [--name <name>] [--source-run <id>] [--adapters-dir <dir>] [--overwrite]` | Import a `.safetensors` LoRA checkpoint into the local adapter registry | Writes `.legends/adapters` |
| `legends-sa3 lora-studio list-adapters [--adapters-dir <dir>]` | List imported `.safetensors` adapters and verify SHA-256 integrity | Read-only |
| `legends-sa3 skill path` | Print the installed canonical skill reference bundle path | Read-only |
| `legends-sa3 skill validate [--path <dir>]` | Validate the bundled or supplied skill reference bundle | Read-only |
| `legends-sa3 skill install --target <dir>` | Copy the bundled operating reference library (`RECIPE.md` + `references/`) into an explicit target | Writes `<target>/legends-stable-audio-3` |

## 3. Hosted Large Pricing & Live API Empirical Verification

- **Live empirical verification (2026-12-03):** A live Stability Platform Stable Audio 3 generation debited **8 credits ($0.08)** (confirmed via live account balance delta `341 -> 333`), matching Stability Docs MCP (`"Flat rate of 8 credits per successful generation"`), `https://platform.stability.ai/pricing` (`dateModified: 2026-11-16`), `https://platform.stability.ai/llms.txt`, and `https://docs.stability.ai/api-reference/stable-audio/{text-to-audio,audio-to-audio,inpaint}.md` (`1 credit = $0.01`).
- **Historical / prior v2beta discrepancy:** Earlier Stability Platform v2beta references and cached `llms.txt` snapshots listed **26 credits ($0.26)** per generation (a 3.25x spread).
- **Conservative preflight policy:** `hosted.py`, `production.py`, `legends-sa3 large plan`, and `legends-sa3 production-plan` keep **26 credits** as the default conservative budget ceiling (`REFERENCE_CREDITS = 26`, `CONSERVATIVE_REFERENCE_CREDITS = 26`) while exposing `published_reference_credits: 8` (`PUBLISHED_REFERENCE_CREDITS = 8`) and `--credits-per-job` override support so preflight checks never silently underestimate spend.
- **Live API balance lag, billing headers, and C2PA re-signing (observed 2026-12-03):**
  - `GET /v2beta/audio/results/{id}` currently returns **no billing headers** (`x-credits-*`, `content-cost`, `seed`, `finish-reason`), though `legends-sa3 large generate` and `large result` still extract, print, and record them in JSON receipts whenever returned.
  - `GET /v1/user/balance` exhibits **~30-45s eventual-consistency lag** after generation completion; wait before reconciling post-run balance deltas.
  - Repeated `legends-sa3 large result --generation-id <id>` GETs cost **0 additional credits** and return **bit-exact identical PCM audio** (`data` chunk identical), while Stability freshly signs a trailing **C2PA JUMBF** provenance chunk per download, so container-level file SHA-256 changes on each GET.
- **Live confirmation gate:** Always check live pricing and your account balance before passing `--confirmed-live-credits <n> --confirm-paid` to `legends-sa3 large generate`.

## 4. Pinned Hugging Face Model Registry

All six allowlisted repositories are pinned to immutable 40-character commit SHAs verified on `2026-12-03` (`legends-sa3 download-model --list-models`). `download-model` blocks pickle checkpoints (`*.bin`, `*.ckpt`, `*.pkl`, `*.pt`, `*.pth`) and native shared libraries (`*.so`, `*.dll`, `*.dylib`), and refuses symlinks before and after download.

| Model Key (Alias) | Hugging Face Repo | Pinned 40-Char SHA | Access & License | Approx. Size |
| --- | --- | --- | --- | --- |
| `stable-audio-3-medium` (`medium`) | `stabilityai/stable-audio-3-medium` | `d4d3579395a8ac0df4ab13b5b1d7138ce7290f81` | Gated (`hf auth login`); Stability AI Community + Gemma | `~9.7 GiB` |
| `stable-audio-3-medium-base` (`medium-base`) | `stabilityai/stable-audio-3-medium-base` | `c397d9a6912dc8b1f71a80e7b9673f4d307e7f8c` | Public; Stability AI Community + Gemma | `~9.7 GiB` (excludes `svd_bases.pt`) |
| `stable-audio-3-small-music` (`small-music`) | `stabilityai/stable-audio-3-small-music` | `8bdfb53c6b0fbc62113cd571fd37373efe15fa14` | Gated (`hf auth login`); Stability AI Community + Gemma | `~3.3 GiB` |
| `stable-audio-3-small-sfx` (`small-sfx`) | `stabilityai/stable-audio-3-small-sfx` | `05ca3857881c94a2b84026b1111c537d78f5f9f0` | Gated (`hf auth login`); Stability AI Community + Gemma | `~3.3 GiB` |
| `stable-audio-3-optimized` (`optimized`) | `stabilityai/stable-audio-3-optimized` | `30cb2644da54bfa63275d1bc7f1fa67fc718680f` | Public; Stability AI Community + Gemma | `~135 GiB` (MLX/ONNX/TensorRT/TFLite; excludes `cpu-amx` `.so`/`.bin`) |
| `stable-audio-open-small` (`open-small`) | `stabilityai/stable-audio-open-small` | `ea2772170fc06f80dfd02bea6e57a44d9d4bc9d3` | Gated (`hf auth login`); Stability AI Community | `~1.6 GiB` (safetensors + configs; excludes `.ckpt`) |

## 5. Adjacent Reference Surface: Stability AI Official Docs MCP (Ambient MCP Off)

`legends-stable-audio-3` operates via deterministic CLI commands and does **not** require or enable any ambient MCP daemon (`ambient_mcp: false`).

When an operator or coding agent wants to query live Stability AI REST API documentation (pricing updates, endpoint parameters, or error codes) without scraping HTML, Stability AI hosts a public, unauthenticated, read-only **Docs MCP server**:

- **Streamable HTTP URL:** `https://docs.stability.ai/mcp`
- **Documentation & setup guide:** `https://docs.stability.ai/ai/docs-mcp` (Platform portal: `https://platform.stability.ai`, docs root: `https://docs.stability.ai`)
- **Cost & auth:** `$0` (0 credits, no API key required; searches and reads Stability documentation only and never calls paid generation endpoints)
- **Usage boundary:** Treat it strictly as an optional, opt-in reference surface alongside `legends-sa3`. Never install it globally without user consent, and always execute actual generation, recovery, and receipt tracking through `legends-sa3`.

## 6. Standard Operating Procedure

1. **Surface routing**: Determine whether the user wants local Medium/Small generation, hosted Large API generation, cue-sheet arrangement (`production-plan` + `arrange`), or active-cue MP3 mixing (`analyze` + `mix`). Never silently substitute one surface for another.
2. **Readiness & planning**:
   - Run `legends-sa3 doctor --offline`.
   - Preview prompts with `legends-sa3 prompt --style "<brief>" --count 3`.
   - Plan segment counts with `legends-sa3 plan` (local Medium) or `legends-sa3 production-plan` / `legends-sa3 large plan` (hosted Large).
3. **Model & paid-action gates**:
   - For local models: run `legends-sa3 download-model --list-models` to verify size and gated status; require the user to accept Stability AI and Gemma gated terms on Hugging Face (`hf auth login`) before downloading gated repositories.
   - For hosted Large: preview with `legends-sa3 large plan` first, verify live platform credit cost (confirming whether your account bills the live published `8` credits or prior `26`-credit tier), and require explicit user confirmation before passing `--confirmed-live-credits <n> --confirm-paid` to `legends-sa3 large generate`. Never retry paid POST submissions automatically; recover interrupted jobs with `legends-sa3 large result --generation-id <id>`.
4. **Post-generation verification**:
   - Inspect generated tracks with `legends-sa3 analyze` or assemble with `legends-sa3 arrange` / `legends-sa3 mix`.

## 7. EDR and Security Guardrails

- **No hidden consoles or shell wrappers**: Never spawn background shells, hidden console windows, or execution-policy bypass shell wrappers. All subprocess invocations (`ffmpeg`, `ffprobe`, `git`) use explicit argument arrays (`shell=False`).
- **No credential harvesting**: Never read local browser profile databases, DPAPI stores, or third-party credential stores. Read `STABILITY_API_KEY` only from explicit environment variables and redact secrets from all receipts and logs.
- **Weight & media hygiene**: Never commit or bundle `.safetensors`, `.ckpt`, `.pt`, `.pth`, `.onnx`, `.bin`, `.wav`, `.mp3`, or `.flac` artifacts into git or release distributions.
- **Pinned third-party code**: Underfit LoRA Studio is pinned to reviewed commit `3cb098f6b402940a09bf950c934d8b2a1e250f9f` (DoRA row-norm bake-on-save and SA3 `--pretrained-name` fix) with origin, commit, required-file, and MIT license SHA-256 verification prior to execution.
