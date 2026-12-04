# Model access

Stable Audio 3 checkpoints and Stable Audio Open Small are separately licensed
open-weight models from Stability AI. This project must not include or
redistribute model files. The wrapper's Apache-2.0 license does not grant rights
to Stable Audio weights or bypass Stability AI, Gemma, and Hugging Face terms.

## Allowlisted Hugging Face model registry

Run `legends-sa3 download-model --list-models` (or `--list-models --json`) to
inspect the complete pinned registry offline. All six repositories are pinned to
immutable 40-character commit SHAs verified on `2026-12-03`:

| Model Key (Alias) | Repository | Pinned 40-Char SHA | Access & License | Approx. Download Size |
|---|---|---|---|---|
| `stable-audio-3-medium` (`medium`) | `stabilityai/stable-audio-3-medium` | `d4d3579395a8ac0df4ab13b5b1d7138ce7290f81` | Gated (`hf auth login`); Stability AI Community + Gemma | `~9.7 GiB` (`8.59 GiB` model + `1.14 GiB` `t5gemma-b-b-ul2`) |
| `stable-audio-3-medium-base` (`medium-base`) | `stabilityai/stable-audio-3-medium-base` | `c397d9a6912dc8b1f71a80e7b9673f4d307e7f8c` | Public; Stability AI Community + Gemma | `~9.7 GiB` (excludes `3.6 GiB` pickle `svd_bases.pt`) |
| `stable-audio-3-small-music` (`small-music`) | `stabilityai/stable-audio-3-small-music` | `8bdfb53c6b0fbc62113cd571fd37373efe15fa14` | Gated (`hf auth login`); Stability AI Community + Gemma | `~3.3 GiB` (`2.12 GiB` model + `1.14 GiB` `t5gemma-b-b-ul2`) |
| `stable-audio-3-small-sfx` (`small-sfx`) | `stabilityai/stable-audio-3-small-sfx` | `05ca3857881c94a2b84026b1111c537d78f5f9f0` | Gated (`hf auth login`); Stability AI Community + Gemma | `~3.3 GiB` (`2.12 GiB` model + `1.14 GiB` `t5gemma-b-b-ul2`) |
| `stable-audio-3-optimized` (`optimized`) | `stabilityai/stable-audio-3-optimized` | `30cb2644da54bfa63275d1bc7f1fa67fc718680f` | Public; Stability AI Community + Gemma | `~135 GiB` across MLX/ONNX/TensorRT/TFLite (excludes `cpu-amx` `.so`/`.bin`) |
| `stable-audio-open-small` (`open-small`) | `stabilityai/stable-audio-open-small` | `ea2772170fc06f80dfd02bea6e57a44d9d4bc9d3` | Gated (`hf auth login`); Stability AI Community | `~1.6 GiB` (`model.safetensors` + configs; excludes `.ckpt`) |

`download-model` blocks pickle weight formats (`*.bin`, `*.ckpt`, `*.pkl`, `*.pt`,
`*.pth`) and native shared libraries (`*.so`, `*.dll`, `*.dylib`), requires a
40-character hex commit SHA for `--revision`, and refuses symlinks before and
after download.

## User-owned approval flow

1. Create or sign in to a Hugging Face account.
2. Open the model page for your chosen repository (for example,
   `stabilityai/stable-audio-3-medium`).
3. Review and accept the Stability AI Community License terms on Hugging Face
   (required for gated models).
4. Review the bundled `LICENSE_GEMMA.md` / Gemma terms linked by Stable Audio 3
   model repositories.
5. Run `hf auth login` locally.
6. Run:

```powershell
legends-sa3 download-model --model stable-audio-3-medium --output .\models\stable-audio-3-medium
```

Expected files for standard Stable Audio 3 safetensors bundles (`medium`,
`medium-base`, `small-music`, `small-sfx`):

- `model_config.json`
- `model.safetensors`
- `t5gemma-b-b-ul2/config.json`
- `t5gemma-b-b-ul2/model.safetensors`
- `t5gemma-b-b-ul2/tokenizer.json` and tokenizer metadata

The T5Gemma conditioner is required for prompt encoding on Stable Audio 3
safetensors checkpoints. `download-model` fetches the complete inference bundle
and rewrites the config's conditioner path to the selected local directory. A
checkpoint plus top-level config alone is an incomplete installation.

For `stable-audio-open-small`, the repository ships `model.safetensors`,
`model_config.json`, and `base_model_config.json` without a `t5gemma-b-b-ul2`
directory. For `stable-audio-3-optimized`, the repository ships experimental
accelerated backend artifacts (`MLX/`, `onnx/`, `tensorRT/`, `tflite/`, and
`tokenizer.model`) without `model_config.json` or `t5gemma-b-b-ul2`; check
available disk space before downloading.

## Release rules

- `.gitignore` excludes `models/`, `*.safetensors`, `*.ckpt`, `*.pt`, and audio outputs.
- GitHub releases must not attach model files.
- Example manifests may include model IDs, but not private tokens or model binaries.
- If a user asks whether they can use generated output commercially, point them
  to the current Stability AI license and model card.

## Known model facts from local validation

The tested Stable Audio 3 Medium config used:

- sample rate: `44100`
- sample size: `16777216`
- practical max single-shot length: about `380.44s`
