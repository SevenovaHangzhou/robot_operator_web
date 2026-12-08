#!/usr/bin/env python3
"""Build the pinned Yomk runtime into an explicit local prefix (no system install)."""

import argparse
from pathlib import Path
import subprocess
import sys

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--prefix", required=True, type=Path)
    args = parser.parse_args()
    pin = yaml.safe_load((Path(__file__).resolve().parents[1] / "runtime.repos").read_text())
    expected = pin["repositories"]["yomk_server_py"]["version"]
    actual = subprocess.check_output(["git", "-C", str(args.source), "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(["git", "-C", str(args.source), "status", "--porcelain"], text=True)
    if actual != expected or dirty.strip():
        parser.error(f"Yomk source must be a clean checkout at {expected}")
    subprocess.run(["cmake", "-S", str(args.source.resolve()), "-B", str(args.build.resolve()),
                    "-DCMAKE_BUILD_TYPE=Release", f"-DPython_EXECUTABLE={sys.executable}",
                    f"-DCMAKE_INSTALL_PREFIX={args.prefix.resolve()}"], check=True)
    subprocess.run(["cmake", "--build", str(args.build), "--parallel", "2"], check=True)
    subprocess.run(["cmake", "--install", str(args.build)], check=True)


if __name__ == "__main__":
    main()
