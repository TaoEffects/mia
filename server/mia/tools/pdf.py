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


def save_file(context, content, name, mime, text, file_id=None):
    """Store a file made for the person (PDF, spreadsheet) with its text for the next answers."""
    store = context.state.store
    file_id = file_id or new_id()
    target = files.folder(store) / context.user_id / file_id
    target.parent.mkdir(parents=True, exist_ok=True)
    # Track before storage: cancellation or a later failure must clean even an unclaimed result.
    context.document_files.append(file_id)
    try:
        target.write_bytes(content)
        if text is None:
            text, total = files.extract_text(target, mime)
        else:
            text, total = text[:files.DOCUMENT_CHARS], len(text)
        target.with_suffix(".txt").write_text(text, encoding="utf-8")
        if total > len(text):
            target.with_suffix(".cut").write_text(str(total), encoding="utf-8")
        store.add_file(id=file_id, user_id=context.user_id, name=name, kind="document", mime=mime, size=len(content))
    except BaseException:
        for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
            path.unlink(missing_ok=True)
        store.delete_document_files(context.user_id, [file_id])
        raise
    return {"id": file_id, "name": name, "kind": "document", "mime": mime}


def save_pdf(context, content, name, file_id=None):
    return save_file(context, content, name, "application/pdf", None, file_id)


def image_finder(context):
    """The person's own photos and drawings, found by (part of) their name: « ![…](samosas) »."""
    store = context.state.store
    with store.connect() as c:
        rows = c.execute("select id, user_id, name from files where user_id = ? and kind = 'photo' "
                         "order by created_at desc", (context.user_id,)).fetchall()

    def find(name: str):
        wanted = name.strip().lower()
        for test in (lambda n: n == wanted, lambda n: n.rsplit(".", 1)[0] == wanted, lambda n: wanted in n,
                     lambda n: all(w in n for w in wanted.split())):
            for row in rows:
                if wanted and test(row["name"].lower()):
                    return files.path_of(store, row)
        return None
    return find


async def create(context: Context, args: dict) -> Result:
    import asyncio
    from .mise_en_page import render_pdf
    settings = context.state.settings
    content = await asyncio.to_thread(
        render_pdf, args["titre"], args["contenu"], subtitle=args.get("sous_titre", ""),
        colour=args.get("couleur", "bleu"), cover=bool(args.get("page_de_garde")),
        landscape=args.get("orientation") == "paysage", font_dir=settings.pdf_font_dir,
        fallback=settings.pdf_fallback_font, image_of=image_finder(context))
    ref = save_pdf(context, content, readable_name(args["titre"]))
    return Result("PDF créé ; le document est sous la réponse." if context.lang == "fr" else
                  "PDFを作りました。回答の下からダウンロードできます。", files=[ref])


COLOUR_NAMES = ["bleu", "vert", "rouge", "orange", "violet", "rose", "or", "noir"]
SYNTAX = ("Mise en forme (Markdown simple) : « # », « ## », « ### » pour les titres ; **gras**, *italique* ; listes « - » "
          "ou « 1. » (deux espaces devant pour un sous-niveau, « - [ ] » / « - [x] » pour des cases) ; tableaux "
          "« | a | b | » avec une ligne « |---|---:| » sous l'en-tête, et des formules dans les cases (« =B2*C2 », "
          "« =ARRONDI(B2/3;2) » ; la ligne 1 est l'en-tête, la 1re donnée est en ligne 2, A la 1re colonne ; pour un total ou "
          "une moyenne de colonne écris simplement « =SOMME(B) » ou « =MOYENNE(B) » : toute la colonne au-dessus) "
          "calculées par le serveur : n'additionne jamais toi-même ; une ligne qui commence par « Total » est en gras ; "
          "encadrés « > [!info] », « > [!attention] », « > [!astuce] » ; « --- » pour une ligne ; « [saut de page] » ; "
          "graphiques : un bloc ```graphique avec en 1re ligne barres, colonnes, camembert ou courbe, puis "
          "« titre: … » et des lignes « libellé: valeur » ; photo de la personne : « ![légende](nom du fichier) ».")


TOOL = Tool(
    name="creer_pdf", feature="pdf",
    description="UNIQUEMENT lorsque la personne demande explicitement de créer ou télécharger un fichier PDF ou un document "
                "(ne JAMAIS appeler pour une simple question, explication, procédure ou dépannage : réponds directement "
                "dans le chat). Crée un document PDF mis en page (lettre, compte rendu, menu, fiche recette, planning, "
                "rapport avec tableaux calculés et graphiques…) et le donne à la personne sous la réponse. " + SYNTAX,
    parameters={"type": "object", "properties": {
        "titre": {"type": "string", "maxLength": 300, "description": "le titre du document, ex. « Menu de Noël »"},
        "contenu": {"type": "string", "maxLength": 60000, "description": "le document complet, en Markdown simple"},
        "sous_titre": {"type": "string", "maxLength": 300, "description": "une ligne sous le titre ; sinon vide"},
        "couleur": {"type": "string", "enum": COLOUR_NAMES, "description": "la couleur des titres et des tableaux"},
        "page_de_garde": {"type": "boolean", "description": "vrai pour une page de garde (rapport, dossier long)"},
        "orientation": {"type": "string", "enum": ["portrait", "paysage"],
                        "description": "paysage pour de grands tableaux"}},
        "required": ["titre", "contenu"]},
    budget=2, status="preparing_document", prompt="pdf", run=create, once_per_answer=True)
