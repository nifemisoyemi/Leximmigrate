"""
portal/packet_guide.py — builds the "START HERE - How to file" PDF that sits
at the top of the filing packet ZIP (and can be downloaded on its own from the
Filing packet page).

The guide is personalized: it lists the exact files in this client's packet
and gives the filing instructions that match their situation:

  MODE_ATTORNEY  the firm files for them (Full Service)
  MODE_MAIL      they asked for a fee waiver, so they must file on paper
  MODE_ONLINE    everyone else: online steps first, paper steps as a backup

Audience: everyday people, not lawyers. Short sentences, one action per step.

Logo: there is no logo file yet, so the header draws the "LexImmigrate" name
in the brand colors. When a logo exists, save it as static/img/logo.png and
the header will use it automatically (see _draw_header).
"""

import io
from pathlib import Path
from xml.sax.saxutils import escape

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus.flowables import Flowable
from reportlab.platypus import (
    BaseDocTemplate, Frame, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle,
)

MODE_ATTORNEY = "attorney"
MODE_MAIL = "mail"
MODE_ONLINE = "online"

# Names used inside the ZIP. The numbers keep them in reading order.
GUIDE_FILENAME = "1. START HERE - How to file.pdf"
APPLICATION_FOLDER = "2. Application"
DOCUMENTS_FOLDER = "3. Documents"

LOGO_PATH = Path(settings.BASE_DIR) / "static" / "img" / "logo.png"

# Brand colors (same values as static/css/main.css).
INK = colors.HexColor("#12283B")
MUTED = colors.HexColor("#566673")
BRAND = colors.HexColor("#1C5A7C")
BRAND_DEEP = colors.HexColor("#123F58")
HONEY_DEEP = colors.HexColor("#B7791F")
HONEY_SOFT = colors.HexColor("#F7E7C6")
SKY = colors.HexColor("#E8F0F4")
LINE = colors.HexColor("#E7DECF")

BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=10.5, leading=15.5,
                      textColor=INK, alignment=TA_LEFT)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=9, leading=13, textColor=MUTED)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Times-Bold", fontSize=24,
                       leading=28, textColor=INK, spaceAfter=4)
SUBTITLE = ParagraphStyle("subtitle", parent=BODY, fontSize=10.5, textColor=MUTED, spaceAfter=14)
H2 = ParagraphStyle("h2", parent=BODY, fontName="Times-Bold", fontSize=15, leading=19,
                    textColor=BRAND_DEEP, spaceBefore=16, spaceAfter=8)
STEP_TITLE = ParagraphStyle("step_title", parent=BODY, fontName="Helvetica-Bold",
                            fontSize=11, leading=15, spaceAfter=2)
STEP_NUM = ParagraphStyle("step_num", parent=BODY, fontName="Times-Bold", fontSize=15,
                          leading=17, textColor=BRAND)
CELL_HEAD = ParagraphStyle("cell_head", parent=BODY, fontName="Helvetica-Bold", fontSize=9.5,
                           leading=13, textColor=BRAND_DEEP)

PAGE_W, PAGE_H = letter
MARGIN = 0.85 * inch
CONTENT_W = PAGE_W - 2 * MARGIN


# --- What is in the packet --------------------------------------------------

def safe_folder_name(name):
    """A category name that is safe to use as a folder name inside the ZIP."""
    return "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in name)[:60].strip()


def packet_entries(case):
    """Every file that goes in the packet, in reading order: forms first, then
    documents in checklist order. Used by BOTH the ZIP and this guide, so the
    guide's list always matches the folders the client actually sees."""
    from cases.models import Document  # local import: avoids a circular import

    docs = (case.documents.select_related("category")
            .exclude(status=Document.Status.REJECTED))
    docs = sorted(docs, key=lambda d: (not d.category.is_form, d.category.order, d.uploaded_at))
    entries = []
    for d in docs:
        top = APPLICATION_FOLDER if d.category.is_form else DOCUMENTS_FOLDER
        entries.append({
            "document": d,
            "top": top,
            "subfolder": safe_folder_name(d.category.name),
            "filename": d.original_filename,
            "path": f"{top}/{safe_folder_name(d.category.name)}/{d.original_filename}",
        })
    return entries


def filing_mode(case):
    if case.package.tier.includes_representation:
        return MODE_ATTORNEY
    if case.applicable_categories.filter(form_code="I-912").exists():
        return MODE_MAIL
    return MODE_ONLINE


# --- The instructions, in plain English -------------------------------------
# Each step is (short title, explanation). Keep one action per step.

UNZIP_STEP = (
    "Open your packet",
    "Your packet downloads as one ZIP file. On a Mac, double-click it. On Windows, "
    "right-click it and choose <b>Extract All</b>. You will get a folder with this "
    "guide, a folder called <b>%s</b>, and a folder called <b>%s</b>."
    % (APPLICATION_FOLDER, DOCUMENTS_FOLDER),
)

ONLINE_STEPS = [
    UNZIP_STEP,
    ("Sign in to your USCIS account",
     "Go to <b>my.uscis.gov</b>. Sign in, or create a free account if you do not have "
     "one. Use an email address you check often, because USCIS will send updates there."),
    ("Start Form N-400 online",
     "In your USCIS account, choose the option to file a form online and pick "
     "<b>Form N-400, Application for Naturalization</b>."),
    ("Type in your answers, using your draft as the answer key",
     "Open the N-400 draft in your <b>%s</b> folder and keep it next to you. The online "
     "form asks the same questions. Copy your answers over so they match your draft. "
     "You can save and come back later. You do not have to finish in one sitting."
     % APPLICATION_FOLDER),
    ("Upload your documents",
     "When USCIS asks for evidence, upload the files from your <b>%s</b> folder. Each "
     "folder inside it is named for what the document proves, so you can match it to "
     "what USCIS is asking for." % DOCUMENTS_FOLDER),
    ("Read everything one more time",
     "Before you submit, check that your name, date of birth, and A-Number are exactly "
     "the same as on your Green Card. Small typos cause delays."),
    ("Sign, pay USCIS, and submit",
     "Type your name to sign, then pay the filing fee to USCIS with a card or bank "
     "account. This fee goes to the government. It is separate from your LexImmigrate "
     "package. You can check the current fee at <b>uscis.gov/n-400</b>."),
    ("Save your receipt number",
     "After you submit, USCIS gives you a receipt number: 3 letters followed by 10 "
     "numbers. Write it down and keep it safe. You will use it to check on your case."),
    ("Come back to your LexImmigrate portal",
     "Mark the <b>File your application</b> step as complete. Your portal will show "
     "you what happens next."),
]


def _mail_steps(fee_waiver):
    steps = [
        UNZIP_STEP,
        ("Print your N-400 and sign it",
         "Print every page of the N-400 in your <b>%s</b> folder. Sign and date it in "
         "black ink where the form asks for your signature. USCIS sends back forms "
         "that are not signed." % APPLICATION_FOLDER),
    ]
    if fee_waiver:
        steps.append((
            "Print and sign your fee waiver request (Form I-912)",
            "Print Form I-912, sign it, and add the proof it asks for, such as proof of "
            "your income or of the public benefits you receive. The fee waiver must be "
            "mailed together with your N-400. It cannot be sent later."))
    else:
        steps.append((
            "Fill out a payment form",
            "USCIS takes payment by card or by bank account. To pay by card, fill out "
            "<b>Form G-1450</b>. To pay from a U.S. bank account, fill out "
            "<b>Form G-1650</b>. You only need one of them. Both are on the Forms page "
            "of your portal. You can check the current fee at <b>uscis.gov/n-400</b>."))
    steps += [
        ("Print a copy of every document",
         "Print each file in your <b>%s</b> folder. Send copies, not your original "
         "documents, unless USCIS asks for an original. If a document is not in "
         "English, include a full English translation, with a signed statement from "
         "the translator saying the translation is complete and accurate."
         % DOCUMENTS_FOLDER),
        ("Optional: ask for a text or email when your application arrives",
         "Fill out <b>Form G-1145</b> (on the Forms page of your portal). It is free. "
         "USCIS will text or email you when they receive your envelope."),
        ("Put everything in this order",
         ("Top of the stack: Form G-1145, if you are using it. Next: your signed Form "
          "I-912 and its proof. Next: your signed N-400. Last: your document copies, "
          "in the same order as your <b>%s</b> folder." % DOCUMENTS_FOLDER)
         if fee_waiver else
         ("Top of the stack: Form G-1145, if you are using it. Next: your payment form "
          "(G-1450 or G-1650). Next: your signed N-400. Last: your document copies, in "
          "the same order as your <b>%s</b> folder." % DOCUMENTS_FOLDER)),
        ("Make a copy of the whole stack for yourself",
         "Before you seal the envelope, copy or photograph every page. Keep it somewhere "
         "safe. You will want it at your interview."),
        ("Find the right mailing address",
         "Go to <b>uscis.gov/n-400</b> and open the section called <b>Where to File</b>. "
         "The address depends on the state you live in and on whether you use the post "
         "office (USPS) or a courier such as FedEx or UPS. Addresses change, so check "
         "on the day you mail it."),
        ("Mail it with tracking",
         "Use a mailing service that gives you a tracking number, and keep that number."),
        ("Watch for your receipt notice",
         "USCIS will mail you a receipt notice. It has your receipt number on it: "
         "3 letters followed by 10 numbers. Keep this notice."),
        ("Come back to your LexImmigrate portal",
         "Mark the <b>File your application</b> step as complete. Your portal will show "
         "you what happens next."),
    ]
    return steps


AFTER_FILING = [
    ("You get a receipt number.",
     "Use it to check your case any time at <b>egov.uscis.gov</b>."),
    ("You may get a fingerprint appointment.",
     "USCIS calls this a biometrics appointment. If they schedule one, bring the "
     "appointment notice and your Green Card."),
    ("You get an interview notice.",
     "Bring the notice, your Green Card, your passport, and the <b>original</b> of "
     "every document you sent a copy of."),
    ("If you move, tell USCIS right away.",
     "Notices are mailed to the address USCIS has for you. Change your address at "
     "<b>uscis.gov/addresschange</b>."),
]

COMMON_MISTAKES = [
    "Forgetting to sign the form. USCIS sends unsigned forms back.",
    "Leaving questions blank. If a question does not apply to you, follow the form's "
    "instructions for what to write.",
    "A name, date of birth, or A-Number that does not match your Green Card.",
    "Sending an old version of a form. Download forms from USCIS right before you use them.",
    "Mailing original documents when a copy was enough.",
]


# --- Drawing ------------------------------------------------------------------

def _draw_header(canvas, doc):
    canvas.saveState()
    top = PAGE_H - 0.55 * inch
    if LOGO_PATH.exists():
        canvas.drawImage(str(LOGO_PATH), MARGIN, top - 0.22 * inch, height=0.34 * inch,
                         width=1.8 * inch, preserveAspectRatio=True, anchor="sw", mask="auto")
    else:
        canvas.setFont("Times-Bold", 15)
        canvas.setFillColor(INK)
        canvas.drawString(MARGIN, top - 4, "Lex")
        lex_w = canvas.stringWidth("Lex", "Times-Bold", 15)
        canvas.setFillColor(HONEY_DEEP)
        canvas.drawString(MARGIN + lex_w, top - 4, "Immigrate")
    canvas.setFont("Helvetica", 8.5)
    canvas.setFillColor(MUTED)
    canvas.drawRightString(PAGE_W - MARGIN, top - 3, "Filing packet guide")
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.8)
    canvas.line(MARGIN, top - 14, PAGE_W - MARGIN, top - 14)

    # Footer
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(
        MARGIN, 0.5 * inch,
        "General filing instructions. If anything here is different from uscis.gov, follow USCIS.")
    canvas.drawRightString(PAGE_W - MARGIN, 0.5 * inch, "Page %d" % doc.page)
    canvas.restoreState()


def _callout(text, background=SKY, border=None):
    table = Table([[Paragraph(text, BODY)]], colWidths=[CONTENT_W])
    style = [
        ("BACKGROUND", (0, 0), (-1, -1), background),
        ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 11), ("BOTTOMPADDING", (0, 0), (-1, -1), 11),
    ]
    if border:
        style.append(("BOX", (0, 0), (-1, -1), 1, border))
    table.setStyle(TableStyle(style))
    return table


def _steps(steps):
    """Numbered steps: big number on the left, title + explanation on the right."""
    flow = []
    for number, (title, text) in enumerate(steps, start=1):
        row = Table(
            [[Paragraph(str(number), STEP_NUM),
              [Paragraph(title, STEP_TITLE), Paragraph(text, BODY)]]],
            colWidths=[0.42 * inch, CONTENT_W - 0.42 * inch],
        )
        row.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ]))
        flow.append(KeepTogether(row))
    return flow


class _Box(Flowable):
    """An empty checkbox square the client can tick with a pen."""
    size = 9

    def wrap(self, available_width, available_height):
        return self.size, self.size + 2

    def draw(self):
        self.canv.setStrokeColor(BRAND)
        self.canv.setLineWidth(1)
        self.canv.rect(0, 0, self.size, self.size)


def _checklist(items):
    rows = [[_Box(), Paragraph(item, BODY)] for item in items]
    table = Table(rows, colWidths=[0.32 * inch, CONTENT_W - 0.32 * inch])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def _contents_table(entries):
    rows = [[Paragraph("Folder", CELL_HEAD), Paragraph("What it is", CELL_HEAD),
             Paragraph("Files", CELL_HEAD)]]
    grouped = []
    for entry in entries:
        key = (entry["top"], entry["subfolder"])
        if not grouped or grouped[-1][0] != key:
            grouped.append((key, entry["document"].category, []))
        grouped[-1][2].append(entry["filename"])
    for (top, subfolder), category, filenames in grouped:
        rows.append([
            Paragraph(escape(top), BODY),
            Paragraph(escape(category.name), BODY),
            Paragraph("<br/>".join(escape(name) for name in filenames), SMALL),
        ])
    table = Table(rows, colWidths=[1.25 * inch, 2.75 * inch, CONTENT_W - 4.0 * inch],
                  repeatRows=1)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), SKY),
        ("LINEBELOW", (0, 0), (-1, -1), 0.6, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return table


# --- Public entry point -----------------------------------------------------------

def build_guide_pdf(case, entries=None):
    """Return the filing guide for this case as PDF bytes."""
    entries = packet_entries(case) if entries is None else entries
    mode = filing_mode(case)
    client = case.client
    client_name = (client.get_full_name() or client.email or "").strip()
    today = timezone.localdate().strftime("%B %d, %Y").replace(" 0", " ")

    story = []
    story.append(Paragraph(
        "Your filing packet" if mode == MODE_ATTORNEY
        else "How to file your citizenship application", TITLE))
    story.append(Paragraph(
        "Prepared for %s on %s" % (escape(client_name), today) if client_name
        else "Prepared on %s" % today, SUBTITLE))

    # 1. The short version
    if mode == MODE_ATTORNEY:
        story.append(_callout(
            "<b>You do not need to send anything to the government.</b> Your attorney "
            "files your application for you. This packet is your copy of what is being "
            "filed. Keep it for your records.", SKY))
    elif mode == MODE_MAIL:
        story.append(_callout(
            "<b>The short version:</b> you are asking for a fee waiver, so you must "
            "file <b>by mail</b>, not online. You will print and sign your forms, add "
            "copies of your documents, and mail one envelope to USCIS. The steps below "
            "walk you through it.", HONEY_SOFT, HONEY_DEEP))
    else:
        story.append(_callout(
            "<b>The short version:</b> most people file <b>online</b>. You will sign in "
            "to a free USCIS account, type in the answers from your N-400 draft, upload "
            "your documents, and pay the government's filing fee. The steps below walk "
            "you through it. If you would rather file by mail, those steps are in this "
            "guide too.", HONEY_SOFT, HONEY_DEEP))

    # 2. What is in the packet
    story.append(Paragraph("What is in your packet", H2))
    story.append(Paragraph(
        "Your packet has this guide and two folders. <b>%s</b> holds your application "
        "form and any extra forms. <b>%s</b> holds the documents that support your "
        "application, sorted by what each one proves."
        % (APPLICATION_FOLDER, DOCUMENTS_FOLDER), BODY))
    story.append(Spacer(1, 8))
    if entries:
        story.append(_contents_table(entries))
    else:
        story.append(Paragraph("No files have been uploaded to this packet yet.", SMALL))

    # 3. How to file
    if mode == MODE_ATTORNEY:
        story.append(Paragraph("What happens next", H2))
    elif mode == MODE_MAIL:
        story.append(Paragraph("How to file by mail", H2))
        story += _steps(_mail_steps(fee_waiver=True))
    else:
        story.append(Paragraph("How to file online", H2))
        story += _steps(ONLINE_STEPS)
        story.append(Paragraph("If you file by mail instead", H2))
        story.append(_callout(
            "You <b>must</b> file by mail if you are asking USCIS for a fee waiver or a "
            "reduced fee. Otherwise, mail is simply your choice.", SKY))
        story.append(Spacer(1, 10))
        story += _steps(_mail_steps(fee_waiver=False))

    # 4. Final check (people who file themselves)
    if mode != MODE_ATTORNEY:
        story.append(Paragraph("Before you submit: a final check", H2))
        checks = [
            "My name, date of birth, and A-Number match my Green Card exactly.",
            "I answered every question on the N-400.",
            "I signed the N-400." if mode == MODE_MAIL else
            "I signed the N-400 (typed my name online, or signed in ink on paper).",
            "Every document in my packet is included.",
            "I kept a copy of everything for myself.",
        ]
        if mode == MODE_MAIL:
            checks.insert(3, "I signed Form I-912 and added the proof it asks for.")
        story.append(_checklist(checks))

    # 5. After filing
    if mode != MODE_ATTORNEY:
        story.append(Paragraph("After you file", H2))
    after = AFTER_FILING
    if mode == MODE_ATTORNEY:
        after = [
            ("Your attorney files your application.",
             "Your portal will show the <b>File your application</b> step as complete "
             "once it has been sent."),
        ] + AFTER_FILING[1:]
    for title, text in after:
        story.append(Paragraph("<b>%s</b> %s" % (title, text), BODY))
        story.append(Spacer(1, 6))

    # 6. Common mistakes
    if mode != MODE_ATTORNEY:
        story.append(Paragraph("Common mistakes to avoid", H2))
        for item in COMMON_MISTAKES:
            story.append(Paragraph("&bull;&nbsp; " + item, BODY))
            story.append(Spacer(1, 3))

    story.append(Spacer(1, 14))
    story.append(_callout(
        "<b>Questions?</b> Log in to your LexImmigrate portal and open <b>Get Help</b>.", SKY))

    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=1.0 * inch, bottomMargin=0.85 * inch,
        title="How to file your citizenship application", author="LexImmigrate",
    )
    frame = Frame(MARGIN, 0.85 * inch, CONTENT_W, PAGE_H - 1.85 * inch,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="guide", frames=[frame], onPage=_draw_header)])
    doc.build(story)
    return buffer.getvalue()
