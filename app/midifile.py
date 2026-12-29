"""Is it a MIDI file that the buzzer can play, and how long is it? The same limits as creator5_midi.py of OpenCreator."""

NOTE_ON, NOTE_OFF, OTHER, TEMPO = 0, 1, 2, 3


def varlen(d, p, end):
    v = 0
    for _ in range(4):
        if p >= end:
            break
        b = d[p]
        p += 1
        v = v << 7 | b & 0x7F
        if not b & 0x80:
            return v, p
    raise ValueError("damaged MIDI file")


def info(d):
    """(notes, length in ms without the silence before the first one); ValueError says what is wrong."""
    bad = ValueError("damaged MIDI file")
    if len(d) < 14 or d[:4] != b"MThd":
        raise ValueError("not a MIDI file")
    be = lambda p, n: int.from_bytes(d[p:p + n], "big")     # noqa: E731
    kind, tracks, div = be(8, 2), be(10, 2), be(12, 2)
    if kind > 1:
        raise ValueError("MIDI format 2 not supported")
    if div & 0x8000 or not div:
        raise ValueError("SMPTE time not supported")
    p, found = 8 + be(4, 4), []
    if p > len(d):
        raise bad
    for _ in range(tracks):
        if p + 8 > len(d) or d[p:p + 4] != b"MTrk" or be(p + 4, 4) > len(d) - p - 8:
            raise bad
        end, tick, status = p + 8 + be(p + 4, 4), 0, 0
        p += 8
        while p < end:
            v, p = varlen(d, p, end)
            if p >= end:
                raise bad
            tick += v
            if d[p] == 0xFF:
                if p + 2 > end:
                    raise bad
                what = d[p + 1]
                v, p = varlen(d, p + 2, end)
                if v > end - p:
                    raise bad
                if what == 0x51 and v == 3:
                    found.append((tick, 0, TEMPO, be(p, 3)))
                p += v
                if what == 0x2F:
                    break
            elif d[p] in (0xF0, 0xF7):
                v, p = varlen(d, p + 1, end)
                if v > end - p:
                    raise bad
                p += v
            else:
                if d[p] & 0x80:
                    status = d[p]
                    p += 1
                elif not status:
                    raise bad
                k = status & 0xF0
                if k in (0xC0, 0xD0):
                    p += 1
                    continue
                if p + 2 > end:
                    raise bad
                note, value = d[p] & 0x7F, d[p + 1] & 0x7F
                p += 2
                if k == 0x90 and value:
                    found.append((tick, 2, NOTE_ON, 0))
                elif k in (0x80, 0x90):
                    found.append((tick, 1, NOTE_OFF, 0))
                elif k == 0xB0 and note in (7, 120, 123):
                    found.append((tick, 1, OTHER, 0))
        p = end
    found.sort(key=lambda e: e[:2])
    now, last, us, first, notes = 0.0, 0, 500000, None, 0
    for tick, _, what, value in found:
        now += (tick - last) * us / div / 1e3
        last = tick
        if what == TEMPO:
            us = value
        elif what == NOTE_ON:
            notes += 1
            first = now if first is None else first
    if not notes:
        raise ValueError("no notes in this file")
    return notes, now - first
