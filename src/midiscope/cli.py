# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""midiscope: work with transcribed MIDI files (pure stdlib).

Usage:
  midiscope summary <file.mid>
      Text summary for reading music without hearing it: duration,
      per-instrument note counts, pitch ranges, top pitches.
  midiscope diff <reference.mid> <candidate.mid> [--shift SECONDS]
      Note-level comparison (onset F1 with 50 ms tolerance, pitch
      match). Use --shift to compensate a known onset offset.
  midiscope mute <file.mid> <program,program,...> <out.mid>
  midiscope solo <file.mid> <program,program,...> <out.mid>
      Keep/drop instruments by GM program number (drums = program 128
      in summary output). For backing tracks / layer exports.
  midiscope loop <file.mid> <start_s> <end_s> <out.mid>
      Cut a segment and shift it to time zero (game BGM loops).
  midiscope transpose <file.mid> <semitones> <out.mid>
  midiscope render <file.mid> <out.wav> [--mute p,p,...]
      Render with FluidR3 GM soundfont via fluidsynth.
  midiscope search <query.mid> <directory>
      Humming search: match the query melody (pitch intervals of the
      top line) against every .mid under directory, ranked.
  midiscope score <file.mid> <out.musicxml> [--bpm N]
      Quantized MusicXML score (16th grid, 4/4, one part per
      instrument) for MuseScore etc. Default bpm 120.

Pairs with audio-to-MIDI transcription: generate -> transcribe ->
summarize / arrange / mute layers / loop / re-render.
"""
import struct
import subprocess
import sys
from collections import Counter, defaultdict

GM_NAMES = {
    0: "acoustic_piano", 1: "bright_piano", 2: "electric_grand",
    3: "honky_tonk", 4: "electric_piano_1", 5: "electric_piano_2",
    6: "harpsichord", 7: "clavinet", 8: "celesta", 9: "glockenspiel",
    10: "music_box", 11: "vibraphone", 12: "marimba", 13: "xylophone",
    14: "tubular_bells", 15: "dulcimer", 16: "drawbar_organ",
    19: "church_organ", 24: "acoustic_guitar_nylon",
    25: "acoustic_guitar_steel", 26: "electric_guitar_jazz",
    27: "electric_guitar_clean", 28: "electric_guitar_muted",
    29: "overdriven_guitar", 30: "distortion_guitar",
    32: "acoustic_bass", 33: "electric_bass_finger",
    34: "electric_bass_pick", 35: "fretless_bass", 36: "slap_bass_1",
    38: "synth_bass_1", 40: "violin", 41: "viola", 42: "cello",
    43: "contrabass", 45: "pizzicato_strings", 46: "orchestral_harp",
    48: "string_ensemble_1", 52: "choir_aahs", 53: "voice_oohs",
    54: "synth_voice", 56: "trumpet", 57: "trombone", 58: "tuba",
    60: "french_horn", 61: "brass_section", 64: "soprano_sax",
    65: "alto_sax", 66: "tenor_sax", 67: "baritone_sax", 68: "oboe",
    69: "english_horn", 70: "bassoon", 71: "clarinet", 72: "piccolo",
    73: "flute", 74: "recorder", 75: "pan_flute", 79: "ocarina",
    80: "synth_lead_1", 88: "synth_pad_1", 128: "drums",
}
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A",
              "A#", "B"]


def pitch_name(p):
    return f"{NOTE_NAMES[p % 12]}{p // 12 - 1}"


def read_vlq(data, pos):
    value = 0
    while True:
        b = data[pos]
        pos += 1
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            return value, pos


def write_vlq(value):
    parts = [value & 0x7F]
    value >>= 7
    while value:
        parts.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(parts))


def parse(path):
    """Return (ticks_per_beat, notes, tempos).
    notes: list of dicts {start_tick, end_tick, pitch, velocity,
    channel, program} with program 128 for drum channel 9.
    tempos: list of (tick, microseconds_per_beat)."""
    data = open(path, "rb").read()
    assert data[:4] == b"MThd", "not a MIDI file"
    _, _fmt, ntracks, division = struct.unpack(">IHHH", data[4:14])
    if division & 0x8000:
        raise ValueError("SMPTE division unsupported")
    pos = 14
    notes = []
    tempos = [(0, 500000)]
    for _ in range(ntracks):
        assert data[pos:pos + 4] == b"MTrk", "bad track chunk"
        length = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        track = data[pos + 8:pos + 8 + length]
        pos += 8 + length
        tick = 0
        p = 0
        running = None
        programs = {}
        active = {}
        while p < len(track):
            delta, p = read_vlq(track, p)
            tick += delta
            b = track[p]
            if b & 0x80:
                status = b
                p += 1
                if status < 0xF0:
                    running = status
            else:
                status = running
            if status == 0xFF:
                meta = track[p]
                p += 1
                size, p = read_vlq(track, p)
                payload = track[p:p + size]
                p += size
                if meta == 0x51 and size == 3:
                    tempos.append(
                        (tick, int.from_bytes(payload, "big")))
            elif status in (0xF0, 0xF7):
                size, p = read_vlq(track, p)
                p += size
            else:
                kind = status & 0xF0
                channel = status & 0x0F
                nbytes = 1 if kind in (0xC0, 0xD0) else 2
                args = track[p:p + nbytes]
                p += nbytes
                if kind == 0xC0:
                    programs[channel] = args[0]
                elif kind == 0x90 and args[1] > 0:
                    prog = 128 if channel == 9 else programs.get(channel, 0)
                    active.setdefault((channel, args[0]), []).append(
                        (tick, args[1], prog))
                elif kind == 0x80 or (kind == 0x90 and args[1] == 0):
                    stack = active.get((channel, args[0]))
                    if stack:
                        start, vel, prog = stack.pop(0)
                        notes.append({
                            "start": start, "end": tick,
                            "pitch": args[0], "velocity": vel,
                            "channel": channel, "program": prog})
        for (channel, pitch), stack in active.items():
            for start, vel, prog in stack:
                notes.append({
                    "start": start, "end": max(tick, start + 1),
                    "pitch": pitch, "velocity": vel,
                    "channel": channel, "program": prog})
    notes.sort(key=lambda n: (n["start"], n["pitch"]))
    tempos.sort()
    return division, notes, tempos


def tick_to_seconds(tick, division, tempos):
    seconds = 0.0
    prev_tick, prev_tempo = tempos[0]
    for t, tempo in tempos[1:]:
        if tick <= t:
            break
        seconds += (t - prev_tick) * prev_tempo / division / 1e6
        prev_tick, prev_tempo = t, tempo
    seconds += (tick - prev_tick) * prev_tempo / division / 1e6
    return seconds


def notes_in_seconds(path):
    division, notes, tempos = parse(path)
    for n in notes:
        n["start_s"] = tick_to_seconds(n["start"], division, tempos)
        n["end_s"] = tick_to_seconds(n["end"], division, tempos)
    return division, notes, tempos


def write_midi(path, notes, division=480, tempo=500000):
    """Write notes (with start/end ticks, channel, program) as SMF-1."""
    events = []  # (tick, order, bytes)
    channels = {}
    for n in notes:
        ch = 9 if n["program"] == 128 else n["channel"] % 16
        if ch == 9 and n["program"] != 128:
            ch = 0
        channels.setdefault(ch, n["program"])
    for ch, prog in channels.items():
        if prog != 128:
            events.append((0, 0, bytes([0xC0 | ch, prog & 0x7F])))
    for n in notes:
        ch = 9 if n["program"] == 128 else n["channel"] % 16
        if ch == 9 and n["program"] != 128:
            ch = 0
        events.append((n["start"], 2,
                       bytes([0x90 | ch, n["pitch"] & 0x7F,
                              max(1, min(127, n["velocity"]))])))
        events.append((max(n["end"], n["start"] + 1), 1,
                       bytes([0x80 | ch, n["pitch"] & 0x7F, 0])))
    events.sort(key=lambda e: (e[0], e[1]))
    track = bytearray()
    track += write_vlq(0) + b"\xFF\x51\x03" + tempo.to_bytes(3, "big")
    prev = 0
    for tick, _order, payload in events:
        track += write_vlq(tick - prev) + payload
        prev = tick
    track += write_vlq(0) + b"\xFF\x2F\x00"
    header = b"MThd" + struct.pack(">IHHH", 6, 1, 1, division)
    chunk = b"MTrk" + struct.pack(">I", len(track)) + bytes(track)
    open(path, "wb").write(header + chunk)


def cmd_summary(path):
    _div, notes, _tempos = notes_in_seconds(path)
    if not notes:
        print("no notes")
        return 0
    duration = max(n["end_s"] for n in notes)
    print(f"duration {duration:.1f}s, {len(notes)} notes")
    by_prog = defaultdict(list)
    for n in notes:
        by_prog[n["program"]].append(n)
    for prog in sorted(by_prog):
        group = by_prog[prog]
        pitches = [n["pitch"] for n in group]
        top = Counter(p % 12 for p in pitches).most_common(3)
        top_str = ",".join(NOTE_NAMES[p] for p, _c in top)
        print(f"program {prog} {GM_NAMES.get(prog, '?')}: "
              f"{len(group)} notes, pitch {pitch_name(min(pitches))}-"
              f"{pitch_name(max(pitches))}, "
              f"{group[0]['start_s']:.1f}-{max(n['end_s'] for n in group):.1f}s, "
              f"top pitch classes {top_str}")
    return 0


def cmd_diff(ref_path, cand_path, shift):
    _d, ref, _t = notes_in_seconds(ref_path)
    _d, cand, _t = notes_in_seconds(cand_path)
    used = [False] * len(ref)
    matched = 0
    errors = []
    for c in cand:
        start = c["start_s"] + shift
        best = None
        for i, r in enumerate(ref):
            if used[i] or r["pitch"] != c["pitch"]:
                continue
            err = abs(r["start_s"] - start)
            if err <= 0.05 and (best is None or err < best[0]):
                best = (err, i)
        if best:
            used[best[1]] = True
            matched += 1
            errors.append(start - ref[best[1]]["start_s"])
    precision = matched / len(cand) if cand else 0
    recall = matched / len(ref) if ref else 0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0)
    print(f"reference {len(ref)} notes, candidate {len(cand)} notes, "
          f"matched {matched}")
    print(f"onset precision {precision:.3f} recall {recall:.3f} "
          f"F1 {f1:.3f} (50ms tolerance, pitch match)")
    if errors:
        errors.sort()
        print(f"median onset error {errors[len(errors)//2]*1000:.1f}ms")
    return 0


def parse_programs(text):
    return {int(x) for x in text.split(",") if x.strip()}


def cmd_filter(path, programs, out, keep):
    division, notes, tempos = parse(path)
    selected = [n for n in notes
                if (n["program"] in programs) == keep]
    write_midi(out, selected, division, tempos[0][1])
    print(f"{out}: {len(selected)} notes")
    return 0


def cmd_loop(path, start_s, end_s, out):
    division, notes, tempos = notes_in_seconds(path)
    tempo = tempos[0][1]
    ticks_per_sec = division * 1e6 / tempo
    selected = []
    for n in notes:
        if n["end_s"] <= start_s or n["start_s"] >= end_s:
            continue
        new = dict(n)
        new["start"] = int((max(n["start_s"], start_s) - start_s)
                           * ticks_per_sec)
        new["end"] = int((min(n["end_s"], end_s) - start_s)
                         * ticks_per_sec)
        if new["end"] > new["start"]:
            selected.append(new)
    write_midi(out, selected, division, tempo)
    print(f"{out}: {len(selected)} notes, {end_s - start_s:.1f}s loop")
    return 0


def cmd_transpose(path, semitones, out):
    division, notes, tempos = parse(path)
    for n in notes:
        if n["program"] != 128:
            n["pitch"] = max(0, min(127, n["pitch"] + semitones))
    write_midi(out, notes, division, tempos[0][1])
    print(f"{out}: transposed {semitones:+d} semitones")
    return 0


def cmd_render(path, out, mute_programs):
    src = path
    if mute_programs:
        src = "/tmp/midiscope-render.mid"
        division, notes, tempos = parse(path)
        selected = [n for n in notes
                    if n["program"] not in mute_programs]
        write_midi(src, selected, division, tempos[0][1])
    import os
    import shutil
    fluidsynth = shutil.which("fluidsynth") or "/usr/bin/fluidsynth"
    result = subprocess.run(
        [fluidsynth, "-ni", "-F", out, "-r", "44100",
         os.environ.get("MIDISCOPE_SOUNDFONT",
                       "/usr/share/sounds/sf2/FluidR3_GM.sf2"), src],
        capture_output=True, text=True, timeout=600)
    if result.returncode:
        print(result.stderr[-500:], file=sys.stderr)
        return 1
    print(out)
    return 0


def melody_intervals(notes):
    """Top-line pitch interval sequence (transposition invariant)."""
    by_onset = {}
    for n in notes:
        if n["program"] == 128:
            continue
        key = round(n["start_s"], 2)
        if key not in by_onset or n["pitch"] > by_onset[key]:
            by_onset[key] = n["pitch"]
    pitches = [by_onset[k] for k in sorted(by_onset)]
    return [b - a for a, b in zip(pitches, pitches[1:])]


def cmd_search(query_path, directory):
    import os
    _d, query_notes, _t = notes_in_seconds(query_path)
    query = melody_intervals(query_notes)
    if len(query) < 3:
        print("query melody too short")
        return 1
    results = []
    for root, _dirs, files in os.walk(directory):
        for name in files:
            if not name.lower().endswith((".mid", ".midi")):
                continue
            path = os.path.join(root, name)
            if os.path.abspath(path) == os.path.abspath(query_path):
                continue
            try:
                _d, notes, _t = notes_in_seconds(path)
            except Exception:
                continue
            target = melody_intervals(notes)
            if len(target) < len(query):
                continue
            best = 0
            for i in range(len(target) - len(query) + 1):
                score = sum(1 for a, b in zip(query, target[i:])
                            if a == b)
                best = max(best, score)
            results.append((best / len(query), best, len(query), path))
    results.sort(reverse=True)
    for ratio, best, total, path in results[:10]:
        print(f"{ratio:.2f} ({best}/{total} intervals) {path}")
    return 0


def cmd_score(path, out, bpm):
    _d, notes, _t = notes_in_seconds(path)
    grid = 60.0 / bpm / 4  # 16th note
    by_prog = defaultdict(list)
    for n in notes:
        by_prog[n["program"]].append(n)
    duration = max((n["end_s"] for n in notes), default=0)
    measures = max(1, int(duration / (grid * 16)) + 1)
    step_names = ["C", "C", "D", "D", "E", "F", "F", "G", "G", "A",
                  "A", "B"]
    alters = [0, 1, 0, 1, 0, 0, 1, 0, 1, 0, 1, 0]
    type_names = {16: "whole", 8: "half", 4: "quarter", 2: "eighth",
                  1: "16th"}
    parts = []
    part_list = []
    for idx, prog in enumerate(sorted(by_prog), 1):
        part_list.append(
            f'<score-part id="P{idx}"><part-name>'
            f'{GM_NAMES.get(prog, prog)}</part-name></score-part>')
        # quantize: onset grid -> list of (pitch, length_grid)
        events = defaultdict(list)
        for n in by_prog[prog]:
            start = int(round(n["start_s"] / grid))
            length = max(1, int(round((n["end_s"] - n["start_s"])
                                      / grid)))
            events[start].append((n["pitch"], length))
        measures_xml = []
        cursor = 0
        for m in range(measures):
            notes_xml = []
            if m == 0:
                notes_xml.append(
                    "<attributes><divisions>4</divisions>"
                    "<key><fifths>0</fifths></key>"
                    "<time><beats>4</beats><beat-type>4</beat-type>"
                    "</time><clef><sign>G</sign><line>2</line></clef>"
                    "</attributes>")
            measure_end = (m + 1) * 16
            while cursor < measure_end:
                if cursor in events:
                    chord = sorted(events[cursor],
                                   key=lambda x: -x[0])
                    length = min(chord[0][1], measure_end - cursor)
                    for j, (pitch, _ln) in enumerate(chord):
                        alter = alters[pitch % 12]
                        alter_xml = (f"<alter>{alter}</alter>"
                                     if alter else "")
                        chord_xml = "<chord/>" if j else ""
                        notes_xml.append(
                            f"<note>{chord_xml}<pitch><step>"
                            f"{step_names[pitch % 12]}</step>{alter_xml}"
                            f"<octave>{pitch // 12 - 1}</octave></pitch>"
                            f"<duration>{length}</duration>"
                            f"<type>{type_names.get(length, '16th')}"
                            f"</type></note>")
                    cursor += length
                else:
                    nxt = min([k for k in events if k > cursor]
                              + [measure_end])
                    rest = min(nxt, measure_end) - cursor
                    notes_xml.append(
                        f"<note><rest/><duration>{rest}</duration>"
                        f"<type>{type_names.get(rest, '16th')}</type>"
                        f"</note>")
                    cursor += rest
            measures_xml.append(
                f'<measure number="{m + 1}">'
                + "".join(notes_xml) + "</measure>")
        parts.append(f'<part id="P{idx}">' + "".join(measures_xml)
                     + "</part>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<score-partwise version="3.1"><part-list>'
           + "".join(part_list) + "</part-list>"
           + "".join(parts) + "</score-partwise>\n")
    open(out, "w").write(xml)
    print(f"{out}: {len(by_prog)} parts, {measures} measures, "
          f"bpm {bpm}")
    return 0


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    cmd, rest = args[0], args[1:]
    if cmd == "summary" and len(rest) == 1:
        return cmd_summary(rest[0])
    if cmd == "diff" and len(rest) >= 2:
        shift = 0.0
        if "--shift" in rest:
            shift = float(rest[rest.index("--shift") + 1])
        return cmd_diff(rest[0], rest[1], shift)
    if cmd == "mute" and len(rest) == 3:
        return cmd_filter(rest[0], parse_programs(rest[1]), rest[2],
                          keep=False)
    if cmd == "solo" and len(rest) == 3:
        return cmd_filter(rest[0], parse_programs(rest[1]), rest[2],
                          keep=True)
    if cmd == "loop" and len(rest) == 4:
        return cmd_loop(rest[0], float(rest[1]), float(rest[2]), rest[3])
    if cmd == "transpose" and len(rest) == 3:
        return cmd_transpose(rest[0], int(rest[1]), rest[2])
    if cmd == "render" and len(rest) >= 2:
        mute = set()
        if "--mute" in rest:
            mute = parse_programs(rest[rest.index("--mute") + 1])
        return cmd_render(rest[0], rest[1], mute)
    if cmd == "search" and len(rest) == 2:
        return cmd_search(rest[0], rest[1])
    if cmd == "score" and len(rest) >= 2:
        bpm = 120.0
        if "--bpm" in rest:
            bpm = float(rest[rest.index("--bpm") + 1])
        return cmd_score(rest[0], rest[1], bpm)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
