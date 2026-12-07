"""Identify explicitly scoped plan edits before buying a complete plan."""
import re


_OPENING = r"(?:the )?(?:first question|opening question|opening line|opening)"
_MATERIALS = r"(?:the )?(?:materials(?: list)?|supplies(?: list)?)"
_REPLACE = r"(?:please )?(?:(?:change|replace|set) (?:just |only )?|(?:just|only) (?:change|replace|set) )"
_EXACT_OPENING = re.compile(_REPLACE + _OPENING + r" (?:to|with)\s*:?\s+(.+)", re.I)
_EXACT_MATERIALS = re.compile(
    r"(?:(?:" + _REPLACE + _MATERIALS + r" (?:to|with))|(?:use only (?:these )?(?:materials|supplies)))\s*:?\s+(.+)",
    re.I,
)
_OPENING_REQUEST = re.compile(
    r"(?:(?:please )?(?:shorten|simplify|rephrase|rewrite) (?:just |only )?" + _OPENING
    + r"(?: only| to \d{1,2} words)?|(?:please )?make (?:just |only )?" + _OPENING
    + r" (?:shorter|simpler|clearer)|(?:첫\s*질문|첫\s*문장|시작\s*질문)만\s*(?:조금\s*|좀\s*|더\s*)?"
    r"(?:(?:짧게|쉽게|자연스럽게|간단하게)\s*(?:바꿔\s*(?:줘|주세요)|해\s*(?:줘|주세요))?"
    r"|다시\s*써\s*(?:줘|주세요)|바꿔\s*(?:줘|주세요)))", re.I)
_MATERIALS_REQUEST = re.compile(
    r"(?:(?:(?:please )?(?:shorten|simplify) (?:just |only )?|" + _REPLACE + ")" + _MATERIALS
    + r"(?: only)?|준비물(?:\s*목록)?만\s*(?:더\s*)?(?:간단하게|(?:줄여|바꿔)\s*(?:줘|주세요)))", re.I)
_KOREAN_OPENING = re.compile(r"(?:첫\s*질문|첫\s*문장|시작\s*질문)만\s*(?:다음(?:과\s*같이)?\s*[:：]|[:：])\s*(.+)")
_KOREAN_MATERIALS = re.compile(r"준비물(?:\s*목록)?만\s*(?:다음(?:과\s*같이)?\s*[:：]|[:：])\s*(.+)")
_ANOTHER_INSTRUCTION = re.compile(
    r"(?:[;.!?]\s+|\s+and\s+|\s+(?:also|then)\s+)(?:please\s+)?"
    r"(?:change|replace|switch|make|add|remove|rewrite|set|use|instead)\b|(?:그리고|또는|그다음)\s+",
    re.I,
)
_PURPOSE = re.compile(
    r"\b(?:educational|learning|teaching|session) (?:goal|purpose|objective|aim)\b|"
    r"\b(?:change|switch|shift|rethink) (?:the |our )?(?:goal|purpose|objective|focus)\b|"
    r"(?:(?:교육|학습|수업|탐구|세션)\s*(?:목표|목적)|(?:목표|목적)(?:를|은|는))", re.I,
)


def changes_purpose(text):
    return bool(isinstance(text, str) and _PURPOSE.search(text))


def focused_edit(text, brief):
    """Return a single editable field, with the parent's exact value when supplied."""
    if not brief or not isinstance(text, str) or len(text) > 600 or '\n' in text:
        return None
    words = text.strip()
    opening = brief.get('kid_opening') or brief.get('opening')
    guide = isinstance(brief.get('session_guide'), dict)
    if opening and (match := _EXACT_OPENING.fullmatch(words) or _KOREAN_OPENING.fullmatch(words)):
        value = match[1].strip()
        if value.startswith(('"', '“', '‘')):
            if value[-1:] != {'"':'"', '“':'”', '‘':'’'}[value[0]] or value[0] in value[1:-1]:
                return None
            value = value[1:-1].strip()
        if value.endswith(('?', '？')) and len(value) <= 400 and not _ANOTHER_INSTRUCTION.search(value):
            return 'opening', value
    if guide and (match := _EXACT_MATERIALS.fullmatch(words) or _KOREAN_MATERIALS.fullmatch(words)):
        value = match[1].strip().rstrip('.。')
        if _ANOTHER_INSTRUCTION.search(value) or changes_purpose(value) or any(c in value for c in '.;!?。；！？'):
            return None
        if value.casefold() in ('none', 'no materials', 'nothing', '없음', '없어'):
            return 'materials', []
        items = [item.strip() for item in re.split(r'[,，]', value)]
        if 1 <= len(items) <= 6 and all(1 <= len(item) <= 100 for item in items):
            return 'materials', items
    wording = words.rstrip(' .!?。！？').strip()
    if opening and _OPENING_REQUEST.fullmatch(wording):
        return 'opening', None
    if guide and _MATERIALS_REQUEST.fullmatch(wording):
        return 'materials', None
    return None
