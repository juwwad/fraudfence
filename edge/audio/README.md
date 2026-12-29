# `edge/audio` — generated WAV files

This directory is **generated** and git-ignored. Recreate it with:

```bash
cd edge
python simulate_audio.py                  # all 100 scripts
python simulate_audio.py --per-class 3    # smoke subset
python simulate_audio.py --ids S01,B01 --force
```

## Layout

```
audio/
  clean/<id>.wav          16 kHz mono PCM, loudness-normalised
  degraded8k/<id>.wav     8 kHz mono, 300-3400 Hz band-pass,
                          real libgsm encode/decode, pink noise
  manifest.json           durations, bytes, voice, text, status
```

## Dependencies

- `edge-tts` (free, no API key) for speech synthesis. This is the only network
  step; it uses the two Urdu (Pakistan) neural voices.
- `ffmpeg` with `libgsm` for the clean conversion, band-pass and GSM round trip.

## Degradation recipe

```text
clean 16 kHz
  → highpass 300 Hz + lowpass 3400 Hz
  → resample 8 kHz
  → libgsm encode → libgsm decode
  → mix with low-level pink noise (amplitude 0.0025, deterministic seed per id)
  → 8 kHz mono PCM WAV
```

The noise seed is derived from the script id, so reruns are deterministic. The
result is a narrow-band, codec-degraded track; it does not simulate packet loss,
jitter or room reverberation.
