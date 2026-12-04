"""The conversation with the assessments, with a stand-in model (no LLM, no files)."""
import pytest

from greta import chat, llm, pdf_text, report, wording

from test_pipeline import SETTINGS, env, run  # noqa: F401  (env is a fixture)


class Talker:
    """Answers the two questions of a turn. `reply` is what the second one gets back."""

    def __init__(self):
        self.asked, self.plan, self.reply, self.embedded = [], {}, {}, []

    def ask(self, role, system, user, *, settings=None, max_tokens=900):
        self.asked.append((system, user))
        return dict(self.plan) if system == chat.PLAN_SYSTEM else dict(self.reply)

    def embed(self, settings, model, texts):
        self.embedded.append(texts)
        return [[1.0, float("waste" in t), float("dam" in t)] for t in texts]


@pytest.fixture
def talk(env, monkeypatch, tmp_path):
    con, _fake, _ = env
    assert run(con)[0]
    t = Talker()
    monkeypatch.setattr(llm, "ask_json", t.ask)
    monkeypatch.setattr(llm, "embed", t.embed)
    monkeypatch.setattr(llm, "list_models", lambda s: ["fake", "nomic-embed-text:latest"])
    monkeypatch.setattr(chat, "load_pages", lambda relpath, sha: __import__("test_pipeline").PAGES[sha])
    monkeypatch.setattr(chat.config, "CACHE_DIR", tmp_path / "cache")
    return con, t


QUOTE = "The proponent will store hazardous waste in bunded containers."


def test_only_quotations_that_stand_in_what_was_given_are_shown(talk):
    con, t = talk
    t.plan = {"question": "Where is hazardous waste stored?", "documents": [1], "status": [], "terms": ["waste", "bunded"]}
    t.reply = {"found": "yes", "answer": "In bunded containers.", "not_found": ["GRETA's finding on L1"],
               "evidence": [{"id": "P1", "quote": QUOTE}, {"id": "L9", "quote": QUOTE},
                            {"id": "P1", "quote": "The proponent will build a new school for the village."},
                            {"id": "L1", "quote": "A developer shall store hazardous waste in bunded containers."}]}
    c = chat.Conversation(con, [3], SETTINGS)
    r = c.ask("And the waste?")
    assert [e["kind"] for e in r["evidence"]] == ["report", "law"] and r["dropped"] == 1      # the same quote once
    assert r["evidence"][0]["page"] == 1 and r["evidence"][1]["title"] == "Law A"
    assert r["not_found"] == [] and r["listing"] == [] and not r["words_only"] and t.embedded
    assert r["looked"] == [{"report": "ESIA E", "doc_id": 3, "pages": [1]}]
    # a follow-up gets the conversation so far
    c.ask("Where exactly?")
    assert "Q: And the waste?" in t.asked[-2][1] and "In bunded containers." in t.asked[-1][1]


def test_the_program_says_that_nothing_was_found(talk):
    con, t = talk
    t.reply = {"found": "no", "answer": "The report does not mention asbestos.", "not_found": ["asbestos"]}
    r = chat.Conversation(con, [3], SETTINGS).ask("Any asbestos?")
    assert r["answer"] == "" and r["not_found"] == ["asbestos"]
    from greta import gui
    shown = gui.ConversationTab.reply_html(0, r)
    assert wording.CHAT_NOTHING in shown and "does not mention" not in shown and "Looked at: ESIA E" in shown


def test_lists_are_made_by_the_program_and_the_undetermined_are_in_them(talk):
    con, t = talk
    waste = con.execute("SELECT id FROM requirements WHERE text LIKE '%hazardous waste%'").fetchone()[0]
    con.execute("UPDATE applicability SET applies='unclear', reason='no tank <seen>' WHERE req_id=?", (waste,))
    con.commit()
    assert report.collect(con, 3, SETTINGS)["uncertain"]
    t.plan = {"status": ["covered", "undetermined", "missing"]}
    t.reply = {"found": "yes", "answer": "A list <b>.", "evidence": []}
    r = chat.Conversation(con, [3], SETTINGS).ask("What are the problems?")
    assert [g["kind"] for g in r["listing"]] == ["missing", "undetermined", "covered"]        # missing first
    unsure = r["listing"][1]["rows"][0]
    assert unsure["status"] == "covered" and "hazardous waste" in unsure["text"]
    assert len(t.asked) == 1 and r["looked"] == [] and "1 missing, 1 undetermined" in r["answer"]   # the program's words
    from greta import gui
    shown = gui.ConversationTab.reply_html(0, r)
    assert "A list" not in shown and "href='l:0:1:0'" in shown and "no tank" not in shown
    # a question after the list: what GRETA holds on a requirement goes with it
    t.plan, t.reply = {"terms": ["waste"]}, {"found": "yes", "answer": "A <b> word."}
    c = chat.Conversation(con, [3], SETTINGS)
    after = c.ask("And the waste?")
    assert "compared all the same and judged covered" in t.asked[-1][1]
    assert "A &lt;b&gt; word." in gui.ConversationTab.reply_html(0, after)


def test_without_a_model_for_meaning_the_search_is_by_words(talk, monkeypatch):
    con, t = talk
    monkeypatch.setattr(llm, "list_models", lambda s: ["fake"])
    t.reply = {"found": "partly", "answer": "Something."}
    r = chat.Conversation(con, [3], SETTINGS).ask("Dust?")
    assert r["words_only"] and not t.embedded


def test_the_names_of_the_material_are_not_shown():
    got = chat.without_ids("law L3 requires 10 per cent (L3). The report gives 5 [P1, P4] on page 3 P2 , and L2 agrees.")
    assert got == "The law requires 10 per cent. The report gives 5 on page 3, and the law agrees."
    assert chat.without_ids("Phase 2 (P2P) uses 12 ha.") == "Phase 2 (P2P) uses 12 ha."


def test_a_conversation_changes_nothing(talk):
    con, t = talk
    before = list(con.iterdump())
    t.reply = {"found": "yes", "answer": "x"}
    chat.Conversation(con, [3], SETTINGS).ask("?")
    assert list(con.iterdump()) == before
    assert pdf_text.same_words("store hazardous  waste", "shall store\nhazardous waste in")


def test_a_page_of_the_pdf_is_drawn_with_the_quotation_marked(tmp_path):
    import pymupdf
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Nothing here.")
        pg = doc.new_page()
        pg.insert_text((72, 72), "The company will release a minimum flow of water")
        pg.insert_text((72, 90), "below the dam at all times.")
        doc.save(tmp_path / "a.pdf")
    quote = "will release a minimum flow of water below the dam at all times"
    png, total, marked = pdf_text.page_picture(tmp_path / "a.pdf", 2, quote)
    assert png.startswith(b"\x89PNG") and total == 2 and marked is not None and 0 < marked < 0.2
    assert png != pdf_text.page_picture(tmp_path / "a.pdf", 2)[0]               # the marking shows
    assert pdf_text.page_picture(tmp_path / "a.pdf", 1, quote)[2] is None
    with pymupdf.open(tmp_path / "a.pdf") as again:
        assert not list(again[1].annots())                                       # the file is left as it was


def test_what_there_is_no_room_for_is_neither_shown_nor_quoted(monkeypatch):
    monkeypatch.setattr(chat, "BODY_CAP", 30)
    items = {"P1": 1, "P2": 2, "L1": 3}
    body = chat._whole_pieces([("", "counts"), ("P1", "x" * 18), ("P2", "y" * 18), ("L1", "z")], items)
    assert body == "counts\n\n" + "x" * 18 + "\n\nz" and sorted(items) == ["L1", "P1"]
