"""Run the installed processing code on a synthetic sunset, without reading photos."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "raw-timelapse" / "scripts"
COUNT, WIDTH, HEIGHT = 100, 320, 180
RIDGE = [[0, .48], [.18, .61], [.39, .39], [.46, .43], [.61, .24],
         [.77, .47], [.82, .44], [1, .57]]
CONFIG = {
    "fps": 25,
    "static": [[.15, .77, .4, .94], [.7, .78, .95, .93]],
    "areas": {"sky": [.1, .03, .9, .2], "rock": [.1, .75, .9, .95]},
    "ridge": RIDGE,
    "sdr": {"sun": .12, "warmth": .35},
    "hdr": {"sun": .18, "warmth": .38, "midtone_nits": 34},
    "sigma": 5,
    "limit": .3,
}


def make_sequence(path):
    # A 16-bit linear RGB source with a fading sky and a sharper light change on the peak.
    frames = np.lib.format.open_memmap(path, mode="w+", dtype=np.uint16,
                                       shape=(COUNT, HEIGHT, WIDTH, 3))
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH] / np.array([HEIGHT, WIDTH])[:, None, None]
    ridge = np.interp(x, *np.array(RIDGE).T)
    sky = np.array([.04, .09, .18]) + y[..., None] * [.45, .24, .07]
    rock = (.84 + .09 * np.cos(x * 63 + y * 8) + .07 * np.sin(70 * y))[..., None]
    rock = rock * [.042, .056, .082]
    light = np.clip((.55 - y) / .14, 0, 1)[..., None] * [.29, .14, .04]
    for i in range(COUNT):
        t = i / (COUNT - 1)
        dusk = -1.25 * (.5 - .5 * np.cos(np.pi * t))
        flicker = .034 * np.sin(2.3 * i) + {23: .16, 57: -.14, 84: .22}.get(i, 0)
        peak = rock + light * np.clip((.85 - t) / .31, 0, 1)
        scene = np.where((y < ridge)[..., None], sky, peak)
        frames[i] = np.rint(scene * np.exp2(dusk + flicker) * 65535).astype(np.uint16)
    frames.flush()


def run(out, hdr):
    out.mkdir(parents=True, exist_ok=False)
    config = out / "look.json"
    config.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")
    src = out / "dusk.npy"
    make_sequence(src)

    def call(script, *args):
        subprocess.run([sys.executable, "-B", "-X", "utf8", SCRIPTS / script, *args], check=True)

    call("review.py", src, "--config", config, "--out", out / "review")
    plan = out / "plan"
    call("plan.py", src, config, "--out", plan)
    stats = json.loads((plan / "jumps.json").read_text(encoding="utf-8"))
    before, after = (stats[f"static_EV_{key}"][1] for key in ("before", "after"))
    track = np.loadtxt(plan / "tracks.csv", delimiter=",", skiprows=1)
    corrected = track[:, 1] + track[:, 2]
    # Catch loss of either behavior: reject flicker, retain the gradual sunset.
    if not (0 < after < before and corrected[0] - corrected[-1] > 1.1):
        raise RuntimeError("Unexpected static-region response. Check plan/tracks.csv.")
    for mode in (["sdr", "hdr"] if hdr else ["sdr"]):
        call("render.py", plan, "--mode", mode, "--out", out / mode)
        dest = out / mode / ("hdr10.mp4" if mode == "hdr" else "sdr.mp4")
        call("audit.py", dest, "--expect", mode, "--size", str(WIDTH), str(HEIGHT),
             "--frames", str(COUNT), "--fps", "25", "--audio", "none")
    print(f"Synthetic test: max adjacent static-region step {before:.3f} -> {after:.3f} EV")
    print(f"Net fade after correction: {corrected[0] - corrected[-1]:.3f} EV")
    print(f"Results: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New destination directory")
    parser.add_argument("--hdr", action="store_true", help="Also render and audit HDR10")
    args = parser.parse_args()
    run(args.out.resolve(), args.hdr)
