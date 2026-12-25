"""Phase 0 probe: check which candidate policy sources are reachable from this runner.

Stdlib only, so it can run in GitHub Actions before any dependency install.
Prints one JSON line per source to stdout.
"""
from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.error
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CANDIDATES = [
    ("gov_zuixin_json", "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json", "application/json"),
    ("gov_zhengce_html", "https://www.gov.cn/zhengce/", "text/html"),
    ("gov_search_api", "https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gwyzcwjk&q=%E6%B6%88%E8%B4%B9%E5%88%B8&timetype=timeqb&sort=pubtime&sortType=1&searchfield=body&p=0&n=5", "application/json"),
    ("mofcom_zc", "https://www.mofcom.gov.cn/zfxxgk/zc/index.html", "text/html"),
    ("mofcom_zcfb", "https://www.mofcom.gov.cn/zwgk/zcfb/", "text/html"),
    ("ndrc_tz", "https://www.ndrc.gov.cn/xxgk/zcfb/tz/", "text/html"),
    ("ndrc_gg", "https://www.ndrc.gov.cn/xxgk/zcfb/gg/", "text/html"),
    ("mof_zcfb", "https://www.mof.gov.cn/zhengwuxinxi/zhengcefabu/", "text/html"),
    ("most_gfxwj", "https://www.most.gov.cn/xxgk/xinxifenlei/fdzdgknr/fgzc/gfxwj/index.html", "text/html"),
    ("miit_zcwj", "https://www.miit.gov.cn/zwgk/zcwj/index.html", "text/html"),
    ("mct_whyw", "https://www.mct.gov.cn/whzx/whyw/", "text/html"),
    ("moa_zcfg", "http://www.moa.gov.cn/gk/zcfg/", "text/html"),
    ("mee_fl", "https://www.mee.gov.cn/ywgz/fgbz/fl/", "text/html"),
]


def probe(url: str, expect: str) -> dict:
    started = time.time()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            raw = resp.read(600_000)
            status = resp.status
            ctype = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "bytes": 0, "secs": round(time.time() - started, 2), "error": "HTTPError"}
    except Exception as exc:  # noqa: BLE001
        return {"status": None, "bytes": 0, "secs": round(time.time() - started, 2), "error": type(exc).__name__}
    text = raw.decode("utf-8", errors="replace")
    valid_json = False
    if "json" in expect or "json" in ctype.lower():
        try:
            json.loads(text)
            valid_json = True
        except ValueError:
            valid_json = False
    return {
        "status": status,
        "bytes": len(raw),
        "secs": round(time.time() - started, 2),
        "content_type": ctype[:40],
        "has_cn": "\u653f\u7b56" in text or "\u901a\u77e5" in text,
        "valid_json": valid_json,
    }


def main() -> int:
    targets = CANDIDATES
    if len(sys.argv) > 1:
        wanted = set(sys.argv[1:])
        targets = [c for c in CANDIDATES if c[0] in wanted]
    for name, url, expect in targets:
        result = probe(url, expect)
        print(json.dumps({"name": name, "url": url, **result}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
