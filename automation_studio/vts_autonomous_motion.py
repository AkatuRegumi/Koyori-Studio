"""Generate VTube Studio tracking inputs from monotonic time and companion state."""

from math import cos, exp, pi, sin, sqrt, tau
from random import Random


_EYE_BASELINE = {"idle": 1.0, "happy": .80, "alert": 1.0, "thinking": .90, "working": .98}
_BROWS = {"idle": .14, "happy": .42, "alert": .78, "thinking": -.18, "working": -.06}
_SMILE = {"idle": .22, "happy": .76, "alert": .06, "thinking": .14, "working": .18}
_GESTURES = ("tilt", "look_around", "bounce", "lean_in", "wink")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _smoothstep(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


class VtsAutonomousMotion:
    def __init__(self, now: float, *, seed: int | None = None) -> None:
        self._random = Random(seed)
        self._start = self._last = now
        self._last_real = now
        self._next_blink = now + self._random.uniform(2.2, 4.8)
        self._blinks: tuple[float, ...] = ()
        self._next_saccade = now + self._random.uniform(1.1, 2.8)
        self._saccade_start = now
        self._gaze_from = self._gaze_to = self._cursor = (0.0, 0.0)
        self._next_gesture = now + self._random.uniform(3.2, 6.2)
        self._gesture_kind = ""
        self._gesture_start = now
        self._gesture_duration = 0.0
        self._gesture_side = 1.0
        self._music_presence = 0.0
        self._music_phase = 0.0
        self._music_hz = 0.48
        self._music_prev_beat = 0.0
        self._music_last_onset_real = now - 2.0
        self._music_nod_smooth = 0.0
        self._music_tilt_smooth = 0.0
        self._music_turn_smooth = 0.0
        self._music_bounce_smooth = 0.0

    def parameters(
        self, now: float, *, emotion: str = "idle", speaking: bool = False,
        mouth_open: float = 0.0, cursor: tuple[float, float] | None = None,
        amplitude: float = 1.0, frequency: float = 1.0,
        music_energy: float = 0.0, music_beat: float = 0.0,
    ) -> dict[str, float]:
        elapsed = now - self._last_real
        self._last_real = now
        now = self._last + elapsed * frequency
        dt_real = max(0.0, min(0.25, elapsed))
        while now >= self._next_blink:
            start = self._next_blink
            self._blinks = (start, start + .30) if self._random.random() < .20 else (start,)
            self._next_blink = start + self._random.uniform(2.2, 4.8)
        blink = 1.0
        for start in self._blinks:
            elapsed = now - start
            if 0 <= elapsed < .22:
                blink = 1 - _smoothstep(elapsed / .085) if elapsed < .085 else _smoothstep((elapsed - .085) / .135)
                break

        while now >= self._next_saccade:
            self._saccade_start = self._next_saccade
            self._gaze_from = self._gaze_to
            self._gaze_to = (self._random.uniform(-.50, .50), self._random.uniform(-.28, .32))
            self._next_saccade += self._random.uniform(1.1, 2.8)
        blend = _smoothstep((now - self._saccade_start) / .24)
        gaze_x, gaze_y = (a + (b - a) * blend for a, b in zip(self._gaze_from, self._gaze_to))
        gaze_scale = .30 if speaking else (1.25 if emotion == "working" else 1.0)
        gaze_x *= gaze_scale
        gaze_y *= gaze_scale
        if emotion == "thinking" and not speaking:
            gaze_x += .32
            gaze_y += .42

        while now >= self._next_gesture:
            self._gesture_start = self._next_gesture
            self._gesture_kind = self._random.choice(_GESTURES)
            self._gesture_duration = 1.35 if self._gesture_kind == "wink" else self._random.uniform(2.0, 3.3)
            self._gesture_side = -1.0 if self._random.random() < .5 else 1.0
            self._next_gesture = self._gesture_start + self._gesture_duration + self._random.uniform(2.6, 5.4)

        dx = dy = dz = py = pz = d_smile = d_brows = 0.0
        left_wink = right_wink = 1.0
        if self._gesture_kind and 0 <= now - self._gesture_start < self._gesture_duration:
            u = (now - self._gesture_start) / self._gesture_duration
            scale = .35 if speaking else 1.0
            env = (sin(pi * u) ** 1.4) * scale
            side = self._gesture_side
            if self._gesture_kind == "tilt":
                dz += 12.5 * side * env
                dx += 4.0 * side * env
                dy += 4.5 * env
                d_smile += .18 * env
                d_brows += .16 * env
            elif self._gesture_kind == "look_around":
                dx += 9.5 * side * env
                dy += 4.0 * env
                dz -= 5.0 * side * env
            elif self._gesture_kind == "bounce":
                wave = sin(tau * u)
                py += .012 * abs(wave) * env
                dz += 9.0 * side * wave * env
                dy += 4.0 * wave * env
                d_smile += .22 * env
            elif self._gesture_kind == "lean_in":
                pz += .015 * env
                dy += 6.0 * env
                d_brows += .22 * env
                d_smile += .14 * env
            elif self._gesture_kind == "wink" and not speaking:
                wink_close = _smoothstep(sin(pi * u) * 1.45)
                if side < 0:
                    left_wink = 1.0 - wink_close
                else:
                    right_wink = 1.0 - wink_close
                dz += 10.0 * side * env
                dx += 3.5 * side * env
                d_smile += .30 * env
                d_brows += .12 * env

        # Organic music groove: smooth continuous pendulum + U-shaped nod instead of
        # jerky transient snapping. Suppressed smoothly whenever Koyori is speaking.
        m_energy = 0.0 if speaking else _clamp(float(music_energy or 0.0), 0.0, 1.0)
        m_beat = 0.0 if speaking else _clamp(float(music_beat or 0.0), 0.0, 1.0)
        has_music = m_energy > 0.03 or m_beat > 0.06
        presence_target = _clamp(0.35 + 0.65 * m_energy, 0.0, 1.0) if has_music else 0.0
        presence_tau = 0.12 if speaking else (0.55 if has_music else 0.90)
        self._music_presence += (presence_target - self._music_presence) * (1.0 - exp(-dt_real / presence_tau))

        # Gently track song tempo from rising beat edges (clamped to relaxed human sway speed).
        if has_music and m_beat >= 0.45 and self._music_prev_beat < 0.45:
            gap = self._last_real - self._music_last_onset_real
            if 0.35 <= gap <= 1.50:
                est_hz = _clamp(0.5 / gap, 0.38, 0.92)
                self._music_hz += (est_hz - self._music_hz) * 0.22
            self._music_last_onset_real = self._last_real
        elif not has_music:
            self._music_hz += (0.48 - self._music_hz) * (1.0 - exp(-dt_real / 2.0))
        self._music_prev_beat = m_beat

        self._music_phase = (self._music_phase + tau * self._music_hz * dt_real) % tau
        groove = self._music_presence
        # Scale gently with sqrt(amplitude) so lively preset never causes neck-whip.
        groove_scale = groove * sqrt(max(0.4, float(amplitude)))
        sway_arc = sin(self._music_phase)
        turn_arc = sin(self._music_phase - 0.38)  # subtle phase lag for hair/ear follow-through
        nod_arc = 0.5 * (1.0 - cos(2.0 * self._music_phase))  # smooth U-curve dip at each half-sway

        target_tilt = 6.2 * groove_scale * sway_arc
        target_turn = 2.6 * groove_scale * turn_arc
        target_nod = groove_scale * (2.2 * nod_arc + 1.6 * m_beat)
        target_bounce = groove_scale * (0.0038 * (0.5 - nod_arc))

        lp_slow = 1.0 - exp(-dt_real / 0.16)
        lp_nod = 1.0 - exp(-dt_real / 0.18)
        self._music_tilt_smooth += (target_tilt - self._music_tilt_smooth) * lp_slow
        self._music_turn_smooth += (target_turn - self._music_turn_smooth) * lp_slow
        self._music_nod_smooth += (target_nod - self._music_nod_smooth) * lp_nod
        self._music_bounce_smooth += (target_bounce - self._music_bounce_smooth) * lp_nod

        # Soften competing idle gestures continuously while grooving so animations never fight.
        if self._gesture_kind in {"tilt", "look_around", "bounce"}:
            damp = 1.0 - 0.65 * groove
            dx *= damp
            dy *= damp
            dz *= damp
            py *= damp

        # Cursor Y uses tracking coordinates, with positive Y pointing up.
        smoothing = 1 - exp(-(now - self._last) / .14)
        self._last = now
        self._cursor = (0.0, 0.0) if cursor is None else tuple(
            a + (_clamp(b, -1.0, 1.0) - a) * smoothing for a, b in zip(self._cursor, cursor)
        )
        cursor_weight = .30 if speaking else (.42 if emotion == "thinking" else .78)
        cx, cy = (value * cursor_weight for value in self._cursor)
        gaze_x = _clamp(amplitude * (gaze_x + cx), -.85, .85)
        gaze_y = _clamp(amplitude * (gaze_y + cy), -.85, .85)

        t = now - self._start
        breath = sin(tau * t / 3.6) + .35 * sin(tau * t / 6.3 + .8)
        sway = (sin(tau * t / 5.4) + .45 * sin(tau * t / 9.1 + 1.4)) * (1.0 - 0.65 * groove)
        energy = 1.25 if emotion == "happy" else (1.15 if emotion == "alert" else 1.0)
        nod = mouth_open * (1 + .45 * sin(tau * t * 2.4)) if speaking else 0.0
        talk_lilt = mouth_open * sin(tau * t * 1.3) if speaking else 0.0
        eye_base = _EYE_BASELINE[emotion] * (1.0 - 0.07 * groove)
        music_smile = 0.14 * groove
        # FaceAngle drives head/body/hair/ear physics in place; keep FacePositionX
        # at 0 and FaceAngleX moderate so coupled ParamBodyAngleX stays centered.
        return {
            "EyeOpenLeft": _clamp(eye_base * blink * left_wink, 0.0, 1.0),
            "EyeOpenRight": _clamp(eye_base * blink * right_wink, 0.0, 1.0),
            "EyeLeftX": gaze_x, "EyeLeftY": gaze_y,
            "EyeRightX": gaze_x, "EyeRightY": gaze_y,
            "FaceAngleX": _clamp(amplitude * (3.8 * energy * sway + (12.0 / .78) * cx + dx) + self._music_turn_smooth, -16.0, 16.0),
            "FaceAngleY": _clamp(amplitude * (3.5 * energy * breath + (11.0 / .78) * cy - 9.5 * nod + dy) - self._music_nod_smooth, -18.0, 18.0),
            "FaceAngleZ": _clamp(
                amplitude * (5.0 * energy * sway + 6.5 * talk_lilt + 1.8 * nod + dz)
                + self._music_tilt_smooth
                + (11.0 if emotion == "thinking" else 0.0),
                -22.0, 22.0,
            ),
            "FacePositionX": 0.0,
            "FacePositionY": _clamp(amplitude * (.008 * energy * breath - .005 * nod + py) + self._music_bounce_smooth, -.020, .020),
            "FacePositionZ": _clamp(amplitude * (.006 * breath + .015 * nod + pz), -.025, .030),
            "MouthSmile": _clamp(_SMILE[emotion] + .26 * nod + music_smile + d_smile, 0.0, 1.0),
            "Brows": _clamp(_BROWS[emotion] + .28 * nod + .08 * groove + d_brows, -1.0, 1.0),
        }
