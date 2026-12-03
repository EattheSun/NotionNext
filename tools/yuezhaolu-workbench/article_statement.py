"""读取现行原创声明并统一生成文章末尾的声明。"""
from html import escape
from pathlib import Path
import re

SOURCE = Path(__file__).with_name("原创声明.md")
LABEL = "原创声明｜"
OPEN = "<!-- article-original-statement -->"
CLOSE = "<!-- /article-original-statement -->"
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
LEGACY = re.compile(
    r"^(?:#{1,6}[ \t]+|>[ \t]*)?(?:\*\*|__)?(?:原创声明|版权声明)"
    r"(?:\*\*|__)?[ \t]*(?:[｜|：:](?:\*\*|__)?[ \t]*|(?:\*\*|__)?[ \t]*$)"
)
COPYRIGHT = re.compile(r"版权|著作权|原创内容|未经.{0,12}授权|请勿.{0,8}(?:转载|商用)|AI.{0,8}训练|转发分享原文")


def strip_statement(markdown):
    """去掉已生成的声明和文末常见旧声明，保留正文中的示例与其他段落。"""
    lines = markdown.rstrip().splitlines()
    while lines:
        fence = None
        candidates = []
        for i, line in enumerate(lines):
            marker = FENCE.match(line)
            if fence:
                if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                    fence = None
                continue
            if marker:
                fence = marker[1]
            elif line.strip() == OPEN or LEGACY.match(line):
                candidates.append(i)
        if not candidates:
            break
        start = candidates[-1]
        tail = [line for line in lines[start + 1:] if line.strip()]
        if lines[start].strip() == OPEN:
            if not tail or tail[-1].strip() != CLOSE:
                break
        elif not all(COPYRIGHT.search(line) for line in tail):
            break
        elif not tail and not COPYRIGHT.search(lines[start]) and not re.search(r"[｜|：:]", lines[start]):
            break
        lines = lines[:start]
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and re.fullmatch(r" {0,3}(?:-{3,}|\*{3,}|_{3,})\s*", lines[-1]):
            lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    return "\n".join(lines)


STYLES = {
    "zen": (
        "margin: 0 16px 40px; padding-top: 18px; border-top: 1px solid #E8E8E8;",
        "margin: 0 0 8px; font-size: 12px; line-height: 1.85; color: #A3A3A3; text-align: justify; letter-spacing: .3px;",
        "color: #1F1F1F; font-weight: 600;",
    ),
    "moon": (
        "margin: 36px 0 40px; padding-top: 18px; border-top: 1px solid #9E8045;",
        "margin: 0; font-family: 'Songti SC', 'SimSun', 'STSong', Georgia, serif; font-size: 12px; line-height: 1.9; color: #666; text-align: justify; letter-spacing: .3px;",
        "color: #9E8045; font-weight: 600;",
    ),
}


def statement_html(theme="zen", *, inline=True):
    _, divider, body = SOURCE.read_text(encoding="utf-8").partition("\n---\n")
    text = body.strip()
    if not divider or not text.startswith(LABEL) or not text[len(LABEL):].strip():
        raise ValueError("原创声明.md 缺少现行声明正文")
    wording = escape(text[len(LABEL):].strip())
    section, paragraph, label = (f' style="{value}"' if inline else "" for value in STYLES[theme])
    return (
        f'<section class="article-original-statement"{section}>'
        f'<p{paragraph}><span{label}><span leaf="">{LABEL}</span></span>'
        f'<span leaf="">{wording}</span></p></section>'
    )


def append_statement(markdown, theme="zen"):
    return f"{strip_statement(markdown)}\n\n{OPEN}\n{statement_html(theme)}\n{CLOSE}\n"
