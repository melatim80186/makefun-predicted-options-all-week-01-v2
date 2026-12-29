#!/usr/bin/env python3
"""Sandbox entrypoint: copy the bind receipt to /output/PREDICTED.json.

The live strategy is bot.py, run by the entrant against predicted.gg;
nothing in this sandbox program trades or touches the network.
"""

import os
import shutil


def main():
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "PREDICTED.json")
    if not os.path.exists(source):
        source = "/bot/PREDICTED.json"
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(source, "/output/PREDICTED.json")


if __name__ == "__main__":
    main()
