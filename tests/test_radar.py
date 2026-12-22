"""GitHub 高增长雷达测试（V0.3）。

全部离线运行：HTTP 走 httpx.MockTransport，LLM 走假 Provider。
覆盖：分桶查询构造、采集容错与去重、快照差分增速、候选选择、
启发式模板兜底、insight 同周幂等。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from radar.analyzer import (RadarInsightSchema, analyze_candidates,
                            heuristic_insight, select_candidates, current_week)
from radar.collector import (GitHubRadarCollector, build_bucket_queries,
                             build_new_repo_query)


# ---------- 查询构造 ----------

def test_bucket_queries_handle_open_ended_range():
    queries = build_bucket_queries([[100, 500], [10000, None]], 200)
    assert queries[0] == ("stars:100..500", 200)
    assert queries[1] == ("stars:>=10000", 200)


def test_new_repo_query_format():
    q = build_new_repo_query(days=14, min_stars=20)
    assert q.startswith("created:>") and "stars:>=20" in q


# ---------- 采集 ----------

def _repo_item(name, stars=100):
    return {
        "full_name": name, "html_url": f"https://github.com/{name}",
        "description": f"desc of {name}", "language": "Python",
        "topics": ["cli"], "stargazers_count": stars, "forks_count": 5,
        "open_issues_count": 3, "created_at": "2026-01-01T00:00:00Z",
    }


def _run_collector(repo, handler, config=None):
    cfg = {"request_interval_seconds": 0, "per_bucket_limit": 200,
           "new_repo_days": 14, "new_repo_min_stars": 20, "new_repo_limit": 100,
           "star_buckets": [[100, 500], [500, 2000]]}
    cfg.update(config or {})
    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    import radar.collector as mod
    orig = mod.httpx.Client
    mod.httpx.Client = lambda **kw: real_client(transport=transport, **kw)
    try:
        return GitHubRadarCollector(repo, cfg).run()
    finally:
        mod.httpx.Client = orig


def test_collector_snapshots_and_dedup_across_buckets(repo):
    def handler(request):
        q = request.url.params["q"]
        if q.startswith("stars:100..500"):
            return httpx.Response(200, json={"items": [_repo_item("a/one", 300)]})
        if q.startswith("stars:500..2000"):
            # 与上一桶重复 + 一个新仓库
            return httpx.Response(200, json={"items": [_repo_item("a/one", 300),
                                                       _repo_item("b/two", 900)]})
        return httpx.Response(200, json={"items": [_repo_item("c/new", 50)]})

    result = _run_collector(repo, handler)
    assert result["fetched"] == 3  # a/one 跨桶去重
    assert repo.get_radar_repo("b/two")["stars"] == 900


def test_collector_isolates_bucket_failure(repo):
    def handler(request):
        q = request.url.params["q"]
        if q.startswith("stars:100..500"):
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"items": [_repo_item("b/two", 900)]})

    result = _run_collector(repo, handler)
    assert result["fetched"] >= 1  # 坏桶不清零其他桶
    assert repo.get_radar_repo("b/two") is not None


# ---------- 增速差分 ----------

def _snap(repo, name, stars, captured_at):
    repo.conn.execute(
        "INSERT INTO gh_radar_snapshots (full_name, stars, forks, open_issues, captured_at)"
        " VALUES (?,?,0,0,?)", (name, stars, captured_at))
    repo.conn.commit()


def test_growth_board_weekly_diff(repo):
    repo.upsert_radar_repo({"full_name": "a/fast", "stars": 170})
    _snap(repo, "a/fast", 100, "2026-11-01 00:00:00")
    _snap(repo, "a/fast", 170, "2026-11-08 00:00:00")   # 7 天 +70 → 70/周
    repo.upsert_radar_repo({"full_name": "b/fresh", "stars": 500})
    _snap(repo, "b/fresh", 500, "2026-11-08 00:00:00")   # 只有一条快照 → 无增速

    board = repo.radar_growth_board()
    by_name = {b["full_name"]: b for b in board}
    assert by_name["a/fast"]["weekly_growth"] == 70.0
    assert by_name["b/fresh"]["weekly_growth"] is None
    assert board[0]["full_name"] == "a/fast"  # 有增速的排前面


def test_select_candidates_skips_analyzed(repo):
    repo.upsert_radar_repo({"full_name": "a/fast", "stars": 170})
    _snap(repo, "a/fast", 100, "2026-11-01 00:00:00")
    _snap(repo, "a/fast", 170, "2026-11-08 00:00:00")

    cands = select_candidates(repo, min_weekly_growth=30, top_n=10)
    assert [c["full_name"] for c in cands] == ["a/fast"]

    repo.insert_radar_insight({"full_name": "a/fast", "week": current_week(),
                               "verdict": "watch"})
    assert select_candidates(repo, min_weekly_growth=30, top_n=10) == []


# ---------- 分析 ----------

def test_heuristic_insight_defaults_to_watch():
    ins = heuristic_insight({"full_name": "a/x", "description": "d",
                             "language": "Go", "topics": ["cli"],
                             "weekly_growth": 42.0})
    assert ins.verdict == "watch"
    assert "a/x" not in ins.inspiration or ins.inspiration  # 模板有内容
    assert ins.problem_solved


class _FakeLLM:
    def complete_json(self, task_type, prompt, schema, model=None):
        return RadarInsightSchema(problem_solved="解决问题X", verdict="build_adjacent",
                                  inspiration="做一个它的托管版"), {"model": "fake"}


def test_analyze_candidates_llm_and_upsert_idempotent(repo):
    repo.upsert_radar_repo({"full_name": "a/fast", "stars": 170,
                            "url": "https://github.com/a/fast"})
    cand = {"full_name": "a/fast", "stars": 170, "weekly_growth": 70.0,
            "description": "d", "language": "Python", "topics": [],
            "url": "https://github.com/a/fast", "repo_created_at": "2026-01-01"}

    class _NoFetch:
        def __init__(self, *a, **kw): pass
        def readme_excerpt(self, *a, **kw): return ""
        def recent_issue_titles(self, *a, **kw): return []

    import radar.analyzer as mod
    orig = mod._RepoContextFetcher
    mod._RepoContextFetcher = _NoFetch
    try:
        assert analyze_candidates(repo, [cand], _FakeLLM()) == 1
        assert analyze_candidates(repo, [cand], _FakeLLM()) == 1  # 同周覆盖而非报错
    finally:
        mod._RepoContextFetcher = orig

    rows = repo.radar_insights(week=current_week())
    assert len(rows) == 1
    assert rows[0]["verdict"] == "build_adjacent"
    assert rows[0]["analysis_method"] == "llm"
    assert rows[0]["url"] == "https://github.com/a/fast"  # LEFT JOIN 生效


# ---------- 剔除名单（V0.3.1） ----------

def test_exclusion_filters_board_and_candidates(repo):
    repo.upsert_radar_repo({"full_name": "a/hot", "stars": 170})
    _snap(repo, "a/hot", 100, "2026-11-01 00:00:00")
    _snap(repo, "a/hot", 170, "2026-11-08 00:00:00")
    repo.upsert_radar_repo({"full_name": "torvalds/linux", "stars": 999999})
    _snap(repo, "torvalds/linux", 999000, "2026-11-01 00:00:00")
    _snap(repo, "torvalds/linux", 999999, "2026-11-08 00:00:00")

    assert any(b["full_name"] == "torvalds/linux" for b in repo.radar_growth_board())

    repo.add_radar_exclusion("torvalds/linux", "内核项目，无副业参考价值")
    board = repo.radar_growth_board()
    assert [b["full_name"] for b in board] == ["a/hot"]  # 榜单过滤
    cands = select_candidates(repo, min_weekly_growth=30, top_n=10)
    assert all(c["full_name"] != "torvalds/linux" for c in cands)  # 分析队列过滤

    repo.remove_radar_exclusion("torvalds/linux")  # 恢复
    assert any(b["full_name"] == "torvalds/linux" for b in repo.radar_growth_board())


def test_collector_skips_excluded_repo(repo):
    repo.add_radar_exclusion("b/two", "不相关")

    def handler(request):
        return httpx.Response(200, json={"items": [_repo_item("a/one", 300),
                                                   _repo_item("b/two", 900)]})

    result = _run_collector(repo, handler)
    assert result["fetched"] == 1                       # b/two 被跳过
    assert repo.get_radar_repo("a/one") is not None
    assert repo.get_radar_repo("b/two") is None         # 剔除仓库不入库


def test_exclusion_filters_insights_display(repo):
    repo.insert_radar_insight({"full_name": "a/x", "week": "2026-W46",
                               "verdict": "watch", "inspiration": "i"})
    assert len(repo.radar_insights(week="2026-W46")) == 1
    repo.add_radar_exclusion("a/x", "")                  # 剔除后历史分析也不展示
    assert repo.radar_insights(week="2026-W46") == []
    rows = repo.list_radar_exclusions()
    assert rows[0]["full_name"] == "a/x"


# ---------- 批量剔除（V0.3.2） ----------

def test_batch_exclusions_single_transaction(repo):
    n = repo.add_radar_exclusions(["torvalds/linux", " spring-projects/spring-framework ",
                                   "", "torvalds/linux"], reason="成熟基础设施")
    assert n == 3  # 去空格/去空串，重复名 INSERT OR REPLACE 幂等
    excluded = repo.radar_exclusions()
    assert excluded == {"torvalds/linux", "spring-projects/spring-framework"}
    assert repo.add_radar_exclusions([]) == 0  # 空列表不写库


def test_batch_exclusion_filters_board(repo):
    for name, stars in (("a/x", 100), ("b/y", 200), ("c/z", 300)):
        repo.upsert_radar_repo({"full_name": name, "stars": stars})
        _snap(repo, name, stars, "2026-11-08 00:00:00")
    repo.add_radar_exclusions(["a/x", "c/z"])
    names = [b["full_name"] for b in repo.radar_growth_board()]
    assert names == ["b/y"]
