"""Exact step-tempo clock reference; tempo_profile gates the enabled document subset.

Beat units are quarter notes. All times start at zero. Decimal JSON numbers are
interpreted through their decimal spelling, not their binary float ratio.
"""
from bisect import bisect_right
from fractions import Fraction
import math

CONTRACT = {'version': 1, 'status': 'rational-clock-reference',
            'unit': 'quarter-note beats; seconds from edit zero',
            'segments': '1..256 sorted steps starting at beat 0; new tempo owns boundary; final step continues',
            'arithmetic': 'exact rational; JSON float shortest decimal spelling',
            'quantization': 'round cumulative exact seconds*fps once; nearest ties to even',
            'legacy': 'existing single-bpm math unchanged; map document support is gated by tempo_profile'}


def number(value, name, positive=False, rational=False):
    allowed = (int, float, Fraction) if rational else (int, float)
    if type(value) not in allowed or (type(value) is float and not math.isfinite(value)):
        raise ValueError(name + ' must be a finite number (not bool/string)')
    result = value if isinstance(value, Fraction) else Fraction(str(value))
    if result < 0 or (positive and result == 0):
        raise ValueError(name + (' must be positive' if positive else ' must be nonnegative'))
    return result


class TempoMap:
    """Immutable segment values and exact prefix seconds; no per-query accumulation."""

    def __init__(self, steps):
        if not isinstance(steps, list) or not 1 <= len(steps) <= 256:
            raise ValueError('tempo map needs 1..256 step objects')
        beats, bpms, seconds = [], [], []
        for i, row in enumerate(steps):
            if not isinstance(row, dict) or set(row) != {'beat', 'bpm'}:
                raise ValueError('each tempo step needs exactly beat and bpm')
            beat = number(row['beat'], 'step beat')
            bpm = number(row['bpm'], 'step bpm', positive=True)
            if (i == 0 and beat != 0) or (i > 0 and beat <= beats[-1]):
                raise ValueError('tempo steps must start at beat 0 and strictly increase')
            seconds.append(Fraction(0) if i == 0 else seconds[-1] + (beat - beats[-1]) * 60 / bpms[-1])
            beats.append(beat)
            bpms.append(bpm)
        self._beats, self._bpms, self._seconds = tuple(beats), tuple(bpms), tuple(seconds)

    @classmethod
    def constant(cls, bpm):
        return cls([{'beat': 0, 'bpm': bpm}])

    def seconds_at_beat(self, beat):
        beat = number(beat, 'beat', rational=True)
        i = bisect_right(self._beats, beat) - 1
        return self._seconds[i] + (beat - self._beats[i]) * 60 / self._bpms[i]

    def beat_at_seconds(self, seconds):
        seconds = number(seconds, 'seconds', rational=True)
        i = bisect_right(self._seconds, seconds) - 1
        return self._beats[i] + (seconds - self._seconds[i]) * self._bpms[i] / 60

    def bpm_at_beat(self, beat):
        beat = number(beat, 'beat', rational=True)
        return self._bpms[bisect_right(self._beats, beat) - 1]

    def frame_at_beat(self, beat, fps):
        fps = number(fps, 'fps', positive=True, rational=True)
        return round(self.seconds_at_beat(beat) * fps)

    def frames_between(self, start_beat, end_beat, fps):
        start_beat = number(start_beat, 'start beat', rational=True)
        end_beat = number(end_beat, 'end beat', rational=True)
        if end_beat < start_beat:
            raise ValueError('end beat precedes start beat')
        # Subtract rounded cumulative boundaries, never round a local duration.
        return self.frame_at_beat(end_beat, fps) - self.frame_at_beat(start_beat, fps)

    def beat_at_frame(self, frame, fps):
        if type(frame) is not int or frame < 0:
            raise ValueError('frame must be a nonnegative integer')
        fps = number(fps, 'fps', positive=True, rational=True)
        return self.beat_at_seconds(Fraction(frame) / fps)

    def tick_at_frame(self, frame, fps, every=1, origin_frame=0):
        """Latest origin-relative tick rounded at/before frame; (index, age).

        Search at the upper half-frame edge, then exclude an odd-frame half tie.
        This handles many ticks per frame without iteration or a float epsilon.
        """
        if type(frame) is not int or frame < 0:
            raise ValueError('frame must be a nonnegative integer')
        if type(origin_frame) is not int or not 0 <= origin_frame <= frame:
            raise ValueError('origin_frame must be an integer in [0,frame]')
        fps = number(fps, 'fps', positive=True, rational=True)
        every = number(every, 'every', positive=True, rational=True)
        origin = self.beat_at_frame(origin_frame, fps)
        index = (self.beat_at_seconds((Fraction(frame) + Fraction(1, 2)) / fps) - origin) // every
        boundary = self.frame_at_beat(origin + index * every, fps)
        if boundary > frame:
            index -= 1
            boundary = self.frame_at_beat(origin + index * every, fps)
        return index, frame - boundary


def health():
    clock = TempoMap([{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 60}])
    valid = clock.seconds_at_beat(6) == 4 and clock.beat_at_seconds(4) == 6
    valid &= sum(clock.frames_between(i, i + 1, 25) for i in range(4)) == 50
    return {'status': 'fixture-clock-pass' if valid else 'fixture-clock-fail',
            'method': 'exact two-step inverse and cumulative half-frame boundaries',
            'scope': 'clock arithmetic only; tempo_profile reports the independently gated document subset'}
