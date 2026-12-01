# Third-party software and models

studio's own code is MIT-licensed (see `LICENSE`). It doesn't bundle the tools and models below. The installer or
you download them, and each keeps its own licence. If you make videos commercially, use models whose licences
allow it. The defaults below do.

| Component | Used for | Licence | Commercial use |
|---|---|---|---|
| [FFmpeg](https://ffmpeg.org) | all video and audio work | LGPL/GPL (depends on your build) | yes |
| [Ollama](https://ollama.com) | runs the local language models | MIT | yes |
| Qwen2.5 7B (`qwen2.5:7b`, default script model) | scripts, captions, judging | Apache 2.0 | yes |
| Qwen3-VL 4B / 2B (`qwen3-vl:4b-instruct`, default vision model) | describing your clips | Apache 2.0 | yes |
| Qwen2.5-VL 7B (`qwen2.5vl:7b`) | vision (older default) | Apache 2.0 | yes |
| ⚠️ Qwen2.5-VL 3B, Qwen2.5 3B | — | Qwen Research Licence | **no**, so don't use them for client or brand work |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) | voiceover | Apache 2.0 | yes |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | aligning your own voiceover | MIT | yes |
| [Depth Anything V2 **Small**](https://huggingface.co/depth-anything/Depth-Anything-V2-Small) | depth for camera moves and focus | Apache 2.0 | yes (the Base and Large models are non-commercial, so studio uses Small) |
| [ISNet / DIS](https://github.com/xuebinqin/DIS) (`isnet-general-use`, ONNX from [rembg](https://github.com/danielgatis/rembg), MIT) | subject cut-out: words behind the subject, smart crops | Apache 2.0 | yes |
| [U²-Net portable](https://github.com/xuebinqin/U-2-Net) (`u2netp`, ONNX from rembg) | fast subject cut-out for drafts | Apache 2.0 | yes |
| [FastMetal-QAD](https://huggingface.co/FastVideo) via [FastVideo](https://github.com/hao-ai-lab/FastVideo) (optional, `./studio generate setup`; not bundled) | scene backgrounds from a prompt | based on Wan 2.1 / 2.2 (Apache 2.0); the FastMetal model cards don't state a licence yet: check before commercial use | see licence note |
| [SAM 3](https://github.com/facebookresearch/sam3) (Meta; [MLX 8-bit build](https://huggingface.co/mlx-community/sam3-8bit) via mlx-vlm; optional, `./studio sam setup`; not bundled) | finding a named product in busy photos | SAM License (commercial use allowed; keep the licence and attribution with the weights; no military, nuclear or espionage use) | yes |
| [RIFE (ncnn-vulkan)](https://github.com/nihui/rife-ncnn-vulkan) | AI slow motion | MIT | yes |
| [Pillow](https://python-pillow.org), [NumPy](https://numpy.org), OpenCV, ONNX Runtime | images, maths, effects | HPND / BSD / Apache 2.0 / MIT | yes |

Fonts, music and sound effects you add (or get in an extras pack) carry their own licences. Check them before
publishing.
