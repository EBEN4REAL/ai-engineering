# Render benchmark: optimization-validation-v2

Measured 2026-12-10T19:30:42 on Apple M4 Pro (14 cores, 24.0 GB), ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers.

Inputs: `scripts/rise-and-fall-of-nokia.json` chapters 0, 20.4 s of documentary, 2 shot clips; identical for every configuration (input digests in the JSON). Every configuration started from an empty render cache. One run each, in the order listed, with a 15.0 s pause between runs.

## Time, CPU and memory

| Config | Wall | CPU time | CPU s per output s | Mean CPU (cores) | Peak CPU (cores) | Peak memory | Mean GPU % (system) | vs legacy wall | vs legacy CPU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| reference | 22 s | 108 s | 5.29 | 4.9 | 8.8 | 0.94 GB | 0.0 | 0.318 | 0.278 |
| legacy | 70 s | 387 s | 19.03 | 5.5 | 9.6 | 1.40 GB | 1.6 | 1.0 | 1.0 |
| eco | 19 s | 31 s | 1.50 | 1.6 | 2.2 | 0.67 GB | 0.0 | 0.271 | 0.079 |
| balanced | 16 s | 34 s | 1.66 | 2.0 | 4.1 | 0.79 GB | 0.0 | 0.236 | 0.087 |
| performance | 17 s | 34 s | 1.66 | 2.0 | 3.2 | 0.92 GB | 0.0 | 0.238 | 0.087 |
| balanced-software | 87 s | 352 s | 17.30 | 4.0 | 6.5 | 1.23 GB | 7.5 | 1.251 | 0.909 |
| balanced-h264 | 19 s | 39 s | 1.94 | 2.1 | 4.1 | 0.79 GB | 5.6 | 0.274 | 0.102 |

Mean CPU (cores) is CPU time divided by wall time: how many cores were busy on average. GPU % is the whole machine's Metal GPU utilisation from ioreg (the display and other apps count too), so it is context, not a cost of the render; VideoToolbox encoding runs on the separate media engine and does not appear in it. Peak memory is the render's whole process tree.

## Output

| Config | Codec | Size | Bitrate | Encoded s per output s | Lossy generations | Decode errors | Frames | A/V start / end offset | Subtitles visible | Text in gaps |
|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| reference | h264 avc1 | 447 MB | 175.28 Mbps | 3.04 | 0 (lossless) | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| legacy | h264 avc1 | 35 MB | 13.66 Mbps | 3.04 | 3 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| eco | hevc hvc1 | 44 MB | 16.89 Mbps | 3.04 | 2 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| balanced | hevc hvc1 | 44 MB | 16.89 Mbps | 3.04 | 2 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| performance | hevc hvc1 | 44 MB | 16.89 Mbps | 3.04 | 2 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| balanced-software | h264 avc1 | 30 MB | 11.38 Mbps | 3.04 | 2 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |
| balanced-h264 | h264 avc1 | 56 MB | 21.69 Mbps | 3.04 | 2 | 0 | 611 | 0.0 / -16.7 ms | 10/10 | 0/1 |

## Picture quality against the lossless reference

| Config | VMAF mean | VMAF 1st percentile | VMAF min | SSIM | PSNR-Y | Per chapter (mean / min) |
|---|---:|---:|---:|---:|---:|---|
| legacy | 97.02 | 92.86 | 91.23 | 0.997 | 43.273 | 97.02 / 91.2 |
| eco | 97.03 | 84.83 | 81.19 | 0.998 | 44.024 | 97.04 / 81.2 |
| balanced | 97.03 | 84.83 | 81.19 | 0.998 | 44.024 | 97.04 / 81.2 |
| performance | 97.03 | 84.83 | 81.19 | 0.998 | 44.024 | 97.04 / 81.2 |
| balanced-software | 97.31 | 93.85 | 92.69 | 0.997 | 43.84 | 97.31 / 92.7 |
| balanced-h264 | 96.68 | 85.18 | 78.75 | 0.998 | 43.602 | 96.68 / 78.8 |

## Vision checks

2 candidate pictures with gemma3:4b:

- Cold cache: 2 model calls, 22.9 s (0 rejected without the model).
- Warm cache (the same pictures again, as when visuals are re-run): 0 model calls, 2 cache hits, 0.0 s.
- A resized copy of a judged picture reused its verdict: True.
- Ollama resident memory: 23.1 MB before, 3529.2 MB with the model loaded, 39.2 MB 3 s after release().


## Resume validation

Output bytes unchanged: True.

- Resume 1: 5.7 s wall, 4.1 s CPU, 1 new encode-log entries.
- Resume 2: 2.5 s wall, 1.7 s CPU, 0 new encode-log entries.

## Measurement limits

- Cold measurements preceded final export-cache and soundtrack allocation refinements.
- Resume validation uses the final implementation; two passes allow upgrading older cache stamps.
- A short sample cannot predict complete documentary production time or cloud cost.
