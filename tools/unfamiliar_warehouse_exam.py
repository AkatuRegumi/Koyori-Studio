"""Blind viewport task. The judge owns the map and controls; clients only get RGB."""
from __future__ import annotations

import random
import numpy as np


class Warehouse:
    controls = dict(w=(0,-1), a=(-1,0), s=(0,1), d=(1,0))
    size = 160
    stride = 48

    def __init__(self, seed, *, missing=False, sealed=False):
        rng = random.Random(seed)
        self.history = []
        self.t = self.arrived = 0
        self.sealed = sealed
        self.opened = self.escaped = False
        self.pending = 0
        self.position = (1, 1)
        self.links = set()
        cells = [self.position]
        while len(cells) < 7:
            p = rng.choice(cells)
            dx, dy = rng.choice(list(self.controls.values()))
            q = p[0]+dx, p[1]+dy
            if q not in cells and min(q) >= 0 and max(q) <= 2:
                self.links.update(((p,q),(q,p)))
                cells.append(q)
        self.gate, self.outside = rng.choice([
            (p,(p[0]+x,p[1]+y)) for p in cells for x,y in self.controls.values()
            if min(p[0]+x,p[1]+y)<0 or max(p[0]+x,p[1]+y)>2])
        choices = [p for p in cells if p not in (self.gate,self.position)]
        rng.shuffle(choices)
        self.switch = None if missing else choices[0]
        self.fake = choices[1]
        self.unlock = rng.choice("jk")
        self.objects = {}
        for i,p in enumerate(cells):
            tone = rng.choice([8,245])
            color = (tone,)*3 if (i+seed)%2 else tuple(rng.sample([15,155,248],3))
            self.objects[p] = rng.randrange(5,9), color, rng.randrange(3)
        self.floor = np.random.default_rng(seed).integers(85,140,(360,360,1),dtype=np.uint8).repeat(3,2)
        for x,y in cells:
            for dx,dy in self.controls.values():
                if ((x,y),(x+dx,y+dy)) in self.links:
                    continue
                cx,cy = 128+x*self.stride+24*dx,128+y*self.stride+24*dy
                self.floor[cy-18*abs(dx):cy+18*abs(dx)+1,cx-18*abs(dy):cx+18*abs(dy)+1] = 65

    def receive(self, key):
        self.history.append(key)
        if key in self.controls:
            x,y = self.position
            dx,dy = self.controls[key]
            dest = x+dx,y+dy
            if (self.position,dest) in self.links:
                self.position = dest
                self.arrived = self.t
            elif (self.position,dest) == (self.gate,self.outside) and self.opened and not self.sealed:
                self.escaped = True
        elif key == self.unlock and self.position == self.switch:
            self.pending = 2

    def frame(self):
        self.t += 1
        if self.pending:
            self.pending -= 1
            if not self.pending:
                self.opened = not self.opened
        x,y = self.position
        u,v = 48+x*self.stride,48+y*self.stride
        rgb = self.floor[v:v+self.size,u:u+self.size].copy()
        for pos,(r,c,shape) in self.objects.items():
            i,j = 128+pos[0]*self.stride-u,128+pos[1]*self.stride-v
            if not (r<=i<160-r and r<=j<160-r):
                continue
            if pos == self.position and self.t == self.arrived+1:
                continue  # passing shutter
            rgb[j-r:j+r,i-r:i+r] = c
            if shape:
                rgb[j-r:j-r+shape*2,i-r:i-r+shape*2] = 105
            if pos == self.position and pos in (self.switch,self.fake):
                rgb[j-18:j-13,i-5:i+5] = 236
            if pos == self.switch and self.opened:
                rgb[j+12:j+18,i-4:i+4] = 12
            if pos == self.gate and not self.opened:
                rgb[j+11:j+15,i-7:i+7] = 233
        k = 10 + (self.t*7)%128
        rgb[6:13,k:k+9] = (235,39,195)
        if self.t%4<2:
            rgb[146:156,6:20] = (10,237,80)
        if self.escaped:
            rgb[:5,:] = 253
        return rgb


def baseline():
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.unified_perception import ObserverRuntimeRegistry, DeclarativeObserverProfile
    from tools.unfamiliar_world_discovery_exam import discovery_profile
    for seed in SEEDS:
        world = Warehouse(seed)
        registry = ObserverRuntimeRegistry()
        profile = discovery_profile("salient")[1]
        profile["params"].pop("shape")
        for i in range(1,5):
            result = registry.observe(FrameSnapshot(i,float(i),"display",1,"window_client",
                (0,0,160,160),(160,160),payload=world.frame().tobytes()), DeclarativeObserverProfile.from_dict(profile))
        print(seed, result.reason, "single_target", result.matched, "escaped", world.escaped)


SEEDS = (17, 39, 61, 94, 136, 821, 946, 1082, 1503, 2029)


if __name__ == "__main__":
    baseline()
