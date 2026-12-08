"""Rich documents from a light Markdown the model writes (Tao, 15/11: « fais en sorte qu'il puisse faire le plus
possible, même des tableurs »). One parser, two outputs: a laid-out PDF (creer_pdf) and a spreadsheet (creer_tableur).

What the model may write in `contenu`:
- titles « # », « ## », « ### »; paragraphs (line breaks kept); **gras**, *italique*, ~~barré~~ is left as text;
- lists « - » or « 1. », a second level with two spaces in front, boxes « - [ ] » / « - [x] »;
- tables « | a | b | » with a « |---|---:| » line under the header (« : » aligns), cells « =SOMME(B2:B5) », « =B2*C2 »,
  « =MOYENNE(C) »… computed here (the model never adds up); a row starting with « Total » is bold;
- boxes « > texte », « > [!info] », « > [!attention] », « > [!astuce] »; « --- » a line; « [saut de page] »;
- code in « ``` »; charts in « ```graphique » (first line « barres », « colonnes », « camembert » or « courbe »,
  « titre: … » optional, then « libellé: valeur » lines);
- photos of the person: « ![légende](nom du fichier) » (their own photos and drawings only).

Nothing here runs code from the text: formulas go through a small evaluator over numbers and cell references."""
from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------- colours

COLOURS = {  # accent, light tint
    "bleu": ((37, 99, 175), (232, 240, 251)),
    "vert": ((34, 122, 82), (228, 244, 236)),
    "rouge": ((185, 45, 52), (251, 233, 234)),
    "orange": ((201, 107, 22), (253, 240, 226)),
    "violet": ((109, 70, 180), (240, 235, 251)),
    "rose": ((196, 61, 125), (251, 234, 243)),
    "or": ((160, 120, 30), (249, 242, 222)),
    "noir": ((40, 40, 46), (238, 238, 240)),
}
CALLOUTS = {  # kind: (label fr, colour)
    "info": ("Info", (37, 99, 175)),
    "note": ("Note", (37, 99, 175)),
    "attention": ("Attention", (201, 107, 22)),
    "important": ("Important", (185, 45, 52)),
    "astuce": ("Astuce", (34, 122, 82)),
    "conseil": ("Conseil", (34, 122, 82)),
}
CHART_COLOURS = [(37, 99, 175), (201, 107, 22), (34, 122, 82), (196, 61, 125), (109, 70, 180), (160, 120, 30),
                 (0, 140, 150), (185, 45, 52)]
INK, MUTED, LINE = (34, 34, 40), (110, 110, 120), (210, 210, 216)


# ---------------------------------------------------------------- parsing

@dataclass
class Block:
    kind: str  # h1 h2 h3 p list table quote hr page code chart image
    text: str = ""
    items: list = field(default_factory=list)  # list: (level, ordered, mark, text); table: rows
    align: list = field(default_factory=list)
    extra: str = ""


TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
LIST_ITEM = re.compile(r"^(\s*)([-*•]|\d+[.)])\s+(.*)$")


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def parse(text: str) -> list[Block]:
    lines = text.replace("\r\n", "\n").replace("\t", "    ").split("\n")
    out: list[Block] = []
    i = 0
    para: list[str] = []

    def flush():
        if para:
            out.append(Block("p", "\n".join(para)))
            para.clear()

    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if not line:
            flush(); i += 1; continue
        if line.startswith("```"):
            flush()
            lang = line[3:].strip().lower()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i]); i += 1
            i += 1
            out.append(Block("chart" if lang in ("graphique", "chart", "graph", "diagramme") else "code", "\n".join(body)))
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            flush(); out.append(Block(f"h{len(m[1])}", m[2].strip())); i += 1; continue
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", line):
            flush(); out.append(Block("hr")); i += 1; continue
        if re.fullmatch(r"\[?\s*(?:saut de page|page suivante|nouvelle page|pagebreak|改ページ)\s*\]?|\\newpage", line, re.I):
            flush(); out.append(Block("page")); i += 1; continue
        m = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", line)
        if m:
            flush(); out.append(Block("image", m[1].strip(), extra=m[2].strip())); i += 1; continue
        if line.startswith("|") and i + 1 < len(lines) and TABLE_SEP.match(lines[i + 1].strip()):
            flush()
            header = _cells(line)
            align = []
            for spec in _cells(lines[i + 1]):
                align.append("C" if spec.startswith(":") and spec.endswith(":") else "R" if spec.endswith(":") else "L")
            rows = [header]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i])); i += 1
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            align = (align + ["L"] * width)[:width]
            out.append(Block("table", items=rows, align=align))
            continue
        if line.startswith(">"):
            flush()
            body = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                body.append(lines[i].strip()[1:].strip()); i += 1
            kind = "note"
            if body:
                m = re.match(r"^\[!(\w+)\]\s*(.*)$", body[0])
                if m:
                    kind = m[1].lower() if m[1].lower() in CALLOUTS else "note"
                    body[0] = m[2]
                    if not body[0]:
                        body = body[1:]
            out.append(Block("quote", "\n".join(body), extra=kind))
            continue
        m = LIST_ITEM.match(raw)
        if m and not (m[2] in "-*" and re.fullmatch(r"[-*]+", line)):
            flush()
            items = []
            while i < len(lines):
                m = LIST_ITEM.match(lines[i])
                if not m:
                    if lines[i].startswith("   ") and items and lines[i].strip():  # continuation line
                        level, ordered, mark, txt = items[-1]
                        items[-1] = (level, ordered, mark, txt + " " + lines[i].strip()); i += 1; continue
                    break
                level = 1 if len(m[1]) >= 2 else 0
                ordered = m[2][0].isdigit()
                txt = m[3]
                box = re.match(r"^\[( |x|X)\]\s+(.*)$", txt)
                mark = m[2].rstrip(".)") if ordered else "•"
                if box:
                    mark, txt = ("☑" if box[1].lower() == "x" else "☐"), box[2]
                items.append((level, ordered, mark, txt)); i += 1
            out.append(Block("list", items=items))
            continue
        para.append(line)
        i += 1
    flush()
    return out


# ---------------------------------------------------------------- numbers and formulas

FUNCTIONS = {
    "SOMME": "SUM", "SUM": "SUM", "MOYENNE": "AVERAGE", "AVERAGE": "AVERAGE", "MIN": "MIN", "MAX": "MAX",
    "NB": "COUNT", "COUNT": "COUNT", "ARRONDI": "ROUND", "ROUND": "ROUND", "ABS": "ABS",
}


def number(text: str) -> float | None:
    """« 1 234,50 € », « 12% », « -3.5 » → a number; anything else → None."""
    t = re.sub(r"[\s  €$£¥円]", "", str(text)).replace("−", "-")
    percent = t.endswith("%")
    t = t.rstrip("%")
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?", t):  # 1.234,50
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+(?:,\d+)?", t):
        t = t.replace(",", ".")
    elif not re.fullmatch(r"-?\d+(?:\.\d+)?", t):
        return None
    value = float(t)
    return value / 100 if percent else value


def column_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def column_letter(index: int) -> str:
    out = ""
    index += 1
    while index:
        index, r = divmod(index - 1, 26)
        out = chr(65 + r) + out
    return out


TOTAL_ROW = re.compile(r"\s*\**\s*(total|sous-total|somme|合計)", re.I)


class Sheet:
    """A table as a spreadsheet: row 1 = the header, as in Excel. Formulas are computed once, safely."""

    def __init__(self, rows: list[list[str]]):
        # « **=SOMME(B2:B5)** », « `=B2*C2` »: the model dresses formulas up (15/11); the formula is what is inside
        rows = [[re.sub(r"^(\*\*|__|`|\*)\s*(=.*?)\s*\1$", r"\2", c.strip()) for c in r] for r in rows]
        self.rows = rows
        self.values: dict[tuple[int, int], float | str | None] = {}
        money = re.compile(r"prix|total|montant|tarif|co[uû]t|€|euros?|ttc|ht\b|budget|recette|d[ée]pense", re.I)
        self.euro = [any("€" in r[c] for r in rows[1:] if c < len(r)) for c in range(len(rows[0]))] if rows else []
        # a computed column is in euros when its formulas use a euro column (quantité × prix) or its title says so
        for c in range(len(self.euro)):
            formulas = [r[c] for r in rows[1:] if c < len(r) and r[c].startswith("=")]
            uses = {column_index(x) for f in formulas for x in re.findall(r"(?<![A-Za-z])([A-Z]{1,2})\d*", f.upper())}
            if formulas and (money.search(rows[0][c]) and any(self.euro) or any(self.euro[u] for u in uses
                                                                                   if u < len(self.euro))):
                self.euro[c] = True

    def column_end(self, r: int) -> int:
        """The last row of data above row r: a bare column (« =MOYENNE(B) ») stops before a Total row."""
        end = r - 1
        for rr in range(1, r):
            if TOTAL_ROW.match(self.rows[rr][0]):
                return rr - 1
        return end

    def formula(self, r: int, c: int) -> str | None:
        cell = self.rows[r][c]
        return cell[1:].strip() if cell.startswith("=") and r > 0 else None

    def value(self, r: int, c: int, seen=frozenset()):
        key = (r, c)
        if key in self.values:
            return self.values[key]
        if r >= len(self.rows) or c >= len(self.rows[r]) or key in seen:
            return None
        f = self.formula(r, c)
        if f is None:
            v = number(self.rows[r][c])
            self.values[key] = v
            return v
        try:
            v = self._eval(f, r, c, seen | {key})
        except Exception:  # noqa: BLE001 — a wrong formula shows « #ERREUR », never breaks the document
            v = "#ERREUR"
        self.values[key] = v
        return v

    def _range(self, ref: str, r: int, seen) -> list[float]:
        ref = ref.strip().upper()
        m = re.fullmatch(r"([A-Z]+)(\d+)?(?::([A-Z]+)(\d+)?)?", ref)
        if not m:
            raise ValueError(ref)
        c1, r1, c2, r2 = column_index(m[1]), m[2], column_index(m[3] or m[1]), m[4]
        top = int(r1) - 1 if r1 else 1
        bottom = int(r2) - 1 if r2 else (int(r1) - 1 if r1 and not m[3] else self.column_end(r))
        values = []
        for rr in range(top, bottom + 1):
            for cc in range(min(c1, c2), max(c1, c2) + 1):
                v = self.value(rr, cc, seen)
                if isinstance(v, (int, float)):
                    values.append(v)
        return values

    def _eval(self, formula: str, r: int, c: int, seen):
        ranges: list[list[float]] = []

        def fn(match):
            name = FUNCTIONS.get(match[1].upper())
            if not name:
                raise ValueError(match[1])
            args = [a for a in re.split(r"[;,](?![^(]*\))", match[2]) if a.strip()]
            if name == "ROUND":
                return f"_round({args[0]}, {args[1] if len(args) > 1 else 0})"
            if name == "ABS":
                return f"abs({args[0]})"
            ranges.append([v for a in args for v in self._range(a, r, seen)])
            return f"_{name}(_R[{len(ranges) - 1}])"

        expr = formula.replace("×", "*").replace("÷", "/")
        expr = re.sub(r"(?<![A-Za-z_])([A-Za-zÉé]+)\(([^()]*)\)", fn, expr)
        # numbers written the French way inside the formula
        expr = re.sub(r"(\d),(\d)", r"\1.\2", expr)

        def ref(match):
            v = self.value(int(match[2]) - 1, column_index(match[1]), seen)
            if v is None:
                return "0"
            if not isinstance(v, (int, float)):
                raise ValueError("text")
            return repr(float(v))

        expr = re.sub(r"(?<![_A-Za-z])([A-Z]{1,2})(\d{1,4})(?!\d)", ref, expr)
        env = {"_SUM": sum, "_AVERAGE": lambda v: sum(v) / len(v) if v else 0, "_MIN": lambda v: min(v) if v else 0,
               "_MAX": lambda v: max(v) if v else 0, "_COUNT": len, "_R": ranges, "_round": round, "abs": abs}
        return _safe_eval(expr, env)

    def display(self, r: int, c: int) -> str:
        cell = self.rows[r][c]
        if self.formula(r, c) is None:
            return cell
        v = self.value(r, c)
        if not isinstance(v, (int, float)):
            return str(v)
        return fmt(v, euro=self.euro[c] if c < len(self.euro) else False)


_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Call, ast.Subscript,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd)


def _safe_eval(expr: str, env: dict):
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(type(node).__name__)
        if isinstance(node, ast.Name) and node.id not in env:
            raise ValueError(node.id)
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError("constant")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            raise ValueError("power")
    value = eval(compile(tree, "<formule>", "eval"), {"__builtins__": {}}, env)  # noqa: S307 — checked above
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise ValueError("nan")
    return value


def fmt(v: float, euro: bool = False) -> str:
    """French formatting: 1 234,5 → « 1 234,50 € » with a euro column, « 1 234,5 » otherwise."""
    if euro or abs(v - round(v)) > 1e-9:
        s = f"{v:,.2f}"
    else:
        s = f"{round(v):,}"
    s = s.replace(",", " ").replace(".", ",")
    return s + (" €" if euro else "")


# ---------------------------------------------------------------- inline text

def inline(text: str) -> str:
    """Our Markdown → fpdf2's (**bold**, __italic__); its « -- » underline markers are kept as text."""
    text = text.replace("--", "–")
    text = re.sub(r"(?<![*\w])\*(?!\*)([^*\n]+?)\*(?!\*)", r"__\1__", text)
    text = re.sub(r"(?<![_\w])_(?!_)([^_\n]+?)_(?!_)", r"__\1__", text)
    return text


def plain(text: str) -> str:
    return re.sub(r"\*\*|__|(?<!\w)[*_](?!\s)|(?<!\s)[*_](?!\w)", "", text)


# ---------------------------------------------------------------- PDF

def render_pdf(title: str, content: str, *, subtitle: str = "", colour: str = "bleu", cover: bool = False,
               landscape: bool = False, font_dir=None, fallback=None, image_of=None) -> bytes:
    """`image_of(name)`: the path of one of the person's own pictures by (part of) its name, or None."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace
    from .pdf import setup_fonts

    accent, tint = COLOURS.get((colour or "bleu").lower(), COLOURS["bleu"])
    blocks = parse(content)

    class Doc(FPDF):
        def footer(self):
            if self.page_no() == 1 and cover:
                return
            self.set_y(-13)
            self.set_font(font, "", 8)
            self.set_text_color(*MUTED)
            self.cell(0, 5, plain(title)[:90], align="L")
            self.set_x(self.l_margin)
            self.cell(0, 5, f"{self.page_no()} / {{nb}}", align="R")

    pdf = Doc(orientation="L" if landscape else "P", format="A4")
    font = setup_fonts(pdf, font_dir, fallback)
    directory = Path(font_dir or "/usr/share/fonts/dejavu-sans-fonts")
    styles = {"I": "DejaVuSans-Oblique.ttf", "BI": "DejaVuSans-BoldOblique.ttf"}
    if font == "DejaVu":
        for style, name in styles.items():
            if (directory / name).is_file():
                pdf.add_font("DejaVu", style, str(directory / name))
    mono = None
    for candidate in (directory / "LiberationMono-Regular.ttf",
                      directory.parent / "liberation-mono-fonts" / "LiberationMono-Regular.ttf"):
        if candidate.is_file():
            pdf.add_font("Mono", "", str(candidate)); mono = "Mono"; break
    has_italic = font != "DejaVu" or (directory / styles["I"]).is_file()
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.alias_nb_pages()
    width = lambda: pdf.w - pdf.l_margin - pdf.r_margin  # noqa: E731

    def txt(s: str) -> str:
        s = inline(s)
        return s if has_italic else s.replace("__", "")

    # -- cover / heading
    pdf.add_page()
    if cover:
        pdf.set_fill_color(*accent)
        pdf.rect(0, 0, pdf.w, pdf.h * 0.42, style="F")
        pdf.set_xy(pdf.l_margin, pdf.h * 0.42 - 62)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font(font, "B", 30)
        pdf.multi_cell(width(), 13, plain(title), new_x="LMARGIN", new_y="NEXT")
        if subtitle:
            pdf.set_font(font, "", 14)
            pdf.multi_cell(width(), 8, plain(subtitle), new_x="LMARGIN", new_y="NEXT")
        pdf.set_xy(pdf.l_margin, pdf.h * 0.42 + 10)
        pdf.set_text_color(*MUTED)
        pdf.set_font(font, "", 11)
        today = date.today()
        pdf.cell(0, 6, f"{today.day}/{today.month}/{today.year}", new_x="LMARGIN", new_y="NEXT")
        if blocks:
            pdf.add_page()
    else:
        pdf.set_fill_color(*accent)
        pdf.rect(pdf.l_margin, pdf.t_margin, 14, 1.6, style="F")
        pdf.set_y(pdf.t_margin + 5)
        pdf.set_text_color(*INK)
        pdf.set_font(font, "B", 22)
        pdf.multi_cell(width(), 10, plain(title), new_x="LMARGIN", new_y="NEXT")
        if subtitle:
            pdf.set_text_color(*MUTED)
            pdf.set_font(font, "", 12)
            pdf.multi_cell(width(), 6.5, plain(subtitle), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)

    def room(h: float):
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()

    for idx, b in enumerate(blocks):
        pdf.set_text_color(*INK)
        if b.kind in ("h1", "h2", "h3"):
            size, gap = {"h1": (17, 7), "h2": (14, 5), "h3": (12, 3.5)}[b.kind]
            nxt = blocks[idx + 1] if idx + 1 < len(blocks) else None
            # Keep headings attached to the beginning of the following block (no orphan headings at page bottom)
            follow_h = 36 if (nxt and nxt.kind == "table") else 24 if nxt else 14
            room(size + gap + follow_h)
            pdf.ln(gap)
            pdf.set_font(font, "B", size)
            if b.kind == "h1":
                pdf.set_text_color(*accent)
            pdf.multi_cell(width(), size * 0.55, plain(b.text), new_x="LMARGIN", new_y="NEXT")
            if b.kind == "h1":
                pdf.set_draw_color(*accent); pdf.set_line_width(0.5)
                pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.l_margin + width(), pdf.get_y() + 1)
                pdf.ln(3)
            pdf.ln(1.5)
        elif b.kind == "p":
            pdf.set_font(font, "", 11)
            room(12)  # avoid a single orphan line at the bottom of a page
            pdf.multi_cell(width(), 6, txt(b.text), markdown=True, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2.5)
        elif b.kind == "list":
            pdf.set_font(font, "", 11)
            for level, ordered, mark, text in b.items:
                indent = 4 + level * 7
                label = f"{mark}." if ordered else ("–" if level and mark == "•" else mark)
                room(7)
                y = pdf.get_y()
                pdf.set_x(pdf.l_margin + indent)
                pdf.set_text_color(*accent)
                pdf.cell(7, 6, label)
                pdf.set_text_color(*INK)
                pdf.set_xy(pdf.l_margin + indent + 7, y)
                pdf.multi_cell(width() - indent - 7, 6, txt(text), markdown=True, align="L", new_x="LMARGIN", new_y="NEXT")
                pdf.ln(0.8)
            pdf.ln(2)
        elif b.kind == "hr":
            pdf.ln(2)
            pdf.set_draw_color(*LINE); pdf.set_line_width(0.3)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + width(), pdf.get_y())
            pdf.ln(4)
        elif b.kind == "page":
            # Avoid creating an empty blank page if we are already at the top of a fresh page
            if pdf.get_y() > pdf.t_margin + 5:
                pdf.add_page()
        elif b.kind == "quote":
            label, colour_ = CALLOUTS.get(b.extra, CALLOUTS["note"])
            light = tuple(round(c + (255 - c) * 0.88) for c in colour_)
            pdf.set_font(font, "", 10.5)
            body = txt(b.text)
            lines = pdf.multi_cell(width() - 14, 5.6, body, markdown=True, align="L", dry_run=True, output="LINES")
            h = len(lines) * 5.6 + 13
            room(h)
            x, y = pdf.l_margin, pdf.get_y()
            pdf.set_fill_color(*light)
            pdf.rect(x, y, width(), h, style="F", round_corners=True, corner_radius=2.5)
            pdf.set_fill_color(*colour_)
            pdf.rect(x, y, 1.6, h, style="F")
            pdf.set_xy(x + 7, y + 3.5)
            pdf.set_font(font, "B", 9.5)
            pdf.set_text_color(*colour_)
            pdf.cell(0, 4.5, label.upper(), new_x="LMARGIN", new_y="NEXT")
            pdf.set_xy(x + 7, y + 9)
            pdf.set_font(font, "", 10.5)
            pdf.set_text_color(*INK)
            pdf.multi_cell(width() - 14, 5.6, body, markdown=True, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.set_y(y + h + 4)
        elif b.kind == "code":
            pdf.set_font(mono or font, "", 9.5)
            lines = b.text.split("\n")
            h = len(lines) * 4.8 + 7
            room(min(h, 60))
            x, y = pdf.l_margin, pdf.get_y()
            if y + h <= pdf.page_break_trigger:
                pdf.set_fill_color(244, 244, 247)
                pdf.rect(x, y, width(), h, style="F", round_corners=True, corner_radius=2)
            pdf.set_xy(x + 4, y + 3.5)
            for line in lines:
                pdf.set_x(x + 4)
                pdf.multi_cell(width() - 8, 4.8, line or " ", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(5)
        elif b.kind == "table":
            sheet = Sheet(b.items)
            header, rows = b.items[0], b.items[1:]
            n = len(header)
            pdf.set_font(font, "", 9.5 if n > 4 else 10.5)
            # column widths from content, within the page
            want = []
            for c in range(n):
                longest = max(pdf.get_string_width(plain(sheet.display(r, c) if r else header[c]).replace("\u202f", " ")) for r in range(len(b.items)))
                want.append(min(max(longest + 6, 16), 90))
            scale = width() / sum(want)
            widths = [w * scale for w in want] if sum(want) > width() or n > 2 else want
            def numeric(c):
                cells = [r for r in range(1, len(b.items)) if b.items[r][c].strip()]
                return bool(cells) and sum(isinstance(sheet.value(r, c), (int, float)) for r in cells) >= len(cells) / 2
            # numbers to the right, text to the left (whatever « ---: » the model wrote), centred if asked
            align = ["C" if a == "C" else "R" if numeric(c) else "L" for c, a in enumerate(b.align)]
            head = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=accent)
            room(20)
            pdf.set_fill_color(255, 255, 255)  # the plain rows: no colour left over from a box above
            with pdf.table(col_widths=widths, width=sum(widths), align="LEFT", text_align=align, headings_style=head,
                           cell_fill_color=tint, cell_fill_mode="ROWS", line_height=6.2, padding=(1.6, 2.2),
                           borders_layout="HORIZONTAL_LINES", markdown=True, first_row_as_headings=True) as table:
                hr = table.row()
                for c in range(n):
                    hr.cell(plain(header[c]))
                for r in range(1, len(b.items)):
                    total = re.match(r"\s*\**\s*(total|sous-total|somme|合計)", b.items[r][0], re.I)
                    row = table.row()
                    for c in range(n):
                        value = sheet.display(r, c)
                        if font == "Helvetica":
                            value = value.replace("\u202f", " ")
                        row.cell(f"**{plain(value)}**" if total and value else txt(value))
            pdf.ln(5)
        elif b.kind == "chart":
            draw_chart(pdf, font, b.text, accent, width())
        elif b.kind == "image":
            path = image_of(b.extra) if image_of else None
            if path is None:
                pdf.set_font(font, "", 9.5); pdf.set_text_color(*MUTED)
                pdf.multi_cell(width(), 5, f"[image introuvable : {b.extra}]", new_x="LMARGIN", new_y="NEXT")
                continue
            from PIL import Image, ImageOps
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img).convert("RGB")
                img.thumbnail((1600, 1600))
                w = min(width(), 150)
                h = w * img.height / img.width
                if h > 150:
                    h, w = 150, 150 * img.width / img.height
                room(h + 10)
                pdf.image(img, x=pdf.l_margin + (width() - w) / 2, w=w, h=h)
            if b.text:
                pdf.set_font(font, "", 9); pdf.set_text_color(*MUTED)
                pdf.multi_cell(width(), 5, plain(b.text), align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(4)
    return bytes(pdf.output())


def chart_data(text: str) -> tuple[str, str, list[tuple[str, float]]]:
    kind, title, points = "barres", "", []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        low = line.lower()
        if low in ("barres", "barre", "colonnes", "colonne", "camembert", "secteurs", "courbe", "ligne", "lignes"):
            kind = {"barre": "barres", "colonne": "colonnes", "secteurs": "camembert", "ligne": "courbe",
                    "lignes": "courbe"}.get(low, low)
            continue
        m = re.match(r"^(?:type)\s*:\s*(\w+)", low)
        if m:
            kind = {"barre": "barres", "colonne": "colonnes", "secteurs": "camembert", "ligne": "courbe",
                    "lignes": "courbe"}.get(m[1], m[1]); continue
        m = re.match(r"^titre\s*:\s*(.+)$", line, re.I)
        if m:
            title = m[1].strip(); continue
        m = re.match(r"^(.+?)\s*[:|=]\s*([-\d\s.,]+[€%]?)\s*$", line)
        if m and number(m[2]) is not None:
            points.append((m[1].strip().strip("|").strip(), number(m[2])))
    return kind, title, points[:24]


def draw_chart(pdf, font, text: str, accent, width: float):
    kind, title, points = chart_data(text)
    if not points:
        return
    height = 70 if kind != "barres" else 9 * len(points) + 6
    if pdf.get_y() + height + 16 > pdf.page_break_trigger:
        pdf.add_page()
    if title:
        pdf.set_font(font, "B", 11); pdf.set_text_color(*INK)
        pdf.multi_cell(width, 6, plain(title), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1.5)
    x0, y0 = pdf.l_margin, pdf.get_y()
    pdf.set_font(font, "", 8.5)
    biggest = max(abs(v) for _, v in points) or 1
    if kind == "barres":
        label_w = min(max(pdf.get_string_width(l) for l, _ in points) + 4, width * 0.4)
        bar_room = width - label_w - 22
        for i, (label, v) in enumerate(points):
            y = y0 + i * 9
            pdf.set_text_color(*INK)
            pdf.set_xy(x0, y)
            pdf.cell(label_w - 2, 7, label, align="R")
            pdf.set_fill_color(*CHART_COLOURS[i % len(CHART_COLOURS)] if len(points) <= 8 else accent)
            pdf.rect(x0 + label_w, y + 1, max(0.6, bar_room * abs(v) / biggest), 5, style="F",
                     round_corners=True, corner_radius=1)
            pdf.set_xy(x0 + label_w + bar_room * abs(v) / biggest + 2, y)
            pdf.set_text_color(*MUTED)
            pdf.cell(20, 7, fmt(v))
        pdf.set_y(y0 + height)
    elif kind == "colonnes":
        base = y0 + height - 10
        slot = width / len(points)
        bw = min(18, slot * 0.6)
        pdf.set_draw_color(*LINE); pdf.line(x0, base, x0 + width, base)
        for i, (label, v) in enumerate(points):
            h = (height - 18) * abs(v) / biggest
            x = x0 + i * slot + (slot - bw) / 2
            pdf.set_fill_color(*CHART_COLOURS[i % len(CHART_COLOURS)] if len(points) <= 8 else accent)
            pdf.rect(x, base - h, bw, h, style="F")
            pdf.set_text_color(*MUTED)
            pdf.set_xy(x0 + i * slot, base - h - 5); pdf.cell(slot, 4, fmt(v), align="C")
            pdf.set_text_color(*INK)
            pdf.set_xy(x0 + i * slot, base + 1.5); pdf.cell(slot, 4, label[:18], align="C")
        pdf.set_y(y0 + height)
    elif kind == "camembert":
        total = sum(abs(v) for _, v in points) or 1
        d = height - 6
        start = 90.0
        for i, (label, v) in enumerate(points):
            sweep = 360 * abs(v) / total
            pdf.set_fill_color(*CHART_COLOURS[i % len(CHART_COLOURS)])
            pdf.set_draw_color(255, 255, 255)
            if sweep >= 359.9:
                pdf.ellipse(x0, y0, d, d, style="F")
            elif sweep > 0.05:
                pdf.solid_arc(x0, y0, d, start, start + sweep, clockwise=False, style="F")
            start += sweep
        lx = x0 + d + 10
        for i, (label, v) in enumerate(points):
            y = y0 + 4 + i * 7
            pdf.set_fill_color(*CHART_COLOURS[i % len(CHART_COLOURS)])
            pdf.rect(lx, y + 1.2, 4, 4, style="F", round_corners=True, corner_radius=0.8)
            pdf.set_xy(lx + 6, y); pdf.set_text_color(*INK)
            pdf.cell(width - d - 16, 6.5, f"{label} — {fmt(v)} ({round(100 * abs(v) / total)} %)")
        pdf.set_y(y0 + max(height, 7 * len(points) + 8))
    else:  # courbe
        base = y0 + height - 10
        top = y0 + 4
        low = min(0.0, min(v for _, v in points))
        span = (max(v for _, v in points) - low) or 1
        pdf.set_draw_color(*LINE); pdf.set_line_width(0.2)
        pdf.line(x0, base, x0 + width, base)
        step = width / max(1, len(points) - 1) if len(points) > 1 else 0
        pts = [(x0 + i * step if len(points) > 1 else x0 + width / 2, base - (v - low) / span * (base - top))
               for i, (_, v) in enumerate(points)]
        pdf.set_draw_color(*accent); pdf.set_line_width(0.8)
        if len(pts) > 1:
            pdf.polyline(pts)
        pdf.set_fill_color(*accent)
        every = max(1, len(points) // 8)
        for i, ((label, v), (x, y)) in enumerate(zip(points, pts)):
            pdf.ellipse(x - 1.2, y - 1.2, 2.4, 2.4, style="F")
            if i % every == 0 or i == len(points) - 1:
                pdf.set_text_color(*MUTED); pdf.set_xy(x - 12, y - 6); pdf.cell(24, 4, fmt(v), align="C")
                pdf.set_text_color(*INK); pdf.set_xy(x - 12, base + 1.5); pdf.cell(24, 4, label[:14], align="C")
        pdf.set_line_width(0.2)
        pdf.set_y(y0 + height)
    pdf.ln(5)
