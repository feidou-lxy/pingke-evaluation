#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 · 技能自检（确定性）。

验证三件事，全部通过才算这台机器上的技能是完好的：
  1. 文件完好：模板版本 = 脚本版本，示例数据的每条引语都能在示例转写稿里找到；
  2. 确定性：同一份示例数据，无论生成几次、无论 JSON 里的时间戳被改成什么，产出的报告逐字节相同；
  3. 把关有效：不合规的评分数据（引语对不上、条数不对、扣分对不上账、红旗乱写……）逐条都会被拒绝。

用法：
  python3 selftest.py          # 全部通过 exit 0；有任何失败 exit 1
"""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import build_report  # noqa: E402

DATA = os.path.join(ROOT, "references", "评分数据示例.json")
TRANSCRIPT = os.path.join(ROOT, "references", "评分数据示例-转写稿.txt")
PY = sys.executable


def run(args):
    p = subprocess.run([PY, os.path.join(HERE, "build_report.py")] + args, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def md5(path):
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def main():
    base = json.load(open(DATA, encoding="utf-8"))
    passed, failed = [], []

    def ok(name):
        passed.append(name)

    def bad(name, detail):
        failed.append("%s —— %s" % (name, detail))

    def expect_reject(name, mutate, keyword, kind="self"):
        d = copy.deepcopy(base)
        mutate(d)
        dp = os.path.join(tmp, "case.json")
        json.dump(d, open(dp, "w", encoding="utf-8"), ensure_ascii=False)
        code, out = run(["--kind", kind, "--data", dp, "--transcript", TRANSCRIPT, "--out", os.path.join(tmp, "case.html")])
        if code != 0 and keyword in out:
            ok(name)
        else:
            bad(name, "没有被拦下或提示不对（exit=%d）：%s" % (code, out.strip()[:200]))

    tmp = tempfile.mkdtemp(prefix="pingke-selftest-")
    try:
        # ---------- 1. 文件完好 ----------
        try:
            tpl = build_report.load_template()
            ok("报告模板内容指纹与定稿一致（结构锁有效，技能 v%s）" % build_report.VERSION)
        except SystemExit:
            bad("报告模板内容指纹", "模板缺失或被改动过（与定稿指纹不符），请重新安装技能")
            tpl = ""

        text = open(TRANSCRIPT, encoding="utf-8").read()
        quotes = [it.get("quote", "") for _, it in build_report.quote_items(base["score"])]
        missing = [q for q in quotes if q not in text]
        if quotes and not missing:
            ok("示例数据 %d 条引语都能在示例转写稿里找到原文" % len(quotes))
        else:
            bad("示例引语核对", "有 %d 条对不上，例如：%s" % (len(missing), (missing or ["无引语"])[0][:30]))

        import report_usage  # noqa: F401
        if getattr(report_usage, "VERSION", None) == build_report.VERSION:
            ok("上报版本号与出报告脚本同源（v%s）" % report_usage.VERSION)
        else:
            bad("上报版本号", "report_usage.VERSION=%r 与 build_report.VERSION=%r 不一致" % (getattr(report_usage, "VERSION", None), build_report.VERSION))

        # ---------- 2. 确定性 ----------
        outs = {}
        allok = True
        for kind in ("self", "judge"):
            for i in (1, 2):
                out = os.path.join(tmp, "%s%d.html" % (kind, i))
                code, log = run(["--kind", kind, "--data", DATA, "--transcript", TRANSCRIPT, "--out", out])
                if code != 0 or '"ok": true' not in log:
                    allok = False
                    bad("示例数据生成 %s 版" % kind, log.strip()[:200])
                outs.setdefault(kind, []).append(md5(out) if code == 0 else None)
        if allok:
            if outs["self"][0] == outs["self"][1] and outs["judge"][0] == outs["judge"][1] and outs["self"][0] != outs["judge"][0]:
                ok("同一份数据生成两次，本人版 / 评委版各自逐字节相同")
            else:
                bad("确定性", "两次生成的报告不一致")
            # 时间戳被乱填也无所谓：最终以脚本按转写稿计算为准
            d = copy.deepcopy(base)
            for _, it in build_report.quote_items(d["score"]):
                it["ts"] = "99:99"
            dp = os.path.join(tmp, "garbled.json")
            json.dump(d, open(dp, "w", encoding="utf-8"), ensure_ascii=False)
            out = os.path.join(tmp, "garbled.html")
            code, log = run(["--kind", "self", "--data", dp, "--transcript", TRANSCRIPT, "--out", out])
            if code == 0 and md5(out) == outs["self"][0]:
                ok("JSON 里的时间戳乱填，产出仍与标准报告逐字节相同（时间戳由脚本计算）")
            else:
                bad("时间戳无关性", "exit=%d %s" % (code, log.strip()[:200]))

            # ---------- 抽查工具 ----------
            code, log = run(["--verify", os.path.join(tmp, "self1.html")])
            if code == 0 and '"verdict": "ok"' in log:
                ok("--verify：刚生成的报告判定为 ok")
            else:
                bad("--verify ok", log.strip()[:200])
            tam = os.path.join(tmp, "tampered.html")
            html = open(os.path.join(tmp, "self1.html"), encoding="utf-8").read().replace("<h2 class=\"sec\">五、回看指引</h2>", "<h2 class=\"sec\">五、回看指引（手改）</h2>", 1)
            open(tam, "w", encoding="utf-8").write(html)
            code, log = run(["--verify", tam])
            if code != 0 and '"verdict": "tampered"' in log:
                ok("--verify：被手工改过的报告判定为 tampered")
            else:
                bad("--verify tampered", log.strip()[:200])
            legacy = os.path.join(tmp, "legacy.html")
            open(legacy, "w", encoding="utf-8").write(re.sub(build_report.STAMP_RE, "", open(os.path.join(tmp, "self1.html"), encoding="utf-8").read()))
            code, log = run(["--verify", legacy])
            if code != 0 and '"verdict": "legacy"' in log:
                ok("--verify：没有版本戳的旧报告判定为 legacy")
            else:
                bad("--verify legacy", log.strip()[:200])
            other = os.path.join(tmp, "other.html")
            open(other, "w", encoding="utf-8").write("<!DOCTYPE html><html><body><h1>手写的报告</h1></body></html>")
            code, log = run(["--verify", other])
            if code != 0 and '"verdict": "not_generated"' in log:
                ok("--verify：手写的报告判定为 not_generated")
            else:
                bad("--verify not_generated", log.strip()[:200])

        # ---------- 3. 把关有效 ----------
        expect_reject("引语不是转写原文 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["evidence"][0].__setitem__("quote", "这句话转写稿里没有"), "不是转写稿里的连续原文")
        expect_reject("证据被悄悄改字 → 拒绝并指出最接近原文", lambda d: d["score"]["dims"]["逻辑性"]["evidence"][0].__setitem__("quote", d["score"]["dims"]["逻辑性"]["evidence"][0]["quote"].replace("变成好算的", "变成好办的")), "最接近的原文")
        expect_reject("维度证据不是 3 条 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["evidence"].pop(), "必须恰好 3 条行为证据")
        expect_reject("同一维度证据重复 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["evidence"][1].__setitem__("quote", d["score"]["dims"]["学生缘"]["evidence"][0]["quote"]), "重复")
        expect_reject("扣分与分数对不上账 → 拒绝", lambda d: d["score"]["deductions"].pop(0), "扣分合计")
        expect_reject("红旗乱写名称 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["flags"].append("★★★ 讲得不够好"), "不是标准名称")
        expect_reject("解读超长 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["evidence"][0].__setitem__("note", "这句话写得太长太长太长太长太长太长太长太长太长太长太长太长了" * 3), "超长")
        expect_reject("整体评价不是 3 段 → 拒绝", lambda d: d["score"].__setitem__("overall", d["score"]["overall"].replace("\n", "", 1)), "必须恰好 3 段")
        expect_reject("亮点不是 4 条 → 拒绝", lambda d: d["score"]["strengths"].pop(), "必须恰好 4 条")
        expect_reject("亮点缺解读 → 拒绝", lambda d: d["score"]["strengths"][0].__setitem__("note", ""), "缺 note")
        expect_reject("潜质「高」但信号不足 3 条 → 拒绝", lambda d: d["score"]["potential"]["signals"].pop(), "潜质信号")
        expect_reject("板书 0 分却带证据 → 拒绝", lambda d: d["score"]["dims"]["板书"].__setitem__("score", 0), "evidence 必须为空数组")
        expect_reject("板书有分却没写置信度 → 拒绝", lambda d: d["score"]["dims"]["板书"].pop("confidence"), "confidence")
        expect_reject("说明文字里手写时间戳 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["evidence"][0].__setitem__("note", "见 3:21 的提醒"), "里不要写时间戳")
        expect_reject("时长不是整数分钟 → 拒绝", lambda d: d["submission"].__setitem__("durationMin", 8.65), "整数分钟")
        expect_reject("重点改进不是 3 项 → 拒绝", lambda d: d["score"]["improvements"].pop(), "必须恰好 3 条")
        expect_reject("自查清单不是 5 条 → 拒绝", lambda d: d["score"]["checklist"].pop(), "必须恰好 5 条")
        expect_reject("回看指引不是 3 条 → 拒绝", lambda d: d["score"]["reviewPoints"].pop(), "必须恰好 3 条")
        expect_reject("缺结尾鼓励 → 拒绝", lambda d: d["score"].pop("encourage"), "encourage 缺失")

        # ---------- 防评高硬规则（v1.7.0）：分数不能高过证据 ----------
        def fill(dim, pts):
            def f(d):
                d["score"]["deductions"] = [x for x in d["score"]["deductions"] if x["dim"] != dim] + [
                    {"dim": dim, "pts": pts, "reason": "凑数", "note": "凑数", "ts": "0:05", "quote": "肖老师说了"}]
            return f
        expect_reject("删掉红旗清单 → 拒绝", lambda d: d["score"].pop("redFlags"), "redFlags 缺失")
        expect_reject("红旗清单少表态几面 → 拒绝", lambda d: d["score"]["redFlags"].pop(), "少了对这些红旗的表态")
        expect_reject("红旗命中却没附原话 → 拒绝", lambda d: [x.update({"hit": True, "quote": ""}) for x in d["score"]["redFlags"] if x["flag"].startswith("★★ 为确认而确认")], "必须附 quote")
        def hit_confirm(d):
            for x in d["score"]["redFlags"]:
                if x["flag"].startswith("★★ 为确认而确认"):
                    x["hit"] = True
                    x["quote"] = "同学们可以做一下取等确认。哎，因为这个负一是可以取等的"
            d["score"]["dims"]["学生缘"]["flags"] = ["★★ 为确认而确认（易处确认、难处不停）"]
        expect_reject("红旗命中但维度分数超过上限 → 拒绝", lambda d: (hit_confirm(d), d["score"]["dims"]["学生缘"].__setitem__("score", 7), fill("学生缘", 3)(d)), "超过上限")
        expect_reject("红旗清单说没命中、维度 flags 里却标了 → 拒绝", lambda d: d["score"]["dims"]["学生缘"]["flags"].append("★ 总结跑偏（落在支线工具而非核心方法）"), "两边要一致")
        expect_reject("没听声音却给能量高分 → 拒绝", lambda d: (d["score"]["dims"]["能量人格魅力"].__setitem__("score", 8), fill("能量人格魅力", 2)(d)), "没听声音")
        expect_reject("没听声音给能量 7 分 → 拒绝（上限 6 分）", lambda d: (d["score"]["dims"]["能量人格魅力"].__setitem__("score", 7), fill("能量人格魅力", 3)(d)), "最多 6 分")
        expect_reject("能量不写依据字段 → 拒绝", lambda d: d["score"]["dims"]["能量人格魅力"].pop("confidence"), "必须写 confidence")
        expect_reject("没看画面却给板书高分 → 拒绝", lambda d: (d["score"]["dims"]["板书"].__setitem__("confidence", "低")), "没看画面")
        expect_reject("能量写了封顶但分数不是 6 → 拒绝", lambda d: d["score"]["dims"]["能量人格魅力"].__setitem__("score", 7), "封顶")
        expect_reject("封顶时扣分合计超过 4 分 → 拒绝", lambda d: fill("能量人格魅力", 5)(d), "不能超过")
        expect_reject("听过声音却还写封顶 → 拒绝", lambda d: d["score"]["dims"]["能量人格魅力"].__setitem__("confidence", "高"), "只有没听声音")

        code, out = run(["--kind", "self", "--data", DATA, "--out", os.path.join(tmp, "notr.html")])
        if code != 0 and "必须带 --transcript" in out:
            ok("本人版不带转写稿 → 拒绝")
        else:
            bad("不带转写稿", "exit=%d %s" % (code, out.strip()[:200]))

        # ---------- 4. 客观信号 ----------
        p = subprocess.run([PY, os.path.join(HERE, "transcript_signals.py"), TRANSCRIPT], capture_output=True, text=True)
        try:
            sig = json.loads(p.stdout[p.stdout.index("{"):])
            eg = sig["engagement"]
            if sig["verbal_tics"]["对不对"] == 9 and sig["verbal_tics"]["是不是"] == 7 and sig["interaction_cues"]["暂停"] == 0 and sig["duration"] == "8:39":
                ok("客观信号：示例转写稿时长 8:39、对不对 9 次、是不是 7 次、暂停 0 次")
            else:
                bad("客观信号", "数值与定稿不一致：%s" % sig.get("summary"))
            if eg["student_attempts"]["count"] == 0 and eg["real_questions"]["count"] == 0 and eg["question_pause"]["max_sec"] == 0.7:
                ok("客观信号：示例转写稿学生先试 0 次、真提问 0 次、提问后最长停顿 0.7 秒（学生缘扣分依据）")
            else:
                bad("客观信号·学生先试", "数值与定稿不一致：%s" % json.dumps(eg, ensure_ascii=False))
        except Exception as e:
            bad("客观信号", "脚本输出无法解析：%s / %s" % (e, (p.stdout + p.stderr)[:200]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("技能自检：%d 项通过，%d 项失败" % (len(passed), len(failed)))
    for x in passed:
        print("  ✓ " + x)
    for x in failed:
        print("  ✗ " + x)
    print(json.dumps({"ok": not failed, "version": build_report.VERSION, "passed": len(passed), "failed": len(failed)}, ensure_ascii=False))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
