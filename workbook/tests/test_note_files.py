"""Files a note can be made from, and the reply of the note summariser (no database, no model)."""
import io
import zipfile

import pytest

from workbook.service import (WorkbookError, docx_text, file_kind, grade_note_quiz, parse_note_quiz, parse_summary,
                              pdf_layers)


def docx(text: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:body>{text}</w:body></w:document>")
    return b.getvalue()


@pytest.mark.parametrize("name,data,kind,ctype", [
    ("a.PNG", b"\x89PNG\r\n\x1a\n....", "image", "image/png"),
    ("a.jpg", b"\xff\xd8\xff....", "image", "image/jpeg"),
    ("a.webp", b"RIFF0000WEBPVP8 ", "image", "image/webp"),
    ("a.mp4", b"\x00\x00\x00\x18ftypmp42", "video", "video/mp4"),
    ("a.mov", b"\x00\x00\x00\x14ftypqt  ", "video", "video/quicktime"),
    ("a.webm", b"\x1a\x45\xdf\xa3....", "video", "video/webm"),
    ("a.doc", b"\xd0\xcf\x11\xe0....", "word", "application/msword"),
])
def test_file_kind(name, data, kind, ctype):
    assert file_kind(name, data) == (kind, ctype)


def test_docx_is_word():
    assert file_kind("n.docx", docx(""))[0] == "word"


@pytest.mark.parametrize("name,data", [
    ("a.png", b"<svg onload=alert(1)>"),   # the content does not match the name
    ("a.svg", b"<svg></svg>"),
    ("a.html", b"<html></html>"),
    ("a.docx", b"PK\x03\x04 not a zip"),
    ("noextension", b"\x89PNG\r\n\x1a\n"),
])
def test_file_kind_refuses(name, data):
    with pytest.raises(WorkbookError):
        file_kind(name, data)


def test_docx_text_keeps_paragraphs():
    xml = "<w:p><w:r><w:t>Mass balance</w:t></w:r></w:p><w:p><w:r><w:t>in &amp; out</w:t></w:r></w:p>"
    assert docx_text(docx(xml)) == "Mass balance\nin & out"


def test_parse_summary_keeps_only_asked_notes_and_adds_titles():
    out = {"notes": [{"id": "n1", "points": ["One. ", "", "Two."]}, {"id": "other", "points": ["x"]}]}
    assert parse_summary(out, [{"note_id": "n1", "title": "T"}]) == [{"note_id": "n1", "title": "T", "points": ["One.", "Two."]}]


def test_parse_summary_without_points_is_an_error():
    with pytest.raises(WorkbookError):
        parse_summary({"notes": []}, [{"note_id": "n1", "title": "T"}])


def pdf(*pages: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox(page.rect + (40, 40, -40, -40), text)
    return doc.tobytes()


LONG = "The electric flux through a closed surface equals the enclosed charge divided by epsilon zero."


def test_a_pdf_is_a_note_file():
    assert file_kind("a.pdf", pdf(LONG)) == ("pdf", "application/pdf")


def test_pdf_with_its_own_text_needs_no_scanning():
    text, pages, text_pages = pdf_layers(pdf(LONG, LONG))
    assert (pages, text_pages) == (2, 2)
    assert text.count("electric flux") == 2


def test_pdf_with_a_scanned_page_is_still_to_be_read():
    text, pages, text_pages = pdf_layers(pdf(LONG, ""))
    assert (pages, text_pages) == (2, 1)
    assert "electric flux" in text


def test_damaged_pdf_is_refused():
    with pytest.raises(WorkbookError):
        pdf_layers(b"%PDF-1.4 nonsense")


def question(text="Q1", options=("a", "b", "c", "d"), correct=2):
    return {"question": text, "options": list(options), "correct": correct, "explanation": "why"}


def test_note_quiz_keeps_the_right_answer_when_options_are_reordered():
    got = parse_note_quiz({"questions": [question(f"Q{i}") for i in range(7)]})
    assert len(got) == 5
    assert all(q["options"][q["correct"]] == "c" for q in got)
    assert len({q["correct"] for q in got}) > 1


@pytest.mark.parametrize("bad", [
    question(options=("a", "b", "c")), question(options=("a", "a", "c", "d")), question(correct=4),
    question(correct="2"), question(correct=True), question(text=" "),
])
def test_note_quiz_drops_malformed_questions(bad):
    with pytest.raises(WorkbookError):
        parse_note_quiz({"questions": [bad]})


def test_note_quiz_grades_only_answered_questions():
    qs = [question("A", correct=0), question("B", correct=1), question("C", correct=3)]
    got = grade_note_quiz(qs, {"0": 0, "2": 1})
    assert got["score"] == 0.5
    assert [(r["n"], r["correct"], r["answer"]) for r in got["review"]] == [(0, True, "a"), (2, False, "d")]


@pytest.mark.parametrize("answers", [{}, {"0": 9}, {"0": "1"}, None])
def test_note_quiz_refuses_bad_answers(answers):
    with pytest.raises(WorkbookError):
        grade_note_quiz([question()], answers)
