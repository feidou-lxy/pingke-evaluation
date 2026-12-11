#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 抽帧看板书（确定性）。

板书只能看画面评，不能凭转写猜。评分前先用本脚本从视频里等间隔抽出若干帧，
逐张看图后再给板书打分，并把评分 JSON 里板书的 confidence 写成「高」。
没有看过画面就评分，build_report.py 会按规则把板书压到 5 分以内。

用法：
  python3 extract_frames.py <视频文件> [--out <目录>] [--times 秒,秒,...]

  不给 --times 时，在视频时长的 10%、20% … 90% 处各抽一帧（共 9 帧）。
  输出目录默认是视频所在目录下的 frames/。

抽帧工具的查找顺序：ffmpeg →（macOS）系统自带的 AVFoundation → 都没有则如实报告抽不了。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

SWIFT_SRC = r'''
import AVFoundation
import AppKit
let a = CommandLine.arguments
let asset = AVURLAsset(url: URL(fileURLWithPath: a[1]))
let outDir = a[2]
let gen = AVAssetImageGenerator(asset: asset)
gen.appliesPreferredTrackTransform = true
gen.requestedTimeToleranceBefore = CMTime(seconds: 1, preferredTimescale: 600)
gen.requestedTimeToleranceAfter = CMTime(seconds: 1, preferredTimescale: 600)
for s in a.dropFirst(3) {
  let t = Double(s)!
  do {
    let cg = try gen.copyCGImage(at: CMTime(seconds: t, preferredTimescale: 600), actualTime: nil)
    let rep = NSBitmapImageRep(cgImage: cg)
    let data = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.8])!
    try data.write(to: URL(fileURLWithPath: outDir + "/frame_" + String(Int(t)) + "s.jpg"))
    print("ok " + s)
  } catch { print("fail " + s + " " + error.localizedDescription) }
}
'''


def duration_ffmpeg(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    try:
        return float(p.stdout.strip())
    except ValueError:
        return None


def duration_swift(path):
    src = 'import AVFoundation\nlet a = CommandLine.arguments\nprint(CMTimeGetSeconds(AVURLAsset(url: URL(fileURLWithPath: a[1])).duration))\n'
    d = tempfile.mkdtemp(prefix="pingke-dur-")
    try:
        f = os.path.join(d, "dur.swift")
        open(f, "w", encoding="utf-8").write(src)
        p = subprocess.run(["swift", f, path], capture_output=True, text=True, timeout=300)
        try:
            return float(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    args = sys.argv[1:]
    if not args or args[0].startswith("-"):
        raise SystemExit(__doc__)
    video = args[0]
    if not os.path.isfile(video):
        raise SystemExit("找不到视频文件：%s" % video)
    out = None
    times = None
    i = 1
    while i < len(args):
        if args[i] == "--out" and i + 1 < len(args):
            out = args[i + 1]
            i += 2
        elif args[i] == "--times" and i + 1 < len(args):
            times = [float(x) for x in args[i + 1].split(",") if x.strip()]
            i += 2
        else:
            raise SystemExit(__doc__)
    out = out or os.path.join(os.path.dirname(os.path.abspath(video)), "frames")
    os.makedirs(out, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    tool = "ffmpeg" if ffmpeg else None
    dur = duration_ffmpeg(video) if ffmpeg else None
    if dur is None and sys.platform == "darwin" and shutil.which("swift"):
        tool, dur = "macOS AVFoundation", duration_swift(video)
    if dur is None or dur <= 0:
        print(json.dumps({"ok": False, "frames": [],
                          "reason": "这台机器抽不了帧：没有检测到 ffmpeg，%s。请安装 ffmpeg（macOS：brew install ffmpeg），或由人工看画面后把板书 confidence 写成「高」并附说明" % (
                              "或系统自带的视频组件不可用" if sys.platform == "darwin" else "且本脚本在非 macOS 系统上只支持 ffmpeg")}, ensure_ascii=False, indent=1))
        sys.exit(2)
    if not times:
        times = [round(dur * k / 10, 1) for k in range(1, 10)]
    frames = []
    if tool == "ffmpeg":
        for t in times:
            fp = os.path.join(out, "frame_%ds.jpg" % int(t))
            p = subprocess.run([ffmpeg, "-loglevel", "error", "-y", "-ss", str(t), "-i", video, "-frames:v", "1",
                                "-vf", "scale=1280:-2", fp], capture_output=True, text=True)
            if p.returncode == 0 and os.path.isfile(fp):
                frames.append({"sec": int(t), "file": fp})
    else:
        d = tempfile.mkdtemp(prefix="pingke-frames-")
        try:
            f = os.path.join(d, "frames.swift")
            open(f, "w", encoding="utf-8").write(SWIFT_SRC)
            p = subprocess.run(["swift", f, video, out] + ["%.2f" % t for t in times], capture_output=True, text=True, timeout=600)
            for t in times:
                fp = os.path.join(out, "frame_%ds.jpg" % int(t))
                if os.path.isfile(fp):
                    frames.append({"sec": int(t), "file": fp})
            if not frames:
                print(p.stderr[-600:], file=sys.stderr)
        except (OSError, subprocess.TimeoutExpired) as e:
            print("抽帧失败：%s" % e, file=sys.stderr)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print(json.dumps({"ok": bool(frames), "tool": tool, "duration_sec": round(dur, 1), "frames": frames}, ensure_ascii=False, indent=1))
    print("已抽出 %d 帧，请逐张看图后再评板书；看过画面后把评分 JSON 里板书的 confidence 写成「高」" % len(frames))
    sys.exit(0 if frames else 2)


if __name__ == "__main__":
    main()
