"""web/place.js: what the map says about the visitor's own spot."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).parents[1] / "web"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def node(code: str, *args):
    code = ("const P=require(process.argv[1]),a=JSON.parse(process.argv[2]);"
            f"console.log(JSON.stringify({code}))")
    out = subprocess.run(["node", "-e", code, str(WEB / "place.js"), json.dumps(args)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def square(w, s, size, **props):
    ring = [[w, s], [w + size, s], [w + size, s + size], [w, s + size], [w, s]]
    return {"type": "Feature", "properties": props, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def test_distance_to_water_and_holes():
    pond = square(39.2, -6.8, 0.01)["geometry"]
    ring = {"type": "Polygon", "coordinates": [pond["coordinates"][0],
                                              square(39.204, -6.796, 0.002)["geometry"]["coordinates"][0]]}
    got = node("[P.metresTo(a[0],-6.795,39.205),P.metresTo(a[0],-6.795,39.211),P.inside(a[1],-6.795,39.205)]",
               pond, ring)
    assert got[0] == 0 and got[1] == pytest.approx(110.5, abs=1) and got[2] is False


def test_deepest_water_within_reach_counts():
    geo = {"features": [square(39.2, -6.8, 0.001, **{"class": 2}),
                        square(39.2015, -6.8, 0.001, **{"class": 4}),
                        square(39.21, -6.8, 0.001, **{"class": 5})]}
    find = "[50,100].map(m=>P.deepest(a[0],-6.7995,39.2005,m).class)"
    assert node(find, geo) == [2, 2]
    assert node("P.deepest(a[0],-6.7995,39.2005,120).class", geo) == 4
    assert node("P.deepest(a[0],-6.7,39.2,100)", geo) is None


def test_inner_catchment_wins():
    geo = {"features": [square(39, -7, 1, id="whole", part_of=None),
                        square(39, -7, 0.5, id="upper", part_of="whole")]}
    assert node("[[-6.9,39.1],[-6.2,39.9],[-5,39]].map(p=>(P.catchmentAt(a[0],...p)||{}).id||null)", geo) \
        == ["upper", "whole", None]


def test_flood_prone_class_is_the_highest_risk_nearby():
    # 10 x 10 cells of about 111 m; lower risk (1) in the west half, one high-risk cell (3) in the middle
    code = """(()=>{const px=new Uint8Array(400),c=["#010000","#020000","#030000","#040000","#050000"];
      const put=(x,y,k)=>px.set([k,0,0,255],4*(y*10+x));
      for(let y=0;y<10;y++)for(let x=0;x<5;x++)put(x,y,1);put(5,5,3);
      const b=[[-0.005,39],[0.005,39.01]],at=(lat,lon,m)=>P.proneClass(px,10,10,b,c,lat,lon,m);
      return [at(0.0045,39.0005,20),at(-0.0005,39.0055,20),at(-0.0005,39.0075,20),
        at(-0.0005,39.0075,200),at(1,39,50)]})()"""
    assert node(code) == [1, 3, 0, 3, 0]


def test_area_and_reach():
    code = "[[-6.82,39.28],[-6.16,39.2],[-5.25,39.77],[-3.4,36.7]].map(p=>P.areaAt(require(a[0]).AREAS,...p))"
    assert node(code, str(WEB / "live.js")) == ["mainland", "unguja", "pemba", None]
    assert node("[0,30,130,900].map(P.reach)") == [100, 100, 150, 900]
