# Little Agora conundrum collection

The original catalog contains 100 fictional starting situations for ages 7–11, written for Little Agora. Its status is **draft for family review**. The Windows library also offers source-linked adaptations of published scenarios. Little Agora is independent of the source publishers.

## Featured bilingual collection

The Windows home offers **Browse conundrums**, with 45 complete plans in English and Korean. Filter the shelf by ages **4–5**, **6–8**, or **9–11**. These age bands are editorial suggestions based on the scenarios. Plans include an opening, two optional paths, a new clue or condition, and a way to finish. The plan and its source use the existing save and live-session paths.

The [published collection](../everyday_starters/published_conundrums.json) contains all 28 episodes in [Astra Nova and ClassDojo’s series](https://ideas.classdojo.com/b/conundrums/), two Philosophy Foundation scenarios, two Quandary scenarios, one Junior School Ethics Olympiad case, one Middle School Ethics Bowl case, and one Prindle picture-book discussion guide. Each plan links to its source and credits the publisher. Most use permission reported by the founder; the picture-book discussion guide is adapted under CC BY 4.0. Source videos, worksheets, book text and illustrations stay at the source. The adaptation may add a new condition or activity, which is coaching setup rather than conversation evidence.

The [ten existing featured plans](../everyday_starters/conundrums.json) remain on the shelf and represent the ten topics below. The 100 English drafts and their IDs are still available through the original catalog.

| Topic | Plan | Source treatment |
|---|---|---|
| Community | Two Doors, One Fair | Original fictional setup |
| Games | The Rule Behind the Curtain | Original fictional setup |
| Animals | Two Trails in the Snow | Original fictional setup |
| Space | The Moon Photo Nobody Faked | Original setting with a factual reference to [NASA Science](https://science.nasa.gov/moon/top-moon-questions/) |
| Inventions | A Crow Gets Two Trips | U.S. public-domain Aesop premise. Adds a two-trip constraint, object choices and a conditional second attempt. [Library of Congress](https://read.gov/aesop/012.html) |
| Stories | Before the Emperor Turns the Corner | U.S. public-domain Andersen premise. Adds a private exchange with a friend before the parade. [Library of Congress](https://www.loc.gov/item/84162887/) |
| Nature | The Dam Under the Shortcut | Original fictional path dilemma with a real flow-device reference from the [National Park Service](https://www.nps.gov/bela/learn/nature/beaver.htm) |
| Technology | The Caption With One Missing Word | Original fictional setup |
| Teamwork | A Bell Nobody Wants to Carry | U.S. public-domain Aesop premise. Adds a deadline, a volunteer's limit and a rehearsal on a map. [Library of Congress](https://www.loc.gov/static/collections/childrens-book-selections/articles-and-essays/aesop/003.html) |
| Everyday life | The Half That Was Bigger | Little Agora adapts a fraction comparison from © 2021 [Illustrative Mathematics](https://im.kendallhunt.com/k5/teachers/grade-3/unit-5/lesson-6/lesson.html), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The bake sale, prices and signage task are new. |

Each adapted plan includes the credited source, reuse basis and a description of the changes in its **Reference** section. Public licenses link to the applicable terms. NASA and NPS supply factual references for two of the existing plans. U.S. public-domain status is the basis recorded for the historical works.

`python -B -m unittest tests.test_conundrums` checks the original catalog and the bilingual shelf. With the project root and Playwright on the Python import path, `python -B scripts/check-featured-conundrums-ui.py --out .local/conundrums-20261127/edge` checks the ten topic labels, age filtering, credits, and one saved-plan start per language with fixtures. Engagement and discussion quality require a family trial.

Read [the complete collection](CONUNDRUMS.md). Edit `catalog.jsonl`, the canonical source, then regenerate the readable edition:

```powershell
python -m src.conundrums --export content/conundrums/CONUNDRUMS.md
```

## What a conundrum contains

- A short situation with concrete constraints and someone who must decide.
- An opening question that permits invention and disagreement.
- A tension and two defensible perspectives. These are not an exhaustive menu or answer key.
- A small paper, drawing, or role-play test; no purchase or prior subject lesson required.
- An optional complication, revealed by the parent only if it becomes useful.
- A content-specific educational opportunity for the existing coach.

All scenario facts are stipulated fiction, including machines, research findings, quantities and hypothetical animal situations. They are not evidence about real science, law, a child, or a family. Real-world claims still use the coach's existing knowledge-verification path. Do not physically enact imagined risks or manipulate living things to reproduce a scenario; the proposed tests use paper, tokens, drawing, or ordinary role-play.

## Current customization

1. The parent enters what the child is interested in **today**. The server ranks existing scenarios by explicit terms and interest aliases. It does not infer a permanent preference from a selection.
2. The parent and child choose Talk, Sketch, or Try. This changes the first action: a decision, a visual comparison, or the scenario's concrete small test. Facts, competing interests and constraints stay the same.
3. Six editorial starter scenarios also offer an authored alternate setting under **Make it about**. For example, dinosaur tracks become player trails in a building game; the distinction between observation and inferred intent is preserved. `settings.json` holds these bounded variations with their own content hashes. Setting variants are drafts too, not evidence of personalized learning gains.
4. The child can reject the frame, propose another option, or use their own topic. No completion streak, fixed answer, compulsory twist or automatic project enrollment is added.

The ten areas each contain ten scenarios: community, games, animals, space, inventions, stories, nature, technology, teams and everyday decisions. Familiar names such as Minecraft help select game-related scenarios; the system does **not** generate unrestricted stories about particular games. Choosing a setting preserves the reasoning problem; choosing an activity changes what the child actually does. Both should be evaluated separately from cosmetic appeal.

Not yet implemented: automatic interest extraction for this selector, free-form model rewriting, difficulty calibration, recommendations based on child outcomes, or human quality approval. The existing Family Context has source-linked records, but it does not automatically supply preferences to this first selector.

## Research basis, checked November 14, 2026

- [Astra Nova](https://www.astranova.org/) describes its relationship to Ad Astra, constructive disagreement, and short thought experiments. Its present school population is older and selected; that is not evidence of engagement for Little Agora's 7–11-year-old families.
- [ClassDojo's official Conundrums collection](https://www.classdojo.com/conundrums/) illustrates concrete decisions with conflicting priorities. The research informed the original catalog and the published collection links to the adapted episodes.
- [ClassDojo's family offering](https://www.classdojo.com/en-gb/familyconundrums/) demonstrates that this format is already offered for family use. It does not establish willingness to record or the incremental value of a live coach.
- [Josh Dahn's first-person NAIS interview](https://www.nais.org/resource-center/nais-podcasts/new-view-edu/episode-21-how-to-create-a-generation-of-super-collaborators) discusses student decision-making and constructing problems. It is a historical account, not recent experimental validation.

Design choices inferred for Little Agora: short entry, genuine tradeoffs, room to invent a third option, visible consequences, and optional changes of condition. Each needs family validation. Existing motivation references in the product discussion support testing choice and achievable entry; they do not guarantee enjoyment.

## Review before promotion

Check whether the situation is understandable aloud, interests conflict for a real reason, two answers have defensible costs, a third approach is possible, the complication actually changes something, and the child has a reason to participate. Then observe voluntary starts, self-initiated attempts, parent effort, and voluntary returns. A schema pass or a large library is not a content-quality score.

Start family review with LA012, LA022, LA031, LA042, LA051 and LA071. They span rule design, inference, resource allocation, agency, interpretation and source evaluation. Selection is an editorial starting point, not a recommendation learned from real children.
