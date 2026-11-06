"""The « automatique » modes of Réglages (Tao, 05/11): Mia decides by herself, from the person's own message, when to
think longer (Réflexion) and when to draw (the image model) — no button to press. Only explicit words count: a wrong
guess costs time (Réflexion) or a drawing nobody asked for, so the rules stay narrow and are tested both ways."""
import re

# Asking for a picture: a verb of making + a picture word, or « dessine », or a photo to transform.
_MAKE = r"(?:dessine|dessiner|dessines|illustre|g[ée]n[èe]re|g[ée]n[ée]rer|cr[ée]e|cr[ée]er|fais|faire|fait|imagine)"
_PICTURE = r"(?:image|dessin|illustration|logo|affiche|aquarelle|peinture|fond d['’]écran|wallpaper|portrait|avatar|ic[ôo]ne)"
DRAW = re.compile(
    rf"\b{_MAKE}\b(?:\W+\w+){{0,5}}?\W+(?:une?|des|l['’]|le|la|mon|ma|ton|ta)?\s*{_PICTURE}\b"
    r"|\bdessine(?:-moi|s)?\b|\bdraw\b|\bgenerate an? (?:image|picture)\b"
    r"|絵を(?:描|か)いて|画像を(?:作|つく|生成)|イラストを(?:描|か|作)",
    re.IGNORECASE)
# With a photo sent: transforming it (a question about it is NOT a retouch).
RETOUCH = re.compile(
    r"\b(?:retouche|transforme|modifie|mets(?:-la|-le)? en style|en style|style ghibli|façon|ajoute|enl[èe]ve|remplace"
    r"|change(?:r)? (?:le|la|les) (?:fond|couleur|ciel|tenue|cheveux))\b|加工して|に変えて",
    re.IGNORECASE)
# Thinking longer: explicit reasoning words, a calculation, code, or a long problem.
THINK = re.compile(
    r"\b(?:r[ée]fl[ée]chis|raisonne|[ée]tape par [ée]tape|d[ée]montre|r[ée]sous|calcule|analyse|compare"
    r"|explique(?:-moi)? pourquoi|quelle est la meilleure|plan d['’]action|strat[ée]gie)\b"
    r"|\d+\s*[-+*/×÷^]\s*\d+|```|よく考えて|理由を説明|計算して",
    re.IGNORECASE)
LONG = 600  # characters: a long, detailed request deserves some thought


def wants_drawing(text: str, with_photo: bool) -> bool:
    if with_photo:
        return bool(RETOUCH.search(text))
    return bool(DRAW.search(text))


def wants_thinking(text: str) -> bool:
    return len(text) > LONG or bool(THINK.search(text))
