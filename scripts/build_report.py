#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 报告生成器（确定性）。

报告的结构与样式 100% 由 assets/report-template.html 决定。本脚本只做
「校验评分数据 → 注入模板 → 写出 HTML」，保证每个人、每次跑出来的报告结构完全一致。
任何情况下都不要手写、拼接或修改报告的 HTML / CSS，也不要绕过本脚本出报告。

用法：
  python3 build_report.py --kind self  --data score.json --out 评课报告-张三-2026-12-10.html
  python3 build_report.py --kind judge --data score.json --out 评课报告-张三-2026-12-10-评委版.html
  python3 build_report.py --kind lead  --data lesson.json --out 评课报告-主讲版-2026-12-10.html

数据格式见 references/评分数据示例.json。校验不通过会逐条列出缺什么，并以 exit 1 结束。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "report-template.html")
D4 = ["学生缘", "逻辑性", "思维品质", "能量人格魅力"]
RATINGS = ["高", "中", "待观察"]
DATA_RE = re.compile(r"/\* __DATA_START__ \*/[\s\S]*?/\* __DATA_END__ \*/;")


def nonempty(v):
    return isinstance(v, str) and bool(v.strip())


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
    bw = dims.get("板书")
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
            if nonempty(x.get("dim")) and x["dim"] not in D4 + ["板书"]:
                errs.append("%s.dim 必须是 %s 之一（要写标准维度名，失分才会显示在对应维度下）" % (w, " / ".join(D4 + ["板书"])))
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
    score["gate"] = gate
    return {"changed": bool(old) and (old.get("pass") != gate["pass"]), "gate": gate}


def validate(data, kind):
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
        # 亮点：本人版、评委版都展示，必填；重点改进只有本人版展示，所以只对本人版必填
        need_strengths = kind in ("self", "judge")
        check_score(data.get("score"), "score", errs, need_improvements=(kind == "self"), need_strengths=need_strengths)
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


def main():
    ap = argparse.ArgumentParser(description="联席评课报告生成器")
    ap.add_argument("--kind", required=True, choices=["self", "judge", "lead"])
    ap.add_argument("--data", required=True, help="评分 JSON 文件")
    ap.add_argument("--out", required=True, help="输出的 HTML 文件路径")
    a = ap.parse_args()

    try:
        with open(a.data, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print("读取评分数据失败：%s" % e)
        sys.exit(1)

    errs = validate(data, a.kind)
    if errs:
        print("评分数据校验未通过，共 %d 处问题（报告未生成）：" % len(errs))
        for i, x in enumerate(errs, 1):
            print("  %d. %s" % (i, x))
        print("请按 references/评分数据示例.json 补齐后重新运行。")
        sys.exit(1)

    notes = []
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

    try:
        with open(TEMPLATE, encoding="utf-8") as f:
            tpl = f.read()
    except Exception as e:
        print("找不到报告模板 assets/report-template.html：%s" % e)
        sys.exit(1)
    blob = "/* __DATA_START__ */\n" + json.dumps(data, ensure_ascii=False, indent=1) + "\n/* __DATA_END__ */;"
    html, n = DATA_RE.subn(lambda m: blob, tpl, count=1)
    if n != 1:
        print("报告模板缺少数据槽标记，模板文件可能被改动过，请从技能包恢复 assets/report-template.html")
        sys.exit(1)

    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(html)

    result = {"ok": True, "kind": a.kind, "out": os.path.abspath(a.out)}
    if a.kind != "lead":
        sc = data.get("score") or {}
        if not sc.get("dataInsufficient"):
            result["total"] = sum(sc["dims"][k]["score"] for k in D4)
            result["pass"] = sc["gate"]["pass"]
    else:
        result["entries"] = len(data["entries"])
    for x in notes:
        print("提示：" + x)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
