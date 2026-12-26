# Third-party AI models

Models are **not bundled** in release zips. Each is downloaded on demand
(download-on-demand with progress + SHA-256 verification) into the local
models folder and verified before use.

## LaMa (big-lama)

- Paper: Suvorov et al., *Resolution-robust Large Mask Inpainting with
  Fourier Convolutions*, WACV 2022.
- ONNX export: `Carve/LaMa-ONNX` (`lama_fp32.onnx`)
- URL: https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx
- Size: 208,044,816 bytes
- SHA-256: `1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6`
- Licence: Apache-2.0

## MI-GAN

- Paper: Sargsyan et al., *MI-GAN: A Simple Baseline for Image
  Inpainting on Mobile Devices*, ICCV 2023 (Picsart AI Research).
- Code + weights: https://github.com/Picsart-AI-Research/MI-GAN
- ONNX pipeline export by the authors: `andraniksargsyan/migan`
  (`migan_pipeline_v2.onnx`, Places2 512), linked from the MI-GAN
  repository's "For Developers" section.
- URL (pinned revision):
  https://huggingface.co/andraniksargsyan/migan/resolve/406830d0fa60666da0071c342ad2fbc8f30c5c64/migan_pipeline_v2.onnx
- Size: 28,079,181 bytes
- SHA-256: `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b`
- Licence: MIT for both code (`LICENSE`) and weights
  (`LICENSE-WEIGHTS`), Copyright (c) 2024 Picsart AI Research.
  Permission is granted to use, copy, modify, merge, publish,
  distribute, sublicense and/or sell copies, provided the copyright
  and permission notices are included. The software is provided
  "as is", without warranty of any kind.
