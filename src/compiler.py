"""Document assembler & execution pipeline (spec 06).

The compiler contains no code path capable of emitting a table, a column,
a text box, a tab-aligned pair, or an image -- structurally, not by
convention. Every element is a top-level paragraph in a single body flow,
added in reading order. The only python-docx APIs used anywhere in this
module are Document(), add_paragraph(), add_run(), run.bold, run.italic,
paragraph style, and paragraph_format spacing.

Never imported or called here, and the ATS rule each would violate:
  - add_table              -- emits <w:tbl>; the single most common way a
                               "single-column" resume is actually a grid.
  - add_picture             -- an image is opaque to an ATS text parser.
  - add_section (columns)   -- a multi-column section parses non-linearly.
  - shapes / text boxes      -- content in a text box is often skipped
                               entirely by an ATS parser.
  - tab stops / WD_TAB_ALIGNMENT -- a tab-aligned pair (e.g. right-aligned
                               dates on the title line) is a column at
                               parse time even though it looks like one
                               line on screen. Dates go on their own line
                               instead (see compile_resume below).
"""

from docx import Document
from docx.shared import Inches, Pt

from src.nodes import _NUMERIC_EXPR_RE

_BULLET_SPACE_AFTER = Pt(2)
_HEADING_SPACE_BEFORE = Pt(6)
_HEADING_SPACE_AFTER = Pt(2)
_MARGIN = Inches(0.75)


def _add_bolded_runs(paragraph, text: str) -> None:
    """Split text into runs at each numeric-expression match and bold only
    those runs. Reuses spec 04's A2 pattern (_NUMERIC_EXPR_RE) rather than
    defining a second one -- the compiler must never bold something the
    validator never verified.
    """
    pos = 0
    for m in _NUMERIC_EXPR_RE.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        run = paragraph.add_run(m.group())
        run.bold = True
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def _tight(paragraph, space_after=0) -> None:
    """Compact spacing for a resume meant to read on 2 pages. Uses only
    the whitelisted paragraph_format.spacing lever -- never a tab stop, a
    table, or a font/margin change."""
    paragraph.paragraph_format.space_after = space_after


def _tight_heading(paragraph) -> None:
    paragraph.paragraph_format.space_before = _HEADING_SPACE_BEFORE
    paragraph.paragraph_format.space_after = _HEADING_SPACE_AFTER


def compile_resume(resume_json: dict, out_path: str) -> None:
    """tailored_resume_json -> a flat, single-column .docx. Renders
    exactly what it is given -- spec 04 already validated the content;
    this function never re-checks it, only lays it out.
    """
    doc = Document()

    section = doc.sections[0]
    section.top_margin = _MARGIN
    section.bottom_margin = _MARGIN
    section.left_margin = _MARGIN
    section.right_margin = _MARGIN

    contact = resume_json.get("contact", {}) or {}
    doc.add_paragraph(contact.get("name", ""), style="Title")

    contact_parts = [
        contact.get(k)
        for k in ("email", "phone", "location", "linkedin", "github")
        if contact.get(k)
    ]
    _tight(doc.add_paragraph(" | ".join(contact_parts)))

    _tight_heading(doc.add_paragraph("PROFESSIONAL SUMMARY", style="Heading 2"))
    _tight(doc.add_paragraph(resume_json.get("summary", "")))

    _tight_heading(doc.add_paragraph("WORK EXPERIENCE", style="Heading 2"))
    for entry in resume_json.get("experience", []):
        title_line = doc.add_paragraph()
        run = title_line.add_run(f"{entry.get('title', '')}, {entry.get('company', '')}")
        run.bold = True
        _tight(title_line)

        # Dates on their OWN line, never right-aligned/tab-stopped on the
        # title line -- the single most common way a "single-column"
        # resume is actually two columns at parse time (spec 06 S3).
        date_line = doc.add_paragraph()
        date_run = date_line.add_run(
            f"{entry.get('location', '')} | {entry.get('start_date', '')} - {entry.get('end_date', '')}"
        )
        date_run.italic = True
        _tight(date_line)

        for bullet in entry.get("bullets", []):
            if not isinstance(bullet, str):
                continue
            p = doc.add_paragraph(style="List Bullet")
            _add_bolded_runs(p, bullet)
            _tight(p, _BULLET_SPACE_AFTER)

    skills = [s for s in resume_json.get("skills", []) if isinstance(s, str)]
    if skills:
        _tight_heading(doc.add_paragraph("SKILLS", style="Heading 2"))
        # tailored_resume_json's skills is spec 03's flat list (not
        # master's categorized dict), so this renders as one paragraph
        # rather than one line per category -- a documented adaptation of
        # spec 06's illustration to the actual upstream data shape.
        _tight(doc.add_paragraph(", ".join(skills)))

    degrees = resume_json.get("education", []) or []
    if degrees:
        _tight_heading(doc.add_paragraph("EDUCATION", style="Heading 2"))
        for degree in degrees:
            heading = " in ".join(p for p in (degree.get("type"), degree.get("major")) if p)
            _tight(doc.add_paragraph(f"{heading}, {degree.get('institution', '')} ({degree.get('date', '')})"))
            extras = []
            if degree.get("honors"):
                extras.append(degree["honors"])
            if degree.get("gpa"):
                extras.append(f"GPA {degree['gpa']}")
            if degree.get("advanced_coursework"):
                extras.append("Coursework: " + ", ".join(degree["advanced_coursework"]))
            if extras:
                _tight(doc.add_paragraph("; ".join(extras)))

    certifications = resume_json.get("certifications", []) or []
    if certifications:
        _tight_heading(doc.add_paragraph("CERTIFICATIONS", style="Heading 2"))
        for cert in certifications:
            _tight(doc.add_paragraph(f"{cert.get('title', '')}, {cert.get('issuer', '')} ({cert.get('date', '')})"))

    projects = resume_json.get("projects", []) or []
    if projects:
        _tight_heading(doc.add_paragraph("PROJECTS", style="Heading 2"))
        for project in projects:
            title_line = doc.add_paragraph()
            run = title_line.add_run(f"{project.get('title', '')} - {project.get('context', '')}")
            run.bold = True
            _tight(title_line)
            for bullet in project.get("bullet_points", []):
                if not isinstance(bullet, str):
                    continue
                p = doc.add_paragraph(style="List Bullet")
                _add_bolded_runs(p, bullet)
                _tight(p, _BULLET_SPACE_AFTER)

    doc.save(out_path)


def compile_cover_letter(letter_text: str, contact: dict, out_path: str) -> None:
    """tailored_cover_letter (plain text) -> a flat, single-column .docx.
    No bolding -- the letter is prose, not a metrics-scan surface.

    Agent 3's letter_text already includes its own header (name, contact
    line, date, recipient block) baked into the prose -- confirmed across
    every real generation in specs 03-05's testing. Rendering a second,
    separate contact block here (as spec 06's illustration alone would
    suggest) duplicates it. This function renders letter_text faithfully,
    as given (spec 06's own "re-validating/re-deriving content is out of
    scope" principle, applied to layout too); `contact` is accepted for
    signature compatibility with the spec but is not needed while Agent 3
    keeps including its own header.
    """
    doc = Document()

    for paragraph_text in letter_text.split("\n\n"):
        stripped = paragraph_text.strip()
        if stripped:
            doc.add_paragraph(stripped)

    doc.save(out_path)
