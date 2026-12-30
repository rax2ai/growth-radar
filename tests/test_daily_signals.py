"""每日线索：时间解析排序 + 候选来源多样化。"""
from daily.analyzer import pick_signals
from daily.store import insert_signal, normalize_signal_time, now_str, parse_signal_time, recent_signals


def _sig(source, cat, n=0, title=None, url=None):
    return {
        "source": source,
        "category_hint": cat,
        "title": title or f"{source}-{n}",
        "url": url or f"https://example.com/{source}/{n}",
    }


def test_parse_and_normalize_mixed_published_at_formats():
    rfc = parse_signal_time("Mon, 28 Dec 2026 10:00:00 +0800")
    iso = parse_signal_time("2026-12-28T09:00:00Z")
    assert rfc is not None and iso is not None
    assert iso > rfc  # ISO 09:00 UTC 比 RFC 10:00 +0800(=02:00 UTC) 新
    assert normalize_signal_time("Mon, 28 Dec 2026 10:00:00 +0800") == "2026-12-28 02:00:00"
    assert normalize_signal_time("2026-12-28T09:00:00Z") == "2026-12-28 09:00:00"
    assert normalize_signal_time("2026-12-28") == "2026-12-28 00:00:00"
    assert parse_signal_time("not-a-date") is None


def test_recent_signals_sorts_by_real_time_not_string(repo):
    conn = repo.conn
    fetched = now_str()
    # 按字符串排 RFC 822 会排在 ISO 前面；正确排序应按真实 UTC 时间：iso 更新
    rows = [
        ("gnews_selection", "selection", "a", "https://example.com/a",
         "RSS 旧线索", "", "Mon, 28 Dec 2026 10:00:00 +0800", fetched),
        ("hn_show_hn", "software", "b", "https://example.com/b",
         "API 新线索", "", "2026-12-28T09:00:00Z", fetched),
        ("policy:中国政府网", "creator", "c", "https://example.com/c",
         "政策线索", "", "2026-12-27", fetched),
    ]
    conn.executemany(
        """INSERT INTO daily_signals
           (source, category_hint, external_id, url, title, summary, published_at, fetched_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    got = recent_signals(conn, max_age_hours=72)
    titles = [s["title"] for s in got]
    assert titles[:2] == ["API 新线索", "RSS 旧线索"]
    assert "政策线索" in titles

    # 新写入的线索会先标准化为 UTC 字符串
    assert insert_signal(conn, source="gnews_creator", title="新线索",
                         url="https://example.com/d", category_hint="creator",
                         published_at="Mon, 28 Dec 2026 18:00:00 +0800")
    stored = conn.execute(
        "SELECT published_at FROM daily_signals WHERE url='https://example.com/d'"
    ).fetchone()[0]
    assert stored == "2026-12-28 10:00:00"


def test_pick_signals_caps_gnews_and_round_robins_other_sources():
    signals = []
    for i in range(12):
        signals.append(_sig("gnews_software", "software", i))
    for i in range(6):
        signals.append(_sig("hn_show_hn", "software", i))
        signals.append(_sig("producthunt", "software", i))
        signals.append(_sig("tmtpost", "software", i))
    # 政策优先
    signals.insert(0, _sig("policy:中国政府网", "software", 0))
    out = pick_signals(signals, "software", 16)
    assert len(out) == 16
    assert out[0]["source"] == "policy:中国政府网"
    gnews = [s for s in out if s["source"].startswith("gnews_")]
    assert len(gnews) <= 6
    assert any(s["source"] == "hn_show_hn" for s in out)
    assert any(s["source"] == "producthunt" for s in out)
    assert any(s["source"] == "tmtpost" for s in out)
    # 非 Google News 排在 Google News 前面，减少 LLM 位置偏差
    first_gnews = min((i for i, s in enumerate(out) if s["source"].startswith("gnews_")), default=99)
    assert all(not s["source"].startswith("gnews_") for s in out[:first_gnews])


def test_pick_signals_cross_category_fills_with_general_chinese_rss_only():
    signals = [
        _sig("gnews_selection", "selection", i) for i in range(10)
    ] + [
        _sig("tmtpost", "software", 1),
        _sig("ifanr", "software", 1),
        _sig("hn_show_hn", "software", 1),
    ]
    out = pick_signals(signals, "selection", 16)
    sources = [s["source"] for s in out]
    assert sources.count("gnews_selection") <= 6
    assert "tmtpost" in sources and "ifanr" in sources
    # 跨分类补充只从通用中文媒体白名单来，不把 HN 等无关来源塞给选品
    assert "hn_show_hn" not in sources
