#!/usr/bin/env python3
"""ClassIn(eeo.cn) 讲课回放视频提取器（游客身份，无需登录）

用法:
  python3 fetch_video.py "<lessonKey 或 live.eeo.cn 完整链接>"              # 列出该课全部视频流（JSON）
  python3 fetch_video.py "<lessonKey 或链接>" --download <目录> [--min时长]  # 下载视频到目录

说明:
  - 一个 lessonKey = 一节课，返回的 fileList 可能含多条视频（屏幕流/摄像头流/上下半场）
  - 下载需带 Referer: https://live.eeo.cn/ 头，脚本已内置
  - 输出 JSON: [{ "index":1, "fileId":"...", "durationSec":619, "sizeMB":79.4, "url":"https://encplayback.eeo.cn/.../f0.mp4", "downloaded":"/abs/path.mp4" }]
"""
import json, os, random, re, sys, urllib.request, urllib.parse

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
API = "https://dynamic.eeo.cn/saasajax/webcast.ajax.php?action=getLessonWebcastData"


def key_from(raw: str) -> str:
    m = re.search(r"lessonKey=([0-9a-zA-F]+)", raw or "")
    if m:
        return m.group(1)
    v = (raw or "").strip()
    if re.fullmatch(r"[0-9a-zA-F]{8,}", v):
        return v
    raise SystemExit("无法从输入中解析 lessonKey：%r（应形如 live.eeo.cn/pc.html?lessonKey=xxxx 或纯 key）" % raw)


def fetch_files(key: str) -> list:
    visitor = "yk_" + "".join(random.choice("0123456789abcdef") for _ in range(10))
    body = urllib.parse.urlencode(
        {"lessonKey": key, "cookie": visitor, "account": visitor, "setCookie": ""}
    ).encode()
    req = urllib.request.Request(
        API,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://live.eeo.cn",
            "Referer": "https://live.eeo.cn/pc.html?lessonKey=" + key,
            "User-Agent": UA,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        resp = json.loads(r.read().decode("utf-8"))
    errno = (resp.get("error_info") or {}).get("errno")
    if errno != 1:
        raise SystemExit("接口返回错误 errno=%s：%s" % (errno, json.dumps(resp.get("error_info"), ensure_ascii=False)))
    lesson = ((resp.get("data") or {}).get("lessonData") or {})
    out = []
    for i, f in enumerate(lesson.get("fileList") or [], 1):
        for p in f.get("Playset") or []:
            url = (p.get("Url") or "").replace("\\/", "/")
            if not url:
                continue
            out.append({
                "index": i,
                "fileId": f.get("FileId", ""),
                "durationSec": f.get("Duration", 0),
                "sizeMB": round(int(f.get("Size") or 0) / 1048576, 1),
                "url": url,
            })
    if not out:
        raise SystemExit("该课程无可用回放视频（fileList 为空）")
    return out


def download(url: str, dest: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://live.eeo.cn/"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as w:
        while True:
            chunk = r.read(1024 * 1024)
            if not chunk:
                break
            w.write(chunk)
    return dest


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    key = key_from(args[0])
    dl_dir = None
    if "--download" in args:
        dl_dir = args[args.index("--download") + 1]
        os.makedirs(dl_dir, exist_ok=True)
    files = fetch_files(key)
    for f in files:
        f["downloaded"] = None
        if dl_dir:
            dest = os.path.join(dl_dir, "v%d.mp4" % f["index"])
            if os.path.exists(dest) and os.path.getsize(dest) > 1048576:
                f["downloaded"] = dest
            else:
                f["downloaded"] = download(f["url"], dest)
    print(json.dumps(files, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
