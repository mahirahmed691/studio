#!/usr/bin/env bash
# Rebuilds docs/images/hero.gif and scene.gif from the demo renders (see hero.py / scene.py for the frames).
# DEMO=/tmp/demo2 by default: <DEMO>/root/output/{noir,honey,bloom}/*/ *-v1.mp4 and <DEMO>/root/clips/*/hero-shot0.mp4
set -euo pipefail
DEMO=${DEMO:-/tmp/demo2}; HERE=$(cd "$(dirname "$0")" && pwd); OUT=$HERE/../images; W=$(mktemp -d); cd "$W"
python3 "$HERE/hero.py" >/dev/null && python3 "$HERE/scene.py" >/dev/null
v() { ls "$DEMO"/root/output/$1/*/*-v1.mp4 | tail -1; }
PAL="palettegen=max_colors=128:stats_mode=diff[pal];[q][pal]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
ffmpeg -loglevel error -y -loop 1 -i bg.png -i "$(v noir)" -i "$(v honey)" -i "$(v bloom)" -loop 1 -i fg.png -filter_complex "\
[1:v]fps=10,scale=216:384:flags=lanczos,setpts=PTS-STARTPTS[a];[2:v]fps=10,scale=216:384:flags=lanczos,setpts=PTS-STARTPTS[b];\
[3:v]fps=10,scale=216:384:flags=lanczos,setpts=PTS-STARTPTS[c];[0:v]fps=10[bg];[bg][a]overlay=94:209:shortest=1[x1];\
[x1][b]overlay=372:209:shortest=1[x2];[x2][c]overlay=650:209:shortest=1[x3];[x3][4:v]overlay=0:0:shortest=1,trim=0:4.9,split[p][q];[p]$PAL" \
  -loop 0 "$OUT/hero.gif"
for b in noir honey bloom; do
  ffmpeg -loglevel error -y -loop 1 -i s-$b.png -i "$DEMO/root/clips/$b/hero-shot0.mp4" -loop 1 -i s-fg.png -filter_complex \
    "[1:v]fps=10,scale=270:480:flags=lanczos,trim=0:2.6,setpts=PTS-STARTPTS[v];[0:v]fps=10[b];[b][v]overlay=540:82:shortest=1[x];\
[x][2:v]overlay=0:0:shortest=1,fade=t=in:st=0:d=0.3,fade=t=out:st=2.3:d=0.3" -t 2.6 -c:v ffv1 seg-$b.mkv
  echo "file seg-$b.mkv" >> l.txt
done
ffmpeg -loglevel error -y -f concat -i l.txt -filter_complex "split[p][q];[p]$PAL" -loop 0 "$OUT/scene.gif"
rm -rf "$W"; ls -la "$OUT"/hero.gif "$OUT"/scene.gif
