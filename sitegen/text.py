"""把项目分析的长文本渲染成有段落、有编号条目的 HTML。

LLM 产出的项目拆解常见形态：
- 一整段文字里用 ``1）… 2）…``、``(1)…(2)…``、``①…②…`` 或 ``一是…二是…`` 分点；
- 没有换行符，直接渲染成一个 <li> 就是一大片墙。

这里只做展示层拆分：先识别连续编号条目，再输出「引导句 + <ol> + 收尾说明」；
没有编号的文本按句号/分号切成适合阅读的段落。所有文本都经过转义。
"""
from __future__ import annotations

import re

from markupsafe import Markup, escape

_CIRCLES = {"①": 1, "②": 2, "③": 3, "④": 4, "⑤": 5, "⑥": 6, "⑦": 7, "⑧": 8, "⑨": 9}

# 1） / 1) / (1) / （1） / 1、 / 1.  / ①
_ENUM_RE = re.compile(
    r"([①②③④⑤⑥⑦⑧⑨])"
    r"|(?<![A-Za-z0-9_.])(?:[（(]\s*([1-9])\s*[)）])"
    r"|(?<![A-Za-z0-9_.])([1-9])\s*[）)]"
    r"|(?<![A-Za-z0-9_.])([1-9])、"
    r"|(?<![A-Za-z0-9_.])([1-9])\.(?=\s)"
)

# 一是 / 二是 / 三是……（条目之间可能是逗号、分号或句号）
_CN_ENUM_RE = re.compile(r"(?:^|[。；;：:，,\n])\s*((?:一|二|三|四|五|六|七|八|九)是)")
# 第一是 / 第二是 / 第三是……
_DI_ENUM_RE = re.compile(r"(?:^|[。；;：:，,\n])\s*(第(?:一|二|三|四|五|六|七|八|九)是)")
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# 最后一条编号条目后面若紧跟说明/评论性段落，拆出来单独成段
_TRAILING_NOTE_RE = re.compile(
    r"(?<=[。；;])\s*(?=(?:需说明|需要说明|需要指出|说明[:：]|注意[:：]?|另[外]?[，,：:]?|"
    r"此外|补充说明|备注[:：]?|温馨提示|这(?:个|一|种|些)?(?:趋势|需求|判断|观察|意味着|可以|也是)|"
    r"因此|所以|同时|换言之|换句话说|值得注意|你可以|你还可以|接下来|下一步|另一个|它(?:背后|的)))"
)


def _marker_value(m: re.Match) -> int:
    if m.group(1):
        return _CIRCLES[m.group(1)]
    for i in (2, 3, 4, 5):
        if m.group(i):
            return int(m.group(i))
    return 0


def _find_numbered_sequence(text: str) -> list[tuple[int, int, int]]:
    """找形如 1,2,3... 的连续编号；返回 (start, end, value) 列表。"""
    matches = list(_ENUM_RE.finditer(text))
    best: list[tuple[int, int, int]] = []
    i = 0
    while i < len(matches):
        m = matches[i]
        value = _marker_value(m)
        if value != 1:
            i += 1
            continue
        seq = [(m.start(), m.end(), 1)]
        j = i + 1
        while j < len(matches):
            nxt = matches[j]
            nv = _marker_value(nxt)
            if nv == len(seq) + 1:
                seq.append((nxt.start(), nxt.end(), nv))
                j += 1
            else:
                break
        if len(seq) >= 2 and len(seq) > len(best):
            best = seq
        i = j
    return best


def _find_cn_style_sequence(text: str, regex: re.Pattern) -> list[tuple[int, int, int]]:
    """找形如 一是/二是 或 第一是/第二是 的连续中文序号。"""
    matches = list(regex.finditer(text))
    best: list[tuple[int, int, int]] = []
    i = 0
    while i < len(matches):
        m = matches[i]
        value = _CN_NUM.get(m.group(1)[-2], 0)
        if value != 1:
            i += 1
            continue
        seq = [(m.start(1), m.end(1), 1)]
        j = i + 1
        while j < len(matches):
            nxt = matches[j]
            nv = _CN_NUM.get(nxt.group(1)[-2], 0)
            if nv == len(seq) + 1:
                seq.append((nxt.start(1), nxt.end(1), nv))
                j += 1
            else:
                break
        if len(seq) >= 2 and len(seq) > len(best):
            best = seq
        i = j
    return best


def _split_sentences(block: str) -> list[str]:
    units: list[str] = []
    for sent in re.split(r"(?<=[。！？!?])", block):
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > 150 and ("；" in sent or ";" in sent):
            parts = re.split(r"(?<=[；;])", sent)
            units.extend(p.strip() for p in parts if p.strip())
        else:
            units.append(sent)
    return units


def _render_paragraphs(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    paragraphs: list[str] = []
    for block in re.split(r"\n+", text):
        block = block.strip()
        if not block:
            continue
        units = _split_sentences(block)
        cur = ""
        for unit in units:
            if cur and (len(cur) >= 90 or len(cur) + len(unit) > 145):
                paragraphs.append(cur)
                cur = unit
            else:
                cur = f"{cur}{unit}" if cur else unit
        if cur:
            paragraphs.append(cur)
    if not paragraphs:
        paragraphs = [text]
    return "".join(f"<p>{escape(p)}</p>" for p in paragraphs)


def _clean_item(text: str) -> str:
    return re.sub(r"[；;，,]\s*$", "", text.strip()).strip()


def render_rich_text(value) -> Markup:
    """Jinja 过滤器：长文本 → 有段落/有序列表的阅读格式。"""
    if not value:
        return Markup("")
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return Markup("")

    numbered = _find_numbered_sequence(text)
    chinese = _find_cn_style_sequence(text, _CN_ENUM_RE)
    ordinal = _find_cn_style_sequence(text, _DI_ENUM_RE)
    # 多套编号都出现时，优先较长的那组；长度相同优先阿拉伯编号
    seq = max((numbered, chinese, ordinal), key=len)
    if len(seq) < 2:
        return Markup(_render_paragraphs(text))

    parts: list[str] = []
    intro = text[: seq[0][0]].strip()
    if intro:
        parts.append(_render_paragraphs(intro))

    items: list[str] = []
    trailing: list[str] = []
    for idx, (_, end, _) in enumerate(seq):
        start = end
        stop = seq[idx + 1][0] if idx + 1 < len(seq) else len(text)
        item = _clean_item(text[start:stop])
        if idx == len(seq) - 1:
            note = _TRAILING_NOTE_RE.search(item)
            if note and item[: note.start()].strip():
                trailing.append(item[note.start():].strip())
                item = item[: note.start()].strip()
        if item:
            items.append(item)

    if items:
        lis = "".join(f"<li>{escape(item)}</li>" for item in items)
        parts.append(f'<ol class="point-list">{lis}</ol>')
    for note in trailing:
        parts.append(_render_paragraphs(note))
    return Markup("".join(parts))
