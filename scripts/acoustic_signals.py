#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 声学客观信号（确定性）。

能量维度的声学判分点（音量起伏、真停顿、一口气讲多长、实际语速）从音频里
确定性计算，不经过任何模型——同一份音频跑多少次，数字完全一样。
评分时，报告里出现的任何「音量 / 停顿 / 实际语速」类数字必须取自本脚本的输出，
不得凭印象估。

用法：
  python3 acoustic_signals.py <音频或视频文件> [--chars 2871]

  --chars  转写稿总字数（transcript_signals.py 输出的 chars）。给了就顺带算
           实际语速（字/有效发声分钟）——比按总时长算的语速更准，因为扣掉了停顿。

依赖：ffmpeg（优先用 PATH 里的，其次 imageio_ffmpeg 自带）。纯本地计算。

口径（写死在脚本里，保证人人一致）：
  - 音频统一降采样 16kHz 单声道；分析窗口 200ms，不重叠
  - 静音判定：窗口 RMS 低于「本音频均值 − 10dB」（下限 −45dBFS）算静音
    （相对阈值，适配不同话筒的录音音量；对同一份音频仍是确定性的）
  - ≥0.4s 的静音记为一次停顿；≥0.4s 的发声记为一个语段
"""
import argparse
import array
import json
import math
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_report import fmt_time  # noqa: E402  (同目录，时间格式与转写信号口径一致)

SR = 16000          # 统一采样率
WINDOW_MS = 200     # 分析窗口
SILENCE_DROP_DB = 10.0   # 低于均值这么多 dB 判静音
SILENCE_FLOOR_DB = -45.0  # 静音阈值下限
MIN_SEG_SEC = 0.4   # 停顿 / 语段的最短计入时长


def find_ffmpeg():
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def pcm(path, ffmpeg):
    cmd = [ffmpeg, "-v", "error", "-i", path, "-vn", "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise SystemExit("ffmpeg 解不出音频：%s\n%s" % (path, r.stderr.decode("utf-8", "replace")[:300]))
    a = array.array("h")
    a.frombytes(r.stdout)
    if not a:
        raise SystemExit("音频是空的：%s" % path)
    return a


def db(x):
    return 20.0 * math.log10(x / 32768.0) if x > 0 else -120.0  # s16 满量程归一 → dBFS


def signals(path, chars=None):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise SystemExit("找不到 ffmpeg（PATH 里没有，imageio_ffmpeg 也没有）")
    samples = pcm(path, ffmpeg)
    win = SR * WINDOW_MS // 1000
    nwin = len(samples) // win
    if nwin < 2:
        raise SystemExit("音频太短（不足 0.4 秒），无法分析：%s" % path)
    # 每窗 RMS → dB
    dbs = []
    for i in range(nwin):
        seg = samples[i * win:(i + 1) * win]
        s = 0
        for v in seg:
            s += v * v
        dbs.append(db(math.sqrt(s / win)))
    mean_db = sum(dbs) / len(dbs)
    thr = max(mean_db - SILENCE_DROP_DB, SILENCE_FLOOR_DB)
    silent = [d < thr for d in dbs]

    # 发声/静音段（以窗口为单位拼接，段长 = 窗口数 × 窗长）
    segs = []  # (is_silent, start_win, end_win_exclusive)
    for i, s in enumerate(silent):
        if segs and segs[-1][0] == s:
            segs[-1][2] = i + 1
        else:
            segs.append([s, i, i + 1])
    wsec = WINDOW_MS / 1000.0

    def sec(x):  # 窗口数 → 秒
        return round(x * wsec, 1)

    sil_all = [g for g in segs if g[0]]
    voi_all = [g for g in segs if not g[0]]
    silence_sec = sum(g[2] - g[1] for g in sil_all) * wsec
    voiced_sec = sum(g[2] - g[1] for g in voi_all) * wsec
    pauses = [g for g in sil_all if (g[2] - g[1]) * wsec >= MIN_SEG_SEC]   # ≥0.4s 的静音 = 停顿
    utter = [g for g in voi_all if (g[2] - g[1]) * wsec >= MIN_SEG_SEC]

    def span(g):
        return "%s–%s" % (fmt_time(g[1] * wsec), fmt_time(g[2] * wsec))

    longest_pause = max(pauses, key=lambda g: g[2] - g[1]) if pauses else None
    longest_utt = max(utter, key=lambda g: g[2] - g[1]) if utter else None
    voiced_dbs = [d for d, s in zip(dbs, silent) if not s]
    std_db = math.sqrt(sum((d - (sum(voiced_dbs) / len(voiced_dbs))) ** 2 for d in voiced_dbs) / len(voiced_dbs)) if voiced_dbs else None

    out = {
        "file": os.path.basename(path),
        "duration": fmt_time(nwin * wsec),
        "duration_sec": int(round(nwin * wsec)),
        "window_ms": WINDOW_MS,
        "silence_threshold_db": round(thr, 1),
        "volume": {
            "mean_db": round(mean_db, 1),
            "max_db": round(max(dbs), 1),
            "utterance_std_db": round(std_db, 1) if std_db is not None else None,  # 发声段音量起伏
        },
        "pauses": {
            "silence_ratio": round(silence_sec / (nwin * wsec), 3),
            "silence_sec": int(round(silence_sec)),
            "voiced_sec": int(round(voiced_sec)),
            "pause_count": len(pauses),
            "longest_pause_sec": sec(longest_pause[2] - longest_pause[1]) if longest_pause else 0.0,
            "longest_pause_span": span(longest_pause) if longest_pause else None,
            "utterance_count": len(utter),
            "mean_utterance_sec": round(sum((g[2] - g[1]) * wsec for g in utter) / len(utter), 1) if utter else None,
            "longest_utterance_sec": sec(longest_utt[2] - longest_utt[1]) if longest_utt else 0.0,
        },
    }
    if chars:
        out["rate"] = {
            "chars": chars,
            "chars_per_min": int(round(chars * 60.0 / (nwin * wsec))),              # 按总时长
            "chars_per_voiced_min": int(round(chars * 60.0 / voiced_sec)) if voiced_sec else None,  # 按有效发声
        }
    return out


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("path")
    ap.add_argument("--chars", type=int, default=None)
    a = ap.parse_args()
    if not os.path.isfile(a.path):
        raise SystemExit("找不到文件：%s" % a.path)
    out = signals(a.path, a.chars)
    p, v, r = out["pauses"], out["volume"], out.get("rate")
    parts = [
        "时长 %s" % out["duration"],
        "音量 %s±%sdB（峰 %sdB）" % (v["mean_db"], v["utterance_std_db"], v["max_db"]),
        "静音比 %d%% · 停顿 %d 次（最长 %s 秒）" % (round(p["silence_ratio"] * 100), p["pause_count"], p["longest_pause_sec"]),
        "语段 %d 个（均长 %s 秒 · 最长 %s 秒）" % (p["utterance_count"], p["mean_utterance_sec"], p["longest_utterance_sec"]),
    ]
    if r:
        parts.append("实际语速 %s 字/分钟（按有效发声）" % r["chars_per_voiced_min"])
    out["summary"] = " · ".join(str(x) for x in parts)
    print(out["summary"])
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
