#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 转写客观信号（确定性）。

评分时，报告里出现的任何「次数 / 时长 / 语速」类数字——暂停了几次、说了几次「对不对」、
最长多久没有提问、语速多少字每分钟——都必须取自本脚本的输出，不得凭印象估、不得自己数。
每个人用同一份转写稿跑出来的数字完全一样，写进报告的数字才一致。

用法：
  python3 transcript_signals.py <转写稿.txt> [<转写稿2.txt=标签> ...]

转写稿就是 AudioTranscribe 的原始输出存成的 txt（每行以 [起,止,说话人] 开头）。
多人视频请先把讲题人的那部分整理成单独文件再统计（行头原样保留）。
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_report import Transcript, fmt_time  # noqa: E402  (同一目录，复用同一套行解析，口径一致)

# 口头禅 / 互动指令词表：只统计这些固定写法，保证每个人口径一致
TICS = {
    "对不对": r"对不对",
    "是不是": r"是不是",
    "对吗": r"对吗",
    "明白了吗/听懂了吗": r"明白吗|听明白|听懂",
    "清楚了吗": r"清楚吗",
    "发现了吗/看到没": r"发现了吗|看到没|看到没有",
    "好不好": r"好不好",
}
CUES = {
    "暂停": r"暂停",
    "想一想/自己做/试一试": r"想一想|想一下|思考一下|自己先|先自己|自己做|自己试|试一试|做一下",
    "扣1": r"扣\s*[1一]",
    "小黑板": r"小黑板",
    "评论区/公屏": r"评论区|公屏",
}
Q_RE = re.compile(r"[？?]")


def _count(pattern, texts):
    return sum(len(re.findall(pattern, t)) for t in texts)


def signals(tr):
    files = []
    for f in tr.files:
        segs = [s for s in tr.segs if s["label"] == f["label"]]
        timed = [s for s in segs if s["t0"] is not None]
        info = {"file": os.path.basename(f["path"]), "label": f["label"] or None, "lines": len(segs), "chars": sum(len(s["text"]) for s in segs)}
        if timed:
            begin, end = timed[0]["t0"], max(s["t1"] for s in timed)
            info["duration"] = fmt_time(end - begin)
            info["duration_sec"] = int(round(end - begin))
            # 最长无提问间隔：以问号为「有互动」的近似信号，取相邻两个问号之间的最大空档（含开头和结尾）
            marks = []
            for s in timed:
                n = len(s["text"])
                for m in Q_RE.finditer(s["text"]):
                    marks.append(s["t0"] + (s["t1"] - s["t0"]) * (m.start() / max(1, n)))
            marks.sort()
            gaps, prev = [], begin
            for t in marks:
                gaps.append((t - prev, prev, t))
                prev = t
            gaps.append((end - prev, prev, end))
            g = max(gaps, key=lambda x: x[0])
            info["questions"] = len(marks)
            info["longest_no_question"] = {"sec": int(round(g[0])), "span": "%s–%s" % (fmt_time(g[1]), fmt_time(g[2]))}
            # 讲解语速（字/分钟）：学生吸收理解的客观参考。含标点按字符计，同一份转写稿口径固定
            info["chars_per_min"] = int(round(info["chars"] * 60.0 / (end - begin)))
        else:
            info["duration"] = None
            info["questions"] = _count(Q_RE.pattern, [s["text"] for s in segs])
            info["longest_no_question"] = None
        files.append(info)

    texts = [s["text"] for s in tr.segs]
    out = {"files": files, "speakers": sorted({s["spk"] for s in tr.segs if s["spk"]})}
    timed_files = [f for f in files if f.get("duration_sec")]
    out["duration"] = timed_files[-1]["duration"] if timed_files else None
    out["duration_sec"] = timed_files[-1]["duration_sec"] if timed_files else None
    out["chars"] = sum(f["chars"] for f in files)
    out["questions"] = sum(f["questions"] for f in files)
    longest = [f["longest_no_question"] for f in files if f.get("longest_no_question")]
    out["longest_no_question"] = max(longest, key=lambda x: x["sec"]) if longest else None
    # 总语速：总字数 ÷ 各文件时长合计（多段视频合并计；含标点）
    total_sec = sum(f.get("duration_sec") or 0 for f in files)
    out["chars_per_min"] = int(round(out["chars"] * 60.0 / total_sec)) if total_sec else None
    out["verbal_tics"] = {k: _count(p, texts) for k, p in TICS.items()}
    out["interaction_cues"] = {k: _count(p, texts) for k, p in CUES.items()}
    return out


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    errs = []
    specs = []
    for a in args:
        path, _, label = a.partition("=")
        if not os.path.isfile(path):
            errs.append("找不到转写稿：%s" % path)
        specs.append((path, label.strip()))
    if len(specs) > 1 and any(not lb for _, lb in specs):
        errs.append("传了多个转写稿时，每个都要带标签：路径=标签（如 v2_part1.txt=上半场）")
    if errs:
        raise SystemExit("\n".join(errs))
    tr = Transcript()
    for path, label in specs:
        tr.add_file(path, label)
    if not tr.segs:
        raise SystemExit("转写稿是空的：%s" % args[0])
    out = signals(tr)
    tics = "、".join("%s×%d" % (k, v) for k, v in out["verbal_tics"].items() if v) or "无"
    cues = "、".join("%s×%d" % (k, v) for k, v in out["interaction_cues"].items() if v) or "0"
    lq = out["longest_no_question"]
    out["summary"] = "时长 %s · 语速 %s · 问句 %d · 互动指令：%s · 口头禅：%s · 最长无提问间隔 %s" % (
        out["duration"] or "未知（转写稿无时间信息）",
        "%d 字/分钟" % out["chars_per_min"] if out.get("chars_per_min") else "未知（转写稿无时间信息）",
        out["questions"], cues, tics,
        "%d 秒（%s）" % (lq["sec"], lq["span"]) if lq else "未知（转写稿无时间信息）")
    print(out["summary"])
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
