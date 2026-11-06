"""Plain text A4 documents and storage shared with invoices."""
import re
from pathlib import Path

from fpdf import FPDF

from .. import files
from ..db import new_id
from .base import Context, Result, Tool


def setup_fonts(pdf, font_dir=None, fallback=None):
    """DejaVu (the PS5's), with `fallback` (a font with Japanese, Droid Sans Fallback on the PS5) for the characters
    it lacks, so that documents in Japanese are written too (Claude's review). Without DejaVu: the fallback
    font alone, else a core font (French and the euro through Windows-1252)."""
    directory = Path(font_dir or "/usr/share/fonts/dejavu-sans-fonts")
    extra = Path(fallback) if fallback and Path(fallback).is_file() else None
    if all((directory / name).is_file() for name in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")):
        pdf.add_font("DejaVu", "", str(directory / "DejaVuSans.ttf"))
        pdf.add_font("DejaVu", "B", str(directory / "DejaVuSans-Bold.ttf"))
        if extra:
            pdf.add_font("Fallback", "", str(extra))
            pdf.set_fallback_fonts(["Fallback"], exact_match=False)
        return "DejaVu"
    if extra:
        pdf.add_font("Fallback", "", str(extra))
        pdf.add_font("Fallback", "B", str(extra))
        return "Fallback"
    pdf.core_fonts_encoding = "cp1252"
    return "Helvetica"


def readable_name(title):
    return (re.sub(r'[\x00-\x1f/\\:*?"<>|]', " ", title).strip()[:160] or "Document") + ".pdf"


def save_pdf(context, content, name, file_id=None):
    store = context.state.store
    file_id = file_id or new_id()
    target = files.folder(store) / context.user_id / file_id
    target.parent.mkdir(parents=True, exist_ok=True)
    # Track before storage: cancellation or a later failure must clean even an unclaimed result.
    context.document_files.append(file_id)
    try:
        target.write_bytes(content)
        text, total = files.extract_text(target, "application/pdf")
        target.with_suffix(".txt").write_text(text, encoding="utf-8")
        if total > len(text):
            target.with_suffix(".cut").write_text(str(total), encoding="utf-8")
        store.add_file(id=file_id, user_id=context.user_id, name=name, kind="document", mime="application/pdf", size=len(content))
    except BaseException:
        for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
            path.unlink(missing_ok=True)
        store.delete_document_files(context.user_id, [file_id])
        raise
    return {"id": file_id, "name": name, "kind": "document", "mime": "application/pdf"}


async def create(context: Context, args: dict) -> Result:
    pdf = FPDF(format="A4")
    font = setup_fonts(pdf, context.state.settings.pdf_font_dir, context.state.settings.pdf_fallback_font)
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_page()
    pdf.set_font(font, "B", 18)
    pdf.multi_cell(0, 10, args["titre"], new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    pdf.set_font(font, "", 11)
    for line in args["contenu"].splitlines():
        if not line.strip():
            pdf.ln(5)
        else:
            # No markup parser: even HTML and Markdown stay literal text.
            pdf.multi_cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")  # by word (a too long word is cut)
    ref = save_pdf(context, bytes(pdf.output()), readable_name(args["titre"]))
    return Result("PDF créé ; le document est sous la réponse." if context.lang == "fr" else
                  "PDFを作りました。回答の下からダウンロードできます。", files=[ref])


TOOL = Tool(
    name="creer_pdf", feature="pdf",
    description="Crée un document PDF simple (lettre, liste, compte rendu, attestation…) à partir de ton texte, et le "
                "donne à la personne sous la réponse, à télécharger. Le texte est écrit tel quel, sans mise en forme.",
    parameters={"type": "object", "properties": {
        "titre": {"type": "string", "maxLength": 300, "description": "le titre du document, ex. « Lettre de résiliation »"},
        "contenu": {"type": "string", "maxLength": 30000,
                    "description": "le texte complet, une ligne vide entre les paragraphes, « - » au début d'une "
                                   "ligne pour une liste"}},
        "required": ["titre", "contenu"]},
    budget=2, status="preparing_document", prompt="pdf", run=create)
