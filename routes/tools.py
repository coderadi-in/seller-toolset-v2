"""coderadi &bull; Tools routing for the project."""

# ? IMPORTS
from flask import Blueprint, render_template, request, send_file, abort
import pdfplumber
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from pypdf import PdfReader, PdfWriter
from io import BytesIO
from data import KEYWORDS
import re

# ! INITIALIZING TOOLS ROUTER
tools = Blueprint("tools", __name__, url_prefix="/tools")


# * FUNCTION TO FIND CROPPING POSITIONS
def find_crop_positions(
    pdf_bytes: bytes, keywords: list[str], fallback_ratio: float
) -> list[float]:
    """
    Detect Y crop positions for every page.

    :param pdf_bytes: PDF file data in bytes
    :type pdf_bytes: bytes
    :param keywords: Platform related keywords
    :type keywords: list[str]
    :param fallback_ratio: Cutout ratio if keywords aren't matched
    :type fallback_ratio: float
    :return: Returns a list of coordinates to crop for all pages
    :rtype: list[float]
    """
    crop_positions = []
    k1, k2 = [k.lower() for k in keywords]

    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(use_text_flow=True)
            crop_y = None

            for i, word in enumerate(words):
                text = word["text"].strip().lower()

                # MATCH FIRST KEYWORD
                if (text == k1) and (i + 1 < len(words)):
                    next_text = words[i + 1]["text"].strip().lower()

                    # MATCH SECOND KEYWORD
                    if next_text == k2:
                        plumber_bottom = word["top"]

                        # CONVERT TOP ORIGIN --> BOTTOM ORIGIN
                        crop_y = page.height - plumber_bottom
                        break

            # FALLBACK
            if crop_y is None:
                crop_y = page.height * fallback_ratio

            crop_positions.append(crop_y)

    return crop_positions

# * FUNCTION TO EXTRACT CODE&QTY FROM AMAZON INVOICES
def extract_amazon_items(pdf_bytes: bytes) -> list[dict]:
    '''
    Extract product_code + quantity from Amazon tax invoices.
    
    :param pdf_bytes: PDF file in bytes form
    :type pdf_bytes: bytes
    :return: Returns a list containing dictionaries of product code & qty.
    :rtype: list[dict]
    '''

    reader = PdfReader(BytesIO(pdf_bytes))
    results = []

    code_pattern = re.compile(r"\|\s*B0[A-Z0-9]+\s*\(\s*([^)]+?)\s*\)")
    qty_pattern = re.compile(r"₹[\d,.]+\s+(\d+)\s+₹")

    for idx, page in enumerate(reader.pages):
        text = page.extract_text() or ""

        # Skip non-tax pages (shipping labels)
        if "Tax Invoice" not in text:
            continue

        # product code
        code_match = code_pattern.search(text)
        code = code_match.group(1).strip() if code_match else None

        # quantity
        qty_match = qty_pattern.search(text)
        qty = int(qty_match.group(1)) if qty_match else 1

        if code:
            results.append({
                "page": idx,
                "code": code,
                "qty": qty,
            })

    return results

# * FUNCTION TO CREATE PAGE OVERLAY
def create_text_overlay(width, height, text, x=60, y=150):
    packet = BytesIO()

    c = canvas.Canvas(packet, pagesize=(width, height))

    c.setFont("Helvetica-Bold", 10)
    c.drawString(x, y, text)

    c.save()

    packet.seek(0)
    return packet

# * FUNCTION TO ADD DATA TO SHIPPING LABEL
def stamp_label_data(label_pdf_stream: BytesIO, items: list[dict]) -> BytesIO:
    label_pdf_stream.seek(0)  # IMPORTANT
    reader = PdfReader(label_pdf_stream)
    writer = PdfWriter()

    item_index = 0

    for page in reader.pages:

        # assume ONLY shipping pages here
        width = float(page.mediabox.width)
        height = float(page.mediabox.height)

        item = items[item_index]

        text = f"({item['code']}) (Qty: {item['qty']})"

        overlay_pdf = create_text_overlay(width, height, text)
        overlay_page = PdfReader(overlay_pdf).pages[0]

        page.merge_page(overlay_page)

        writer.add_page(page)

        item_index += 1

    out = BytesIO()
    writer.write(out)
    out.seek(0)

    return out

# * FUNCTION TO REMOVE A PAGE FROM PDF
def remove_pages_with_phrase(pdf_bytes: bytes, phrase: str) -> BytesIO:
    """
    Removes all pages from a PDF that contains a specific phrase

    :param pdf_bytes: Bytes data of PDF file
    :type pdf_bytes: bytes
    :param phrase: Phrase to match and remove
    :type phrase: str
    :return: Returns the Bytes data of splitted PDF
    :rtype: BytesIO
    """

    phrase = phrase.lower().strip()

    reader = PdfReader(BytesIO(pdf_bytes))
    writer = PdfWriter()

    with pdfplumber.open(BytesIO(pdf_bytes)) as plumber_pdf:
        for i, page in enumerate(plumber_pdf.pages):

            text = page.extract_text() or ""

            # normalize text
            normalized = " ".join(text.lower().split())

            # skip page if phrase exists
            if phrase in normalized:
                continue

            # otherwise keep page
            writer.add_page(reader.pages[i])

    output = BytesIO()
    writer.write(output)
    output.seek(0)

    return output


# * FUNCTION TO CROP A PDF
def crop_pdf_bytes(pdf_bytes: bytes, crop_positions: list[float]) -> BytesIO:
    """
    Crops a pdf from the given positions

    :param pdf_bytes: PDF data in bytes
    :type pdf_bytes: bytes
    :param crop_positions: A list of positions for cropping all pages
    :type crop_positions: list[float]
    :return: Returns bytes data of cropped PDF file
    :rtype: BytesIO
    """
    reader = PdfReader(BytesIO(pdf_bytes))
    writer = PdfWriter()

    for i, page in enumerate(reader.pages):
        y = crop_positions[i]

        page.cropbox.lower_left = (0, y)
        writer.add_page(page)

    output = BytesIO()
    writer.write(output)
    output.seek(0)

    return output


# & PDF CROPPER ROUTE
@tools.route("/pdf-cropper/")
def pdf_cropper():
    return render_template("pages/pdf_cropper.html")


# | PDF CROP HANDLER ROUTE
@tools.route("/pdf-cropper/crop", methods=["POST"])
def crop_pdf_route():
    # VALIDATION
    pdf_file = request.files.get("fileUpload")
    platform = request.form.get("platformSelect")

    if not pdf_file:
        abort(400, "Missing PDF file")

    if (not platform) or (platform not in KEYWORDS):
        abort(400, "Invalid platform")

    pdf_bytes = pdf_file.read()

    if not pdf_bytes:
        abort(400, "Empty file")

    config = KEYWORDS[platform]
    keywords = config["words"]
    fallback_ratio = config["cutout"]

    if platform != "amazon":
        # DETECT CROP LINES
        crop_positions = find_crop_positions(pdf_bytes, keywords, fallback_ratio)

        # APPLY CROP
        output = crop_pdf_bytes(pdf_bytes, crop_positions)

    else:
        items = extract_amazon_items(pdf_bytes=pdf_bytes)
        labels_pdf = remove_pages_with_phrase(pdf_bytes=pdf_bytes, phrase=keywords)
        output = stamp_label_data(labels_pdf, items)

    # RETURN FILE
    return send_file(
        output,
        as_attachment=True,
        download_name="cropped_label.pdf",
        mimetype="application/pdf",
    )


# & CR CALCULATOR ROUTE
@tools.route("/cr-calculator/")
def cr_calculator():
    return render_template("pages/cr_calculator.html")


# & PRICE CALCULATOR ROUTE
@tools.route("/price-calculator/")
def price_calculator():
    return render_template("pages/price_calculator.html")