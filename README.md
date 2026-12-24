# Networks of Nortlight

The small neural networks that [Nortlight](https://github.com/MillerMora/Nortlight) downloads when a tool needs them, and only if the user agrees. **Do not delete this branch:** published versions download the files from here.

Each one has a single job, takes no prompts, and runs on the user's computer.

| File | What it does | Made from | License |
| --- | --- | --- | --- |
| `noise.onnx` | Removes noise | [FFDNet](https://github.com/cszn/KAIR), by Kai Zhang and others | MIT |
| `enlarge.onnx` | Makes a photo 4 times larger | [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (realesr-general-x4v3), by Xintao Wang and others | BSD 3-Clause |
| `enlarge2.onnx` | Makes a photo 2 times larger | [2xNomosUni_compact_multijpg_ldl](https://github.com/Phhofm/models/releases/tag/2xNomosUni_compact_multijpg_ldl), by Philip Hofmann | CC BY 4.0 |
| `depth.onnx` | Says how far each part of a photo is | [Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2), Small, by Lihe Yang and others | Apache 2.0 |
| `object-look.onnx`, `object-find.onnx` | Finds the object inside a box | [EfficientSAM](https://github.com/yformer/EfficientSAM), Tiny, by Yunyang Xiong and others | Apache 2.0 |

`build_networks.py` made these files (`build_enlarge2.py` made `enlarge2.onnx`) from the original ones. They were changed: the numbers are stored with fewer digits, so that they take up to four times less, and the steps before and after each network are inside the file. The licenses are in `licenses`.
