"""Makes sky.onnx from the files that its author published for another program (ncnn).

git clone https://github.com/xiongzhu666/Sky-Segmentation-and-Post-processing
python3 build_sky.py Sky-Segmentation-and-Post-processing sky.onnx

It is U2-Net in its small version, trained to find the sky. Nothing is trained again: the same numbers, with the same
16 bits each, go in the form that ONNX Runtime reads. Needs: pip install onnx numpy
"""
import sys

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

folder, target = sys.argv[1:3]
NAME = folder + "/skysegsmall_sim-opt-fp16"
SIDE, FINAL = 384, "1959"
data, place = open(NAME + ".bin", "rb").read(), 0
nodes, weights, same = [], [], {}


def numbers(count, half):
    global place
    if half:
        assert data[place:place + 4] == b"\x47\x6b\x30\x01", "it is not in 16 bits"
        place += 4
    values = np.frombuffer(data, "<f2" if half else "<f4", count, place)
    place += (count * (2 if half else 4) + 3) // 4 * 4
    return values


def store(name, values):
    """With 16 bits in the file, and as ordinary numbers when it runs."""
    weights.append(numpy_helper.from_array(values.astype(np.float16), name + "_half"))
    nodes.append(helper.make_node("Cast", [name + "_half"], [name], to=TensorProto.FLOAT))
    return name


for line in open(NAME + ".param").read().splitlines()[2:]:
    kind, name, *rest = line.split()
    n_in, n_out = int(rest[0]), int(rest[1])
    inputs = [same.get(i, i) for i in rest[2:2 + n_in]]
    outputs, options = rest[2 + n_in:2 + n_in + n_out], {int(k): float(v) for k, v in (o.split("=") for o in rest[2 + n_in + n_out:])}
    if kind == "Input":
        continue
    if kind == "Split":
        same.update({o: inputs[0] for o in outputs})
    elif kind == "Convolution":
        many, size, wide, pad = int(options[0]), int(options[1]), int(options.get(2, 1)), int(options.get(4, 0))
        shape = many, int(options[6]) // (many * size * size), size, size
        given = [inputs[0], store(name + "_w", numbers(int(options[6]), True).reshape(shape)), store(name + "_b", numbers(many, False))]
        after = {0: None, 1: "Relu", 4: "Sigmoid"}[int(options.get(9, 0))]
        middle = outputs[0] + "_plain" if after else outputs[0]
        nodes.append(helper.make_node("Conv", given, [middle], kernel_shape=[size] * 2, dilations=[wide] * 2, pads=[pad] * 4))
        if after:
            nodes.append(helper.make_node(after, [middle], outputs))
    elif kind == "Pooling":
        nodes.append(helper.make_node("MaxPool", inputs, outputs, kernel_shape=[int(options[1])] * 2, strides=[int(options[2])] * 2))
    elif kind == "Interp":
        size = numpy_helper.from_array(np.array([1, 0, int(options[3]), int(options[4])], np.int64), name + "_size")
        weights.append(size)
        nodes.append((name, inputs[0], outputs[0], int(options[3])))
    elif kind == "Concat":
        nodes.append(helper.make_node("Concat", inputs, outputs, axis=1))
    elif kind == "BinaryOp":
        nodes.append(helper.make_node("Add", inputs, outputs))
    elif kind != "Sigmoid":                  # the other outputs only served to train it
        raise SystemExit("unknown layer " + kind)
    if outputs[0] == FINAL:
        break
assert place == len(data), "%d of %d bytes" % (place, len(data))
# Each size goes as a scale: that way the number of planes does not have to be known.
sizes, final = {"input.1": SIDE}, []
for node in nodes:
    if isinstance(node, tuple):
        name, before, after, side = node
        scale = side / sizes[before]
        weights[:] = [w for w in weights if w.name != name + "_size"] + [numpy_helper.from_array(np.array([1, 1, scale, scale], np.float32), name + "_scale")]
        node = helper.make_node("Resize", [before, "", name + "_scale"], [after], mode="linear", coordinate_transformation_mode="half_pixel")
        sizes[after] = side
    elif node.op_type != "Cast":
        sizes[node.output[0]] = sizes[node.input[0]] // (2 if node.op_type == "MaxPool" else 1)
    final.append(node)
graph = helper.make_graph(final, "sky", [helper.make_tensor_value_info("input.1", TensorProto.FLOAT, [1, 3, SIDE, SIDE])],
                          [helper.make_tensor_value_info(FINAL, TensorProto.FLOAT, [1, 1, SIDE, SIDE])], weights)
model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], producer_name="Nortlight")
model.ir_version = 8
onnx.checker.check_model(model)
onnx.save(model, target)
