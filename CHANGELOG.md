# Changelog

All notable changes to `legends-stable-audio-3` will be documented here.

## 0.2.1 - 2026-12-26

### Changed

- Default local `legends-sa3 generate` to `--cfg-scale 2.0` on instrumental runs (`--allow-vocals` defaults to `1.0`) so negative prompts actively fire instead of being silently bypassed at `cfg_scale=1.0`. Explicit `--cfg-scale 1.0` overrides remain supported and emit a clear warning on `stderr` noting that negative-prompt suppression is inactive at `1.0`.
- Updated `legends-sa3 prompt` status reporting and local documentation to reflect the active instrumental `cfg_scale=2.0` default and explicit `1.0` bypass warning.
- Expanded `NEGATIVE_PROMPT_INSTRUMENTAL` in `src/legends_sa3/prompts.py` to block `chants`, `choir`, `vocal chops`, `piercing lead`, `harsh upper mids`, `sirens`, `sudden drops`, `trailer risers`, `cinematic booms`, and `abrupt genre switch` alongside `vocals`, `singing`, `rapping`, `speech`, `spoken words`, `crowd noise`, `harsh distortion`, `clipping`, and `jarring transition`.

### Fixed

- Removed `"granular vocal-like synth texture without words"` from the `trip-hop-trance` recipe's instrument pool in `src/legends_sa3/prompts.py` to prevent unintended vocal-like bleed in instrumental generations.

## 0.2.0 - 2026-12-03

### Added

- Expanded the pinned Hugging Face model registry in `hf_download.py` and `legends-sa3 download-model` to six allowlisted Stability AI repositories with live-verified 40-char commit SHAs, per-model license/size metadata, and `--list-models [--json]`: `stable-audio-3-medium` (`medium`), `stable-audio-3-medium-base` (`medium-base`), `stable-audio-3-small-music` (`small-music`), `stable-audio-3-small-sfx` (`small-sfx`), `stable-audio-3-optimized` (`optimized`), and `stable-audio-open-small` (`open-small`).
- Added machine-readable `routes.json` (`legends.routes/v1`) cataloging hosted Large, local model, LoRA Studio, active-cue mixing, and bundled skill routes with explicit cost/credit tags and the adjacent read-only Stability AI Official Docs MCP server (`https://docs.stability.ai/mcp`, ambient MCP off).
- Added hosted Large pricing transparency in `hosted.py`, `production.py`, and `cli.py`: `large plan` and `production-plan` expose both the live-verified `8`-credit rate (`$0.08`, empirically confirmed on 2026-12-03 via live balance delta `341 -> 333` and Stability Docs MCP alongside `platform.stability.ai/pricing`, `llms.txt`, and `v2beta` OpenAPI) and the conservative `26`-credit ceiling (`$0.26`) with configurable `--credits-per-job` and explicit discrepancy warnings; `large generate` and `large result` capture, print, and record any billed-credit response headers when returned, and document live `/v1/user/balance` ~30-45s eventual-consistency lag and per-GET C2PA JUMBF re-signing (bit-exact PCM, varying container SHA-256).

### Changed

- Widened `huggingface_hub` dependency bounds in `pyproject.toml` and `uv.lock` from `>=0.23,<2` to `>=0.23,<3` after auditing `snapshot_download` call signatures for `2.x` compatibility (zero removed kwargs such as `local_dir_use_symlinks` or `resume_download`).
- Updated the audited `dada-bots/underfit` LoRA Studio pin in `lora_studio.py` from `8a96800a58c0e8b82327fc04ac31c473ed900b73` to `3cb098f6b402940a09bf950c934d8b2a1e250f9f` (24 commits ahead: DoRA row-norm bake-on-save and Stable Audio 3 Gradio `--pretrained-name` fix; MIT license SHA-256 unchanged), and enforced repo-local `core.autocrlf=false` plus `-c core.autocrlf=false` on fetch/checkout with hardened CRLF license verification so Windows Git (`core.autocrlf=true`) keeps `LICENSE`, `install.sh`, and `run.sh` in pure LF.
- Documented Stability AI's official Docs MCP server (`https://docs.stability.ai/mcp`) as an optional adjacent read-only reference surface in `docs/AGENT-RECIPE.md` and refreshed model/pricing references across docs and the bundled skill library.

### Security

- Enforced strict 40-char lowercase hex commit SHA validation on `download-model --revision`, cross-platform symlink and Windows NTFS directory junction refusal (`_is_symlink_or_junction` with Python 3.12+ `os.path.isjunction` and Python 3.11 `os.lstat` reparse-tag fallback that avoids OneDrive cloud placeholder false positives) across `hosted.py`, `hf_download.py`, `cli.py`, `doctor.py`, `mixer.py`, `production.py`, and `sa3_runner.py`, and shared-library exclusion (`*.so`, `*.dll`, `*.dylib`) alongside pickle checkpoint blocks (`*.bin`, `*.ckpt`, `*.pkl`, `*.pt`, `*.pth`).

## 0.1.8 - 2026-12-02

- Ship canonical `cto-legends.com` homepage/documentation URLs, sync vendored `cto-legends` router skill pin (`ff90a8bd2348`), and standardize release artifact checksums.

## 0.1.7 - 2026-11-22

- Sync vendored `cto-legends` router skill pin (`69ddc4f68faa`), enforce LF line endings via `.gitattributes`, and standardize release artifact checksums.

## 0.1.6 - 2026-11-21

### Added

- Added `scripts/render_cards.py` and the 7 outlined Legends Font `r1` SVG design cards under `assets/cards/r1/` (`slot-1-agent-handoff.svg`, `slot-2-three-pillars.svg`, `slot-3-plain-english-chains.svg`, `slot-4-stable-audio-architecture.svg`, `slot-5-adhoc-vs-stable-audio.svg`, `slot-7-message-avalon-reset.svg`, and `slot-collection-star-shrine.svg`).

### Changed

- Rewrote `README.md` to the evergreen CTO Legends standard with copy-paste agent handoff, visual plain-english operator prompt chains, two-chamber preview-first and active-cue mastering architecture, ad-hoc vs deterministic audio studio comparison matrix, and collapsible reference drawers.
- Removed the duplicate root `assets/collection-star-shrine.svg` in favor of `assets/cards/r1/slot-collection-star-shrine.svg`.

## 0.1.5 - 2026-11-10

### Added

- Added `--overwrite` and `--allow-external-sources` flags to `legends-sa3 arrange`, `--overwrite` and `--max-tracks` to `legends-sa3 mix` and `legends-sa3 analyze`, `--overwrite` to `legends-sa3 generate`, and `--revision` to `legends-sa3 download-model`.
- Added `assets/stable-audio-3-youtube.png`, `bytes`, and `sha256` integrity entries to `assets/manifest.json` and expanded `scripts/check_release.py` to match the Gold-Standard static gate.

### Security

- Enforced symlink refusal (`CWE-59`), `1 MiB` JSON plan bounds, and base-directory path containment (`CWE-22`) on `arrange` manifests, `mix`, `analyze`, `generate`, and `hosted` receipt/output paths prior to `.resolve()`.
- Enforced `.safetensors`-only validation on `--lora-ckpt-path` in `sa3_runner.py` (`CWE-502`) and pinned default Hugging Face revision with pickle weight exclusion patterns (`*.bin`, `*.ckpt`, `*.pkl`, `*.pt`, `*.pth`) in `hf_download.py` (`CWE-494`).
- Hardened `ffprobe` and `ffmpeg` invocations with explicit `-i` / `--` argument terminators (`CWE-88`), strict `--bitrate` regex validation, subprocess timeouts, and `512 MiB` decoded PCM buffer bounds (`CWE-400`).
- Sanitized multipart upload filenames (`CWE-93`) and bounded HTTP response reads in `hosted.py`.

## 0.1.4 - 2026-11-05

### Added

- Added `docs/AGENT-RECIPE.md` with complete CLI reference and Windows Defender / EDR security guardrails, and added security guardrails to `AGENTS.md`.
- Added `--offline`, `--json`, and `--text` flags to `legends-sa3 doctor`.
- Added `assets/preview.png`, `assets/manifest.json`, and `scripts/check_release.py`.

### Changed

- Renamed the bundled package recipe entrypoint from `SKILL.md` to `RECIPE.md` under `src/legends_sa3/_bundled_skill/legends-stable-audio-3/` so `skills/cto-legends/SKILL.md` is the sole `SKILL.md` file in the repository.

## 0.1.3 - 2026-10-29

### Changed

- Raise minimum supported Python runtime to Python 3.11 (`requires-python = ">=3.11"`) across package metadata, documentation, and multi-OS CI.
- Upgrade release lockfile (`uv.lock`) with `uv 0.13.6`, bumping `pip` to `26.2.2` (fixing `CVE-2026-1703`) and `certifi` to `2026.10.23`.
- Harden `.github/workflows/contract.yml` with 40-character commit SHA action pins and explicit `contents: read` permissions.

## 0.1.2 - 2026-10-04

### Changed

- Hosted Large requests now explicitly default to 380 seconds for full songs.
  Explicit durations still support short cues and SFX; the provider's own
  omitted-field default remains 190 seconds.
- Replaced short dense-genre recommendations with full-length calibration,
  reuse of good candidates, separate discovery/production roles, and honest
  listening-review status. Approximate set length never implies body trims.

### Added

- `production-plan` separates individual song length from set runtime, estimates
  flat-rate job cost, and records exact edits as a separate explicit task.
- `arrange` renders a cue sheet with individual overlap lengths, linear or
  equal-power curves, optional independent incoming/outgoing fade lengths,
  source hashes, trim reasons and discovery promotion reasons.
- Streaming float WAV output preserves overlap headroom without clipping and
  preserves complete sources by default. Existing outputs are protected.
- Regression tests cover full-song defaults, explicit short overrides,
  approximate/exact planning, unpromoted discoveries, undocumented trims,
  invalid overlaps and actual sample counts through variable transitions.

## 0.1.1 - 2026-10-04

### Fixed

- Hosted Large result retrieval now sends the service-required `Accept:
  audio/*` header for both WAV and MP3. Format-specific Accept values caused
  HTTP 400 after an otherwise successful paid submission.
- Updated the portable Large reference with the correct header and existing-job
  recovery instructions. The requested format, response validation, pending
  receipts, and no-retry policy for paid submissions remain intact.
- Added a regression test for both output formats that rejects the former
  header and proves retrieval uses only GET.
- Refreshed the development dependency lock to urllib3 2.8.0 after the release
  audit identified three advisories affecting the previously locked 2.7.0.

## 0.1.0 - 2026-09-25

Router-native reset: the repo now vendors a pinned copy of the single
`cto-legends` router skill at `skills/cto-legends/SKILL.md` and no longer
registers `legends-stable-audio-3` as its own skill. Removed
`skills/legends-stable-audio-3`, the `.agents/skills` and `.claude/skills`
mirrors, the `CLAUDE.md`/`GEMINI.md`/`GROK.md` shims,
`gemini-extension.json`, `skill-package.json`, and the mirror-sync script.
The installable Python bundle (`legends-sa3 skill validate/install`) is
unchanged. Version reset to `0.1.0` as the router-native generation marker.

## 0.4.1 - 2026-09-03

### Changed

- Reworked the README around the agent-first value proposition, explicit surface
  routing, copyable installation paths, and the live public release.
- Linked the project to CTO Legends from the README and Python package metadata.
- Expanded CI to Windows, Ubuntu, and macOS across Python 3.10, 3.12, and 3.14.
- Aligned issue and generated-release categories with the actual product surfaces
  and repository labels.
- Updated Hugging Face authentication guidance to the current `hf auth login`
  command and documented the hosted `STABILITY_API_KEY` environment boundary.

### Fixed

- Removed stale README and security-policy language that still described the
  repository as private or unreleased.
- Corrected the canonical skill's five-surface count and synchronized every
  generated agent and package mirror.
- Added release checks that reject stale pre-publication statements in future
  candidates.

## 0.4.0 - 2026-09-03

### Added

- Added a canonical cross-platform skill package with generated Agent Skills and
  Claude mirrors, Codex/Grok/Claude/Gemini adapters, UI metadata, and deterministic
  sync/validation tooling.
- Added release-boundary checks for stale private positioning, token-shaped
  secrets, and forbidden model, adapter, and audio artifacts.
- Refreshed the repository banner to use the public `Legends Stable Audio 3`
  name without the retired point-oh suffix.
- Added least-privilege Windows and Ubuntu CI, release-content validation,
  clean sdist/wheel installation checks, secret scanning, dependency auditing,
  and SBOM/license-report generation.
- Added package-installed `legends-sa3 skill validate/install` commands and
  included the canonical skill bundle in built artifacts.
- Added guarded Stable Audio 3 Large REST planning and execution for
  text-to-audio, audio-to-audio, and inpaint, including asynchronous polling,
  atomic download, SHA-256, and secret-free receipts.
- Added a portable live-schema reference covering exact endpoints, parameters,
  paid-action gates, result handling, and web/API/DAW boundaries.
- Added interrupted-job recovery through `large result`, immediate pending
  receipts, upload preflight, response validation, public-safe file names,
  bounded safe-GET retries, and overwrite protection for hosted Large
  operations. Paid POSTs are never automatically retried.
- Added complete gated Medium bundle download support, including the required
  T5Gemma conditioner, local config wiring, and incomplete-bundle validation.
- Added `legends-sa3 --version`, cross-platform fresh-environment commands, and
  repository adapters in the source archive.
- Added security, support, citation, ownership, Dependabot, NOTICE, and asset
  provenance surfaces for the first public release.

### Changed

- Renamed the public project/repository target to `legends-stable-audio-3`.
- Licensed project-owned source and the current project-owned banner under
  Apache License 2.0, with PEP 639 metadata and explicit non-affiliation terms.
- Added the evidence-backed source-license record and kept model
  weights, hosted services, gated terms, datasets, adapters, and third-party
  components outside the project source-license scope.
- Updated the Stable Audio 3 operating skill for the prompting, adapter, hosted
  generation, receipt, and long-mix guidance recovered in the current worktree.
- Pinned Underfit to reviewed commit
  `8a96800a58c0e8b82327fc04ac31c473ed900b73` and required origin, commit,
  required-file, and license-hash verification before execution.
- Made source-export validation independent of Git metadata.

## 0.3.0 - 2026-06-07

### Added

- Added prompt-first generation with `--style` / `--prompt` for free-form Stable
  Audio requests.
- Added `legends-sa3 prompt` to preview expanded prompts before spending GPU
  time.
- Added `legends-sa3 analyze` to inspect generated source tracks for quiet heads,
  quiet tails, active-cue trims, and JSON reporting before mixing.
- Added `--negative-prompt`, `--allow-vocals`, and `--bpm` controls.
- Added a dedicated source-informed prompting guide.

### Changed

- Repositioned built-in presets as optional recipes instead of the primary user
  interface.
- Kept `--genre` as a compatibility alias for `--recipe`.
- Updated Codex, Claude, Gemini, and portable skill instructions around the new
  prompt-first workflow.

## 0.2.0 - 2026-06-07

### Added

- Added default `active-cue` mix policy for generated long masters.
- Added per-track cue analysis for quiet heads, near-silent tails, active cue
  starts, trim seconds, and manifest warnings.
- Added `--mix-policy`, `--quality-gate`, `--cue-threshold-db`,
  `--silence-threshold-db`, and `--cue-padding-seconds` CLI controls.
- Added synthetic tests for trimming generated dead air and rejecting all-silent
  tracks.

### Changed

- Reframed the project as an agentic Stable Audio 3 operator instead of only a
  long-form instrumental music factory.
- Clarified that crossfaded long-duration mixes are one workflow built from
  multiple bounded Stable Audio generations.
- Added a dedicated `trip-hop-trance` prompt preset for more driving, less chill
  generations.
- Kept `--mix-policy strict` available for exact raw-boundary crossfades.

## 0.1.1 - 2026-06-06

### Changed

- Marked the wrapper repository under the private-preview proprietary policy
  that applied at the time.
- Replaced MIT metadata with proprietary license language.
- Updated agent and release docs to keep wrapper redistribution rights separate
  from Stable Audio model and output terms.

## 0.1.0 - 2026-06-06

Initial preview release.

### Added

- Python CLI with `doctor`, `download-model`, `plan`, `generate`, and `mix`.
- VRAM-aware segment planning.
- Stable Audio 3 Medium runtime adapter.
- Gated Hugging Face model download helper.
- Lo-fi study prompt preset.
- Resumable MP3 track generation.
- Streaming crossfade mixer for long MP3 masters.
- Codex `AGENTS.md`.
- Claude skill wrapper.
- Gemini CLI extension wrapper.
- Documentation for setup, model access, VRAM, music factory workflow, and troubleshooting.
- Unit tests and a synthetic mixer test.
