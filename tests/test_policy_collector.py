"""阶段 1：EcoPolicy-AI 政策信号采集测试（全离线）。"""
import json

from policy_engine.collector import (
    classify_policy_type,
    clean_text,
    collect_policies,
    extract_amount,
    extract_deadline,
    extract_effective_date,
    is_excluded,
    match_categories,
    normalize_date,
    parse_gov_zuixin_json,
    parse_html_list,
    summarize_detail,
)

CATEGORIES = {
    "selection": ["跨境电商", "海外仓", "外贸", "保税"],
    "creator": ["直播", "短视频", "文旅"],
    "software": ["人工智能", "大模型", "软件"],
    "side_hustle": ["消费券", "补贴", "就业"],
    "dev": ["专精特新", "中小企业", "开源"],
}

EXCLUDES = ["赌博", "专家解读"]


def test_parse_gov_zuixin_json():
    payload = json.dumps([
        {"TITLE": "国务院办公厅关于促进跨境电商发展的通知", "URL": "https://www.gov.cn/a", "DOCRELPUBTIME": "2026-12-24"},
        {"TITLE": "缺少日期", "URL": "https://www.gov.cn/b", "DOCRELPUBTIME": ""},
    ], ensure_ascii=False)
    items = parse_gov_zuixin_json(payload)
    assert len(items) == 1
    assert items[0]["title"] == "国务院办公厅关于促进跨境电商发展的通知"
    assert items[0]["date"] == "2026-12-24"
    assert parse_gov_zuixin_json("not json") == []


def test_parse_html_list_resolves_relative_links():
    html = """
    <html><body>
      <a href="#">首页</a>
      <a href="./202612/t20261224_1.html">关于2026年跨境电商综试区建设的通知</a>
      <span>2026-12-24</span>
      <a href="https://www.ndrc.gov.cn/x.html">关于数据赋能服务业扩能提质行动的通知</a>
      <span>2026年12月23日</span>
      <a href="/short">太短</a>
    </body></html>
    """
    items = parse_html_list("https://www.ndrc.gov.cn/xxgk/zcfb/tz/", html)
    assert len(items) == 2
    assert items[0]["url"] == "https://www.ndrc.gov.cn/xxgk/zcfb/tz/202612/t20261224_1.html"
    assert items[0]["date"] == "2026-12-24"
    assert items[1]["date"] == "2026-12-23"


def test_match_categories_and_exclude():
    hits = match_categories("国务院办公厅关于促进跨境电商与消费券发放的通知", CATEGORIES)
    assert hits[0][0] in ("selection", "side_hustle")
    assert {k for k, _ in hits} == {"selection", "side_hustle"}
    assert is_excluded("跨境赌博防治条例", EXCLUDES)
    assert is_excluded("专家解读 | 优化民营经济发展环境的标志性举措", EXCLUDES)
    assert match_categories("无关标题", CATEGORIES) == []


def test_extract_fields():
    text = (
        "关于申报2027年中小企业发展专项资金的通知。申报截止日期为2026年12月31日，"
        "对符合条件的专精特新企业给予最高100万元补贴。本办法自2027年1月1日起施行。"
    )
    assert extract_deadline(text) == "2026-12-31"
    assert extract_amount(text) == "100万元"
    assert extract_effective_date(text) == "2027-01-01"
    assert normalize_date("2026年5月3日") == "2026-05-03"
    assert classify_policy_type("关于申报补贴的通知") == "通知"
    assert classify_policy_type("某条例") == "法规"


def test_summarize_detail_prefers_content_block():
    html = """
    <html><head><title>通知</title></head><body>
    <div>导航 首页 新闻</div>
    <div id="UCAP-CONTENT"><p>关于跨境电商海外仓建设的通知</p>
    <p>为支持外贸企业建设海外仓，对符合条件的项目给予最高200万元补助。申报截止时间为2027-01-15。</p></div>
    </body></html>
    """
    text = summarize_detail(html, "关于跨境电商海外仓建设的通知")
    assert "海外仓" in text
    assert "导航" not in text


def test_collect_policies_end_to_end(repo, tmp_path):
    gov_json = json.dumps([
        {
            "TITLE": "国务院办公厅关于促进跨境电商海外仓发展的通知",
            "URL": "https://www.gov.cn/zhengce/a.htm",
            "DOCRELPUBTIME": "2026-12-24",
        },
        {
            "TITLE": "国务院关于某地自然保护区的批复",
            "URL": "https://www.gov.cn/zhengce/b.htm",
            "DOCRELPUBTIME": "2026-12-24",
        },
    ], ensure_ascii=False)
    ndrc_html = """
    <a href="./202612/t1.html">关于开展消费券促消费活动的通知</a><span>2026-12-23</span>
    <a href="./202612/t2.html">关于专精特新中小企业补贴的通知</a><span>2026-12-22</span>
    <a href="./202612/t3.html">专家解读：消费形势分析</a><span>2026-12-22</span>
    """
    detail_a = (
        '<meta name="description" content="跨境电商海外仓支持政策">'
        '<div class="pages_content"><p>支持跨境电商海外仓建设，对项目给予最高300万元补贴，'
        '申报截止日期为2027年1月20日。</p></div>'
    )
    detail_consumer = '<div class="pages_content"><p>各地可发放消费券，总规模不低于1000万元。</p></div>'
    detail_sme = '<div class="pages_content"><p>对专精特新中小企业给予最高50万元奖励。</p></div>'
    pages = {
        "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json": gov_json,
        "https://www.ndrc.gov.cn/xxgk/zcfb/tz/": ndrc_html,
        "https://www.gov.cn/zhengce/a.htm": detail_a,
        "https://www.ndrc.gov.cn/xxgk/zcfb/tz/202612/t1.html": detail_consumer,
        "https://www.ndrc.gov.cn/xxgk/zcfb/tz/202612/t2.html": detail_sme,
    }
    calls = []

    def fake_fetch(url, timeout):
        calls.append(url)
        if url not in pages:
            raise RuntimeError("404")
        return pages[url]

    cfg = {
        "enabled": True,
        "fetch": {
            "timeout_seconds": 5,
            "detail_timeout_seconds": 5,
            "delay_seconds": 0,
            "max_age_days": 30,
            "max_policies_per_run": 10,
            "fetch_detail": True,
        },
        "categories": CATEGORIES,
        "exclude_keywords": EXCLUDES,
        "title_include_keywords": ["通知", "公告", "条例", "意见", "办法"],
        "sources": [
            {"id": "gov_zuixin", "name": "中国政府网", "type": "gov_zuixin_json",
             "url": "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json", "doc_kind": "政策",
             "enabled": True, "limit": 10},
            {"id": "ndrc_tz", "name": "国家发展改革委", "type": "html_list",
             "url": "https://www.ndrc.gov.cn/xxgk/zcfb/tz/", "doc_kind": "政策",
             "enabled": True, "limit": 10},
        ],
    }
    stats = collect_policies(repo.conn, cfg, fetch_text_fn=fake_fetch, today="2026-12-25")
    assert stats["saved"] == 3
    assert stats["new_policies"] == 3
    assert stats["errors"] == []

    rows = {r["url"]: dict(r) for r in repo.conn.execute("SELECT * FROM policy_items").fetchall()}
    assert "https://www.gov.cn/zhengce/a.htm" in rows
    a = rows["https://www.gov.cn/zhengce/a.htm"]
    assert a["category"] == "selection"
    assert a["deadline"] == "2027-01-20"
    assert a["amount"] == "300万元"
    assert a["published_at"] == "2026-12-24"
    assert "class=" not in a["summary"] and "支持跨境电商海外仓建设" in a["summary"]
    assert not any("自然保护" in r["title"] for r in rows.values())

    sigs = [dict(r) for r in repo.conn.execute("SELECT * FROM daily_signals ORDER BY id").fetchall()]
    assert len(sigs) == 3
    assert all(s["source"].startswith("policy:") for s in sigs)
    by_cat = {s["category_hint"] for s in sigs}
    assert {"selection", "side_hustle", "dev"} <= by_cat
    a_sig = next(s for s in sigs if s["url"] == a["url"])
    assert "申报截止:2027-01-20" in a_sig["summary"]
    assert "金额:300万元" in a_sig["summary"]

    # 第二次采集：同一批内容不重复入库
    stats2 = collect_policies(repo.conn, cfg, fetch_text_fn=fake_fetch, today="2026-12-25")
    assert stats2["saved"] == 0
    assert stats2["new_policies"] == 0
    assert repo.conn.execute("SELECT COUNT(*) FROM policy_items").fetchone()[0] == 3
    assert repo.conn.execute("SELECT COUNT(*) FROM daily_signals").fetchone()[0] == 3


def test_collect_policies_respects_disable_env(monkeypatch, repo):
    monkeypatch.setenv("GOI_POLICY_DISABLED", "1")
    cfg = {"enabled": True, "sources": []}
    stats = collect_policies(repo.conn, cfg)
    assert stats["enabled"] is False
