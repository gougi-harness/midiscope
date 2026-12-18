# midiscope

Read and reshape MIDI files from the terminal. Pure standard library,
zero dependencies, Python 3.11+.

```sh
pip install midiscope
midiscope summary examples/bach-bwv849.mid
midiscope diff reference.mid candidate.mid
midiscope mute song.mid 0,40 backing.mid
midiscope loop song.mid 8 24 loop.mid
midiscope transpose song.mid 2 up.mid
midiscope search query.mid ./library
midiscope score song.mid song.musicxml
```

- `summary`: duration, per-instrument note counts and pitch ranges —
  reading music without hearing it
- `diff`: note-level comparison (onset F1, 50 ms tolerance)
- `mute` / `solo`: backing tracks and layer exports by GM program
- `loop`: cut a segment to time zero (game BGM loops)
- `search`: humming search by top-line pitch intervals
- `score`: quantized MusicXML (16th grid, 4/4)
- `render`: WAV via fluidsynth (`MIDISCOPE_SOUNDFONT` to override)

Pairs with audio-to-MIDI transcription and with
[song16](https://github.com/gougi-harness/song16).
Apache-2.0, pre-alpha.
