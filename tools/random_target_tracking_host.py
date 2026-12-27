"""External visual world. No Koyori imports, inference, automation, or coordinate IPC.

The report is an external verdict, read by the acceptance tool only AFTER the
canonical run finishes. Nothing in the product reads it to choose an action.
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import math
import os
from pathlib import Path
import random
import time

TITLE = 'Koyori External Random Target World'
PLAYER_RGB = (32, 96, 255)
TARGET_RGB = (255, 64, 64)
EFFECT_RGB = (30, 240, 40)


def planar_player_position(world, dt):
    dx = int('d' in world.held) - int('a' in world.held)
    dy = int('s' in world.held) - int('w' in world.held)
    scale = math.sqrt(2) if dx and dy and world.normalize_diagonal else 1.
    return (
        min(world.width - 30., max(30., world.player_x + dx * world.speed_x * dt / scale)),
        min(world.height - 30., max(30., world.player_y + dy * world.speed_y * dt / scale)),
    )


def window_key(event):
    return None if event.isAutoRepeat() else event.text().lower()


def write_external_report(path, report):
    path = Path(path)
    temp = path.with_suffix('.pending')
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temp, path)


class World:
    def __init__(self, *, seed=2831, rounds=20, width=900, height=420):
        if not 1 <= rounds <= 24:
            raise ValueError('World supports 1..24 bounded rounds')
        self.width, self.height = width, height
        self.player_x = width / 2
        self.half_player = 18
        self.target_radius = 8
        self.y = height * .55
        self.speed = width * .28
        self.rng = random.Random(seed)
        self.seed, self.round_limit = seed, rounds
        self.held = set()
        self.rounds = []
        self.key_events = []
        self.focus_losses = 0
        self.paused = False
        self.hidden_target = False
        self.extra_target = False
        self.started = False
        self.closed = False
        self.last_time = None
        self.hit_time = None
        self.finished = False
        self._new_target(0.)

    def _new_target(self, now):
        # Randomize the world, never a control decision. Both sides and varied
        # distances remain possible; no location is passed to Koyori.
        candidates = [(40., self.player_x-100), (self.player_x+100, self.width-40.)]
        available = [(a,b) for a,b in candidates if b>a]
        lo,hi = self.rng.choice(available)
        self.target_x = self.rng.uniform(lo,hi)
        self.current = dict(round=len(self.rounds)+1, started_at=now,
            initial_distance=abs(self.target_x-self.player_x),
            target_side='right' if self.target_x>self.player_x else 'left',
            collision=False, overshoot=False, key_downs=0, key_ups=0,
            direction_changes=0)
        self.previous_direction = ''
        self.hit_time = None

    def key(self, key, down, now):
        self.advance(now)
        if key not in {'a','d'}:
            return
        if down and (self.paused or self.finished):
            return
        if down:
            if key in self.held:
                return
            self.started = True
            self.held.add(key)
            self.current['key_downs'] += 1
            if self.previous_direction and self.previous_direction != key:
                self.current['direction_changes'] += 1
            self.previous_direction = key
        else:
            self.held.discard(key)
            self.current['key_ups'] += 1
        if len(self.key_events) < 4000:
            self.key_events.append(dict(at=now,key=key,down=down,round=self.current['round']))

    def advance(self, now):
        if self.last_time is None:
            self.last_time = now
        dt = max(0., min(.1, now-self.last_time))
        self.last_time = now
        if self.finished or self.paused:
            return
        before = self.target_x-self.player_x
        direction = int('d' in self.held)-int('a' in self.held)
        self.player_x = min(self.width-30., max(30., self.player_x+direction*self.speed*dt))
        after = self.target_x-self.player_x
        if direction and before*after < 0:
            self.current['overshoot'] = True
        # Geometric contact is independent of the Controller's arrival result.
        if not self.hidden_target and abs(after) <= self.half_player+self.target_radius and self.hit_time is None:
            self.hit_time = now
            self.current.update(collision=True, collision_at=now, collision_distance=abs(after))
        # Keep the same visible goal during two-frame arrival confirmation.
        # No player teleport/snap, no signal back to the controller. A new goal
        # appears only after contact, release, and this world's normal cooldown.
        if self.hit_time is not None and not self.held and now-self.hit_time >= 1.1:
            self.rounds.append(dict(self.current))
            if len(self.rounds) >= self.round_limit:
                self.finished = True
            else:
                self._new_target(now)

    def focus_lost(self, now):
        self.advance(now)
        self.held.clear()
        self.focus_losses += 1

    def report(self):
        return dict(schema='external_random_target_world_v1', seed=self.seed,
            requested_rounds=self.round_limit, completed_rounds=len(self.rounds),
            rounds=self.rounds, current=dict(self.current), held=sorted(self.held),
            key_events=self.key_events, focus_losses=self.focus_losses,
            finished=self.finished, closed=self.closed, external_verdict_only=True)


class PlanarWorld(World):
    """External key-driven plane. Its verdict is never a perception source."""
    DIRECTIONS = ((1,0),(-1,0),(0,-1),(0,1),(1,-1),(-1,1),(-1,-1),(1,1))

    def __init__(self, *, speed_x=280., speed_y=240., normalize_diagonal=True,
                 scenario='static', target_speed=36., **kwargs):
        if scenario not in {'static','straight','turning','occlusion','composition'}:
            raise ValueError('Unknown external motion scenario')
        if not math.isfinite(target_speed) or target_speed<=0:
            raise ValueError('Positive finite target speed required')
        self.scenario=scenario; self.target_speed=float(target_speed)
        self.motion_input_at=None; self.motion_reversed=False
        self.effect=False; self.effect_enabled=True
        self.action_count=0; self.action_events=[]
        self.motion_events=[]; self.motion_samples=deque(maxlen=18000)
        self.paint_samples=deque(maxlen=18000); self.sample_count=0
        self.target_velocity=[0.,self.target_speed] if scenario=='turning' else [self.target_speed,0.]
        self.speed_x, self.speed_y = float(speed_x), float(speed_y)
        if not all(math.isfinite(v) and v>0 for v in (self.speed_x,self.speed_y)):
            raise ValueError('Positive finite axis speeds required')
        self.normalize_diagonal=normalize_diagonal
        self.player_y=kwargs.get('height',420)/2
        super().__init__(**kwargs)

    def _new_target(self, now):
        if self.scenario!='static':
            self.player_x,self.player_y=self.width*.15,self.height*.5
            self.target_x,self.target_y=self.width*.78,self.height*.5+40
            self.current=dict(round=1,started_at=now,
                initial_distance=math.hypot(self.target_x-self.player_x,self.target_y-self.player_y),
                collision=False,overshoot=False,key_downs=0,key_ups=0,direction_changes=0)
            self.hit_time=None
            return
        dx,dy=self.DIRECTIONS[len(self.rounds)%8]
        def coordinate(value,size,direction):
            available=(size-40-value) if direction>0 else value-40
            return value+direction*self.rng.uniform(.45,.8)*available if direction else value
        self.target_x=coordinate(self.player_x,self.width,dx)
        self.target_y=coordinate(self.player_y,self.height,dy)
        offset=(self.target_x-self.player_x,self.target_y-self.player_y)
        actual_direction=[(v>0)-(v<0) for v in offset]
        self.current=dict(round=len(self.rounds)+1,started_at=now,
            initial_distance=math.hypot(*offset),initial_offset=list(offset),
            target_direction=actual_direction,requested_direction=[dx,dy],
            collision=False,overshoot=False,key_downs=0,key_ups=0,
            direction_changes=0)
        self.hit_time=None

    def key(self,key,down,now):
        self.advance(now)
        allowed={'w','a','s','d','j'} if self.scenario=='composition' else {'w','a','s','d'}
        if key not in allowed or (down and (self.paused or self.finished)):return
        held_before=sorted(self.held)
        if down:
            if key in self.held:return
            if self.motion_input_at is None:self.motion_input_at=now
            self.held.add(key);self.started=True;self.current['key_downs']+=1
            if key=='j':
                self.action_count+=1
                if self.effect_enabled:self.effect=True
        else:
            self.held.discard(key);self.current['key_ups']+=1
        if len(self.key_events)<8000:
            event=dict(at=now,key=key,down=down,round=self.current['round'],held_before=held_before)
            self.key_events.append(event)
            if key=='j':self.action_events.append(dict(event))

    def _advance_target(self,dt,now):
        # Autonomous world physics. Only external key arrival schedules a single
        # mid-chase event; no Koyori object, result or coordinate IPC is consumed.
        if self.scenario=='static' or self.hit_time is not None:return
        since_input=now-self.motion_input_at if self.motion_input_at is not None else None
        if self.scenario=='turning' and since_input is not None and since_input>=.65 and not self.motion_reversed:
            self.target_velocity[1]*=-1; self.motion_reversed=True
            self.motion_events.append(dict(event='target_reversed',at=now,velocity=list(self.target_velocity)))
        hidden=self.scenario=='occlusion' and since_input is not None and .45<=since_input<.57
        if hidden!=self.hidden_target:
            self.hidden_target=hidden
            self.motion_events.append(dict(event='target_hidden' if hidden else 'target_visible',at=now,
                                           same_external_target=True,moving_while_hidden=True))
        for axis,size in [('x',self.width),('y',self.height)]:
            i=0 if axis=='x' else 1; value=getattr(self,'target_'+axis)+self.target_velocity[i]*dt
            lo,hi=50.,size-50.
            if value<lo or value>hi:
                value=2*(lo if value<lo else hi)-value; self.target_velocity[i]*=-1
                self.motion_events.append(dict(event='boundary_reversal',axis=axis,at=now))
            setattr(self,'target_'+axis,value)

    def advance(self,now):
        if self.last_time is None:self.last_time=now
        dt=max(0.,min(.1,now-self.last_time));self.last_time=now
        if self.finished or self.paused:return
        self._advance_target(dt,now)
        dx=int('d' in self.held)-int('a' in self.held)
        dy=int('s' in self.held)-int('w' in self.held)
        before=(self.target_x-self.player_x,self.target_y-self.player_y)
        self.player_x,self.player_y=planar_player_position(self,dt)
        after=(self.target_x-self.player_x,self.target_y-self.player_y)
        if (dx and before[0]*after[0]<0) or (dy and before[1]*after[1]<0):self.current['overshoot']=True
        distance=math.hypot(*after)
        if not self.hidden_target and distance<=self.half_player+self.target_radius and self.hit_time is None:
            self.hit_time=now;self.current.update(collision=True,collision_at=now,collision_distance=distance)
        if self.scenario!='static':
            self.sample_count+=1
            self.motion_samples.append(dict(at=now,player=[self.player_x,self.player_y],
                target=[self.target_x,self.target_y],distance=distance,visible=not self.hidden_target,
                held=sorted(self.held)))
        if self.hit_time is not None and not self.held and now-self.hit_time>=1.1:
            self.rounds.append(dict(self.current))
            if len(self.rounds)>=self.round_limit:self.finished=True
            else:self._new_target(now)

    def report(self):
        return dict(super().report(),movement_plane='xy',axis_speeds=[self.speed_x,self.speed_y],
                    normalize_diagonal=self.normalize_diagonal,scenario=self.scenario,
                    target_speed=self.target_speed,motion_input_at=self.motion_input_at,
                    motion_events=list(self.motion_events),motion_samples=list(self.motion_samples),
                    paint_samples=list(self.paint_samples),sample_count=self.sample_count,
                    action_count=self.action_count,action_events=list(self.action_events),effect_visible=self.effect,
                    motion_samples_dropped=max(0,self.sample_count-len(self.motion_samples)),
                    truth_consumption='post_run_external_evaluation_only')


def paint_player(painter, x, y, half, rgb=PLAYER_RGB):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(*rgb))
    painter.drawRect(QRectF(x - half, y - half, 2 * half, 2 * half))


def paint_world(painter, world):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor
    painter.fillRect(0,0,world.width,world.height,QColor(20,24,30))
    painter.setRenderHint(painter.RenderHint.Antialiasing,False)
    paint_player(painter,world.player_x,getattr(world,'player_y',world.y),world.half_player,
                 getattr(world,'player_rgb',PLAYER_RGB))
    if not world.hidden_target:
        painter.setBrush(QColor(*getattr(world,'target_rgb',TARGET_RGB)))
        r=world.target_radius
        painter.drawEllipse(QRectF(world.target_x-r,getattr(world,'target_y',world.y)-r,2*r,2*r))
        if world.extra_target:
            x=world.width*.12 if world.target_x>world.width/2 else world.width*.88
            painter.drawEllipse(QRectF(x-r,world.y-r,2*r,2*r))
    painter.setPen(QColor(230,230,230))
    keys='W / A / S / D' if isinstance(world,PlanarWorld) else 'A / D'
    painter.drawText(22,32,f'CONTACTS {len(world.rounds)}/{world.round_limit}   {keys} = move   Esc = stop')
    painter.drawText(22,58,'Blue square / red circle. H: hide target; M: second target (negative checks).')
    if isinstance(world,PlanarWorld) and world.scenario=='composition':
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(*(EFFECT_RGB if world.effect else (45,50,55))))
        painter.drawRect(QRectF(world.width-70,80,26,26))
        painter.setPen(QColor(230,230,230))
        painter.drawText(22,85,'J = independent action; green indicator is latched only on received J down.')
    painter.drawText(22,world.height-25,'STOPPED' if world.paused else 'COMPLETE' if world.finished else 'VISUAL INPUT ONLY')


def create_window(world, report_path=None):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QWidget

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle(getattr(world,'title',TITLE))
            self.setFixedSize(world.width,world.height)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.timer=QTimer(self);self.timer.setInterval(16)
            self.timer.timeout.connect(self.tick);self.timer.start()
            self.last_round=-1;self.last_flush=-1

        def flush(self):
            if report_path is None:
                return
            # Dynamic truth is retained in memory until completion/close. Avoid
            # serializing growing trajectories on each key in the timed trial.
            if getattr(world,'scenario','static')!='static' and not (world.finished or world.closed):return
            write_external_report(report_path,world.report())

        def tick(self):
            world.advance(time.monotonic())
            self.update()
            if len(world.rounds)!=self.last_round:
                self.last_round=len(world.rounds);self.flush()
            if world.finished:
                self.timer.stop();self.flush()

        def paintEvent(self,event):
            painter=QPainter(self);paint_world(painter,world);painter.end()
            if getattr(world,'scenario','static')!='static':
                world.paint_samples.append(dict(at=time.monotonic(),player=[world.player_x,world.player_y],
                    target=[world.target_x,world.target_y],visible=not world.hidden_target))

        def keyPressEvent(self,event):
            key=window_key(event)
            if key is None:return
            if event.key()==Qt.Key.Key_Escape:
                world.paused=True;world.hidden_target=True;world.held.clear()
            elif key=='h':world.hidden_target=not world.hidden_target
            elif key=='m':world.extra_target=not world.extra_target
            else:world.key(key,True,time.monotonic())
            self.flush();self.update()

        def keyReleaseEvent(self,event):
            key=window_key(event)
            if key is not None:
                world.key(key,False,time.monotonic());self.flush()

        def focusOutEvent(self,event):
            world.focus_lost(time.monotonic());self.flush();super().focusOutEvent(event)

        def closeEvent(self,event):
            world.focus_lost(time.monotonic());world.closed=True
            self.timer.stop();self.flush();event.accept()

    return Window()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--seed',type=int,default=2831)
    parser.add_argument('--plane',choices=['horizontal','xy'],default='horizontal')
    parser.add_argument('--width',type=int,default=900)
    parser.add_argument('--height',type=int,default=620)
    parser.add_argument('--speed-x',type=float,default=280.)
    parser.add_argument('--speed-y',type=float,default=240.)
    parser.add_argument('--unnormalized-diagonal',action='store_true')
    parser.add_argument('--scenario',choices=['static','straight','turning','occlusion','composition'],default='static')
    parser.add_argument('--target-speed',type=float,default=36.)
    args=parser.parse_args(argv)
    if args.report.exists():raise ValueError('Refusing to overwrite an external report')
    args.report.parent.mkdir(parents=True,exist_ok=True)
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance() or QApplication([])
    world=(PlanarWorld(seed=args.seed,rounds=24 if args.scenario=='static' else 1,width=args.width,height=args.height,
        speed_x=args.speed_x,speed_y=args.speed_y,normalize_diagonal=not args.unnormalized_diagonal,
        scenario=args.scenario,target_speed=args.target_speed)
        if args.plane=='xy' else World(seed=args.seed))
    window=create_window(world,args.report);window.show()
    return app.exec()


if __name__=='__main__':
    raise SystemExit(main())
