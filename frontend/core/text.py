"""Text from other systems (chat messages, Jira issues) is untrusted: show it exactly as written, never as markup."""
import re

MAX_CHARS = 5000
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~<$:&])")


def plain(text: str | None) -> str:
    """Text exactly as written, safe to put through st.markdown: no formatting, links, images, HTML or :emoji: shortcodes get
    through. Line breaks are kept."""
    text = (text or "")[:MAX_CHARS]
    return _MD_SPECIAL.sub(r"\\\1", text).replace("\r\n", "\n").replace("\n", "  \n")
