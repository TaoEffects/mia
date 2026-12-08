"""Spreadsheets (Tao, 15/11: « même des tableurs »): the model writes Markdown tables with formulas, the person gets
a real .xlsx (Excel, Numbers, Google Sheets: the formulas stay live) and the same tables as a PDF to look at on the
phone. One sheet per table; « ## Nom » above a table names its sheet."""
import io
import re

from .base import Context, Result, Tool
from .mise_en_page import COLOURS, FUNCTIONS, Sheet, column_index, number, parse, plain, render_pdf
from .pdf import COLOUR_NAMES, image_finder, readable_name, save_file, save_pdf

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXCEL_NAMES = {"SUM": "SUM", "AVERAGE": "AVERAGE", "MIN": "MIN", "MAX": "MAX", "COUNT": "COUNT", "ROUND": "ROUND",
               "ABS": "ABS"}


def excel_formula(formula: str, rows: int) -> str:
    """`rows`: the last data row (1-based, as in Excel) a bare column stands for."""
    """« SOMME(B2:B5;C2) » → « SUM(B2:B5,C2) »; « MOYENNE(C) » (the column above) → « AVERAGE(C2:Cn) »."""
    def fn(m):
        return EXCEL_NAMES[FUNCTIONS[m[1].upper()]] + "("
    out = re.sub(r"(?<![A-Za-z_])([A-Za-zÉé]+)\(", lambda m: fn(m) if m[1].upper() in FUNCTIONS else m[0], formula)
    out = re.sub(r"(\d),(\d)", r"\1.\2", out).replace(";", ",").replace("×", "*").replace("÷", "/")
    # a bare column « (C) » or « C:C » means its values above this row
    out = re.sub(r"\(([A-Z]{1,2})\)", lambda m: f"({m[1]}2:{m[1]}{rows})", out)
    out = re.sub(r"\b([A-Z]{1,2}):([A-Z]{1,2})\b", lambda m: f"{m[1]}2:{m[2]}{rows}", out)
    return "=" + out


def tables_of(content: str) -> list[tuple[str, list[list[str]]]]:
    named, name = [], ""
    for block in parse(content):
        if block.kind in ("h1", "h2", "h3"):
            name = plain(block.text)
        elif block.kind == "table":
            named.append((name, block.items))
            name = ""
    return named


def sheet_name(name: str, index: int, used: set) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", name).strip()[:28] or f"Tableau {index}"
    out, n = base, 2
    while out.lower() in used:
        out, n = f"{base[:25]} {n}", n + 1
    used.add(out.lower())
    return out


def _cell_display_width(text: str) -> float:
    """Estimate Excel column width accounting for wide CJK characters and multi-line text."""
    import unicodedata
    best = 0.0
    for line in (text or "").splitlines() or [""]:
        w = 0.0
        for ch in line:
            w += 1.8 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.05
        if w > best:
            best = w
    return best


def build_xlsx(title: str, content: str, colour: str = "vert") -> tuple[bytes, str]:
    """(the workbook, its text for the next answers)."""
    import math
    import xlsxwriter
    accent = "#%02x%02x%02x" % COLOURS.get(colour, COLOURS["vert"])[0]
    tint = "#%02x%02x%02x" % COLOURS.get(colour, COLOURS["vert"])[1]
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    book.set_properties({"title": plain(title)})
    head = book.add_format({"bold": True, "font_color": "#ffffff", "bg_color": accent, "border": 0, "valign": "vcenter", "text_wrap": True})
    formats = {}

    def fmt(euro=False, bold=False, zebra=False, percent=False, decimals=True):
        key = (euro, bold, zebra, percent, decimals)
        if key not in formats:
            spec = {"bold": bold, "valign": "vcenter", "text_wrap": True}
            if zebra:
                spec["bg_color"] = tint
            if euro:
                spec["num_format"] = '#,##0.00 "€"'
            elif percent:
                spec["num_format"] = "0 %"
            elif decimals:
                spec["num_format"] = "#,##0.##"
            if bold:
                spec["top"] = 1
            formats[key] = book.add_format(spec)
        return formats[key]

    text, used = [], set()
    tables = tables_of(content)
    if not tables:
        raise ValueError("aucun tableau « | a | b | » dans le contenu")
    for index, (name, rows) in enumerate(tables, 1):
        ws = book.add_worksheet(sheet_name(name or (plain(title) if len(tables) == 1 else ""), index, used))
        sheet = Sheet(rows)
        # Header gets +5 padding to fit bold text + autofilter dropdown arrow cleanly.
        widths = [max(11.0, min(_cell_display_width(plain(h)) * 1.1 + 5.0, 55.0)) for h in rows[0]]
        for c, h in enumerate(rows[0]):
            ws.write_string(0, c, plain(h), head)
        text.append(f"[{ws.get_name()}]")
        text.append(" | ".join(plain(h) for h in rows[0]))
        row_texts = []
        for r in range(1, len(rows)):
            total = bool(re.match(r"\s*\**\s*(total|sous-total|somme|合計)", rows[r][0], re.I))
            zebra = r % 2 == 0 and not total
            line = []
            for c, cell in enumerate(sheet.rows[r]):
                euro = sheet.euro[c] if c < len(sheet.euro) else False
                percent = cell.strip().endswith("%")
                f = fmt(euro=euro, bold=total, zebra=zebra, percent=percent)
                if cell.startswith("="):
                    value = sheet.value(r, c)
                    cached = value if isinstance(value, (int, float)) else 0
                    ws.write_formula(r, c, excel_formula(cell[1:], sheet.column_end(r) + 1), f, cached)
                    shown = sheet.display(r, c)
                    needed = _cell_display_width(f"{cached:,.2f} €" if euro else shown) + 4.0
                else:
                    v = number(cell)
                    if v is not None:
                        ws.write_number(r, c, v, f)
                        shown = plain(cell)
                        needed = _cell_display_width(f"{v:,.2f} €" if euro else f"{v:,.2f}") + 4.0
                    else:
                        shown = plain(cell)
                        ws.write_string(r, c, shown, f)
                        needed = _cell_display_width(shown) + 3.5
                if total:
                    needed *= 1.08
                widths[c] = max(widths[c], min(needed, 55.0))
                line.append(shown)
            row_texts.append((r, line))
            text.append(" | ".join(line))
        for c, w in enumerate(widths):
            ws.set_column(c, c, round(max(w, 11.0), 1))
        header_lines = max(
            1,
            *(math.ceil(_cell_display_width(plain(h)) * 1.1 / max(widths[c] - 3.5, 8.0)) for c, h in enumerate(rows[0])),
        )
        ws.set_row(0, max(24, min(64, header_lines * 16 + 8)))
        for r, line in row_texts:
            max_lines = 1
            for c, cell_text in enumerate(line):
                col_w = max(widths[c] - 2.0, 9.0)
                est_lines = sum(max(1, math.ceil(_cell_display_width(seg) / col_w)) for seg in (cell_text.splitlines() or [""]))
                if est_lines > max_lines:
                    max_lines = est_lines
            ws.set_row(r, max(20, min(120, max_lines * 15 + 6)))
        ws.freeze_panes(1, 0)
        ws.autofilter(0, 0, len(rows) - 1, len(rows[0]) - 1)
        if len(rows[0]) > 5:
            ws.set_landscape()
        ws.fit_to_pages(1, 0)
        text.append("")
    book.close()
    return out.getvalue(), "\n".join(text)


async def create(context: Context, args: dict) -> Result:
    import asyncio
    settings = context.state.settings
    colour = args.get("couleur") or "vert"
    try:
        workbook, text = await asyncio.to_thread(build_xlsx, args["titre"], args["contenu"], colour)
    except ValueError as e:
        return Result(f"Erreur : {e}. Écris au moins un tableau Markdown.")
    preview = await asyncio.to_thread(
        render_pdf, args["titre"], args["contenu"], subtitle=args.get("sous_titre", ""), colour=colour,
        landscape=args.get("orientation") == "paysage", font_dir=settings.pdf_font_dir,
        fallback=settings.pdf_fallback_font, image_of=image_finder(context))
    name = readable_name(args["titre"])[:-4]
    sheet = save_file(context, workbook, name + ".xlsx", XLSX, text)
    pdf = save_pdf(context, preview, name + ".pdf")
    return Result("Tableur créé sous la réponse : le fichier .xlsx (formules actives, à ouvrir dans Excel, Numbers ou "
                  "Google Sheets) et le même en PDF pour le regarder. Valeurs calculées :\n" + text[:3000]
                  if context.lang == "fr" else "表計算ファイル（.xlsx）とPDFを回答の下に作りました。\n" + text[:3000],
                  files=[sheet, pdf])


TOOL = Tool(
    name="creer_tableur", feature="pdf",
    description="UNIQUEMENT lorsque la personne demande explicitement un fichier Excel ou un tableur à télécharger "
                "(jamais pour une simple question). Crée un tableur Excel (.xlsx) aux formules actives, plus le même en PDF : budget, devis détaillé, "
                "planning, suivi de dépenses, inventaire, notes… Écris un ou plusieurs tableaux Markdown "
                "« | a | b | » avec une ligne « |---|---:| » sous l'en-tête ; « ## Nom » juste au-dessus d'un tableau "
                "nomme sa feuille. Dans les cases : nombres (« 3,50 € », « 12 % ») et formules à la française "
                "(« =B2*C2 », « =ARRONDI(B2/3;2) », « =MAX(B2:B9) ») ; la ligne 1 est l'en-tête, la 1re donnée en ligne 2, "
                "A la 1re colonne ; pour un total ou une moyenne de colonne, écris « =SOMME(B) » ou « =MOYENNE(B) » "
                "(toute la colonne au-dessus), sans gras autour. Le serveur calcule tout : ne fais aucun calcul toi-même.",
    parameters={"type": "object", "properties": {
        "titre": {"type": "string", "maxLength": 300, "description": "le nom du fichier, ex. « Budget décembre »"},
        "contenu": {"type": "string", "maxLength": 60000, "description": "les tableaux en Markdown, avec du texte autour si besoin"},
        "sous_titre": {"type": "string", "maxLength": 300, "description": "une ligne sous le titre du PDF ; sinon vide"},
        "couleur": {"type": "string", "enum": COLOUR_NAMES, "description": "la couleur des en-têtes"},
        "orientation": {"type": "string", "enum": ["portrait", "paysage"], "description": "du PDF : paysage si large"}},
        "required": ["titre", "contenu"]},
    budget=2, status="preparing_document", prompt="pdf", run=create, once_per_answer=True)
