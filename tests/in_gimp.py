#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs inside_gimp.py in an installed GIMP: python3 tests/in_gimp.py <gimp-console and its options>.

On GitHub, the results are also shown as notes of the run.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
report = os.path.abspath(os.environ.get("NORTLIGHT_REPORT") or os.path.join(HERE, "..", "report.json"))
if os.path.exists(report):
    os.remove(report)
script = os.path.join(HERE, "inside_gimp.py").replace("\\", "/")
command = sys.argv[1:] + ["-n", "--batch-interpreter", "python-fu-eval", "-b", "exec(open('%s', encoding='utf-8').read())" % script, "--quit"]
try:
    done = subprocess.run(command, env={**os.environ, "NORTLIGHT_REPORT": report}, timeout=900, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = done.stdout.decode("utf-8", "replace")
except subprocess.TimeoutExpired as e:
    output = "TIMEOUT\n" + (e.stdout or b"").decode("utf-8", "replace")
results = []
if os.path.exists(report):
    with open(report, encoding="utf-8") as f:
        results = json.load(f)
if "gegl_tile_dup" in output:                # some computers go on after this, and in others GIMP closes
    results.insert(max(0, len(results) - 1), ["damaged picture", False, "GEGL warned %d times" % output.count("gegl_tile_dup")])
bad = [r for r in results if not r[1]]
finished = bool(results) and results[-1][0] == "end"
for name, ok, text in results:
    print("%-4s %-28s %s" % ("ok" if ok else "BAD", name, text))
if bad or not finished:
    print(output[-6000:])
if os.environ.get("GITHUB_ACTIONS"):
    def say(kind, title, lines):
        print("::%s title=%s::%s" % (kind, title, "%0A".join(line.replace("%", "%25").replace("\n", " ") for line in lines)))
    say("notice", "%s: %d of %d good" % (sys.platform, len(results) - len(bad), len(results)),
        ["%s: %s" % (n, t) for n, ok, t in results if n in ("procedures", "language", "print profile", "screen", "timeline") or n.startswith("GIMP")])
    if bad:
        say("error", "Did not work", ["%s: %s" % (n, t) for n, ok, t in bad])
    if not finished:
        say("error", "GIMP did not finish", output[-3000:].splitlines())
sys.exit(1 if bad or not finished else 0)
