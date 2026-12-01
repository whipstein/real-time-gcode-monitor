#!/usr/bin/env python3
"""Do two built plugin files hold the same plugin?

  python3 tools/same_plugin.py dist/orca_playback.py /tmp/committed.py

The build compresses three.js and the video encoders with zlib (VENDOR_B64, ENCODERS_B64). Different zlib versions
(macOS, a Linux runner, zlib-ng) pack the same input into different bytes, so a byte-for-byte comparison fails although
nothing changed. This compares the files with those blocks decompressed. Exit status 0: the same; 1: different.
"""
import base64
import re
import sys
import zlib

BLOCK = re.compile(r'^(VENDOR_B64|ENCODERS_B64) = """\n(.*?)\n"""', re.S | re.M)


def unpacked(path):
    text = open(path, encoding="utf-8").read()
    blocks = {}

    def swap(m):
        blocks[m.group(1)] = zlib.decompress(base64.b64decode("".join(m.group(2).split())))
        return m.group(1) + ' = """<unpacked>"""'

    rest = BLOCK.sub(swap, text)
    return rest, blocks


def main(a, b):
    (ra, ba), (rb, bb) = unpacked(a), unpacked(b)
    if set(ba) != {"VENDOR_B64", "ENCODERS_B64"}:
        print(f"{a}: the compressed blocks were not found")
        return 1
    if ra != rb:
        print("the plugin code or page differs")
        return 1
    for name in ba:
        if ba[name] != bb.get(name):
            print(f"{name} differs once decompressed")
            return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
