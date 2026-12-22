import email
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

from collectors.f5bot import parse_alert_email
from intelligence.classification import classify_topic
from intelligence.extraction import (
    detect_signal_heuristic,
    extract_pain_point_heuristic,
)

KEYWORDS = yaml.safe_load(
    (Path(__file__).resolve().parent.parent / "config" / "keywords.yaml").read_text(encoding="utf-8")
)
PHRASES = KEYWORDS["signal_phrases"]
TOPICS = KEYWORDS["topics"]


def test_signal_detected_on_pain_text():
    text = ("I wish there was a tool for invoicing. Everything is too expensive. "
            "I ended up using a spreadsheet manually every week. I would pay for this.")
    result = detect_signal_heuristic(text, PHRASES)
    assert result.is_demand_signal
    assert "pain_point" in result.signal_types
    assert "willingness_to_pay" in result.signal_types
    assert result.payment_evidence == "explicit"
    assert result.confidence > 0.3


def test_signal_rejected_on_neutral_text():
    text = "I built a small CLI tool this weekend. Posting for feedback on the flag design."
    result = detect_signal_heuristic(text, PHRASES)
    assert not result.is_demand_signal
    assert result.rejection_reason


def test_pain_point_heuristic_extracts_relevant_sentences():
    text = ("The weather is nice. I wish there was a tool for scheduling. "
            "It is so time consuming to do this manually. Anyway, nice forum.")
    signal = detect_signal_heuristic(text, PHRASES)
    pp = extract_pain_point_heuristic(text, signal)
    assert "scheduling" in pp.core_problem
    assert "weather" not in pp.core_problem


def test_classify_topic():
    assert classify_topic("expense tracking is a pain", TOPICS) == "personal_finance"
    assert classify_topic("totally unrelated text about cooking recipes", TOPICS) is None


def test_f5bot_email_parsing():
    eml_path = Path(__file__).resolve().parent.parent / "demo" / "eml" / "f5bot_alert_sample.eml"
    msg = email.message_from_bytes(eml_path.read_bytes())
    docs = parse_alert_email(msg)
    urls = [d.url for d in docs]
    assert "https://www.reddit.com/r/smallbusiness/comments/demo001/" in urls
    assert "https://news.ycombinator.com/item?id=demo777" in urls
    assert all("f5bot.com" not in u for u in urls)
    assert all(d.ingestion_method == "email_alert" for d in docs)
