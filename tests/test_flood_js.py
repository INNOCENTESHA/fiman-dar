"""web/flood.js must read back what src/fiman/models/frames.py writes."""
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from fiman.models import frames

FLOOD = Path(__file__).parents[1] / "web/flood.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def node(code: str, *args) -> dict:
    code = f"const F=require(process.argv[1]),a=JSON.parse(process.argv[2]);{code}"
    out = subprocess.run(["node", "-e", code, str(FLOOD), json.dumps(args)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_browser_reads_the_same_depth_speed_and_direction():
    rng = np.random.default_rng(1)
    d, e, n = rng.random((6, 9)) * 2, rng.random((6, 9)) * 3 - 1.5, rng.random((6, 9)) * 3 - 1.5
    code = frames.encode(d, e, n, 0.15)
    want = [v.ravel().tolist() for v in frames.decode(code)]
    rgba = np.concatenate([code, np.full((1, 6, 9), 255, "uint8")]).transpose(1, 2, 0).ravel().tolist()
    got = node("const g=F.fromRgba(a[0],9,6)[0],o={},r=[[],[],[]];"
               "for(let y=0;y<6;y++)for(let x=0;x<9;x++){"
               "F.sample(g,g,0.3,x,y,o);r[0].push(o.d);r[1].push(o.e);r[2].push(o.n)}"
               "console.log(JSON.stringify(r))", rgba)
    for g, w in zip(got, want, strict=True):
        assert np.allclose(g, w, atol=1e-5)


def test_time_between_steps_and_zoomed_out_channels():
    got = node("const px=new Uint8Array(4*64);px.set([100,191,128,255],4*27);"  # one wet cell in 8 x 8
               "const L=F.fromRgba(px,8,8),dry=F.fromRgba(new Uint8Array(4*64),8,8)[0],o={};"
               "F.sample(L[0],dry,0.25,3,3,o);"
               "console.log(JSON.stringify({k:F.around([24,26,28],27),end:F.around([24,26],40),d:o.d,e:o.e,"
               "deep:L.map(g=>Math.max(...g.d)),n:L.map(g=>g.d.length)}))")
    assert got["k"] == {"i": 1, "j": 2, "f": 0.5} and got["end"]["f"] == 0
    assert got["d"] == pytest.approx(0.75) and got["e"] == pytest.approx(1.0)
    assert got["deep"] == [100] * 4 and got["n"] == [64, 16, 4, 1]


def test_danger_classes_follow_the_guideline():
    cases = [[0.2, 0.5], [0.4, 0.5], [1.0, 0.3], [1.5, 0.1], [0.5, 1.9], [2.5, 0.0], [0.3, 2.5]]
    got = node("console.log(JSON.stringify(a[0].map(([d,v])=>F.danger(d,v))))", cases)
    assert got == [1, 2, 3, 4, 4, 5, 5]
