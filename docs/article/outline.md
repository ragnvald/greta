# Outline of the article

## Working titles

- Reviewing an impact assessment against the law as a mapping task: method, tool and a first test
- What the law requires and what the report promises: systematic mapping applied to the review of impact assessments
- From law to promise: a traceable gap analysis of impact assessments with a language model

## The questions

- **Q1.** Can the review of an ESIA against the law be set up as a systematic map of two bodies of text, and does
  it then meet what the method asks for: a protocol, provenance, stated exclusions and a report of what was not
  done?
- **Q2.** How well does a language model do the reading and the judging? At each step: how often does it agree
  with trained reviewers, set against how often the reviewers agree with each other?
- **Q3.** What does a reviewer gain: time, findings that would have been missed, findings wrongly raised?

Q1 is answered by argument and by the tool as it stands ([framework.md](framework.md)). Q2 needs the measurements
in [evidence.md](evidence.md). Q3 needs reviewers at an institution, and may be a second article.

## What the article contributes

1. **A framing.** The review of an ESIA against the law is described as a mapping task, with the standards of
   evidence synthesis as the measure of whether it is done well.
2. **A tool that anyone can run.** Open source, working with a language model on the user's own computer, so that
   confidential documents stay where they are and no subscription is needed.
3. **A measurement** of how far the model can be relied on at each step.
4. **Its limits, stated**: what the tool does not examine, what it did not read, and where words still decide.

## Two possible shapes

| | A. Method and evaluation | B. Perspective with a tool |
|---|---|---|
| Contains | Framing, method, measured agreement with reviewers, limits | Framing, method, limits; the evaluation as a stated plan |
| Needs | Two reviewers for the hand-coded sample; some months | Only what exists today |
| Strength | Answers Q2, which is the question every reader will ask | Puts the idea in print early |
| Weakness | Slower | Says "not measured" at the decisive point |

A is the article worth writing. B is a way to make the idea public first, for instance as a preprint, and it does
not stand in the way of A.

## Sections

| # | Section | What it must show | Built from | State |
|---|---|---|---|---|
| 1 | Introduction | The four links between law and ground; that the first link is where a reviewing authority spends its reading; the call for traceable evidence | framework 1–2 | Can be drafted |
| 2 | Framework | Systematic mapping as the method; the table of stages; where the comparison fails | framework 3–5 | Can be drafted |
| 3 | Method | GRETA's steps in the vocabulary of section 2; the rules that keep the model traceable; the released version with its DOI | The repository's README and guide; the code | Can be drafted once the version is fixed |
| 4 | Evaluation design | The sample, the reviewers, the measures | evidence 2 | Waits for decisions 2 and 3 in the README of this folder |
| 5 | Results | The flow of numbers through a run; agreement at each step; what the word search leaves out; stability; time | evidence 2–3 | Not measured |
| 6 | Discussion | What holds; the limits; the position of the evidence-synthesis organisations on artificial intelligence; what it means for authorities with little capacity; the further step | framework 4, 6, 7 | Can be sketched |
| 7 | Conclusion | | | Last |

## Figures and tables

- **Figure 1.** The four links, with the one GRETA examines marked (framework 1).
- **Figure 2.** The stages of a systematic map beside the steps of GRETA (framework 3, drawn).
- **Figure 3.** The flow of numbers through one run: pages, items, requirements in scope, verdicts (evidence 3).
- **Figure 4.** One finding as the report shows it, with made-up content.
- **Table 1.** Stage by stage: what the method asks, what GRETA does, whether it holds (framework 3).
- **Table 2.** Agreement at each step: reviewer with reviewer, reviewer with model (evidence, E2).

## Statements the journal will ask for

- **Code and data.** The code is open under the MIT licence and archived with a DOI. The laws are public
  documents. The ESIA reports are not passed on; whether they are named is decision 3. The hand-coded sample can be
  published only in a form that shows nothing of a report's content.
- **Use of artificial intelligence.** A language model is the object of the study. Separately, the tool and these
  working papers were written with the help of an AI assistant, and journals ask for that to be declared.
- **Independence, affiliation and funding.** The repository's README has the wording the author has approved.

## Journals to consider

Each has published work this article builds on. None has been approached, and the kinds of article each accepts
have not been checked against its current guide for authors.

| Journal | Why | What it would hold the article to |
|---|---|---|
| Environmental Evidence | The journal of CEE; published the mapping method, the reporting standard and the position on artificial intelligence | The claim about mapping, by the strictest readers of it |
| Environmental Impact Assessment Review | Published the work on EIA performance in low- and middle-income countries | What the tool changes for an EIA system |
| Impact Assessment and Project Appraisal | Published the study of mitigation as "paper promises"; read by practitioners | Usefulness in practice |
| Ecological Solutions and Evidence | Published Hunter et al.; close to the Conservation Evidence community | The link from promises to evidence (framework 7) |
| Conservation Science and Practice | Published Downey et al. on evidence in guidance | The same, with a wider readership |

## What is not in the article

- Whether the promises are kept, and whether they work (links 2–4).
- Laws of other countries than those tested, and other languages than English.
- A claim that the report replaces a reviewer.
