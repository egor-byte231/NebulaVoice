"""Regression tests for the owner-only 3D club's continuous human motion."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'nebulla_3d_assets'
MODULES = ('three.module.min.js', 'three.core.min.js', 'SkeletonUtils.js',
           'BufferGeometryUtils.js')

@unittest.skipUnless(shutil.which('node') and all((ASSETS / n).exists() for n in MODULES),
                     'Node and installed 3D engine assets required')
class HumanMotionTests(unittest.TestCase):
    def run_js(self, script):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'package.json').write_text('{"type":"module"}')
            for name in MODULES:
                shutil.copyfile(ASSETS / name, directory / name)
            for name in ('nebulla_motion.js', 'nebulla_club.js'):
                shutil.copyfile(ROOT / name, directory / name)
            result = subprocess.run(['node', '--input-type=module', '-e', script],
                                    cwd=directory, text=True, capture_output=True,
                                    timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_idle_channels_remain_continuous_and_independent(self):
        self.run_js("""
import assert from 'node:assert/strict';
import {humanIdle,easedUnit} from './nebulla_motion.js';
for(let seed=1;seed<20;seed++){
  let before=humanIdle(0,seed),blinks=0;
  for(let t=.016;t<180;t+=.016){
    const p=humanIdle(t,seed);
    for(const k of ['breath','weight','blink','shift','yaw','pitch','roll','lookDown'])
      assert(Number.isFinite(p[k]));
    assert(p.weight>=0&&p.weight<=1&&p.blink>=0&&p.blink<=1);
    if(p.gesture!==before.gesture)assert(p.weight<.001&&before.weight<.001);
    assert(Math.abs(p.yaw-before.yaw)<.01);
    if(p.blink>.75)blinks++;
    before=p;
  }
  assert(blinks>8);
}
assert.notDeepEqual(humanIdle(7,12),humanIdle(7,13));
assert.equal(easedUnit(-1),0);assert.equal(easedUnit(2),1);
""")

    def test_visitors_start_and_stop_at_exact_waypoints(self):
        self.run_js("""
import assert from 'node:assert/strict';
import {visitPosition,VISIT_PLANS,pathLength} from './nebulla_club.js';
for(const plan of VISIT_PLANS){
  const speed=.86,enter=pathLength(plan.in)/speed,leave=pathLength(plan.out)/speed;
  const a=visitPosition(plan,0,speed),b=visitPosition(plan,.01,speed);
  assert.deepEqual([a.x,a.z],plan.in[0]);
  assert(Math.hypot(a.x-b.x,a.z-b.z)<.001);
  const c=visitPosition(plan,enter-.01,speed),d=visitPosition(plan,enter,speed);
  assert(Math.hypot(c.x-d.x,c.z-d.z)<.001);
  assert.equal(visitPosition(plan,enter+2,speed).stage,'visiting');
  const end=visitPosition(plan,enter+plan.stay+leave+.01,speed);
  assert(end.done);assert.deepEqual([end.x,end.z],plan.out.at(-1));
}
""")

if __name__ == '__main__':
    unittest.main()
