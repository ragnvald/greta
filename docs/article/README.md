# Towards an article about GRETA

This folder holds the working papers for a scientific article about GRETA. It is not the article. It fixes what the
article argues, what that argument rests on, and what must be measured before the article can be written.

Status: first version, 26 November 2026. Nobody but the author has reviewed it. The folder is kept in the
repository with the code (the author's decision, 27 November 2026); it holds nothing taken from an ESIA report and
names no place on the author's computer.

## The argument in four sentences

1. Reviewing an impact assessment against the law is done by few people under time pressure, and what they conclude
   is hard for anyone else to check.
2. Evidence synthesis has a method for that kind of problem, the systematic map: the question is set in advance,
   every source is read, every item is catalogued with where it came from, every exclusion has a stated reason, and
   the gaps are shown.
3. GRETA applies that method to two bodies of text, laws that require and a report that promises. A language model
   does the reading and the sorting, and rules around it keep everything it says traceable to a page.
4. Whether the model reads and judges as a trained reviewer would is not yet measured, and the article stands or
   falls on that measurement.

## The documents

| File | What it answers |
|---|---|
| [framework.md](framework.md) | Which theory the article builds on, how GRETA's steps correspond to the stages of a systematic map, and where the comparison fails |
| [outline.md](outline.md) | What the article contains, section by section, and what each section still needs |
| [evidence.md](evidence.md) | Which claims the article may make today, which measurements are missing, and what to keep from the runs behind them |
| [sources.md](sources.md) | The literature, with a note for each reference of what has been checked |

Read them in that order. `framework.md` carries the idea; the other three follow from it.

## Rules for working here

- **A claim goes into the article only when `evidence.md` shows it as checked or measured.** What has only been seen
  while working is written as a limit, not as a result.
- **A reference goes into the article only when `sources.md` shows it as read.** Details that come from a catalogue
  record or from memory are marked, and are checked against the publication before they are cited.
- **An ESIA report may be named; what it says is not shown.** Examples are made up, of the same shape as the real
  case they stand for. This is the rule of the whole repository.
- **When the analysis in GRETA changes, these papers change with it**: the table in `framework.md` section 3 and
  the rows concerned in `evidence.md`, in the same piece of work.

## Decisions that are the author's

1. **The kind of article and the journal.** `outline.md` describes two possible shapes and lists candidate journals.
2. **Who reads the sample by hand.** The central measurement needs two reviewers who work independently of each
   other and of GRETA (`evidence.md`, E1 and E2). Without them there is no measure of agreement, and no article of
   the kind sketched here.
3. **Which documents the article may describe.** The laws are public. For each ESIA report: may it be named, and
   may counts and findings for it be published? A finding about a named report is a statement about a named
   proponent.
4. **Whether the second question belongs in this article.** GRETA asks whether the report answers the law. Whether
   the promised measures are known to work is a different question with its own literature (`framework.md`,
   section 7).

## Licence

These papers are under the [Creative Commons Attribution 4.0 International licence](https://creativecommons.org/licenses/by/4.0/) (CC BY 4.0), as is
the rest of GRETA's documentation: copy and build on them freely, give credit to Ragnvald Larsen and say what you
changed. The program code is under the MIT licence.
