"""The PDF receipt attached to the receipt email. Built with reportlab, the
same library as the filing guide. Returns bytes, or None if it cannot be
built (the email is still sent without it)."""

import io
import logging
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

NAVY = (0x0B / 255, 0x24 / 255, 0x3F / 255)
GOLD = (0xB6 / 255, 0x98 / 255, 0x5B / 255)
GREY = (0.36, 0.42, 0.47)


def receipt_number(payment):
    return f"LX-{payment.pk:06d}"


def build_receipt_pdf(payment):
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.units import inch
        from reportlab.pdfgen import canvas

        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=letter)
        width, height = letter
        left, right = inch, width - inch
        y = height - inch

        logo = Path(settings.BASE_DIR) / "static" / "img" / "logo.png"
        if logo.exists():
            c.drawImage(str(logo), left, y - 30, height=34, width=200,
                        preserveAspectRatio=True, anchor="sw", mask="auto")
        else:
            c.setFillColorRGB(*NAVY)
            c.setFont("Helvetica-Bold", 18)
            c.drawString(left, y - 18, "LexImmigrate")
        c.setFillColorRGB(*GREY)
        c.setFont("Helvetica", 10)
        c.drawRightString(right, y - 6, "RECEIPT")
        c.setFillColorRGB(*NAVY)
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(right, y - 22, receipt_number(payment))

        y -= 62
        c.setStrokeColorRGB(*GOLD)
        c.setLineWidth(1.2)
        c.line(left, y, right, y)

        def pair(label, value, x, top):
            c.setFillColorRGB(*GREY)
            c.setFont("Helvetica", 9)
            c.drawString(x, top, label.upper())
            c.setFillColorRGB(*NAVY)
            c.setFont("Helvetica", 11.5)
            c.drawString(x, top - 16, value)

        user = payment.user
        name = (f"{user.first_name} {user.last_name}").strip() or user.email
        from django.utils import timezone
        paid = (timezone.localtime(payment.paid_at).strftime("%B %-d, %Y")
                if payment.paid_at else "")
        y -= 30
        pair("Paid by", name, left, y)
        pair("Date paid", paid, left + 3.4 * inch, y)
        y -= 46
        pair("Email", user.email, left, y)
        pair("Payment method", "Card, through Stripe", left + 3.4 * inch, y)

        y -= 56
        c.setStrokeColorRGB(0.85, 0.87, 0.89)
        c.setLineWidth(0.8)
        c.line(left, y, right, y)
        y -= 20
        c.setFillColorRGB(*GREY)
        c.setFont("Helvetica", 9)
        c.drawString(left, y, "DESCRIPTION")
        c.drawRightString(right, y, "AMOUNT")
        y -= 24
        package = payment.package
        if payment.upgrade_for_id:
            description = f"Upgrade to {package.tier.name}"
        else:
            description = f"{package.tier.name} package"
        c.setFillColorRGB(*NAVY)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(left, y, description)
        c.drawRightString(right, y, payment.amount_display)
        y -= 16
        c.setFillColorRGB(*GREY)
        c.setFont("Helvetica", 10.5)
        c.drawString(left, y, package.application_type.display_name)
        for option in payment.options.all():
            y -= 14
            c.drawString(left + 10, y, f"- {option.name}")

        y -= 26
        c.setStrokeColorRGB(0.85, 0.87, 0.89)
        c.line(left, y, right, y)
        y -= 26
        c.setFillColorRGB(*NAVY)
        c.setFont("Helvetica-Bold", 13)
        c.drawString(left, y, "Total paid")
        c.drawRightString(right, y, payment.amount_display)

        y -= 60
        c.setFillColorRGB(*GREY)
        c.setFont("Helvetica", 9.5)
        for line in (
            "This payment is non-refundable.",
            "Government filing fees are not included. They are paid directly to the government.",
            "Questions about this receipt? Write to info@leximmigrate.com.",
        ):
            c.drawString(left, y, line)
            y -= 14

        c.setFont("Helvetica", 8.5)
        c.drawString(left, 0.7 * inch, "LexImmigrate")
        c.showPage()
        c.save()
        return buffer.getvalue()
    except Exception:
        logger.exception("Could not build the receipt PDF for payment %s", getattr(payment, "pk", None))
        return None
