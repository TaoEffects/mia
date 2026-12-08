"""Private invoices: calculations and layout ported unchanged from devis_pdf.py."""
import fcntl
import json
import os
import re
import tempfile
import time
from datetime import date
from pathlib import Path

from ..db import new_id
from .base import Context, Result, Tool
from .pdf import setup_fonts, save_pdf, readable_name

# Fictional fallback only. Real issuer details belong in a private JSON file, outside the export.
FOOTER = ["Atelier Exemple · entreprise fictive", "Coordonnées à configurer avant tout usage réel"]


def footer_lines(path: Path | None) -> list[str]:
    if path is None or not path.exists():  # no private file (tests, GitHub copy): the fictional footer
        return FOOTER
    lines = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(lines, list) or not lines or not all(isinstance(line, str) for line in lines):
        raise ValueError("le pied de page privé doit être une liste JSON non vide de textes")
    return lines


UNITS = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix",
         "onze", "douze", "treize", "quatorze", "quinze", "seize"]
TENS = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _below_100(n: int) -> str:
    if n <= 16:
        return UNITS[n]
    if n < 20:
        return "dix-" + UNITS[n - 10]
    t, u = divmod(n, 10)
    if t in (7, 9):  # soixante-dix..., quatre-vingt-dix...
        base = "soixante" if t == 7 else "quatre-vingt"
        if t == 7 and u == 1:
            return "soixante et onze"
        return base + "-" + _below_100(10 + u)
    if t == 8:
        return "quatre-vingts" if u == 0 else "quatre-vingt-" + UNITS[u]
    if u == 0:
        return TENS[t]
    if u == 1:
        return TENS[t] + " et un"
    return TENS[t] + "-" + UNITS[u]


def _below_1000(n: int) -> str:
    h, r = divmod(n, 100)
    if h == 0:
        return _below_100(r)
    head = "cent" if h == 1 else UNITS[h] + " cent"
    if r == 0:
        return head + ("s" if h > 1 else "")
    return head + " " + _below_100(r)


def en_lettres(n: int) -> str:
    """French words for 0 <= n < 1 000 000 000 (traditional spelling)."""
    if n == 0:
        return "zéro"
    parts = []
    millions, rest = divmod(n, 1_000_000)
    thousands, units = divmod(rest, 1000)
    if millions:
        parts.append(_below_1000(millions) + (" million" if millions == 1 else " millions"))
    if thousands:
        # "cent" and "quatre-vingts" lose their s before "mille"
        t = _below_1000(thousands)
        if t.endswith("cents") or t.endswith("vingts"):
            t = t[:-1]
        parts.append("mille" if thousands == 1 else t + " mille")
    if units:
        parts.append(_below_1000(units))
    return " ".join(parts)


def montant_en_lettres(cents: int) -> str:
    euros, c = divmod(cents, 100)
    text = en_lettres(euros) + (" euro" if euros == 1 else " euros")
    if c:
        text += " et " + en_lettres(c) + (" centime" if c == 1 else " centimes")
    return text[0].upper() + text[1:]


def _number(text: str) -> float:
    cleaned = re.sub(r"[^\d,.\-]", "", text).replace(",", ".")
    if not cleaned:
        raise ValueError(f"nombre illisible : {text!r}")
    return float(cleaned)


def _money(cents: int) -> str:
    euros, c = divmod(cents, 100)
    s = f"{euros:,}".replace(",", " ")
    return f"{s},{c:02d} €" if c else f"{s} €"


# "60 repas à 11 euros", "3 frais de déplacement à 20 € : 60 euros" (any written total is ignored)
NATURAL = re.compile(
    r"^\s*(\d+(?:[.,]\d+)?)\s+(.+?)\s+(?:à|a|x|×|@|de)\s*(\d+(?:[.,]\d+)?)\s*(?:€|eur(?:o|os)?)?\b.*$",
    re.IGNORECASE,
)


def parse_lines(lignes: str) -> list[tuple[float, str, int, int]]:
    """One item per line, 'quantité | désignation | prix unitaire' or '60 repas à 11 euros'.

    Returns (qty, label, unit_cents, total_cents); totals are always recomputed here.
    """
    items = []
    # Some models (Gemma 4) send an escaped "\n" instead of a real newline.
    lignes = lignes.replace("\\n", "\n")
    for raw in re.split(r"\n|;| / ", lignes):
        if not raw.strip():
            continue
        cells = [c.strip() for c in raw.split("|")]
        if len(cells) == 3 and re.fullmatch(r"\d+(?:[.,]\d+)?", cells[0]):
            items.append((_number(cells[0]), cells[1], _number(cells[2])))
            continue
        # Natural phrasing, possibly several items separated by "|"
        for part in cells:
            if not part:
                continue
            m = NATURAL.match(part)
            if not m:
                raise ValueError(f"ligne illisible (écris « quantité | désignation | prix unitaire ») : {part!r}")
            items.append((_number(m.group(1)), m.group(2).strip(), _number(m.group(3))))
    rows = []
    for qty, label, unit in items:
        unit_cents = round(unit * 100)
        rows.append((qty, label[:1].upper() + label[1:], unit_cents, round(qty * unit_cents)))
    if not rows:
        raise ValueError("aucune ligne")
    return rows


def attribuer_numero(kind: str, client: str, total: int, file_id: str, name: str, registre=None) -> str:
    """Next number for this kind and year (F2026-001, D2026-001).

    Redoing a document for the same client the same day, before it was sent, keeps its number,
    so corrections do not leave gaps in the invoice sequence.
    """
    REGISTRE = str(registre or "data/factures/registre.json")
    os.makedirs(os.path.dirname(REGISTRE), exist_ok=True)
    with open(REGISTRE + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(REGISTRE, encoding="utf-8") as source:
                entries = json.load(source)
        except (FileNotFoundError, ValueError):
            entries = []
        prefix = ("F" if kind == "FACTURE" else "D") + str(date.today().year) + "-"
        same_kind = [e for e in entries if e["numero"].startswith(prefix)]
        last = same_kind[-1] if same_kind else None
        if (last and not last.get("envoye") and last["client"].lower() == client.lower()
                and last["date"] == date.today().isoformat()):
            numero = last["numero"]
            entries.remove(last)
        else:
            numero = f"{prefix}{len(same_kind) + 1:03d}"
        entries.append({"numero": numero, "client": client, "total": total, "date": date.today().isoformat(),
                        "file_id": file_id, "fichier": name, "envoye": False, "cree": int(time.time())})
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(REGISTRE), prefix="registre-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=1)
            os.replace(tmp, REGISTRE)
        finally:
            Path(tmp).unlink(missing_ok=True)
    return numero


def build_pdf(type_document: str, client: str, periode: str, rows, day: str, numero: str = "", *, logo=None, font_dir=None,
              fallback=None, footer=None) -> tuple[bytes, int]:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=30)
    font = setup_fonts(pdf, font_dir, fallback)
    pdf.add_page()
    if logo and Path(logo).is_file():
        pdf.image(str(logo), x=15, y=12, w=80)
    pdf.set_font(font, "", 11)
    pdf.set_xy(130, 15)
    pdf.cell(65, 8, day, align="R")

    pdf.set_y(70)
    pdf.set_font(font, "B", 22)
    pdf.cell(0, 12, f"{type_document} N° {numero}" if numero else type_document, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font(font, "B", 12)
    pdf.multi_cell(0, 7, client, align="C", new_x="LMARGIN", new_y="NEXT")
    if periode:
        pdf.set_font(font, "", 11)
        pdf.multi_cell(0, 7, periode, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)

    widths = (85, 25, 35, 35)

    def header():
        pdf.set_font(font, "B", 10)
        pdf.set_fill_color(240, 232, 220)
        for w, head in zip(widths, ("Désignation", "Quantité", "Prix unitaire", "Total")):
            pdf.cell(w, 9, head, border=1, align="C", fill=True)
        pdf.ln()
        pdf.set_font(font, "", 10)

    header()
    total = 0
    line_h, pad = 5.5, 1.75
    for qty, label, unit, line_total in rows:
        total += line_total
        q = f"{qty:g}".replace(".", ",")
        # A long designation wraps inside its cell (long « Forfait goûter (…) » labels ran across other columns,
        # 14/11): the row is as tall as its text, and moves whole to the next page if it does not fit.
        lines = pdf.multi_cell(widths[0] - 2 * pad, line_h, label, align="L", dry_run=True, output="LINES")
        h = max(9, len(lines) * line_h + 2 * pad)
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()
            header()
        x, y = pdf.get_x(), pdf.get_y()
        pdf.rect(x, y, widths[0], h)
        pdf.set_xy(x + pad, y + (h - len(lines) * line_h) / 2)
        pdf.multi_cell(widths[0] - 2 * pad, line_h, label, align="L")
        pdf.set_xy(x + widths[0], y)
        pdf.cell(widths[1], h, q, border=1, align="C")
        pdf.cell(widths[2], h, _money(unit), border=1, align="R")
        pdf.cell(widths[3], h, _money(line_total), border=1, align="R")
        pdf.set_xy(x, y + h)
    pdf.set_font(font, "B", 11)
    pdf.cell(sum(widths[:3]), 10, "Total", border=1, align="R")
    pdf.cell(widths[3], 10, _money(total), border=1, align="R")
    pdf.ln(14)
    pdf.set_font(font, "", 11)
    pdf.multi_cell(0, 7, montant_en_lettres(total), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.cell(0, 7, "TVA non applicable, art. 293 B du CGI", new_x="LMARGIN", new_y="NEXT")

    # The footer sits inside the bottom margin: stop auto page breaks or it lands on page 2.
    pdf.set_auto_page_break(False)
    pdf.set_y(-28)
    pdf.set_font(font, "", 8)
    pdf.set_text_color(110, 110, 110)
    for line in FOOTER if footer is None else footer:
        pdf.cell(0, 4.5, line, align="C", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output()), total


def document_date(value: str) -> str:
    today = date.today()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value.strip())
    if m:
        try:
            given = date(int(m[3]), int(m[2]), int(m[1]))
            if abs((given - today).days) <= 120:
                return value.strip()
        except ValueError:
            pass
    return f"{today.day}/{today.month}/{today.year}"


async def create(context: Context, args: dict) -> Result:
    kind = args["type_document"].upper()
    if kind not in ("DEVIS", "FACTURE"):
        return Result("Erreur : type_document doit être DEVIS ou FACTURE.")
    try:
        rows = parse_lines(args["lignes"])
    except ValueError as exc:
        return Result(f"Erreur : {exc}")
    client = args["client"].strip()
    today = date.today()
    periode = re.sub(r"\b(19\d\d|20\d\d)\b", lambda y: y[0] if int(y[0]) >= today.year - 1 else str(today.year),
                     args.get("periode", "").strip())
    if periode and periode.lower() in client.lower():
        periode = ""
    settings = context.state.settings
    footer = footer_lines(settings.pdf_footer_file)
    file_id = new_id()
    total = sum(r[3] for r in rows)
    # Preserve the legacy registry entry format; each edit holds the same inter-process lock.
    # One register per database (Claude, essai PS5 : Tao's instance and the tests' share data/, so a test invoice
    # took F2026-001 in the real register): data/factures/<base>/registre.json.
    registry = settings.factures_registre or settings.db_path.parent / "factures" / settings.db_path.stem / "registre.json"
    numero = attribuer_numero(kind, client, total, file_id, "", registry)
    name = readable_name(f"{kind.capitalize()} {numero} {client}")
    content, total = build_pdf(kind, client, periode, rows, document_date(args.get("date_document", "")), numero,
                               logo=settings.pdf_logo, font_dir=settings.pdf_font_dir, fallback=settings.pdf_fallback_font, footer=footer)
    set_filename(registry, file_id, name)
    ref = save_pdf(context, content, name, file_id)
    return Result(f"PDF créé : {kind.lower()} n° {numero}. Total : {_money(total)} ({montant_en_lettres(total)}). "
                  "Le PDF est sous la réponse.", files=[ref])


def set_filename(registry, file_id, name):
    # Match the file id as well: another correction may have replaced this entry meanwhile.
    with open(str(registry) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(registry, encoding="utf-8") as source:
            entries = json.load(source)
        for entry in entries:
            if entry["file_id"] == file_id:
                entry["fichier"] = name
        fd, tmp = tempfile.mkstemp(dir=Path(registry).parent, prefix="registre-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(entries, target, ensure_ascii=False, indent=1)
            os.replace(tmp, registry)
        finally:
            Path(tmp).unlink(missing_ok=True)


TOOL = Tool(
    name="creer_document_pdf", feature="devis",
    # The old tool's descriptions (Claude's review: Sol's were too short to guide the model).
    description="Crée le PDF d'un devis ou d'une facture de la personne, rendu sous la réponse. Seuls type_document, "
                "client et lignes sont requis : le numéro (F/D), les totaux et le montant en lettres sont générés "
                "automatiquement par le serveur ; l'adresse postale du client n'est pas nécessaire et date_document "
                "prend la date du jour par défaut si omis. N'invente jamais les prix ou quantités manquants.",
    parameters={"type": "object", "properties": {
        "type_document": {"type": "string", "maxLength": 20, "description": "« DEVIS » ou « FACTURE »"},
        "client": {"type": "string", "maxLength": 500,
                   "description": "nom du client (et événement si connu), ex. « Association Exemple, Festival Exemple » ; l'adresse postale n'est pas demandée"},
        "lignes": {"type": "string", "maxLength": 16000,
                   "description": "une ligne par élément, au format « quantité | désignation | prix unitaire en euros », "
                                  "par exemple « 48 | Repas | 10 » puis « 2 | Frais de déplacement | 20 » sur la ligne "
                                  "suivante ; aucun total"},
        "periode": {"type": "string", "maxLength": 500,
                    "description": "facultatif : période ou date de la prestation, par exemple « Repas du 13 au 16 octobre 2026 »"},
        "date_document": {"type": "string", "maxLength": 30,
                          "description": "facultatif : date du document au format 3/10/2026 ; vide pour la date du jour"}},
        "required": ["type_document", "client", "lignes"]},  # periode optional, as in the old tool
    budget=2, status="preparing_invoice", prompt="devis", run=create, detail="type_document", once_per_answer=True)


PDF_TOOLS = ("creer_document_pdf", "creer_pdf", "creer_tableur")
_ACTION = re.compile(r"\b(?:re ?fais|refaire|refait|modifie|modifier|corrige|corriger|change|changer|rectifie|rectifier|"
                     r"regenere|genere|generer|cree|creer|fais|faire|sors|sortir|lance|remets|remettre|ajoute|ajouter|"
                     r"enleve|enlever|mets|mettre|nouveau|nouvelle)\b")
_COMPLAINT = re.compile(r"\bpas (?:un|de|le|en) pdf\b|\btexte brut\b|\bpas de fichier\b|\bpas de document\b")
_ACK_ONLY = re.compile(r"^\s*(?:parfait|merci(?:\s+beaucoup)?|super|nickel|top|ok|d['’ ]?accord|tres bien|c['’ ]?est bon|genial|impeccable)[\s!.,;?]*$", re.I)


def wants_pdf(branch) -> str | None:
    """The PDF tool this request needs, when the person clearly asks for a PDF, invoice or quote to be made or redone; else None.

    Then the answer is held back until a real file exists: previously the model answered « modifie le pdf » and
    « refais un pdf » with the PDF's text and « le nouveau PDF est sous la réponse », and no file."""
    from .mails import _normalized
    if not branch or branch[-1]["role"] != "user":
        return None
    text = _normalized(re.sub(r"[’']", " ", branch[-1]["content"]))  # « d’en faire » → « d en faire »
    if re.search(r"\bcomment\b", text):
        return None
    made = [f.get("tool") or ("creer_document_pdf" if re.match(r"(?:Devis|Facture)\b", f.get("name", "")) else "creer_pdf")
            for m in branch[:-1] if m["role"] == "assistant"
            for f in m.get("files", []) if f.get("kind") == "document"]
    pdf = re.search(r"\bpdf\b", text)
    invoice = re.search(r"\b(?:devis|facture)\b", text)
    paper = re.search(r"\b(?:pdf|devis|facture|document)\b", text)
    action = _ACTION.search(text) or (made and re.search(
        r"\b(?:en (?:re)?faire|en (?:re)?fais|refais en|fais en|un autre|une autre|un nouveau|encore un|plus gros|plus long)\b", text))
    again = made and re.search(r"\b(?:en (?:re)?faire|en (?:re)?fais|refais en|fais en|un autre|une autre|encore un)\b", text)
    if not ((pdf and action) or (invoice and action) or (made and paper and action) or (made and _COMPLAINT.search(text)) or again):
        return None
    if invoice:
        return "creer_document_pdf"
    if made:
        return made[-1]
    return "creer_pdf"


NOT_MADE = {"fr": "Je n'ai pas réussi à faire le PDF cette fois. Redis-moi ce qu'il doit contenir (client, lignes, dates) "
                  "et je le refais.",
            "ja": "今回はPDFを作れませんでした。内容（お客さま、項目、日付）をもう一度教えてください。作り直します。"}


_CLAIM = re.compile(r"\b(?:sous (?:la|ta|cette) reponse|ci dessous|juste en dessous|est pret|est prete|est la|t ai fait|j ai fait|"
                    r"j ai cree|j ai genere|c est fait|voila|voici)\b")
_PAPER = re.compile(r"\b(?:pdf|document|devis|facture|tableur|excel|xlsx)\b")


def claimed_pdf(said: str, branch, usable: set[str]) -> str | None:
    """The PDF tool to run when an answer says a PDF is ready although no tool made one (Tao, 15/11: « assez gros et
    stylé » had no « pdf » in it, the model answered « le pdf est sous la réponse » and there was none).
    Never triggers on a simple acknowledgement (« Parfait », « Merci ») when a PDF was already created on the previous turn."""
    from .mails import _normalized
    last_user = _normalized(re.sub(r"[’']", " ", branch[-1]["content"])) if branch and branch[-1].get("role") == "user" else ""
    if _ACK_ONLY.match(last_user):
        return None
    prev_assistant = next((m for m in reversed(branch[:-1]) if m.get("role") == "assistant"), None) if branch else None
    if prev_assistant and any(f.get("kind") == "document" for f in prev_assistant.get("files", [])):
        if not (_ACTION.search(last_user) or _COMPLAINT.search(last_user)):
            return None
    text = _normalized(re.sub(r"[’']", " ", said))
    if not (_PAPER.search(text) and _CLAIM.search(text)):
        return None
    made = [f.get("tool") or ("creer_document_pdf" if re.match(r"(?:Devis|Facture)\b", f.get("name", "")) else "creer_pdf")
            for m in branch if m["role"] == "assistant" for f in m.get("files", []) if f.get("kind") == "document"]
    if re.search(r"\b(?:tableur|excel|xlsx)\b", text):
        made = ["creer_tableur"]
    name = made[-1] if made and made[-1] in PDF_TOOLS else (
        "creer_document_pdf" if re.search(r"\b(?:devis|facture)\b", text) else "creer_pdf")
    return name if name in usable else None


MADE_SILENTLY = {"fr": "C'est fait : le PDF est sous la réponse.", "ja": "できました。PDFは回答の下にあります。"}
ALREADY_MADE = {"fr": "Ce PDF vient déjà d'être créé, il est sous la réponse : ne le refais pas.",
                "ja": "このPDFはもう作りました（回答の下）。作り直さないでください。"}
