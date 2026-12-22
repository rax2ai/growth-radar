import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.deduplicate import content_hash, normalize_url
from pipeline.language import detect_language
from pipeline.normalize import normalize_text, strip_html
from pipeline.quality_filter import quality_check


def test_strip_html_basic():
    html = "<p>Hello <b>world</b></p><script>var x=1;</script><p>second</p>"
    text = strip_html(html)
    assert "Hello world" in text
    assert "var x" not in text
    assert "second" in text


def test_normalize_text_collapses_whitespace():
    assert normalize_text("a   b\n\n\n\nc") == "a b\n\nc"


def test_content_hash_stable_and_insensitive():
    h1 = content_hash("Hello   World")
    h2 = content_hash("hello world")
    assert h1 == h2
    assert h1 != content_hash("different text")


def test_normalize_url_strips_tracking():
    url = "https://Example.com/path/?utm_source=x&id=42#frag"
    assert normalize_url(url) == "https://example.com/path?id=42"


def test_detect_language():
    assert detect_language("This is a normal English sentence about tools.") == "en"
    assert detect_language("这是一段中文内容，用来测试语言识别功能。") == "zh"


def test_quality_check_rejects_short():
    keep, reason = quality_check("too short")
    assert not keep
    assert "too_short" in reason


def test_quality_check_rejects_link_only():
    keep, reason = quality_check("check this https://example.com/" + "a" * 200)
    assert not keep


def test_quality_check_keeps_normal_post():
    text = ("I wish there was a tool for invoice management. "
            "Every week I spend hours doing this manually in spreadsheets. " * 2)
    keep, reason = quality_check(text)
    assert keep
