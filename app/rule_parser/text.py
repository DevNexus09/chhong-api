"""Text helpers: quote masking, normalisation, tidy edges."""

import re

QUOTED = re.compile(r'["“”]([^"“”]*)["“”]')
SLOT = re.compile(r"⟦(\d+)⟧")


def mask_quotes(text: str) -> tuple[str, list[str]]:
    """Replace every "quoted value" by ⟦i⟧ so commas, case and outcome words inside it
    never confuse the parser. Returns the masked text and the original values."""
    values: list[str] = []

    def keep(match: re.Match) -> str:
        values.append(match.group(1))
        return f"⟦{len(values) - 1}⟧"

    masked = QUOTED.sub(keep, text)
    if '"' in masked or "“" in masked or "”" in masked:
        raise ValueError("unbalanced quote")
    return masked, values


def normalise(text: str) -> str:
    """Lower case, straight apostrophes, single spaces."""
    text = text.replace("’", "'").replace("‘", "'").lower()
    return re.sub(r"\s+", " ", text).strip()


def tidy(text: str) -> str:
    """Strip leading 'if/when/then' and stray punctuation at both ends."""
    text = text.strip(" ,;:.")
    text = re.sub(r"^(?:if|when|whenever|then)\s+", "", text)
    text = re.sub(r"[\s,;:.]+(?:then)?[\s,;:.]*$", "", text)
    return text.strip(" ,;:.")
