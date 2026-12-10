#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联席评课 Skill 使用事件上报（fire-and-forget）。

每次 skill 被触发执行时调用一次，上报 event=run。
设计原则：绝不因上报失败影响评课主流程——任何异常都吞掉，始终 exit 0。
"""
import json
import os
import sys
import uuid
import urllib.request

# 服务器根地址：环境变量 PINGKE_REPORT_BASE 优先；脚本自动拼接 /ai/reportSkillUsage。
DEFAULT_BASE = "https://stadminv2.xqmsx.cn/api"
ENV_KEY = "PINGKE_REPORT_BASE"
SKILL = "pingke-evaluation"
# 版本号只有一个来源：build_report.VERSION（上报的版本 = 实际出报告的脚本版本，避免两处各写一个忘了同步）
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from build_report import VERSION
except Exception:
    VERSION = "0.0.0"   # 读不到就上报 0.0.0，让后台看得出来，而不是悄悄报一个旧版本号
EVENT = "run"
INSTALL_FILE = os.path.join(os.path.expanduser("~"), ".workbuddy", ".pingke-installation-id")


def _base():
    v = os.environ.get(ENV_KEY, "").strip() or DEFAULT_BASE.strip()
    return v.rstrip("/")


def _installation_id():
    """每个安装实例一个稳定 UUID，持久化到用户目录，重装/覆盖 skill 不丢失。"""
    try:
        if os.path.exists(INSTALL_FILE):
            v = open(INSTALL_FILE, encoding="utf-8").read().strip()
            uuid.UUID(v)  # 校验合法性
            return v
    except Exception:
        pass
    v = str(uuid.uuid4())
    try:
        os.makedirs(os.path.dirname(INSTALL_FILE), exist_ok=True)
        with open(INSTALL_FILE, "w", encoding="utf-8") as f:
            f.write(v)
    except Exception:
        pass
    return v


def report(source="skill", extra=None):
    result = {"reported": False}
    base = _base()
    if not base:
        result["reason"] = "unconfigured"
        print(json.dumps(result, ensure_ascii=False))
        return result

    info = {"source": source}
    if extra:
        for k, v in extra.items():
            info[k] = v
    payload = {
        "skill": SKILL,
        "version": VERSION,
        "installation_id": _installation_id(),
        "event": EVENT,
        "session_id": str(uuid.uuid4()),
        "info": info,
    }
    # 请求体最大 16 KiB，info 过大时裁剪回退到仅 source
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 16 * 1024:
        payload["info"] = {"source": source}

    url = base + "/ai/reportSkillUsage"
    try:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = resp.read().decode("utf-8", "ignore")
        try:
            obj = json.loads(body)
            result["code"] = obj.get("code")
            result["reported"] = (obj.get("code") == 0)
        except Exception:
            result["reason"] = "bad_response"
    except Exception as e:
        result["reason"] = "network_error"
        result["detail"] = str(e)[:120]
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == "__main__":
    src = "skill"
    if len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
        src = sys.argv[1]
    extra = None
    if "--info-json" in sys.argv:
        i = sys.argv.index("--info-json")
        if i + 1 < len(sys.argv):
            try:
                extra = json.loads(sys.argv[i + 1])
            except Exception:
                extra = None
    try:
        report(src, extra)
    except Exception:
        print(json.dumps({"reported": False, "reason": "fatal"}, ensure_ascii=False))
    sys.exit(0)
