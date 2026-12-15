#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 报告生成器（确定性）。

报告「每一次都一致」靠三层锁，全部由本脚本强制，不依赖每个人的自觉：

  1. 结构锁：章节与样式 100% 由 assets/report-template.html 决定，脚本校验模板内容指纹，模板被改过就拒绝生成；
  2. 内容锁：本人版 / 评委版的评分数据必须符合「内容规格」——每个板块的条数、字数上限、
     扣分与分数对账、红旗用标准名（规格见 references/报告产出规范.md）；
  3. 证据锁：引语必须是转写稿里的连续原文（逐条核对），时间戳由脚本按转写稿自动计算。

任何情况下都不要手写、拼接或修改报告的 HTML / CSS，也不要绕过本脚本出报告。

用法：
  python3 build_report.py --kind self  --data score.json --transcript 转写稿.txt --out 评课报告-张三-2026-12-10.html
  python3 build_report.py --kind judge --data score.json --transcript 转写稿.txt --out 评课报告-张三-2026-12-10-评委版.html
  python3 build_report.py --kind lead  --data lesson.json --transcript 上半场.txt=上半场 --transcript 下半场.txt=下半场 --out 评课报告-主讲版-2026-12-10.html
  python3 build_report.py --verify 某份报告.html        # 抽查：是否由本技能脚本生成、是否被手工改过

  --transcript  转写稿 txt（原样保留每行的 [起,止,说话人] 头）。多个文件用「路径=标签」区分，
                生成的时间戳形如「上半场 35:27」。本人版 / 评委版必须传。
  --calibrated  把校准后的评分数据（时间戳已按转写稿计算）另存一份，供成长档案复用。

数据格式见 references/评分数据示例.json。校验不通过会逐条列出缺什么，并以 exit 1 结束。
"""
import argparse
import bisect
import difflib
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "report-template.html")
VERSION = "1.7.2"
D4 = ["学生缘", "逻辑性", "思维品质", "能量人格魅力"]
BOARD = "板书"
RATINGS = ["高", "中", "待观察"]
DATA_RE = re.compile(r"/\* __DATA_START__ \*/[\s\S]*?/\* __DATA_END__ \*/;")
# 定稿模板的内容指纹（把换行统一成 \n 后算 sha256）。模板任何一个字符被改动，脚本都拒绝生成——
# 这是「结构锁」：所有人用的必须是同一份模板。模板确需改版时，同步更新此指纹并升级 VERSION。
TEMPLATE_SHA256 = "b0780ecc3b64418046dffd21d03e7ba63557748c5a5249f6c98188e526cdd644"
STAMP_RE = re.compile(r"\n?<!-- 联席评课报告 · v([\d.]+) · [^\n]*-->")

# ===== 内容规格（本人版 / 评委版强制；主讲版沿用原规则）=====
SPEC = {
    "evidence_per_dim": 3,   # 四大维度：每维行为证据恰好 3 条
    "evidence_board": 3,     # 板书有分时：恰好 3 条
    "strengths": 4,          # 值得保持的亮点：恰好 4 条
    "improvements": 3,       # 本次重点改进：恰好 3 项（本人版）
    "checklist": 5,          # 自查清单：恰好 5 条（本人版）
    "reviewPoints": 3,       # 回看指引：恰好 3 条（本人版）
    "overall_paras": 3,      # 整体评价：恰好 3 段（结论与亮点 / 扣分与问题 / 置信度与说明）
}
SIGNALS_RANGE = {"高": (3, 3), "中": (2, 3), "待观察": (1, 3)}   # 潜质信号条数
LIM = {   # 字数上限：写短，每个人的版式才一致
    "quote": 80, "note": 50, "flag": 40,
    "ded_reason": 20, "ded_note": 80,
    "st_title": 20, "st_note": 60, "signal": 70,
    "overall_first": 60, "overall_para": 320,
    "imp_title": 20, "imp_me": 80, "imp_best": 80, "imp_how": 100, "imp_verify": 60,
    "check_item": 30, "review_item": 60, "encourage": 50, "gate_reason": 80,
    "name": 20, "subject": 10, "topic": 60, "form": 10, "session_title": 40, "video_name": 80,
}
STANDARD_FLAGS = [   # 红旗只能用这些标准名称（后面可加「：补充说明」）
    "★★★ 拿写好的板书念稿",
    "★★★ 连续 4 分钟以上无互动",
    "★★★ 方法点到不讲 / 经验不给信号",
    "★★ 术语裸奔（新名词无解释）",
    "★★ 教学目标 ≥3 个",
    "★★ 为确认而确认（易处确认、难处不停）",
    "★★ 教师视角跳步",
    "★★ 推销半句话",
    "★ 总结跑偏（落在支线工具而非核心方法）",
    "★ 与主讲方法不一致",
    "★ 语言平淡无重音",
]
FLAG_SPLIT_RE = re.compile(r"[：:]")
# 每面红旗归属的维度：命中后该维度有分数上限（★★★ / ★★ → 不超过 5 分；★ → 不超过 7 分）。
# 这是评课标准原本就有的规则（「红旗出现即该维度 ≤5」「踩中即可扣到维度低分」），由脚本强制。
FLAG_DIM = {
    "★★★ 拿写好的板书念稿": ["学生缘"],
    "★★★ 连续 4 分钟以上无互动": ["学生缘"],
    "★★★ 方法点到不讲 / 经验不给信号": ["思维品质"],
    "★★ 术语裸奔（新名词无解释）": ["逻辑性"],
    "★★ 教学目标 ≥3 个": ["思维品质"],
    "★★ 为确认而确认（易处确认、难处不停）": ["学生缘"],
    "★★ 教师视角跳步": ["逻辑性"],
    "★★ 推销半句话": ["思维品质"],
    "★ 总结跑偏（落在支线工具而非核心方法）": ["思维品质"],
    "★ 与主讲方法不一致": ["思维品质"],
    "★ 语言平淡无重音": ["能量人格魅力"],
}


# 「为确认而确认」在评课标准里是 6 分及格线的写照（「有互动动作，但为确认而确认」），所以它单独命中时上限是 6 分；
# 若全片连一处学生自己想 / 自己做的机会都没有，则由 objective_rules 另行压到 5 分以内。
FLAG_CAP_OVERRIDE = {"★★ 为确认而确认（易处确认、难处不停）": 6}


def flag_cap(flag):
    """命中这面红旗后，归属维度最多能得几分。"""
    if flag in FLAG_CAP_OVERRIDE:
        return FLAG_CAP_OVERRIDE[flag]
    return UNVERIFIED_CAP if flag.startswith("★★") else 7
TS_LINE_RE = re.compile(r"^\[(\d+):([\d.]+)\s*,\s*(\d+):([\d.]+)\s*,\s*([^\]]*)\]\s*(.*)$")


# ===== 基础工具 =====
def nonempty(v):
    return isinstance(v, str) and bool(v.strip())


def check_len(v, where, lim, errs, label=""):
    if isinstance(v, str) and len(v.strip()) > lim:
        errs.append("%s%s超长：%d 字，上限 %d 字（写短，版式才统一）" % (where, " 的" + label if label else "", len(v.strip()), lim))


def check_exact(items, n, where, errs, label):
    if not isinstance(items, list):
        errs.append("%s 的%s必须是数组" % (where, label))
        return False
    if len(items) != n:
        errs.append("%s 的%s必须恰好 %d 条（现在是 %d 条）" % (where, label, n, len(items)))
        return False
    return True


def check_no_dup(items, where, errs, label):
    seen = {}
    for i, x in enumerate(items or []):
        k = (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, sort_keys=True)).strip()
        if k in seen:
            errs.append("%s 的%s第 %d 条与第 %d 条重复" % (where, label, i + 1, seen[k] + 1))
        else:
            seen[k] = i


# ===== 基础校验（三个版本通用）=====
def check_evidence_list(items, where, errs, min_len=0):
    if items is None:
        items = []
    if not isinstance(items, list):
        errs.append("%s 必须是数组" % where)
        return 0
    good = 0
    for i, it in enumerate(items):
        w = "%s[%d]" % (where, i)
        if not isinstance(it, dict):
            errs.append("%s 必须是对象" % w)
            continue
        if not nonempty(it.get("ts")):
            errs.append("%s 缺时间戳 ts（如 \"下半场 35:27\"）" % w)
        if not nonempty(it.get("quote")):
            errs.append("%s 缺转写原话 quote" % w)
        if nonempty(it.get("ts")) and nonempty(it.get("quote")):
            good += 1
    if good < min_len:
        errs.append("%s 至少需要 %d 条「时间戳 + 原话」齐全的证据（现有 %d 条）" % (where, min_len, good))
    return good


def check_score(score, where, errs, need_improvements, need_strengths=True):
    if not isinstance(score, dict):
        errs.append("%s 缺评分对象 score" % where)
        return
    if score.get("dataInsufficient"):
        if not nonempty(score.get("insufficientNote")):
            errs.append("%s.dataInsufficient 为 true 时必须写 insufficientNote（说明缺什么）" % where)
        return

    dims = score.get("dims")
    if not isinstance(dims, dict):
        errs.append("%s.dims 缺失或不是对象" % where)
        dims = {}
    for name in D4:
        d = dims.get(name)
        w = "%s.dims.%s" % (where, name)
        if not isinstance(d, dict):
            errs.append("%s 缺失（四大维度一个都不能少）" % w)
            continue
        s = d.get("score")
        if not isinstance(s, int) or isinstance(s, bool) or not 0 <= s <= 10:
            errs.append("%s.score 必须是 0~10 的整数" % w)
        check_evidence_list(d.get("evidence"), w + ".evidence", errs, min_len=1)
    bw = dims.get(BOARD)
    if bw is not None:
        if not isinstance(bw, dict) or not isinstance(bw.get("score"), int) or isinstance(bw.get("score"), bool) or not 0 <= bw["score"] <= 10:
            errs.append("%s.dims.板书 若填写，score 必须是 0~10 的整数（音频无法评估时填 0）" % where)

    pot = score.get("potential")
    if not isinstance(pot, dict) or pot.get("rating") not in RATINGS:
        errs.append("%s.potential.rating 必须是 %s 之一" % (where, " / ".join(RATINGS)))
    elif pot["rating"] == "高":
        sig = pot.get("signals")
        if not isinstance(sig, list) or not any(nonempty(x) for x in sig):
            errs.append("%s.potential.signals：潜质评级为「高」时必须给出至少 1 条潜质信号" % where)

    if not nonempty(score.get("overall")) or len(score.get("overall", "")) < 20:
        errs.append("%s.overall 缺失或过短（整体评价，首句必须是结论句，以「。」结尾）" % where)

    # 亮点：本人版/评委版必填；主讲版选填，但只要填了每条就必须有提炼标题（否则会显示成一排笼统的「亮点」）
    strengths = score.get("strengths")
    if strengths is None or (isinstance(strengths, list) and len(strengths) == 0):
        if need_strengths:
            errs.append("%s.strengths 至少 1 条（值得保持的亮点）" % where)
    elif not isinstance(strengths, list):
        errs.append("%s.strengths 必须是数组" % where)
    else:
        for i, x in enumerate(strengths):
            w = "%s.strengths[%d]" % (where, i)
            if not isinstance(x, dict):
                errs.append("%s 必须是对象" % w)
                continue
            if not nonempty(x.get("title")):
                errs.append("%s 缺 title（亮点的提炼标题，如「三层归因给辅助线，教怎么想到」）" % w)
            if not nonempty(x.get("quote")) and not nonempty(x.get("note")):
                errs.append("%s 至少要有 quote（原话）或 note（这句说明了什么）" % w)

    ded = score.get("deductions")
    if ded is None:
        ded = []
    if not isinstance(ded, list):
        errs.append("%s.deductions 必须是数组（无扣分则给 []）" % where)
    else:
        for i, x in enumerate(ded):
            w = "%s.deductions[%d]" % (where, i)
            if not isinstance(x, dict):
                errs.append("%s 必须是对象" % w)
                continue
            for k in ["dim", "reason", "ts", "quote"]:
                if not nonempty(x.get(k)):
                    errs.append("%s 缺 %s" % (w, k))
            # 失分按 dim 归入对应维度栏；维度名写错会导致该条在报告里消失，所以必须是标准名
            if nonempty(x.get("dim")) and x["dim"] not in D4 + [BOARD]:
                errs.append("%s.dim 必须是 %s 之一（要写标准维度名，失分才会显示在对应维度下）" % (w, " / ".join(D4 + [BOARD])))
            pts = x.get("pts")
            # 「扣分」写 4 或 -4 都收，统一成绝对值；其余一律视为不合法
            try:
                pts_abs = abs(float(pts))
            except (TypeError, ValueError):
                errs.append("%s.pts 必须是数字（扣了几分，如 4 或 -4）" % w)
            else:
                if pts_abs == 0 or isinstance(pts, bool):
                    errs.append("%s.pts 必须是不为 0 的数字（扣了几分）" % w)
                else:
                    x["pts"] = int(pts_abs) if pts_abs == int(pts_abs) else pts_abs

    if need_improvements:
        imps = score.get("improvements")
        if not isinstance(imps, list) or len(imps) == 0:
            errs.append("%s.improvements 至少 1 条（重点改进项）" % where)
        else:
            for i, x in enumerate(imps):
                w = "%s.improvements[%d]" % (where, i)
                if not isinstance(x, dict):
                    errs.append("%s 必须是对象" % w)
                    continue
                for k in ["title", "how", "verify"]:
                    if not nonempty(x.get(k)):
                        errs.append("%s 缺 %s（改进项必须写清 怎么改、怎么算改好了）" % (w, k))


# ===== 内容规格（本人版 / 评委版）=====
def check_flag(f, where, errs):
    if not nonempty(f):
        errs.append("%s 的红旗必须是非空字符串" % where)
        return
    s = f.strip()
    head = FLAG_SPLIT_RE.split(s, 1)[0].strip()
    if head not in STANDARD_FLAGS:
        errs.append("%s 的红旗「%s」不是标准名称：只能从标准红旗清单里选（可写成「标准名：补充说明」），清单见 references/报告产出规范.md" % (where, s))
        return
    check_len(s, where, LIM["flag"], errs, "红旗")


VERIFIED = ("高", "低")   # confidence：高 = 看过画面 / 听过声音；低 = 只有转写文字


def flag_head(f):
    return FLAG_SPLIT_RE.split(str(f or "").strip(), 1)[0].strip()


def check_red_flags(score, where, errs):
    """评分必须对 11 面标准红旗逐条表态（redFlags），命中的要附转写原话，并接受分数封顶。
    目的是防止「问题都看到了，分数却没压下去」：命中 ★★★ / ★★ 红旗的维度不超过 5 分，★ 不超过 7 分。"""
    dims = score.get("dims") or {}
    items = score.get("redFlags")
    if not isinstance(items, list):
        errs.append("%s.redFlags 缺失：必须对 %d 面标准红旗逐条表态，每条写 {flag, hit, quote}（flag 用标准名原样；hit 为 true 时 quote 写转写原话）" % (where, len(STANDARD_FLAGS)))
        return
    seen = {}
    for i, x in enumerate(items):
        w = "%s.redFlags[%d]" % (where, i)
        if not isinstance(x, dict) or x.get("flag") not in STANDARD_FLAGS:
            errs.append("%s 的 flag 必须是标准红旗名（原样照抄，不加说明）：%s" % (w, " / ".join(STANDARD_FLAGS)))
            continue
        if not isinstance(x.get("hit"), bool):
            errs.append("%s.hit 必须是 true / false" % w)
            continue
        if x["flag"] in seen:
            errs.append("%s 的红旗「%s」重复出现" % (w, x["flag"]))
        seen[x["flag"]] = x
        if x["hit"] and not nonempty(x.get("quote")):
            errs.append("%s 命中的红旗必须附 quote（能说明命中的转写原话）" % w)
    missing = [f for f in STANDARD_FLAGS if f not in seen]
    if missing:
        errs.append("%s.redFlags 少了对这些红旗的表态（没命中也要写一条 hit:false）：%s" % (where, " / ".join(missing)))
    # 清单与维度 flags 必须一致；命中的红旗按归属维度封顶
    for f, x in seen.items():
        marked = {n for n in D4 + [BOARD] if isinstance(dims.get(n), dict) and any(flag_head(y) == f for y in (dims[n].get("flags") or []))}
        if x.get("hit") is not True:
            if marked:
                errs.append("红旗「%s」在 redFlags 里写的是未命中，却出现在 %s 的 flags 里——两边要一致" % (f, "、".join(sorted(marked))))
            continue
        for n in FLAG_DIM[f]:
            d = dims.get(n) if isinstance(dims.get(n), dict) else {}
            if n not in marked:
                errs.append("红旗「%s」已命中，请把它同时写进 dims.%s.flags（可写成「标准名：补充说明」），报告里才会显示" % (f, n))
            if isinstance(d.get("score"), int) and d["score"] > flag_cap(f):
                errs.append("dims.%s 命中红旗「%s」，得分 %d 超过上限 %d 分（评课标准：红旗出现即该维度判低分）——要么把分数压到上限以内，要么确认这面红旗没有命中" % (n, f, d["score"], flag_cap(f)))


def objective_rules(score, where, errs, tr):
    """由转写稿算出来的硬规则（不依赖评分者的自觉）。
    注意：学生先试 / 真提问的次数只作为评分依据（transcript_signals.py 输出），不再自动封顶——
    「学生先试」是学生缘八条高分信号之一，缺了该扣几分由评分者对整段表现综合判断。"""
    dims = score.get("dims") or {}
    timed = any(s["t0"] is not None for s in tr.segs)
    if timed:
        lq = longest_no_question(tr)
        if lq is not None and lq >= 240:
            hit = any(isinstance(x, dict) and x.get("flag") == "★★★ 连续 4 分钟以上无互动" and x.get("hit") is True for x in (score.get("redFlags") or []))
            if not hit:
                errs.append("转写稿显示最长有 %d 秒没有任何提问（超过 4 分钟）：红旗「★★★ 连续 4 分钟以上无互动」必须标为命中" % int(round(lq)))


def check_content_spec(score, where, errs):
    """条数、字数、扣分对账、红旗标准名——保证每个人的报告「内容形态」一致。"""
    if not isinstance(score, dict) or score.get("dataInsufficient"):
        return
    dims = score.get("dims") or {}

    # —— 逐维度证据：每维恰好 3 条，原话 + 解读都写短 ——
    for name in D4:
        d = dims.get(name) if isinstance(dims.get(name), dict) else {}
        ev = d.get("evidence") if isinstance(d.get("evidence"), list) else []
        w = "%s.dims.%s.evidence" % (where, name)
        if len(ev) != SPEC["evidence_per_dim"]:
            errs.append("%s 必须恰好 %d 条行为证据（现在是 %d 条）" % (w, SPEC["evidence_per_dim"], len(ev)))
        for i, e in enumerate(ev):
            if isinstance(e, dict):
                check_len(e.get("quote"), "%s[%d]" % (w, i), LIM["quote"], errs, "原话 quote")
                if not nonempty(e.get("note")):
                    errs.append("%s[%d] 缺 note（这句原话说明了什么，%d 字以内）" % (w, i, LIM["note"]))
                check_len(e.get("note"), "%s[%d]" % (w, i), LIM["note"], errs, "解读 note")
        check_no_dup([e.get("quote") for e in ev if isinstance(e, dict)], w, errs, "原话")
        flags = d.get("flags") if isinstance(d.get("flags"), list) else []
        for i, f in enumerate(flags):
            check_flag(f, "%s.dims.%s.flags[%d]" % (where, name, i), errs)
        check_no_dup(flags, where, errs, "维度「%s」的红旗" % name)

    # —— 板书：有分才要证据（恰好 3 条 + 置信度）；0 分表示无法评估，不能带证据 ——
    bw = dims.get(BOARD)
    if isinstance(bw, dict):
        w = "%s.dims.%s" % (where, BOARD)
        ev = bw.get("evidence") if isinstance(bw.get("evidence"), list) else []
        if bw.get("score", 0) > 0:
            if len(ev) != SPEC["evidence_board"]:
                errs.append("%s 有分数时 evidence 必须恰好 %d 条（现在是 %d 条）；评估不了就把 score 填 0 并清空 evidence" % (w, SPEC["evidence_board"], len(ev)))
            if bw.get("confidence") not in VERIFIED:
                errs.append('%s 有分数时必须写 confidence："高"（已用 extract_frames.py 抽帧看过画面）或 "低"（没看画面，仅凭转写）' % w)
            elif bw["confidence"] == "低" and bw["score"] > UNVERIFIED_CAP:
                errs.append("%s 没看画面（confidence 为「低」）却给了 %d 分：没看画面的维度最多 %d 分。请先用 scripts/extract_frames.py 抽帧看板书再评，看过后把 confidence 改成「高」" % (w, bw["score"], UNVERIFIED_CAP))
            for i, e in enumerate(ev):
                if isinstance(e, dict):
                    for k in ("ts", "quote", "note"):
                        if not nonempty(e.get(k)):
                            errs.append("%s.evidence[%d] 缺 %s" % (w, i, k))
                    check_len(e.get("quote"), "%s.evidence[%d]" % (w, i), LIM["quote"], errs, "原话 quote")
                    check_len(e.get("note"), "%s.evidence[%d]" % (w, i), LIM["note"], errs, "解读 note")
        elif ev:
            errs.append("%s.score 为 0（无法评估）时 evidence 必须为空数组 []" % w)

    # —— 能量：没听声音就不给高分 ——
    en = dims.get("能量人格魅力")
    if isinstance(en, dict) and isinstance(en.get("score"), int):
        if en.get("confidence") not in VERIFIED:
            errs.append('%s.dims.能量人格魅力 必须写 confidence："高"（听过视频声音）或 "低"（只有转写文字）——重音、底气、感染力从文字判断不了' % where)
        elif en["confidence"] == "低" and en["score"] > UNHEARD_CAP:
            errs.append("%s.dims.能量人格魅力 没听声音（confidence 为「低」）却给了 %d 分：没听声音时这个维度最多 %d 分。若文字上能看到的扣分不到 %d 分、分数是被封顶压到 %d 分的，请把扣分只写学生能感受到的问题，加 \"cap\": \"未听声音\"，分数写 %d；想给 7 分以上须人工听音后把 confidence 改成「高」" % (where, en["score"], UNHEARD_CAP, 10 - UNHEARD_CAP, UNHEARD_CAP, UNHEARD_CAP))

    # —— 红旗清单：11 面标准红旗逐条表态，命中即封顶 ——
    check_red_flags(score, where, errs)

    # —— 扣分对账：每个维度的扣分合计 = 10 − 得分，一分都不能悬空 ——
    # 例外：能量写了 cap（未听声音，封顶 6 分）——封顶不是学生能感受到的问题，不进扣分明细：
    # 扣分合计只要不超过 10 − 6 = 4 分即可，分数就记为封顶分。
    ded = score.get("deductions") if isinstance(score.get("deductions"), list) else []
    for name in D4:
        d = dims.get(name) if isinstance(dims.get(name), dict) else {}
        if not isinstance(d.get("score"), int):
            continue
        got = sum(x["pts"] for x in ded if isinstance(x, dict) and x.get("dim") == name and isinstance(x.get("pts"), (int, float)))
        cap = d.get("cap")
        if cap is not None:
            w = "%s.dims.%s.cap" % (where, name)
            if name != "能量人格魅力":
                errs.append("%s 目前只允许用在能量人格魅力上（没听声音的封顶）" % w)
            elif not nonempty(cap) or len(str(cap).strip()) > 10:
                errs.append("%s 必须写明封顶原因（10 字以内，如「未听声音」）" % w)
            elif d.get("confidence") != "低":
                errs.append("%s：只有没听声音（confidence 为「低」）才能写封顶" % w)
            elif d["score"] != UNHEARD_CAP:
                errs.append("%s 写了封顶，dims.%s 的 score 必须就是封顶分 %d 分（现在是 %d 分）；如果实际比封顶还低，去掉 cap，把扣分逐条写全" % (w, name, UNHEARD_CAP, d["score"]))
            elif got > 10 - d["score"]:
                errs.append("%s 得 %d 分（封顶分），扣分明细里该维度的扣分合计是 %g 分，不能超过 %d 分（10 − 封顶分）——扣分只写学生能感受到的问题，封顶不写成扣分" % (where, name, d["score"], got, 10 - d["score"]))
            continue
        want = 10 - d["score"]
        if abs(got - want) > 1e-9:
            errs.append("%s.dims.%s 得 %d 分，但扣分明细里该维度的扣分合计是 %g 分，应为 %d 分（10 − 得分）——把失分原因拆成几条，分值加起来必须对得上" % (where, name, d["score"], got, want))
    for i, x in enumerate(ded):
        if isinstance(x, dict):
            w = "%s.deductions[%d]" % (where, i)
            check_len(x.get("reason"), w, LIM["ded_reason"], errs, "原因 reason")
            if not nonempty(x.get("note")):
                errs.append("%s 缺 note（补充说明，%d 字以内）" % (w, LIM["ded_note"]))
            check_len(x.get("note"), w, LIM["ded_note"], errs, "说明 note")
            check_len(x.get("quote"), w, LIM["quote"], errs, "原话 quote")

    # —— 亮点：恰好 4 条，提炼标题 + 原话 + 解读 ——
    st = score.get("strengths") if isinstance(score.get("strengths"), list) else []
    if check_exact(st, SPEC["strengths"], where, errs, "亮点 strengths"):
        for i, x in enumerate(st):
            if isinstance(x, dict):
                w = "%s.strengths[%d]" % (where, i)
                for k in ("title", "quote", "note"):
                    if not nonempty(x.get(k)):
                        errs.append("%s 缺 %s（亮点 = 提炼标题 + 原话 + 解读，三样都要）" % (w, k))
                check_len(x.get("title"), w, LIM["st_title"], errs, "标题 title")
                check_len(x.get("quote"), w, LIM["quote"], errs, "原话 quote")
                check_len(x.get("note"), w, LIM["st_note"], errs, "解读 note")
        check_no_dup([x.get("quote") for x in st if isinstance(x, dict)], where, errs, "亮点原话")

    # —— 潜质信号：高 = 3 条；中 2–3 条；待观察 1–3 条 ——
    pot = score.get("potential")
    if isinstance(pot, dict) and pot.get("rating") in SIGNALS_RANGE:
        sig = pot.get("signals") if isinstance(pot.get("signals"), list) else []
        lo, hi = SIGNALS_RANGE[pot["rating"]]
        if not (lo <= len(sig) <= hi) or not all(nonempty(s) for s in sig):
            errs.append("%s.potential.signals：潜质评级为「%s」时必须写 %d–%d 条非空潜质信号（现在是 %d 条）" % (where, pot["rating"], lo, hi, len(sig)))
        for i, s in enumerate(sig):
            check_len(s, "%s.potential.signals[%d]" % (where, i), LIM["signal"], errs, "潜质信号")
        check_no_dup(sig, where, errs, "潜质信号")

    # —— 整体评价：恰好 3 段（用换行分段），首句是一句话结论 ——
    ov = score.get("overall")
    if nonempty(ov):
        paras = [p.strip() for p in re.split(r"\n+", ov) if p.strip()]
        if len(paras) != SPEC["overall_paras"]:
            errs.append("%s.overall 必须恰好 %d 段（用换行符分段：① 结论与亮点 ② 扣分与问题 ③ 置信度与说明；现在是 %d 段）" % (where, SPEC["overall_paras"], len(paras)))
        for i, p in enumerate(paras):
            check_len(p, "%s.overall 第 %d 段" % (where, i + 1), LIM["overall_para"], errs, "")
        first = re.split(r"。", ov.strip(), maxsplit=1)[0] + "。"
        check_len(first, "%s.overall 首句（一句话结论）" % where, LIM["overall_first"], errs, "")

    # —— 门槛说明写短 ——
    gate = score.get("gate")
    if isinstance(gate, dict):
        check_len(gate.get("reason"), "%s.gate.reason" % where, LIM["gate_reason"], errs, "门槛说明")

    # —— 可选：AI 与人类评委一致性核对 ——
    cons = score.get("aiJudgeConsistency")
    if cons is not None and not isinstance(cons, list):
        errs.append("%s.aiJudgeConsistency 必须是数组" % where)
    else:
        for i, c in enumerate(cons or []):
            w = "%s.aiJudgeConsistency[%d]" % (where, i)
            if not isinstance(c, dict):
                errs.append("%s 必须是对象" % w)
                continue
            for k in ("judge", "theirView", "aiView"):
                if not nonempty(c.get(k)):
                    errs.append("%s 缺 %s" % (w, k))
            if not isinstance(c.get("match"), bool):
                errs.append("%s.match 必须是 true / false" % w)

    # —— 可选：成长档案对比 ——
    hist = score.get("history")
    if hist is not None and (not isinstance(hist, dict) or not nonempty(hist.get("summary"))):
        errs.append("%s.history 必须是对象且写 summary（如「四维总分 26→29，学生缘 7→8」）" % where)

    # —— 头部字段写短 ——
    check_len(score.get("insufficientNote"), "%s.insufficientNote" % where, 200, errs, "")


def check_content_spec_entry(e, w, errs):
    """头部字段（姓名 / 学科 / 讲题 / 时长）：本人版 / 评委版要求时长为整数分钟、字段写短。"""
    if not isinstance(e, dict):
        return
    p = e.get("person") if isinstance(e.get("person"), dict) else {}
    check_len(p.get("name"), "%s.person.name" % w, LIM["name"], errs, "")
    check_len(p.get("subject"), "%s.person.subject" % w, LIM["subject"], errs, "")
    s = e.get("submission") if isinstance(e.get("submission"), dict) else {}
    check_len(s.get("topic"), "%s.submission.topic" % w, LIM["topic"], errs, "")
    check_len(s.get("form"), "%s.submission.form" % w, LIM["form"], errs, "")
    check_len(s.get("videoName"), "%s.submission.videoName" % w, LIM["video_name"], errs, "")
    dm = s.get("durationMin")
    if isinstance(dm, float) and not isinstance(dm, bool):
        errs.append("%s.submission.durationMin 请写整数分钟（四舍五入，如 9）：报告里显示的是「约 N 分钟」" % w)
    sess = e.get("session") if isinstance(e.get("session"), dict) else {}
    check_len(sess.get("title"), "%s.session.title" % w, LIM["session_title"], errs, "")


def check_self_extras(score, where, errs):
    """本人版独有板块：重点改进 3 项、自查清单 5 条、回看指引 3 条、结尾鼓励 1 句。"""
    if not isinstance(score, dict) or score.get("dataInsufficient"):
        return
    imps = score.get("improvements") if isinstance(score.get("improvements"), list) else []
    if check_exact(imps, SPEC["improvements"], where, errs, "重点改进 improvements"):
        for i, x in enumerate(imps):
            if isinstance(x, dict):
                w = "%s.improvements[%d]" % (where, i)
                for k, lim in (("title", "imp_title"), ("me", "imp_me"), ("best", "imp_best"), ("how", "imp_how"), ("verify", "imp_verify")):
                    if not nonempty(x.get(k)):
                        errs.append("%s 缺 %s（改进项 = 标题 / 这次的做法 / 标杆做法 / 怎么改 / 怎么算改好了）" % (w, k))
                    check_len(x.get(k), w, LIM[lim], errs, "")
        check_no_dup([x.get("title") for x in imps if isinstance(x, dict)], where, errs, "改进项标题")

    ck = score.get("checklist") if isinstance(score.get("checklist"), list) else []
    if check_exact(ck, SPEC["checklist"], where, errs, "自查清单 checklist"):
        for i, c in enumerate(ck):
            if not nonempty(c):
                errs.append("%s.checklist[%d] 必须是非空字符串" % (where, i))
            check_len(c, "%s.checklist[%d]" % (where, i), LIM["check_item"], errs, "")
        check_no_dup(ck, where, errs, "自查清单")

    rp = score.get("reviewPoints") if isinstance(score.get("reviewPoints"), list) else []
    if check_exact(rp, SPEC["reviewPoints"], where, errs, "回看指引 reviewPoints"):
        for i, r in enumerate(rp):
            if not nonempty(r):
                errs.append("%s.reviewPoints[%d] 必须是非空字符串（回看哪里、看什么，带时间戳）" % (where, i))
            check_len(r, "%s.reviewPoints[%d]" % (where, i), LIM["review_item"], errs, "")
        check_no_dup(rp, where, errs, "回看指引")

    if not nonempty(score.get("encourage")):
        errs.append("%s.encourage 缺失（结尾送给他的一句话，%d 字以内）" % (where, LIM["encourage"]))
    check_len(score.get("encourage"), "%s.encourage" % where, LIM["encourage"], errs, "")


TS_IN_TEXT_RE = re.compile(r"(?<![\d.])\d{1,2}:\d{2}(?![\d.])")


def check_no_inline_ts(score, where, errs):
    """说明性文字里不写时间戳：时间戳只放在 ts 字段，由脚本按转写稿统一计算，
    否则各人手写的时间会和计算值差几秒，同一份报告里前后对不上。"""
    if not isinstance(score, dict):
        return
    fields = []
    dims = score.get("dims") or {}
    for name in D4 + [BOARD]:
        for i, e in enumerate(((dims.get(name) or {}) if isinstance(dims.get(name), dict) else {}).get("evidence") or []):
            if isinstance(e, dict):
                fields.append(("%s.dims.%s.evidence[%d].note" % (where, name, i), e.get("note")))
    for key in ("deductions", "strengths"):
        for i, x in enumerate(score.get(key) or []):
            if isinstance(x, dict):
                for k in ("reason", "note", "title"):
                    if k in x:
                        fields.append(("%s.%s[%d].%s" % (where, key, i, k), x[k]))
    pot = score.get("potential")
    if isinstance(pot, dict):
        for i, s in enumerate(pot.get("signals") or []):
            fields.append(("%s.potential.signals[%d]" % (where, i), s))
    for key in ("checklist", "reviewPoints"):
        for i, s in enumerate(score.get(key) or []):
            fields.append(("%s.%s[%d]" % (where, key, i), s))
    for i, x in enumerate(score.get("improvements") or []):
        if isinstance(x, dict):
            for k in ("title", "me", "best", "how", "verify"):
                if k in x:
                    fields.append(("%s.improvements[%d].%s" % (where, i, k), x[k]))
    for key in ("overall", "encourage"):
        fields.append(("%s.%s" % (where, key), score.get(key)))
    if isinstance(score.get("gate"), dict):
        fields.append(("%s.gate.reason" % where, score["gate"].get("reason")))
    for w, v in fields:
        if isinstance(v, str):
            m = TS_IN_TEXT_RE.search(v)
            if m:
                errs.append("%s 里不要写时间戳（“%s”）：时间戳只放在 ts 字段，由脚本按转写稿统一计算；需要指路就写「见 学生缘 第 2 条失分」这类引用" % (w, m.group(0)))


def normalize_gate(score):
    """门槛判定由分数自动推导，杜绝「分数与判定不一致」。"""
    if not isinstance(score, dict) or score.get("dataInsufficient"):
        return None
    dims = score.get("dims") or {}
    vals = [(n, dims[n]["score"]) for n in D4 if isinstance(dims.get(n), dict) and isinstance(dims[n].get("score"), int)]
    if len(vals) < 4:
        return None
    low = [n for n, v in vals if v < 6]
    zeros = [n for n, v in vals if v == 0]
    old = score.get("gate") or {}
    gate = {"pass": not low, "zeroFlags": bool(zeros)}
    # 是否通过只认分数；说明文字保留评分时写的那句（往往更有信息量），没写才自动生成
    if nonempty(old.get("reason")):
        gate["reason"] = old["reason"].strip()
    else:
        gate["reason"] = "四维均 ≥6，进入排名" if not low else "、".join(low) + " 低于 6 分及格线，不进入排名"
    notes = []
    dims = score.get("dims") or {}
    en = dims.get("能量人格魅力")
    if isinstance(en, dict) and en.get("confidence") == "低":
        notes.append("能量仅凭转写文字判断、未听声音，按规则不超过 %d 分，待人工听音复核" % UNHEARD_CAP)
    if notes:
        gate["reason"] = gate["reason"].rstrip("。；;") + "；" + "；".join(notes)
    score["gate"] = gate
    return {"changed": bool(old) and (old.get("pass") != gate["pass"]), "gate": gate}


# ===== 转写稿：引语核对 + 时间戳自动计算 =====
def _norm(s):
    return "".join(str(s or "").split())


def fmt_time(sec):
    return "%d:%02d" % divmod(int(round(sec)), 60)


# ===== 客观信号：学生有没有得到「自己想 / 自己做」的机会 =====
# 「学生先试」的两种成立方式（录播课里学生不在现场，只能靠这两种）：
#   ① 明确让学生「暂停」视频（学生按暂停键自己做，老师接着讲不算没停）；
#   ② 让学生「想一下 / 自己做 / 试一试」之后，老师真的安静了 PAUSE_SEC 秒以上。
# 只说了「大家想一下」话音刚落就自己讲下去的，不算学生先试——那是「为确认而确认」。
PAUSE_SEC = 3
PAUSE_CUE_RE = re.compile(r"暂停")
THINK_CUE_RE = re.compile(r"想一想|想一下|思考一下|自己先|先自己|自己做|自己试|试一试|做一下")
Q_ANY_RE = re.compile(r"[？?]")
# 「真提问」：这句话以问号收尾（问完就闭嘴，没有自己接着答），且不是「哪里？」这类三两个字的自我停顿
Q_AT_END_RE = re.compile(r"[？?][”’」』\"']*$")
Q_MIN_LEN = 8
UNVERIFIED_CAP = 5   # 没看画面的板书，最多给 5 分：证据不足不得给高分
UNHEARD_CAP = 6      # 没听声音的能量，最多给 6 分（及格线）：文字能判断的部分照常评，声音部分留给人工听音复核


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def engagement(tr):
    """学生有没有得到「自己想 / 自己做」的机会——学生缘评分的客观依据。"""
    attempts, real_q, pauses = [], [], []
    for f in tr.files:
        timed = [s for s in tr.segs if s["label"] == f["label"] and s["t0"] is not None]
        for i, s in enumerate(timed):
            g = timed[i + 1]["t0"] - s["t1"] if i + 1 < len(timed) else None   # 讲完到下一段开口之间的安静秒数
            pause = None if g is None else round(g, 1)
            if PAUSE_CUE_RE.search(s["text"]) or (THINK_CUE_RE.search(s["text"]) and g is not None and g >= PAUSE_SEC):
                attempts.append({"ts": fmt_time(s["t0"]), "cue": s["text"][:30], "pause_after_sec": pause})
            if Q_ANY_RE.search(s["text"]):
                if g is not None:
                    pauses.append(round(g, 1))
                if g is not None and g >= PAUSE_SEC and len(s["text"]) >= Q_MIN_LEN and Q_AT_END_RE.search(s["text"]):
                    real_q.append({"ts": fmt_time(s["t0"]), "quote": s["text"][:30], "pause_after_sec": pause})
    return {
        "pause_sec": PAUSE_SEC,
        "student_attempts": {"count": len(attempts), "items": attempts},
        "real_questions": {"count": len(real_q), "items": real_q},
        "question_pause": {"median_sec": _median(pauses), "max_sec": max(pauses) if pauses else None},
    }


def longest_no_question(tr):
    """最长无提问间隔（秒）：以问号为「有互动」的近似信号，取相邻两个问号之间的最大空档（含开头和结尾）。"""
    marks = []
    for s in tr.segs:
        if s["t0"] is None:
            continue
        n = max(1, len(s["text"]))
        marks += [s["t0"] + (s["t1"] - s["t0"]) * (m.start() / n) for m in Q_ANY_RE.finditer(s["text"])]
    if not marks:
        return None
    begin = min(s["t0"] for s in tr.segs if s["t0"] is not None)
    end = max(s["t1"] for s in tr.segs if s["t0"] is not None)
    pts = [begin] + sorted(marks) + [end]
    return max(pts[i + 1] - pts[i] for i in range(len(pts) - 1))


def parse_ts_hint(s):
    """从人工填的时间戳里取第一个 m:ss 当定位提示（引语在转写里重复出现时，取离提示最近的那处）。"""
    m = re.search(r"(\d+):(\d{2})", str(s or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


class Transcript:
    """转写稿集合。每行形如 [起,止,说话人] 文本；没有这种行头的文件整体当作一段无时间文本。"""

    def __init__(self):
        self.segs = []      # {start, t0, t1, label, text, spk}
        self.starts = []    # 各段在拼接文本里的起始下标
        self.text = ""
        self.files = []     # {path, label, timed, segs}

    def add_file(self, path, label=""):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        rows = []
        for ln in lines:
            m = TS_LINE_RE.match(ln.strip())
            if m:
                t0 = int(m.group(1)) * 60 + float(m.group(2))
                t1 = int(m.group(3)) * 60 + float(m.group(4))
                rows.append((t0, max(t0, t1), m.group(5).strip(), m.group(6)))
        if not rows:
            whole = _norm(" ".join(lines))
            if whole:
                rows.append((None, None, "", whole))
        for t0, t1, spk, txt in rows:
            t = _norm(txt)
            if not t:
                continue
            self.starts.append(len(self.text))
            self.segs.append({"start": len(self.text), "t0": t0, "t1": t1, "label": label, "text": t, "spk": spk})
            self.text += t
        self.files.append({"path": path, "label": label, "timed": any(r[0] is not None for r in rows), "lines": len(rows)})

    def _seg(self, idx):
        return self.segs[max(0, bisect.bisect_right(self.starts, idx) - 1)]

    def _est(self, seg, idx):
        local = (idx - seg["start"]) / max(1, len(seg["text"]))
        return seg["t0"] + (seg["t1"] - seg["t0"]) * local

    def locate(self, quote, hint=None):
        """返回 None（找不到）/ {"keep": True}（转写稿无时间信息，沿用原填时间戳）/ {"ts": 计算出的时间戳}。"""
        q = _norm(quote)
        if not q or not self.text:
            return None
        hits = []
        i = self.text.find(q)
        while i >= 0 and len(hits) <= 50:
            hits.append(i)
            i = self.text.find(q, i + 1)
        if not hits:
            return None
        if len(hits) > 1 and hint is not None:
            i = min(hits, key=lambda h: abs(self._est(self._seg(h), h) - hint))
        else:
            i = hits[0]
        seg = self._seg(i)
        if seg["t0"] is None:
            return {"keep": True}
        est = self._est(seg, i)
        return {"keep": False, "ts": (seg["label"] + " " if seg["label"] else "") + fmt_time(est), "sec": est}

    def nearest(self, quote):
        """引语对不上时，给出转写稿里最接近的原文，方便照着改。"""
        q = _norm(quote)
        if not q or not self.text:
            return ""
        sm = difflib.SequenceMatcher(None, q, self.text, autojunk=False)
        a, b, size = sm.find_longest_match(0, len(q), 0, len(self.text))
        if size == 0:
            return ""
        s = max(0, b - a)
        seg = self._seg(s)
        where = ("（%s%s 附近）" % (seg["label"] + " " if seg["label"] else "", fmt_time(self._est(seg, s)))) if seg["t0"] is not None else ""
        return "；转写稿里最接近的原文%s：“%s”" % (where, self.text[s:s + len(q) + 6])


def quote_items(score):
    """遍历评分数据里所有「时间戳 + 引语」条目。"""
    if not isinstance(score, dict):
        return
    dims = score.get("dims") or {}
    for name in D4 + [BOARD]:
        d = dims.get(name) if isinstance(dims.get(name), dict) else {}
        for i, e in enumerate(d.get("evidence") or []):
            if isinstance(e, dict):
                yield "%s.evidence[%d]" % (name, i), e
    for key in ("deductions", "strengths"):
        for i, x in enumerate(score.get(key) or []):
            if isinstance(x, dict):
                yield "%s[%d]" % (key, i), x
    for i, x in enumerate(score.get("redFlags") or []):
        if isinstance(x, dict) and x.get("hit") is True:
            yield "redFlags[%d]" % i, x


def apply_transcript(score, where, tr, errs, stats):
    """逐条核对引语是否为转写稿连续原文；时间戳一律改写为脚本计算值。"""
    if not isinstance(score, dict) or score.get("dataInsufficient"):
        return
    for w, it in quote_items(score):
        if not nonempty(it.get("quote")):
            continue   # 缺原话由基础校验报
        loc = tr.locate(it.get("quote"), parse_ts_hint(it.get("ts")))
        tag = "%s.%s" % (where, w)
        if loc is None:
            errs.append("%s 的引语不是转写稿里的连续原文：“%s”%s" % (tag, str(it.get("quote"))[:40], tr.nearest(it.get("quote"))))
            continue
        stats["quotes"] += 1
        if loc["keep"]:
            if not nonempty(it.get("ts")):
                errs.append("%s 缺时间戳 ts（转写稿没有时间信息，需要手填）" % tag)
        else:
            if it.get("ts") != loc["ts"]:
                stats["ts"] += 1
            it["ts"] = loc["ts"]


def load_transcripts(specs, errs):
    tr = Transcript()
    specs = specs or []
    if len(specs) > 1 and any("=" not in s for s in specs):
        errs.append("--transcript 传了多个文件时，每个都要带标签区分：路径=标签（如 v2_part1.txt=上半场）")
    for spec in specs:
        path, _, label = spec.partition("=")
        label = label.strip()
        if not os.path.isfile(path):
            errs.append("找不到转写稿：%s" % path)
            continue
        tr.add_file(path, label)
    return tr


# ===== 总校验 =====
def validate(data, kind, tr=None, stats=None):
    errs = []
    if not isinstance(data, dict):
        return ["评分 JSON 根节点必须是对象"]
    if kind == "lead":
        entries = data.get("entries")
        if not isinstance(entries, list) or not entries:
            return ["主讲版必须有 entries，且至少 1 人"]
        sess = data.get("session")
        if not isinstance(sess, dict) or not nonempty(sess.get("date")):
            errs.append("session.date 缺失（上课日期，如 2026-12-10）——主讲版写在顶层 session 里")
        for i, e in enumerate(entries):
            w = "entries[%d]" % i
            check_entry_common(e, w, errs)
            check_score((e or {}).get("score"), w + ".score", errs, need_improvements=False, need_strengths=False)
    else:
        check_entry_common(data, "根节点", errs)
        check_session_date(data.get("session"), "session", errs)
        strict = kind in ("self", "judge")
        # 亮点：本人版、评委版都展示，必填；重点改进只有本人版展示，所以只对本人版必填
        check_score(data.get("score"), "score", errs, need_improvements=(kind == "self"), need_strengths=strict)
        if strict:
            check_content_spec(data.get("score"), "score", errs)
            check_content_spec_entry(data, "根节点", errs)
            if kind == "self":
                check_self_extras(data.get("score"), "score", errs)
            check_no_inline_ts(data.get("score"), "score", errs)
    if tr is not None:
        stats = stats if stats is not None else {"quotes": 0, "ts": 0}
        if kind == "lead":
            for i, e in enumerate(data.get("entries") or []):
                apply_transcript((e or {}).get("score"), "entries[%d].score" % i, tr, errs, stats)
        else:
            apply_transcript(data.get("score"), "score", tr, errs, stats)
            if kind in ("self", "judge"):
                sc = data.get("score")
                if isinstance(sc, dict) and not sc.get("dataInsufficient"):
                    objective_rules(sc, "score", errs, tr)
    return errs


def check_entry_common(e, w, errs):
    """person / submission 是每个条目都必有的；session 只在单人版随条目走，
    主讲版由顶层 session 统一给出（见 validate）。"""
    if not isinstance(e, dict):
        errs.append("%s 必须是对象" % w)
        return
    p = e.get("person")
    if not isinstance(p, dict) or not nonempty(p.get("name")):
        errs.append("%s.person.name 缺失（讲题人姓名，识别不确定就问用户，不要编造）" % w)
    if not isinstance(p, dict) or not nonempty(p.get("subject")):
        errs.append("%s.person.subject 缺失（学科）" % w)
    s = e.get("submission")
    if not isinstance(s, dict):
        errs.append("%s.submission 缺失" % w)
    else:
        if not nonempty(s.get("topic")):
            errs.append("%s.submission.topic 缺失（讲题）" % w)
        if not nonempty(s.get("form")):
            errs.append("%s.submission.form 缺失（录播 / 现场讲）" % w)
        dm = s.get("durationMin")
        if not isinstance(dm, (int, float)) or isinstance(dm, bool) or dm <= 0:
            errs.append("%s.submission.durationMin 必须是大于 0 的数字（讲题时长，分钟）" % w)


def check_session_date(sess, w, errs):
    if not isinstance(sess, dict) or not nonempty(sess.get("date")):
        errs.append("%s 缺 date（上课日期，如 2026-12-10）" % w)


# ===== 模板结构锁 =====
def load_template():
    try:
        with open(TEMPLATE, encoding="utf-8") as f:
            tpl = f.read().replace("\r\n", "\n")
    except Exception as e:
        print("找不到报告模板 assets/report-template.html：%s" % e)
        sys.exit(1)
    fp = hashlib.sha256(tpl.encode("utf-8")).hexdigest()
    if fp != TEMPLATE_SHA256:
        print("报告模板与定稿版本不一致（内容指纹不符）：模板可能被手工修改，或安装时文件新旧混搭。"
              "请重新安装技能（安装命令不变）；不要手工修改模板。")
        sys.exit(1)
    if not DATA_RE.search(tpl):
        print("报告模板缺少数据槽标记，模板文件可能被改动过，请重新安装技能")
        sys.exit(1)
    return tpl


STAMP = "<!-- 联席评课报告 · v%s · 由 build_report.py 生成（结构与内容规格固定，请勿手工修改） -->"


def verify(path, tpl):
    """抽查一份报告：是否由本技能脚本生成、用的哪个版本、生成后有没有被手工改过。"""
    with open(path, encoding="utf-8") as f:
        html = f.read()
    m = STAMP_RE.search(html)
    out = {"file": os.path.abspath(path)}
    dm = DATA_RE.search(html)
    data = None
    if dm:
        blob = dm.group(0)
        try:
            data = json.loads(blob[len("/* __DATA_START__ */"): -len("/* __DATA_END__ */;")])
        except Exception:
            data = None
    if data is None:
        out.update({"verdict": "not_generated", "reason": "不是由本技能脚本生成的报告（没有脚本写入的数据槽）"})
        return out
    kind = data.get("kind")
    if kind == "lead":
        who = "%d 人：%s" % (len(data.get("entries") or []), "、".join((e.get("person") or {}).get("name", "?") for e in data.get("entries") or []))
    else:
        who = (data.get("person") or {}).get("name", "?")
    out.update({"kind": kind, "who": who})
    if not m:
        out.update({"generated_by": "旧版本（无版本戳，早于 v1.6.0）", "verdict": "legacy"})
        return out
    out["generated_by"] = "pingke-evaluation v" + m.group(1)
    body = html[:m.start()] + html[m.end():]   # 版本戳整段去掉后，应与当前模板逐字一致
    same = DATA_RE.sub("/* __DATA_SLOT__ */", body, count=1) == DATA_RE.sub("/* __DATA_SLOT__ */", tpl, count=1)
    out["template_matches_current"] = same
    out["is_latest"] = m.group(1) == VERSION
    if same:
        out["verdict"] = "ok"
    elif m.group(1) != VERSION:
        out.update({"verdict": "outdated", "reason": "由旧版 v%s 生成，结构与当前版本（v%s）不同；让对方重新安装技能后再跑一次" % (m.group(1), VERSION)})
    else:
        out.update({"verdict": "tampered", "reason": "生成后被手工改动过（与模板不一致）"})
    return out


def main():
    ap = argparse.ArgumentParser(description="联席评课报告生成器")
    ap.add_argument("--kind", choices=["self", "judge", "lead"])
    ap.add_argument("--data", help="评分 JSON 文件")
    ap.add_argument("--out", help="输出的 HTML 文件路径")
    ap.add_argument("--transcript", action="append", default=[], metavar="路径=标签",
                    help="转写稿 txt，可重复；多个文件时用「路径=标签」区分（本人版/评委版必须传）")
    ap.add_argument("--calibrated", help="把校准后的评分数据另存到这个路径（可选）")
    ap.add_argument("--no-transcript-check", action="store_true",
                    help="仅用于历史数据重新出报告：跳过引语核对与时间戳校准（正常评课禁用）")
    ap.add_argument("--verify", metavar="报告.html", help="不生成，只抽查这份报告是否由本技能脚本生成、是否被改动过")
    a = ap.parse_args()

    tpl = load_template()
    if a.verify:
        r = verify(a.verify, tpl)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if r.get("verdict") == "ok" else 1)

    if not (a.kind and a.data and a.out):
        ap.print_help()
        sys.exit(1)

    try:
        with open(a.data, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print("读取评分数据失败：%s" % e)
        sys.exit(1)

    notes = []
    tr = None
    stats = {"quotes": 0, "ts": 0}
    if a.transcript:
        errs_pre = []
        tr = load_transcripts(a.transcript, errs_pre)
        if errs_pre:
            print("转写稿读取失败，共 %d 处问题（报告未生成）：" % len(errs_pre))
            for i, x in enumerate(errs_pre, 1):
                print("  %d. %s" % (i, x))
            sys.exit(1)
    elif a.kind in ("self", "judge") and not a.no_transcript_check:
        print("本人版 / 评委版必须带 --transcript <转写稿>：脚本要逐条核对引语原文、自动计算时间戳，"
              "才能保证每个人的报告证据与时间戳口径一致。把转写稿原样存成 txt（保留每行的 [起,止,说话人] 头）后重跑。")
        sys.exit(1)
    else:
        notes.append("⚠ 未核对引语：本次没有传 --transcript，引语与时间戳未经脚本校验")

    errs = validate(data, a.kind, tr, stats)
    if errs:
        print("评分数据校验未通过，共 %d 处问题（报告未生成）：" % len(errs))
        for i, x in enumerate(errs, 1):
            print("  %d. %s" % (i, x))
        print("请按 references/评分数据示例.json 与 references/报告产出规范.md 的「内容规格」补齐后重新运行。")
        sys.exit(1)

    if a.kind == "lead":
        data["kind"] = "lead"
        for e in data["entries"]:
            r = normalize_gate(e.get("score"))
            if r and r["changed"]:
                notes.append("%s：门槛判定已按分数自动更正为「%s」" % (e["person"]["name"], "进入排名" if r["gate"]["pass"] else "不进入排名"))
    else:
        data["kind"] = a.kind
        r = normalize_gate(data.get("score"))
        if r and r["changed"]:
            notes.append("门槛判定已按分数自动更正为「%s」" % ("进入排名" if r["gate"]["pass"] else "不进入排名"))

    if tr is not None:
        notes.append("引语已核对：%d 条全部能在转写稿里找到原文；时间戳按转写稿自动计算（其中 %d 处与原填不同，已以脚本为准）" % (stats["quotes"], stats["ts"]))

    blob = "/* __DATA_START__ */\n" + json.dumps(data, ensure_ascii=False, indent=1) + "\n/* __DATA_END__ */;"
    html, n = DATA_RE.subn(lambda m: blob, tpl, count=1)
    if n != 1:
        print("报告模板缺少数据槽标记，模板文件可能被改动过，请从技能包恢复 assets/report-template.html")
        sys.exit(1)
    if "<head>" in html:
        html = html.replace("<head>", "<head>\n" + STAMP % VERSION, 1)

    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(html)

    if a.calibrated:
        cdir = os.path.dirname(os.path.abspath(a.calibrated))
        os.makedirs(cdir, exist_ok=True)
        with open(a.calibrated, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    result = {"ok": True, "kind": a.kind, "out": os.path.abspath(a.out), "version": VERSION}
    if a.kind != "lead":
        sc = data.get("score") or {}
        if not sc.get("dataInsufficient"):
            result["total"] = sum(sc["dims"][k]["score"] for k in D4)
            result["pass"] = sc["gate"]["pass"]
    else:
        result["entries"] = len(data["entries"])
    if tr is not None:
        result["quotes_checked"] = stats["quotes"]
    for x in notes:
        print("提示：" + x)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
