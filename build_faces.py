# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes parts.onnx, face-find.onnx, face-points.onnx and face-eyes.onnx from the files that Google publishes for MediaPipe.

    pip install tensorflow-cpu tf2onnx onnx
    python3 build_faces.py original

In the folder "original": selfie_multiclass_256x256.tflite, from https://ai.google.dev/edge/mediapipe/solutions/vision/image_segmenter, and
face_detection_short_range.tflite, face_landmark.tflite and iris_landmark.tflite, which are inside the package mediapipe 0.10.21 of
PyPI. Nothing is trained again: the same numbers, stored with fewer digits, in the form that ONNX Runtime reads.
"""
import subprocess
import sys

import onnx
from onnx import helper as H

from build_networks import floats, halve, number

SOURCES = {"parts": ("selfie_multiclass_256x256", 256), "face-find": ("face_detection_short_range", 128),
           "face-points": ("face_landmark", 192), "face-eyes": ("iris_landmark", 64)}
RESULTS = {"parts": {"Identity": "parts"}, "face-find": {"regressors": "places", "classificators": "sure"},
           "face-points": {"conv2d_21": "points", "conv2d_31": "sure"}, "face-eyes": {"output_eyes_contours_and_brows": "eye", "output_iris": "iris"}}

for name, (source, side) in SOURCES.items():
    subprocess.run([sys.executable, "-m", "tf2onnx.convert", "--tflite", "%s/%s.tflite" % (sys.argv[1], source), "--output", name + ".onnx", "--opset", "13"], check=True)
    model = onnx.load(name + ".onnx")
    graph = model.graph
    nodes, numbers = halve(list(graph.node), list(graph.initializer))
    del graph.node[:], graph.initializer[:]
    graph.node.extend(nodes)
    graph.initializer.extend(numbers)
    for node in graph.node:                  # an old name that ONNX Runtime warns about: each point is doubled
        for one in node.attribute:
            if one.name == "coordinate_transformation_mode" and one.s == b"tf_half_pixel_for_nn":
                one.s = b"asymmetric"
    old, first = graph.input[0].name, []
    if name == "face-find":                  # this one was trained with numbers from -1 to 1
        graph.initializer.extend([number("nort_two", 2.0), number("nort_one", 1.0)])
        first = [H.make_node("Mul", ["photo", "nort_two"], ["nort_double"]), H.make_node("Sub", ["nort_double", "nort_one"], [old])]
    else:
        first = [H.make_node("Identity", ["photo"], [old])]
    nodes = first + list(graph.node)
    outputs = []
    for one in graph.output:
        new, shape = RESULTS[name][one.name], [d.dim_value for d in one.type.tensor_type.shape.dim]
        nodes.append(H.make_node("Softmax", [one.name], [new], axis=-1) if name == "parts" else H.make_node("Sigmoid", [one.name], [new]) if new == "sure" else
                     H.make_node("Identity", [one.name], [new]))
        outputs.append(floats(new, shape))
    del graph.node[:], graph.input[:], graph.output[:]
    graph.node.extend(nodes)
    graph.input.extend([floats("photo", [1, side, side, 3])])
    graph.output.extend(outputs)
    model.producer_name = "nortlight"
    onnx.checker.check_model(model)
    onnx.save(model, name + ".onnx")
