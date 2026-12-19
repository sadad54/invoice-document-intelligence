"""Turn the raw recording into the final MP4: the extraction wait becomes a ~15 s time-lapse."""
import json, subprocess, sys
from pathlib import Path

out_dir = Path(sys.argv[1]); final = Path(sys.argv[2])
m = json.loads((out_dir / "marks.json").read_text())
t = {x["name"]: x["t"] for x in m["marks"]}
a, b, end = t["wait_start"] + 4, t["wait_end"], t["end"]
speed = max(1.0, (b - a) / 15)
fc = (f"[0:v]trim=0:{a},setpts=PTS-STARTPTS[v0];"
      f"[0:v]trim={a}:{b},setpts=(PTS-STARTPTS)/{speed:.2f}[v1];"
      f"[0:v]trim={b}:{end},setpts=PTS-STARTPTS[v2];"
      "[v0][v1][v2]concat=n=3:v=1:a=0,fps=30[v]")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", m["video"], "-filter_complex", fc, "-map", "[v]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(final)], check=True)
print(f"wrote {final} (wait {b - a:.0f}s shown at {speed:.1f}x)")
