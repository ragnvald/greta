"""The demonstration documents about Atlantia (greta/demo)."""
import hashlib
import subprocess

import pytest

from greta import config, demo, extract, lang, pdf_text


@pytest.fixture
def folder(monkeypatch, tmp_path):
    """An empty working folder of the test's own."""
    for name, sub in (("ROOT", ""), ("REGS_DIR", "regulations"), ("EIA_DIR", "eia"), ("DATA_DIR", "data"),
                      ("REPORTS_DIR", "reports"), ("CACHE_DIR", "data/cache")):
        monkeypatch.setattr(config, name, tmp_path / sub if sub else tmp_path)
    return tmp_path


def _pages(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [pdf_text._clean(page.get_text("text")) for page in doc]


def test_six_laws_and_three_reports_that_can_be_written_and_read(folder):
    assert [kind for kind, _ in demo.sources()] == ["regulation"] * 6 + ["eia"] * 3
    for _kind, source in demo.sources():
        source.read_text(encoding="utf-8").encode("cp1252")      # the standard fonts of a PDF have no other characters
    made = demo.add()
    assert len(made) == 9 and sorted(p.parent.name for p in made) == ["eia"] * 3 + ["regulations"] * 6
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]          # nothing left over from the making
    english = lang.get("en")
    for path in made:
        pages = _pages(path)
        whole = " ".join(pages)
        assert "(Atlantia)" in path.name and demo.HEADER in pages[-1] and "fictitious" in pages[0]
        assert lang.guess(whole, 20) == "en"
        if path.parent.name == "regulations":
            assert english.re_req.search(whole)
        else:
            chunks = pdf_text.chunk_pages(pages, language=english)
            assert all(len(english.re_commit.findall(c.text)) >= extract.COMMIT_MIN_HITS for c in chunks)
            assert extract.find_coordinates(pages, language=english)


def test_git_leaves_none_of_the_texts_out():
    """.gitignore leaves out documents and the folders they are kept in: a text of Atlantia in such
    a place would work here and be missing everywhere else."""
    repo = demo.SOURCE.parents[2]
    if not (repo / ".git").exists():
        pytest.skip("not a checkout")
    got = subprocess.run(["git", "-C", str(repo), "check-ignore", *map(str, (s for _, s in demo.sources()))],
                         capture_output=True, text=True)
    assert got.returncode == 1 and not got.stdout, got.stdout or got.stderr


def test_no_sentence_of_a_law_is_cut_by_a_page_break(folder):
    """A law of few pages keeps its running header in the text GRETA reads: it must not stand
    in the middle of a sentence, where it would spoil a quote."""
    for path in demo.add():
        if path.parent.name == "regulations":
            for page in _pages(path)[1:-1]:
                lines = [l for l in page.split("\n") if l.strip() and l != demo.HEADER and not l.strip().isdigit()]
                assert lines[-1].rstrip().endswith((".", ";")), (path.name, lines[-1])


def test_the_same_text_gives_the_same_file(folder, tmp_path):
    source = demo.sources()[0][1]
    first, again = tmp_path / "first.pdf", tmp_path / "again.pdf"
    demo.render(source, first)
    demo.render(source, again)
    assert hashlib.sha256(first.read_bytes()).digest() == hashlib.sha256(again.read_bytes()).digest()


def test_never_beside_documents_that_are_there(folder):
    (folder / "eia").mkdir()
    own = folder / "eia" / "Own report.PDF"
    own.write_bytes(b"%PDF-1.4")
    with pytest.raises(demo.NotEmpty):
        demo.add()
    assert demo.main() == 0                       # the installer's tick box: nothing is done, and that is no failure
    assert [p.name for p in folder.rglob("*") if p.is_file()] == ["Own report.PDF"]


def test_main_adds_them_once(folder):
    assert demo.main() == 0 and demo.main() == 0
    assert len(list(folder.rglob("*.pdf"))) == 9
