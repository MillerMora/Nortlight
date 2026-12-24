"""Builds enlarge2.onnx the same way build_networks.py builds enlarge.onnx, for a network that enlarges 2 times."""
import collections
import re
import sys

from onnx import helper as H
from safetensors.numpy import load_file

import build_networks as B


def enlarge_by(weights, k, name):
    numbers = [B.number("times", [1, 1, k, k]), B.number("low", 0.0), B.number("high", 1.0)]
    nodes = [H.make_node("Transpose", ["photo"], ["planes"], perm=[0, 3, 1, 2])]
    last = B.layers(weights, nodes, numbers, "planes")

    def up(x, y, mode, **more):
        return H.make_node("Resize", [x, "", "times"], [y], mode=mode, **more)
    nodes += [H.make_node("DepthToSpace", [last], ["d"], blocksize=k, mode="CRD"),
              up("planes", "blocks", "nearest", coordinate_transformation_mode="asymmetric", nearest_mode="floor"), H.make_node("Add", ["d", "blocks"], ["drawn"]),
              H.make_node("AveragePool", ["drawn"], ["again"], kernel_shape=[k, k], strides=[k, k]), H.make_node("Sub", ["planes", "again"], ["off"]),
              up("off", "fix", "linear"), H.make_node("Add", ["drawn", "fix"], ["true"]), up("planes", "plain", "cubic"),
              H.make_node("Sub", ["true", "plain"], ["more"]), H.make_node("Mul", ["more", "detail"], ["part"]), H.make_node("Add", ["plain", "part"], ["sum"]),
              H.make_node("Clip", ["sum", "low", "high"], ["c"]), H.make_node("Transpose", ["c"], ["result"], perm=[0, 2, 3, 1])]
    B.write(name, nodes, numbers, [B.floats("photo", [1, "h", "w", 3]), B.floats("detail", [1])], [B.floats("result", [1, "H", "W", 3])])


if __name__ == "__main__":
    raw = load_file(sys.argv[1])
    # In layer order (body.0, body.1, ... body.33), as the network runs.
    order = sorted(raw, key=lambda key: (int(re.search(r"\.(\d+)\.", key).group(1)), key))
    enlarge_by(collections.OrderedDict((key, raw[key]) for key in order), 2, "enlarge2")
