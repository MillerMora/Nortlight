# Networks of Nortlight

The small neural networks that [Nortlight](https://github.com/MillerMora/Nortlight) downloads when a tool needs them, and only if the user agrees. **Do not delete this branch:** published versions download the files from here.

Each one has a single job, takes no prompts, and runs on the user's computer.

| File | What it does | Made from | License |
| --- | --- | --- | --- |
| `u2netp.onnx`, `silueta.onnx` | Find the subject of a photo | [U²-Net](https://github.com/xuebinqin/U-2-Net), small and large, by Xuebin Qin and others. The large one was reduced by [rembg](https://github.com/danielgatis/rembg) | Apache 2.0 |
| `sky.onnx` | Finds the sky | [Sky-Segmentation-and-Post-processing](https://github.com/xiongzhu666/Sky-Segmentation-and-Post-processing), by xiongzhu666, a small [U²-Net](https://github.com/xuebinqin/U-2-Net) trained with skies | MIT |
| `noise.onnx` | Removes noise | [FFDNet](https://github.com/cszn/KAIR), by Kai Zhang and others | MIT |
| `enlarge.onnx` | Makes a photo 4 times larger | [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (realesr-general-x4v3), by Xintao Wang and others | BSD 3-Clause |
| `enlarge2.onnx` | Makes a photo 2 times larger | [2xNomosUni_compact_multijpg_ldl](https://github.com/Phhofm/models/releases/tag/2xNomosUni_compact_multijpg_ldl), by Philip Hofmann | CC BY 4.0 |
| `depth.onnx` | Says how far each part of a photo is | [Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2), Small, by Lihe Yang and others | Apache 2.0 |
| `parts.onnx` | Tells the hair, the skin of the face and of the body, the clothes and other things of a person | [MediaPipe](https://github.com/google-ai-edge/mediapipe) (SelfieMulticlass 256 × 256), by Google | Apache 2.0 |
| `face-find.onnx`, `face-points.onnx`, `face-eyes.onnx` | Find a face, 468 points of it, and the outline of its eyes | [MediaPipe](https://github.com/google-ai-edge/mediapipe) (BlazeFace, Face Mesh and Iris), by Google | Apache 2.0 |
| `object-look.onnx`, `object-find.onnx` | Finds the object inside a box | [EfficientSAM](https://github.com/yformer/EfficientSAM), Tiny, by Yunyang Xiong and others | Apache 2.0 |

`u2netp.onnx` and `silueta.onnx` are exact copies of the files that rembg publishes. `build_networks.py` made the others (`build_enlarge2.py` made `enlarge2.onnx`) from the original ones. Those were changed: the numbers are stored with fewer digits, so that they take up to four times less, and the steps before and after each network are inside the file. `build_sky.py` made `sky.onnx`: the numbers are those of its author, in another file format. `build_faces.py` made `parts.onnx` and the ones of the face: also the same numbers, with 16 bits each, in another file format. The licenses are in `licenses`.
