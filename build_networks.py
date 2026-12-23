# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""How the files of this branch were made. Needs numpy and onnx, and the original files in the folder "original".

The numbers of the networks are not changed, only stored with fewer digits, and what Nortlight would have to do before
and after (order of the colors, usual ranges) goes inside, because Nortlight has no NumPy.
"""
import collections
import io
import os
import pickle
import struct
import sys
import zipfile

import numpy as np
import onnx
from onnx import TensorProto as TP
from onnx import helper as H
from onnx import numpy_helper as N

KINDS = {"FloatStorage": ("<f4", 4), "HalfStorage": ("<f2", 2), "LongStorage": ("<i8", 8)}


class Lazy:
    def __init__(self, *place):
        self.place = place

    def read(self, data):
        storage, start, size, stride = self.place
        a = data(storage)
        return np.lib.stride_tricks.as_strided(a[start:], size, [k * a.itemsize for k in stride]).copy().astype("f4")


class Weights(pickle.Unpickler):
    """Only what a list of weights needs: a file cannot run anything else."""
    def find_class(self, module, name):
        if name in KINDS:
            return name
        made = {"_rebuild_tensor_v2": lambda storage, start, size, stride, *_rest: Lazy(storage, start, size, stride),
                "OrderedDict": collections.OrderedDict, "_rebuild_parameter": lambda value, *_rest: value}
        return made[name]

    def persistent_load(self, storage):
        return storage


def load(path):
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        base = next(n for n in z.namelist() if n.endswith("data.pkl"))[:-8]
        found = Weights(io.BytesIO(z.read(base + "data.pkl"))).load()

        def data(s):
            return np.frombuffer(z.read(base + "data/" + s[2]), KINDS[s[1]][0])
    else:
        with open(path, "rb") as f:
            for _i in range(3):
                Weights(f).load()
            found, keys, at = Weights(f).load(), Weights(f).load(), f.tell()
            f.seek(0)
            whole = f.read()
        kinds = {v.place[0][2]: v.place[0][1] for v in found.values()}
        stored = {}
        for k in keys:
            count, = struct.unpack("<q", whole[at:at + 8])
            kind, size = KINDS[kinds[k]]
            stored[k], at = np.frombuffer(whole, kind, count, at + 8), at + 8 + count * size

        def data(s):
            return stored[s[2]]
    while "params" in found:
        found = found["params"]
    return collections.OrderedDict((k, v.read(data)) for k, v in found.items())


def number(name, value, kind="f4"):
    return N.from_array(np.array(value, kind), name)


def floats(name, shape):
    return H.make_tensor_value_info(name, TP.FLOAT, shape)


def shorten(graph):
    """Numbers of 8 bits with one scale per row, and of 16 bits for lists."""
    new = []
    for node in list(graph.node):
        if node.op_type == "Constant" and node.attribute[0].name == "value" and N.to_array(node.attribute[0].t).size > 2000:
            graph.initializer.append(N.from_array(N.to_array(node.attribute[0].t), node.output[0]))
            graph.node.remove(node)
    for i in list(graph.initializer):
        a = N.to_array(i)
        if a.dtype != np.float32 or a.size < 2000:
            continue
        if a.ndim > 1:
            axis = int(np.argmax(a.shape)) if a.ndim == 2 else 0
            scale = np.maximum(abs(a).max(axis=tuple(k for k in range(a.ndim) if k != axis)), 1e-9) / 127
            shape = [-1 if k == axis else 1 for k in range(a.ndim)]
            graph.initializer.extend([N.from_array(np.clip(np.round(a / scale.reshape(shape)), -127, 127).astype("i1"), i.name + "_q"),
                                      N.from_array(scale.astype("f4"), i.name + "_s")])
            new.append(H.make_node("DequantizeLinear", [i.name + "_q", i.name + "_s"], [i.name], axis=axis))
        else:
            graph.initializer.append(N.from_array(a.astype("f2"), i.name + "_h"))
            new.append(H.make_node("Cast", [i.name + "_h"], [i.name], to=TP.FLOAT))
        graph.initializer.remove(i)
    nodes = list(graph.node)
    del graph.node[:]
    graph.node.extend(new + nodes)


def halve(nodes, numbers):
    """Numbers of 16 bits: for networks that rebuild a photo, 8 would leave marks."""
    result, casts = [], []
    for i in numbers:
        a = N.to_array(i)
        if a.dtype == np.float32 and a.size > 200:
            result.append(N.from_array(a.astype("f2"), i.name + "_h"))
            casts.append(H.make_node("Cast", [i.name + "_h"], [i.name], to=TP.FLOAT))
        else:
            result.append(i)
    return casts + nodes, result


def write(name, nodes, numbers, inputs, outputs):
    nodes, numbers = halve(nodes, numbers)
    model = H.make_model(H.make_graph(nodes, name, inputs, outputs, numbers), opset_imports=[H.make_opsetid("", 13)], producer_name="nortlight")
    model.ir_version = 8
    onnx.checker.check_model(model)
    onnx.save(model, name + ".onnx")


def layers(weights, nodes, numbers, x):
    """Convolutions one after another. Returns the name of the last result."""
    names = list(dict.fromkeys(k.rsplit(".", 1)[0] for k in weights))
    curved = any(weights[k + ".weight"].ndim == 1 for k in names)
    for i, k in enumerate(names):
        w, y = weights[k + ".weight"], "x%d" % i
        if w.ndim == 1:
            numbers.append(N.from_array(w.reshape(-1, 1, 1), k))
            nodes.append(H.make_node("PRelu", [x, k], [y]))
        else:
            numbers += [N.from_array(w, k + ".w"), N.from_array(weights[k + ".bias"], k + ".b")]
            nodes.append(H.make_node("Conv", [x, k + ".w", k + ".b"], [y], kernel_shape=[3, 3], pads=[1, 1, 1, 1]))
            if not curved and i < len(names) - 1:
                nodes.append(H.make_node("Relu", [y], [y + "r"]))
                y += "r"
        x = y
    return x


def noise(weights):
    numbers = [number("order", [b * 3 + c for c in range(3) for b in range(4)], "i8"), number("one", [1], "i8"), number("spot", [1, 1, 1, 1], "i8"),
               number("low", 0.0), number("high", 1.0), number("first", [0], "i8")]
    nodes = [H.make_node("Transpose", ["photo"], ["planes"], perm=[0, 3, 1, 2]), H.make_node("SpaceToDepth", ["planes"], ["s"], blocksize=2),
             H.make_node("Gather", ["s", "order"], ["p"], axis=1), H.make_node("Slice", ["p", "first", "one", "one"], ["plane"]),
             H.make_node("Shape", ["plane"], ["shape"]), H.make_node("Reshape", ["strength", "spot"], ["dot"]),
             H.make_node("Expand", ["dot", "shape"], ["map"]), H.make_node("Concat", ["p", "map"], ["x"], axis=1)]
    last = layers(weights, nodes, numbers, "x")
    nodes += [H.make_node("DepthToSpace", [last], ["d"], blocksize=2, mode="CRD"), H.make_node("Clip", ["d", "low", "high"], ["c"]),
              H.make_node("Transpose", ["c"], ["result"], perm=[0, 2, 3, 1])]
    write("noise", nodes, numbers, [floats("photo", [1, "h", "w", 3]), floats("strength", [1])], [floats("result", [1, "h", "w", 3])])


def enlarge(weights):
    numbers = [number("four", [1, 1, 4, 4]), number("low", 0.0), number("high", 1.0)]
    nodes = [H.make_node("Transpose", ["photo"], ["planes"], perm=[0, 3, 1, 2])]
    last = layers(weights, nodes, numbers, "planes")

    def up(x, y, mode, **more):
        return H.make_node("Resize", [x, "", "four"], [y], mode=mode, **more)
    nodes += [H.make_node("DepthToSpace", [last], ["d"], blocksize=4, mode="CRD"),
              up("planes", "blocks", "nearest", coordinate_transformation_mode="asymmetric", nearest_mode="floor"), H.make_node("Add", ["d", "blocks"], ["drawn"]),
              # Made small again it has to be the photo: what differs is taken back, so colors and light stay as they were.
              H.make_node("AveragePool", ["drawn"], ["again"], kernel_shape=[4, 4], strides=[4, 4]), H.make_node("Sub", ["planes", "again"], ["off"]),
              up("off", "fix", "linear"), H.make_node("Add", ["drawn", "fix"], ["true"]), up("planes", "plain", "cubic"),
              H.make_node("Sub", ["true", "plain"], ["more"]), H.make_node("Mul", ["more", "detail"], ["part"]), H.make_node("Add", ["plain", "part"], ["sum"]),
              H.make_node("Clip", ["sum", "low", "high"], ["c"]), H.make_node("Transpose", ["c"], ["result"], perm=[0, 2, 3, 1])]
    write("enlarge", nodes, numbers, [floats("photo", [1, "h", "w", 3]), floats("detail", [1])], [floats("result", [1, "H", "W", 3])])


def wrap(source, name, before=None, shape=None):
    """The same network, smaller, that takes a photo as Nortlight has it."""
    model = onnx.load(source)
    shorten(model.graph)
    if shape:
        old = model.graph.input[0].name
        nodes = list(model.graph.node)
        del model.graph.node[:]
        first = [H.make_node("Transpose", ["photo"], ["nort_planes" if before else old], perm=[0, 3, 1, 2])]
        if before:
            model.graph.initializer.extend([number("nort_middle", np.reshape(before[0], (3, 1, 1))), number("nort_spread", np.reshape(before[1], (3, 1, 1)))])
            first += [H.make_node("Sub", ["nort_planes", "nort_middle"], ["nort_sub"]), H.make_node("Div", ["nort_sub", "nort_spread"], [old])]
        model.graph.node.extend(first + nodes)
        rest = list(model.graph.input)[1:]
        del model.graph.input[:]
        model.graph.input.extend([floats("photo", shape)] + rest)
    onnx.save(model, name + ".onnx")


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else "original"
    noise(load(os.path.join(folder, "ffdnet_color.pth")))
    strong, weak = load(os.path.join(folder, "realesr-general-x4v3.pth")), load(os.path.join(folder, "realesr-general-wdn-x4v3.pth"))
    enlarge(collections.OrderedDict((k, 0.5 * strong[k] + 0.5 * weak[k]) for k in strong))
    wrap(os.path.join(folder, "depth_anything_v2_vits.onnx"), "depth", ((0.485, 0.456, 0.406), (0.229, 0.224, 0.225)), [1, 518, 518, 3])
    wrap(os.path.join(folder, "efficient_sam_vitt_encoder.onnx"), "object-look", None, [1, "h", "w", 3])
    wrap(os.path.join(folder, "efficient_sam_vitt_decoder.onnx"), "object-find")
