# SPDX-License-Identifier: MIT
"""Compile the native callback against the Klippy tree that will load it."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
LIB = HERE / "nonlinear_pa.so"
# The plugin dereferences two private Klippy structures in the step thread.
# Verify their layouts both at build time and before handing over a pointer.
HEADERS = {
    "itersolve.h": "bd4f052827cdcf3916a8df8bcf7683ab50ee4cc0576401239ea7266d244d775b",
    "trapq.h": "ce9a8097b629dd8f09c640448971dd13bcea59f0e6a47eb22ad504acadc747c6",
    "list.h": "11d2c6b3c72e2fcd2843a52ab57a1c608200d95e40e3c0ad09d90c8219dd88ae",
}


def check_headers(folder):
    for name, digest in HEADERS.items():
        path = Path(folder) / name
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Check nonlinear_pa ABI against updated " + str(path))


def build(chelper, output):
    check_headers(chelper)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        target = Path(tmp) / LIB.name
        subprocess.run(
            [
                os.environ.get("CC", "cc"),
                "-std=gnu11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-fPIC",
                "-shared",
                "-I",
                str(chelper),
                str(HERE / "nonlinear_pa.c"),
                "-lm",
                "-o",
                str(target),
            ],
            check=True,
        )
        os.replace(target, output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--klippy", type=Path, default=HERE.parents[1])
    p.add_argument("--output", type=Path, default=LIB)
    args = p.parse_args()
    build(args.klippy / "chelper", args.output)
    print(args.output)
