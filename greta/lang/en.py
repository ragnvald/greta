"""English. The values are those that stood in the code before there was a language library
(`extract.py`, `gap.py`, `pdf_text.py`), word for word (`advice` came later): what was read and
found in English before stays valid. Only `req_gate` (see `pipeline.law_read_with`), `commit_gate`
and `profile` are in the marks of finished work: changing one makes its step due again. Changing
another value does not: raise the version concerned (`pipeline.CHUNKING` for `headings`,
`gap.RETRIEVER_VERSION` for the word lists, `search.SEARCH_VERSION` for what ranks passages)."""
from . import Language

STOP = frozenset("""the a an and or of to in on for with by is are be was were shall will must may
any all each such that this these those from as at it its their his her which who whom
under into than then there not no nor but if so any other shall person project proposed
including include provide provided ensure where when whether has have had can could""".split())
# Words every legal clause and every commitment share ("in accordance with this Act or any
# other written law"): they say nothing about the subject and made a noise limit match a
# pension scheme "in accordance with the Pensions Act".
BOILERPLATE = frozenset("""act acts law laws written accordance section subsection regulation regulations pursuant
provision provisions prescribed thereof hereby developer proponent operator owner occupier holder licensee
authority minister director relevant applicable appropriate necessary required requirement requirements
measure measures comply compliance complie establish established exces exceed respect manner""".split())
# Laws and reports name the same thing differently ("licence" / "certificate" / "approval";
# "effluent" / "wastewater" / "sewage"). Without this, a requirement to hold an ESIA licence
# never meets the promise to obtain an ESIA certificate. Keys are stems as `Language.tokens` gives them.
SYNONYMS = {w: canon for canon, words in {
    "permit": "licence license licenc licens certificate certificat approval approv authorisation authorization "
              "authoris authoriz consent permission clearance",
    "sewer": "sewerage sewage wastewater effluent drain drainage",
    "consult": "consultation consulted stakeholder",
    "toilet": "latrine sanitary sanitation",
    "air": "dust atmosphere smoke",
    "compensate": "compensation compensat",
    "rehabilitate": "rehabilitation rehabilitat restoration restore reinstate",
}.items() for w in words.split()}

LANGUAGE = Language(
    code="en", name="English", reads="English", writes="English", tesseract="eng",
    req_gate=(r"\b(shall|must|is required|are required|is prohibited|are prohibited|no person|"
              r"obliged|liable|offence|duty|duties|requirements?)\b"),
    commit_gate=(r"\b(will|shall|must|commit\w*|undertak\w*|ensur\w*|mitigat\w*|"       # promises, and statements that
                 r"monitor\w*|implement\w*|compensat\w*|rehabilit\w*|"                   # something is already in place
                 r"connected|obtain\w*|approv\w*|licen[cs]\w*|permit\w*|certificate\w*|consult\w*|install\w*|acquir\w*)\b"),
    profile={
        "water_supply": r"water supply|water board|borehole\w*|abstract\w*|water source|piped water|water utility|water tank",
        "wastewater": r"waste\s?water|sewer\w*|septic|effluent|sewage|soak\s?away",
        "water_bodies": r"\briver|\bstream\b|wetland|dambo|\blake\b|\bdam\b|flood\w*",
        "land": r"land acquisition|resettle\w*|relocat\w*|displac\w*|compensat\w*|customary land|\bleas\w*|title deed|land ?owner\w*",
        "protected_areas": r"forest reserve|national park|wildlife reserve|protected area|game reserve|heritage|monument|grave\w*",
        "vegetation": r"vegetation clear\w*|tree felling|felling of trees|land clearing|site clearing|clearing of|indigenous trees",
        "hazardous": r"\bfuel\b|diesel|explosive\w*|blasting|chemical\w*|hazardous|lubricant\w*",
        "emissions": r"\bdust\b|emission\w*|\bnoise\b|generator\w*|crush\w*",
        "solid_waste": r"solid waste|refuse|landfill|dump\s?site|waste collection|waste disposal",
        "workforce": r"\bworkers\b|workforce|employees|labou?r force|construction camp",
        "approvals": r"approv\w*|\bpermits?\b|licen[cs]e\w*|certificate\w*|planning permission",
        "consultation": r"consult\w*|stakeholder\w*|public meeting|district council|city council|traditional authorit\w*",
    },
    summary_page=r"executive summary|non-technical summary",
    coord_word=r"latitude|longitude|coordinate|\bGPS\b|\blat\b|\blong?\b",
    grid_page=r"easting|northing|grid ref|\bUTM\b",
    headings=(r"(?:PART|Part|CHAPTER|Chapter|SECTION|Section|ANNEX|Annex|APPENDIX|Appendix|"
              r"SCHEDULE|Schedule|ARTICLE|Article)\b"),
    stop=STOP, boilerplate=BOILERPLATE, suffixes=("ing", "ed", "es", "s"), synonyms=SYNONYMS,
    long_names=r"environmental and social impact assessment|environmental impact assessment",
    signal=frozenset("the and of to is that with shall be by or this are which".split()),
    advice=r"\b(should|recommended|recommends?|encouraged|advised|advisable|good practice|best practice)\b",
)
