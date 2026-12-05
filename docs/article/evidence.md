# What the article may claim, and what must be measured first

## 1. The claims, and what each rests on today

Four words are used for the state of a claim:

- **Checked**: it holds by the way the program is built, and a test shows it.
- **Measured**: there is a number, with a date and a sample size.
- **Seen**: observed during the work, without a number.
- **Not measured**: nothing.

Numbers below come from development runs on thirteen acts and four ESIA reports in November 2026. The rules have
changed since some of them were taken, so every number is counted again on the released version before it is used.

| # | Claim | What it rests on today | State | Needed |
|---|---|---|---|---|
| C1 | Every finding can be traced to a page and a quote | An item is kept only when its quote is found in the text of the document (`pdf_text.locate_quote`); the tests cover it | Checked | Describe it |
| C2 | The model seldom invents what a document says | In one full run the quote check rejected 150 of 2 865 proposed items. Seven of the 150 held wording that was not in the source; the others were real text, shortened or put together from several places | Measured once | Count again |
| C3 | The report says what was not read | Every page has a state, and the report lists the pages that were not read | Checked | Describe it |
| C4 | A scanned page read by a model is used only when two readings agree | On 51 scanned pages and two models: typed pages agreed at 0.95–1.00, handwritten lists at 0.92 or less; the limit is 0.95 | Measured, small sample | Enough for the method section; name the risk that is left |
| C5 | The model finds the requirements a law holds | Nothing. There is no answer key | Not measured | E1 |
| C6 | The model finds the commitments a report holds | It passes over statements that a thing is already in place when they stand in descriptive chapters | Seen | E1 |
| C7 | Requirements are sorted as a reviewer would sort them (a duty an ESIA should answer, a general duty, outside) | Nothing | Not measured | E2 |
| C8 | The screening for applicability is right, and its reasons are true | One invented reason was found in an early run; the model must now name the project fact it relied on | Seen | E2 |
| C9 | The word search gives the model the commitments that matter | Ten requirements checked by hand: for the eight that had an answer in the report, the answer was among the first three; for the two real gaps nothing was offered | Measured, n = 10 | E3 |
| C10 | The verdict is the one a reviewer would give | One report was read in full during development. Most of what the first version called missing was not missing; five causes were found and removed. One weakness is left: a broad promise can be taken to cover a broad duty | Seen | E2 |
| C11 | The result is stable | When everything was read again with the text cut at other places, the totals moved in both directions. The causes have not been separated | Measured, not explained | E4 |
| C12 | It saves the reviewer time | The time the program takes is measured. The time a reviewer saves is not | Not measured | E6 |
| C13 | It works for the laws of other countries and for other languages | Tested with the acts of one country, in English, and, for requirements about a report's content only, with a Norwegian list of requirements (E8) | Not measured | State it as a limit |
| C14 | Looking a requirement about content up in the report's own text finds what is there | On four Norwegian licence applications for small hydropower and twenty requirements, comparing with commitments reported 49 % of the matters that were there as missing; the first version of the search 10 % (design and answer key fixed beforehand). As built into the program it gave 16 %, and 7 % after three faults found on the same applications were corrected | Measured, small sample, one judge who was not a reviewer | E8 |
| C15 | A law quoted in a report is not taken as evidence | A word-for-word check against the laws added to GRETA (`lawtext`), with tests. Before it, in one stored analysis, 3 of about 1 700 extracted statements were a law's own words, and 8 findings rested on them alone, 6 of them as covered. A law that has not been added, or is retold, is not recognised | Checked for quotations of added laws | Count how often other quotations of law pass (E1) |
| C16 | What a guideline or a standard asks for is found, and is kept apart from what the law requires | Read as a law, a guideline of 22 pages on impact assessment had half its text shown to the model; marked as a guideline it is read whole, with an instruction of its own. Tried on that guideline and on a lender's standard of nine pages, against three made-up reports, by the maker alone, with one model. On two pieces of the guideline not looked at while the instruction was worded, all 18 clear provisions for the project were taken and none that asked nothing. The first wording had taken explanations for provisions (about half of what it took from two pieces) and restated "should" as "must". Of 56 findings read against one report, 41 were as the maker would judge; most of the others were "missing" where the report holds the matter in descriptive text, or "partial" where every sub-clause was demanded. The model is asked about laws and guidelines apart: with the two documents added, none of 116 requirements of the laws differed in any respect, in each of the three reports | Tried, not measured | E1 and E2 with such documents among the sample |
| C17 | A model that reads pictures can count the tables, maps, photographs and figures on the pages of a scanned report | On 64 pages of three scanned assessments for hydropower projects the counts agreed with labels set beforehand on 63 (E9) | Measured, small sample, one reader who was not a reviewer | E9 |

Read as a whole: what GRETA shows can be traced (C1–C4), and that part is solid. Whether what it shows is complete
and right (C5–C11) is seen in places and measured almost nowhere.

## 2. The measurements

### E1. Is the extraction complete?

Two reviewers, each alone, mark every requirement in a sample of the laws and every commitment in a sample of
report chapters. They work from the same instruction as the model: the standard wording is the coding instruction,
so the comparison is fair and the instruction is the protocol. Reported: how much of what the reviewers marked
GRETA also took out, how much of what GRETA took out the reviewers accept, and how far the two reviewers agree.
Their agreement is the ceiling; the model cannot be asked to agree with reviewers more than they agree with each
other.

### E2. Does the model judge as a reviewer does?

A random sample of requirements, drawn so that every law and every outcome is represented. For each, two reviewers
decide three things without seeing GRETA's answer or each other's: the kind of duty, whether it applies to the
project, and the verdict. Reported: Cohen's kappa between the reviewers and between each reviewer and the model
(the measure James et al. 2016 name for checks of consistency), the tables of who said what, and the disagreements
read one by one and sorted by cause.

### E3. What does the word search leave out?

For a sample of requirements that GRETA called missing, a reviewer looks through the report for a statement that
answers it. Each false "missing" is sorted: the statement was never taken out (a matter for E1), or it was taken
out and not offered to the model. Then the same requirements are run with three ways of choosing candidates: by
words, by meaning, and by both, the comparison Iyer et al. (2025) made on their task.

### E4. Is the result stable?

The same documents and the same instructions, run twice with nothing reused from before, and once with another
model. Reported: the share of requirements whose verdict changes, and at which step the change arises.

### E5. What does another wording cost?

A reviewer puts one instruction in other words (the prompts, reached from the Settings tab), and the steps
concerned are run again.
Reported: what changes. This shows what a departure from the protocol does to the result.

### E6. What does a reviewer gain?

A trial with reviewers at an institution: the same report reviewed with and without GRETA's output. It needs
people and an institution's consent, and may belong to a second article.

### E7. What do the unread pages hide?

The findings with and without the scanned pages. Seen once already: scanned annexes held the statements that
several findings turned on.

### E8. Does looking a requirement up in the report work?

Done once, 28 November 2026, with a model run on the author's computer. What was measured is presence only: whether
the matter a requirement asks for stands in the application, not whether it is treated well enough. The answer key
was set by the AI assistant that was used to build the program, reading the applications and searching them; it is
not a reviewer's judgement and nobody has checked it. A script was developed on four applications, then fixed with
its success criteria and tried on four others (80 comparisons): matters reported missing though they were there,
7 of 69; real absences reported, 7 of 10; made-up requirements no application answers, 31 of 32 reported missing.
Built into the program, with other wording of three instructions, the first run on the same four applications gave
11 of 69 and 8 of 10, which failed the first criterion (under 15 %). After three corrections the figures were 5 of
69, 8 of 10 and 30 of 32; these are not an independent test. The ten real absences lie in three requirements. In
the script's trial, 7 of 61 quotes behind a correct "covered" did not show the matter.

Two further changes were then made and tried on the same eight applications, so neither is an independent test.
(1) A requirement the screening set aside is searched for all the same: of five set aside, four of which stood in
the applications, three were listed again, one stayed aside with the page where part of it stands, and no new false
gap arose (false gaps 5 and 3 of 69 on the two sets of four). (2) A second question about each quote behind
"covered": a first version that lowered the status was dropped, because of seven judgements it changed, three became
better and four worse. As a warning that changes no status it marked 7 of 134, about half of them rightly. Put to
the quotes of the script's trial, it turned down 2 of 10 that did not show the matter and 2 of 54 others. The second
question is weak, and the article must say so.

Needed: applications or reports not seen before, an answer key by two reviewers, and requirements whose absences
are spread over more matters.

The applications are public documents, published by the Norwegian Water Resources and Energy Directorate. They were
used to build and try the search. No case was handled with the program, and no finding about a single application is
reported: the article gives counts only.

### E9. Can the pages be counted by what is on them?

Done once, 5 December 2026, with one model of 36 billion parameters on the author's computer, on three scanned
impact assessments for hydropower projects. Each page was shown to the model as a picture, and it was
asked for the kind of page and the number of tables, maps, photographs and figures. The labels were set before the
model's answers were read, by the AI assistant used to build the program; no other person has checked them. First
sample, 40 pages drawn at random: the kind of page and all counts agreed on 40 (26 tables on 17 pages, 3 maps; no
photograph or figure was drawn). Second sample, 24 pages chosen as likely to hold photographs and figures or hard
to read: counts agreed on 23, the kind of page on 23 (photographs 4 of 4, figures 8 of 8, maps 4 of 4, and one
title block of a drawing counted as a table). On two pages a plan drawing was accepted as map or figure, and on a
few pages either of two kinds was accepted. After all pages of the three had been counted, the 18 pages said to hold
photographs were looked at and their counts agreed; photographs missed on other pages were not looked for. About
2.6 seconds a page. Built into the program, with the question sent as it was measured, the same 64 pages gave the
same figures: counts on 63, the kind of page on 63. A first version that sent the question as an instruction with a
second message beside it gave 62 and 60. On the three made-up reports of the demonstration (22 pages, not scanned)
the tables counted on each page were those a program finds in the files' own layout.

Needed: reports that are not scanned, other sectors, other models, and labels by a second reader.

**Order.** E3, E4, E5 and E7 can be done now, by the author alone. E1 and E2 need the two reviewers and are the
core of the article. E6 needs an institution.

## 3. What the article reports from a run, and what is kept

**The flow of numbers**, in one figure, as a reporting standard for evidence synthesis would ask (Haddaway et al.
2018): pages read and not read; items proposed, kept, and rejected by the quote check; requirements that bind only
authorities, general duties, those outside, and duties an ESIA should answer; of those, not applicable, not
decided, and compared; of those, covered, partly covered, missing. GRETA counts most of these already
(`pipeline.found`, and section 7 of the report).

**The use of the model**: its name and version, that it ran on the user's own computer, the date, and the
instructions word for word (they stand in the code of the released version), with the steps where the model makes
a judgement named.

**Kept for every run that the article uses**, outside the repository: the released version it was made with, the
model and its version, the database file, the file with the user's own instructions if there is one, and the
reports. An earlier comparison in the project survived only as numbers in notes, because the database had been
written over.

## 4. The documents

- The laws are public and can be named and quoted.
- An ESIA report can be named but not quoted. Examples in the article are made up, of the same shape as the real
  case.
- A finding about a named report is a statement about a named proponent. Whether findings are published per
  report, or only as totals over reports that are not named, is the author's decision, and may need the consent of
  the authority that holds the reports.
