# GRETA — Gap and Risk Evaluation Tool for environmental Assessments

GRETA helps a reviewer check an environmental and social impact assessment (ESIA/EIA) against the law. It reads the laws you select and extracts what they require of a project, reads the ESIA and extracts what the proponent commits to, and then shows which legal requirements the ESIA covers, covers only in part, or does not answer at all. Every finding cites the law and the page in the ESIA. The result is a report (PDF or Word) that supports the review; it does not replace the reviewer's judgement.

A duty to do something is compared with what the report promises, or says is in place. A requirement about what the
report itself must contain (that something is described, mapped or assessed) is looked up in the report's own text, and
a passage is quoted only when it stands there word for word. GRETA decides which is which when it reads a law, and the
user can change it. The second way is new and has been tried on little material: it says whether a matter is there, not
whether it is dealt with well enough.

![Laws and impact assessments go into GRETA, requirements and commitments are matched, and a gap report comes out to a reviewer](greta/help/img/how_greta_works.gif)

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```
1. **Settings**: say which language the documents are in, choose provider/URL/models (Test connection), enter your
   institution and logo.
2. **Documents**: upload or drop PDFs (or place them in `regulations/` and `eia/`), tick what to include.
   A document in `regulations/` is read as a law until you say that it is a guideline or a standard
   ("Law or guideline…"). Such a document is read in full, with an instruction of its own, and what comes of it
   stands apart from the requirements of the laws in the report.
3. **Analysis**: two parts. *Preparing the laws* is done once per law and reused for every ESIA; *analysing the ESIAs*
   is done per report. "Run analysis" does what is ticked under "What to run": both, or with "Analyse the ESIA reports"
   unticked the first alone (no ESIA needed).
   Check the time estimate first. Progress is kept; cancel and resume any time. Nothing that is done is done twice
   unless you ask for it: a right-click on a document on the Documents tab offers "Read again…" for one law and
   "Analyse again…" for one ESIA, and "Read or analyse again" on the Analysis tab does the same for all ticked documents.
4. **Results**: review findings; export PDF or Word. PDFs are also written to `reports/`. A requirement GRETA cannot
   decide the applicability of is compared too, apart from the others: its finding is marked uncertain and counted in
   none of the figures.
5. **Conversation** (a trial): ask about the reports in your own words. An answer is made from the passages and
   requirements a search brings, with quotations that link to the page; it can be wrong, and the guide says how far
   it has been tried. The search goes by meaning too when a model for it is there (`ollama pull nomic-embed-text`).

**To try GRETA** there are demonstration documents about Atlantia, an island state that does not exist: six laws and
the impact assessments of a hospital, a hydropower dam and a gravel pit. "Add demonstration documents…" on the
Documents tab is there while both lists are empty, and the Windows installer has a box for them. Their texts are in
`greta/demo/atlantia/`, and `docs/atlantia.md` says what each report was written to show.

Under **Settings**, *Prompts (language model instructions)* opens a window that shows what the model is told
at each step: what to look for and how to judge. This is where GRETA is adapted to a particular subject or field. Any
instruction can be put in your own words and set back to GRETA's standard wording. The steps it concerns are then
done again on the next run, and a report made with other wording than the standard says so. **Save set…** writes your
wordings to a file (`*.greta-prompts.json`, by default in the working folder) and **Import set…** takes such a file
into use, so adaptations can be kept and exchanged. Use a set only from someone you trust: it decides how the findings
are made.

**Language of the documents.** The window, the Help and the headings of the report are in English. The laws and the
ESIA reports can be in English or in Norwegian (bokmål and nynorsk; new, and tried on little material): the first box
under Settings says which. What GRETA must know of a language is kept in a library of its own, one module per language
in `greta/lang/`: the words that mark a duty or a commitment (they decide what the model is shown), the words by which
a report's subjects are found, headings and coordinates, the words that mean the same in a law and a report, and the
language scanned pages are read as. The model writes what it finds in the language of the documents. English is
`greta/lang/en.py`, Norwegian `greta/lang/nb.py`; a new language is a new module beside them. The instructions to the
model stay in English and are the same for every language, so a set of instructions works for all of them.

Scanned pages (annexes that are pictures of paper, or whole scanned documents) are read with text recognition when
the free program Tesseract is installed (`brew install tesseract`; optional). On the Settings page a model that can
read pictures can be chosen instead: it also reads text in two languages and printed forms, takes some seconds per
page, and is checked by reading every page twice. Pages that cannot be read reliably are left out and listed in the
report.

**As a Mac app.** `tools/build_mac.py` makes `dist/GRETA.app`, which needs neither Python nor the code:

```
python3.14 -m venv .venv_build && .venv_build/bin/pip install -r requirements_build.txt    # once
.venv_build/bin/python tools/build_mac.py --results-from . --dmg
```
The app keeps its documents and results in `Documents/GRETA`, not in the folder of the code. It carries its own
Tesseract (English and Norwegian), so nothing has to be installed for scanned pages. It runs on Apple Silicon with the macOS of the computer that built it, or newer.
Built like this it is signed for the Mac it was built on. For other Macs it needs a Developer ID signature and Apple's
notarization: `--sign-id`, `--timestamp` and `--notarize`, explained in the first lines of `tools/build_mac.py`.

Without the window: `python -m greta.cli status | estimate | prepare | run`. The user guide is the Help tab
(`greta/help/guide.html`); it opens with the animation above, which a click stops and starts.

**As an unsigned Windows app.** On Windows, build a portable one-folder app (not an installer):

```powershell
winget install -e --id tesseract-ocr.tesseract                                                # once; 5.5.3 or newer
py -3.14 -m venv .venv_build_win
.\.venv_build_win\Scripts\python.exe -m pip install -r requirements_build_win.txt
.\.venv_build_win\Scripts\python.exe tools\build_windows.py --installer
```

The versions of all that is installed are fixed in `constraints.txt`. The output is `dist\GRETA\GRETA.exe`; the build runs the app's self-check before reporting success. Like the Mac app
it carries its own Tesseract (English and Norwegian), taken from the one installed on the computer that builds it, so
nothing has to be installed for scanned pages; `--no-tesseract` builds without it, and `--tesseract <folder>` takes the
one in another folder. The build stops at a version older than 5.5.3, and if the language data of a language in
GRETA's library is not there: `eng.traineddata` and `nor.traineddata` from
<https://github.com/tesseract-ocr/tessdata_fast> go into Tesseract's `tessdata` folder (on a Mac:
`brew install tesseract-lang`). `--installer` also makes
`dist\GRETA-<version>-setup.exe` with Inno Setup (`winget install JRSoftware.InnoSetup`): one file to hand on, which
installs for the user who runs it; over an earlier GRETA it says which version it found and replaces it, and a box
that is not ticked beforehand adds the demonstration documents. Built like this the app is not signed, and Windows
warns before it opens. `--sign`
signs the app, the installer and the uninstaller with what `secrets\signing.ini` says (Azure Artifact Signing, or a
certificate in the Windows certificate store); that file is never in git, and the first lines of
`tools/build_windows.py` say what goes in it.

## Background

GRETA is written by Ragnvald Larsen and published through Mindland Consulting. It was made as a test of an idea. The
ideas come from work in development cooperation in Malawi and Nepal.

One way of checking, looking a requirement up in the report's own text, was built and tried on Norwegian licence
applications for small hydropower plants. They are public documents, and thanks are due to the Norwegian Water
Resources and Energy Directorate (NVE) for publishing its cases openly. The applications were used to learn how such
documents are built. No case was handled with GRETA, no finding about any single application is published, and NVE
has had no part in GRETA.

Why the name? An acronym is seldom a coincidence: let us say that this one is a tribute to those who say outright
what they mean, without compromise.

GRETA is an independent project. Responsibility for the tool and its errors rests with the author.

To cite GRETA, see `CITATION.cff`.

## Questions

Nothing is promised about further development. GRETA may grow, and it may stay as it is.

GRETA is free software. It is not sold: nobody pays for it, or for the right to use it.

Questions about GRETA are welcome. The author, Ragnvald Larsen, can be reached on
[LinkedIn](https://www.linkedin.com/in/ragnvald/).

## FAIR

GRETA is made to follow the FAIR principles for research software: findable, accessible, interoperable and
reusable ([Barker et al. 2022](https://doi.org/10.1038/s41597-022-01710-x)). The table says what is in place, and
what comes with the first release. The repository is open. Until that release two of the four are still met only in
part: the software has no DOI yet, and no copy of it is archived at Zenodo.

| Principle | In GRETA | State |
|---|---|---|
| **Findable**: a persistent identifier, and metadata that describe the software | `CITATION.cff` describes GRETA: title, author, version, date, licence, keywords and a summary. Each release is to be archived at Zenodo, which gives every version a DOI of its own | Metadata: in place. DOI: with the first release |
| **Accessible**: can be fetched by its identifier over a standard protocol, and the metadata outlive the software | The source code at GitHub, and at Zenodo the archived releases: the source code and the built apps, over https and without a login. A built app also carries its own source code and every licence text, so the right to the source does not depend on a web site | In the app and in the open repository: in place. Archive at Zenodo: with the first release |
| **Interoperable**: exchanges data in standard formats and through documented interfaces | Reads PDF, writes PDF and Word. Keeps what it has read in an SQLite database, and settings and instructions as JSON; a set of instructions is one JSON file that can be handed to others. Reaches the language model through the Ollama, OpenAI-compatible or Anthropic interface, so the model can be exchanged. Runs without the window too (`python -m greta.cli`) | In place |
| **Reusable**: a clear licence, provenance, and references to what it is built on | MIT for GRETA's own code (`LICENSE`); see Licence below for a built app. `requirements.txt` names what GRETA is built on, and a built app lists every part inside it with version, licence and source. The instructions to the model can be read and changed, and the tests run without a model. A report says which model and which instructions it was made with and what was read, and every finding gives the document, the page and a quote | In place |

FAIR is about whether the software can be found and used again. It says nothing about how right the findings are:
see “Limits you should know about” in the guide.

## Licence

GRETA's own source code is free software under the MIT licence (`LICENSE`).

GRETA is built on other free software, and two of the libraries set conditions for passing a built app on:
PyMuPDF (GNU Affero General Public License, version 3), which reads the PDF files, and Qt with PySide6 (GNU Lesser
General Public License, version 3), which draws the window. **A built app that contains PyMuPDF is therefore passed
on, as a whole, under the AGPL-3.0**: whoever receives it may use it and pass it on under that licence and has a
right to the source code of all of it. `tools/build_mac.py` puts what is needed into the app: a notice of what it is
made of, every licence text, and GRETA's source code as built (`Contents/Resources/licenses`); “About” in the window
leads there. GRETA comes with no warranty.

### The documentation

[![CC BY 4.0](greta/help/cc-by.png)](https://creativecommons.org/licenses/by/4.0/)

The documentation is under the [Creative Commons Attribution 4.0 International licence](https://creativecommons.org/licenses/by/4.0/) (CC BY 4.0; the text is in `tools/licenses/CC-BY-4.0.txt`): this README, the guide (`greta/help`), the
working papers in `docs/article`, the demonstration documents about Atlantia (`greta/demo`, `docs/atlantia.md`) and
GRETA's icon. You may copy them, pass them on and build on them for any purpose, as long as you give credit, link
to the licence and say whether you changed anything. Credit: “GRETA, by Ragnvald Larsen, CC BY 4.0”, with a link
to this repository. The licence is for these texts and pictures; the program code is under the MIT licence, as said above.
