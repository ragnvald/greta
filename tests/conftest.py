"""Tests never depend on the settings of the person running them."""
import pytest

from greta import config, instructions, lang, llm, pdf_text, pipeline


@pytest.fixture(autouse=True)
def _documents_in_english(monkeypatch):
    """Unless a test chooses another language, the documents are read as English — whatever
    `data/settings.json` on this computer says."""
    monkeypatch.setattr(lang, "_forced", "en")


@pytest.fixture(autouse=True)
def _scanned_pages_read_by_the_program(monkeypatch):
    """Unless a test chooses a model, scanned pages are read by the OCR program — whatever
    `data/settings.json` on this computer says."""
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: {"kind": "tesseract", "tag": "", "name": ""})
    monkeypatch.setattr(pdf_text, "_SEES", {})


@pytest.fixture(autouse=True)
def _instructions_in_the_standard_wording(monkeypatch, tmp_path):
    """Unless a test writes a wording of its own, the model is instructed in GRETA's standard
    words — whatever `data/instructions.json` on this computer says."""
    monkeypatch.setattr(instructions, "STORE", tmp_path / "instructions.json")
    monkeypatch.setitem(instructions._read, "stamp", None)


@pytest.fixture(autouse=True)
def _pieces_of_the_standard_size(monkeypatch):
    """Unless a test chooses another size, a piece of text is as long as GRETA makes it — whatever
    `data/settings.json` on this computer says. And what a text reads like is not remembered from
    one test to the next: the tests give the same file names other texts."""
    monkeypatch.setattr(config, "chunk_chars", lambda: config.DEFAULTS["llm"]["chunk_chars"])
    monkeypatch.setattr(pipeline, "_hints", {})


@pytest.fixture(autouse=True)
def _no_model_server_asked(monkeypatch):
    """A report asks the model server what it knows of its models; tests never ask a server."""
    monkeypatch.setattr(llm, "model_details", lambda settings, model: None)
