#!/usr/bin/env python3
"""Sandbox entrypoint: copy the bind receipt to /output/PREDICTED.json."""
import os
import shutil


def main():
    os.makedirs("/output", exist_ok=True)
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
    shutil.copyfile(src, "/output/PREDICTED.json")


if __name__ == "__main__":
    main()
