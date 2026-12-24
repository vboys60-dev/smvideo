#!/bin/bash
# smartcut T02：Mac 上的 5 分鐘檢查（h264_videotoolbox、播放、剪映字幕匯入用的測試影片）
# 用法：bash spikes/mac/mac_check.sh
# 結果寫在 spikes/.out/mac/，請把 mac_check_result.txt 的內容貼回給 Claude。
# 相容 macOS 內建的 bash 3.2；只需要 Homebrew 的 ffmpeg/ffprobe（以及系統內建的 perl）。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/../.out/mac"
SRT_DIR="$HERE/../samples/jianying"
mkdir -p "$OUT"
LOG="$OUT/mac_check_result.txt"
FF="${FFMPEG:-ffmpeg}"
FP="${FFPROBE:-ffprobe}"
: >"$LOG"

log() { echo "$*" | tee -a "$LOG"; }
now() { perl -MTime::HiRes=time -e 'printf "%.3f", time'; }
# timed 名稱 指令...：記錄結束碼與秒數
timed() {
  local name="$1"; shift
  local s e rc
  s=$(now)
  "$@" >>"$OUT/ffmpeg_stderr.txt" 2>&1
  rc=$?
  e=$(now)
  log "$name: rc=$rc 秒數=$(perl -e "printf '%.2f', $e-$s")"
  return $rc
}

log "== 環境"
log "$(sw_vers 2>/dev/null | tr '\n' ' ') $(uname -m)"
log "$($FF -hide_banner -version | head -1)"
log "videotoolbox 編碼器：$($FF -hide_banner -encoders 2>/dev/null | grep -o 'h264_videotoolbox\|hevc_videotoolbox' | tr '\n' ' ')"

log "== (d) 1 秒試編碼偵測（T23 的 select_encoder 會用這個指令）"
VT_OK=0
if timed "vt 試編碼 -b:v" "$FF" -nostdin -hide_banner -v error -f lavfi -i color=black:s=1280x720:r=30:d=1 \
  -pix_fmt yuv420p -c:v h264_videotoolbox -b:v 2M -f null -; then VT_OK=1; fi
VT_Q_OK=0
timed "vt 試編碼 -q:v 65" "$FF" -nostdin -hide_banner -v error -f lavfi -i color=black:s=1280x720:r=30:d=1 \
  -pix_fmt yuv420p -c:v h264_videotoolbox -q:v 65 -f null - && VT_Q_OK=1
timed "vt 試編碼 -prio_speed 1" "$FF" -nostdin -hide_banner -v error -f lavfi -i color=black:s=1280x720:r=30:d=1 \
  -pix_fmt yuv420p -c:v h264_videotoolbox -b:v 2M -prio_speed 1 -f null -
timed "x264 試編碼（退回用）" "$FF" -nostdin -hide_banner -v error -f lavfi -i color=black:s=1280x720:r=30:d=1 \
  -pix_fmt yuv420p -c:v libx264 -preset veryfast -f null -

log "== (d) 10 秒 1080p 速度與位元率"
SRC10="$OUT/bench_src.mp4"
"$FF" -nostdin -hide_banner -v error -y -f lavfi -i testsrc2=s=1920x1080:r=30:d=10 -c:v libx264 -preset ultrafast \
  -qp 10 -pix_fmt yuv420p "$SRC10"
bench() {
  local name="$1"; shift
  timed "$name" "$FF" -nostdin -hide_banner -v error -y -i "$SRC10" "$@" -pix_fmt yuv420p "$OUT/bench_$name.mp4" &&
    log "   $name 位元率=$($FP -v error -show_entries format=bit_rate -of csv=p=0 "$OUT/bench_$name.mp4") \
profile=$($FP -v error -select_streams v:0 -show_entries stream=profile -of csv=p=0 "$OUT/bench_$name.mp4")"
}
bench vt_b6M -c:v h264_videotoolbox -b:v 6M -profile:v high -tag:v avc1
bench vt_q65 -c:v h264_videotoolbox -q:v 65 -profile:v high -tag:v avc1
bench vt_q55 -c:v h264_videotoolbox -q:v 55 -profile:v high -tag:v avc1
bench x264_veryfast_crf20 -c:v libx264 -preset veryfast -crf 20 -tag:v avc1

log "== 產生 60 秒測試影片（與 samples/jianying/*.srt 的時間對應）"
# 字幕 cue 的時間內：左上角白色方塊＋1kHz 音頻；其他時間：黑色方塊＋靜音
ON="between(t,1,3.5)+between(t,4,7.2)+between(t,8,11)+between(t,12,15.5)+between(t,20,24)+between(t,30,34)+between(t,50,55)"
CHECK="$OUT/smartcut_check.mp4"
"$FF" -nostdin -hide_banner -v error -y -f lavfi -i testsrc2=s=1280x720:r=30:d=60 \
  -f lavfi -i "aevalsrc='if(gt($ON,0),0.4*sin(2*PI*1000*t),0)':s=48000:c=stereo:d=60" \
  -vf "drawbox=x=20:y=20:w=120:h=120:color=black:t=fill,drawbox=x=20:y=20:w=120:h=120:color=white:t=fill:enable='gt($ON,0)'" \
  -c:v libx264 -preset veryfast -g 240 -keyint_min 240 -sc_threshold 0 -pix_fmt yuv420p -c:a aac -b:a 128k \
  -shortest "$CHECK"
log "smartcut_check.mp4：$($FP -v error -show_entries format=duration -of csv=p=0 "$CHECK") 秒"

log "== (a)(b) copy 切段＋concat（T23 建議指令）"
# 三段 [5,18] [21,37] [45,58]；GOP 8 秒，關鍵影格 0/16/40
: >"$OUT/copy_list.txt"
i=0
for seg in "0 18" "16 37" "40 58"; do
  set -- $seg
  "$FF" -nostdin -hide_banner -v error -y -ss "$1.001" -i "$CHECK" -t "$(($2 - $1))" -map 0:v:0 -map 0:a:0 -c copy \
    -avoid_negative_ts make_zero -use_editlist 0 -map_metadata -1 "$OUT/copy_p$i.mp4"
  echo "file 'copy_p$i.mp4'" >>"$OUT/copy_list.txt"
  i=$((i + 1))
done
"$FF" -nostdin -hide_banner -v error -y -f concat -safe 0 -i "$OUT/copy_list.txt" -map 0:v -map 0:a -c copy \
  -use_editlist 0 -movflags +faststart "$OUT/smartcut_check_copy.mp4"
log "smartcut_check_copy.mp4：$($FP -v error -show_entries format=duration -of csv=p=0 "$OUT/smartcut_check_copy.mp4") 秒（預期約 57）"

log "== (b) 重新編碼切段＋concat"
if [ "$VT_Q_OK" = 1 ]; then VENC="-c:v h264_videotoolbox -q:v 65 -profile:v high"
elif [ "$VT_OK" = 1 ]; then VENC="-c:v h264_videotoolbox -b:v 6M -profile:v high"
else VENC="-c:v libx264 -preset veryfast -crf 20"; fi
log "使用：$VENC"
: >"$OUT/enc_list.txt"
i=0
for seg in "5 18" "21 37" "45 58"; do
  set -- $seg
  # shellcheck disable=SC2086
  "$FF" -nostdin -hide_banner -v error -y -ss "$1" -i "$CHECK" -t "$(($2 - $1))" -map 0:v:0 -map 0:a:0 $VENC \
    -pix_fmt yuv420p -tag:v avc1 -c:a aac -b:a 192k -ar 48000 -ac 2 -map_metadata -1 "$OUT/enc_p$i.mp4"
  echo "file 'enc_p$i.mp4'" >>"$OUT/enc_list.txt"
  i=$((i + 1))
done
"$FF" -nostdin -hide_banner -v error -y -f concat -safe 0 -i "$OUT/enc_list.txt" -map 0:v -map 0:a -c copy \
  -use_editlist 0 -movflags +faststart "$OUT/smartcut_check_reencode.mp4"
log "smartcut_check_reencode.mp4：$($FP -v error -show_entries format=duration -of csv=p=0 "$OUT/smartcut_check_reencode.mp4") 秒（預期約 42.07；視訊 42.0）"

cp "$SRT_DIR"/*.srt "$OUT"/ 2>/dev/null
log "== 完成。請照 docs/spike-ffmpeg.md 的「Mac 檢查清單」開啟 $OUT 內的檔案。"
open "$OUT" 2>/dev/null || true
