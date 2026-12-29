"""长文本排版过滤器测试：编号条目拆分、段落拆分与转义。"""
from sitegen.text import render_rich_text


def test_numbered_list_with_cn_markers_and_trailing_note():
    text = (
        "明显盲区：1）只提供英文文档；2）缺少合规模板；3）生态空白。"
        "需说明：从给定证据无法判断真实付费意愿。"
    )
    html = str(render_rich_text(text))
    assert "<p>明显盲区：</p>" in html
    assert '<ol class="point-list">' in html
    assert html.count("<li>") == 3
    assert "1）只提供" not in html
    assert "<li>只提供英文文档</li>" in html
    assert "<li>缺少合规模板</li>" in html
    assert "<li>生态空白。</li>" in html
    assert "<p>需说明：从给定证据无法判断真实付费意愿。</p>" in html


def test_numbered_list_ascii_parens_and_circled_numbers():
    ascii_text = "三条趋势：(1) GPU 普及；(2) 内容需求；(3) 合规收紧。另外需观察平台规则。"
    html = str(render_rich_text(ascii_text))
    assert "<ol class=\"point-list\">" in html and html.count("<li>") == 3
    assert "另外需观察平台规则。" in html and "<p>另外需观察平台规则。</p>" in html

    circled = "①语言单一；②缺少移动端规范；③没有校验环节"
    html2 = str(render_rich_text(circled))
    assert html2.count("<li>") == 3
    assert "①" not in html2


def test_chinese_yishi_ershi_separated_by_commas():
    text = "它解决三类痛点：一是订阅成本，二是隐私合规，三是语言与批量场景。它背后的需求是本地语音。"
    html = str(render_rich_text(text))
    assert html.count("<li>") == 3
    assert "<li>订阅成本</li>" in html
    assert "<li>隐私合规</li>" in html
    assert "<li>语言与批量场景。</li>" in html
    assert "<p>它背后的需求是本地语音。</p>" in html


def test_alphanumeric_before_dunhao_is_not_a_list_marker():
    text = "四类产品：1）硬件包（WSL2、低显存笔记本）；2）CLI 批处理；3）合规插件；4）本地混合版。"
    html = str(render_rich_text(text))
    assert html.count("<li>") == 4
    assert "WSL2、低显存笔记本" in html
    assert "<li>硬件包（WSL2、低显存笔记本）</li>" in html
    assert "<li>CLI 批处理</li>" in html


def test_chinese_yishi_ershi_enumeration():
    text = "三条趋势叠加：一是 GPU 普及；二是内容需求增长；三是合规收紧。这个趋势可以复用到别处。"
    html = str(render_rich_text(text))
    assert "<p>三条趋势叠加：</p>" in html
    assert html.count("<li>") == 3
    assert "一是 GPU 普及" not in html
    assert "<li>GPU 普及</li>" in html
    assert "<p>这个趋势可以复用到别处。</p>" in html


def test_diyi_shi_enumeration_and_decimal_parenthesis_is_not_marker():
    text = "第一是语言：全英文。第二是平台：只有预览。第三是人群：偏开发者。"
    html = str(render_rich_text(text))
    assert html.count("<li>") == 3
    assert "<li>语言：全英文。</li>" in html
    assert "<li>平台：只有预览。</li>" in html

    text2 = "1）规则通用；2）数据自测（Opus 5.5）无第三方评测；3）工作流扩张；4）语言单一。"
    html2 = str(render_rich_text(text2))
    assert html2.count("<li>") == 4
    assert "Opus 5.5" in html2
    assert "<li>语言单一。</li>" in html2


def test_plain_long_text_splits_into_paragraphs_and_escapes_html():
    sentences = "".join(f"这是第{i}句用于测试段落拆分，内容足够长以触发自动分段。" for i in range(1, 8))
    html = str(render_rich_text(sentences))
    assert html.count("<p>") >= 2
    assert "".join(f"这是第{i}句" for i in range(1, 8)) not in html  # 已被拆成段落
    escaped = str(render_rich_text("测试 <script>alert(1)</script> 内容"))
    assert "<script>alert(1)</script>" not in escaped
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in escaped
