# Guided sessions

These 10–20-minute English sessions give the child the first move. The parent responds to what happens. The child can try again, change a rule or swap roles to bring the session to a close.

## Six sessions inspired by alternative schools, homeschooling and making

| Session | Opening, investigation and ending | Inspiration |
|---|---|---|
| **The Door in Your Kitchen**, 10 minutes | Would you let a neighbor take a shortcut through your kitchen to catch the last bus? Word spreads. The child writes a rule and the parent plays a guest who tests its limits. Swap roles and let the child test their own rule. | [Astra Nova / ClassDojo, The Masterpiece Conundrum](https://ideas.classdojo.com/i/the-masterpiece-conundrum/) |
| **The Museum of One Mark**, 10 minutes | Each person makes a mark. The child curates one for an empty frame. If a signature makes something art, the parent submits a signed blank page. Swap artist and curator and exhibit again. | [Prindle Institute, The Dot](https://www.prindleinstitute.org/books/the-dot/) |
| **Last Pod Out**, 12 minutes | After the child chooses a passage, the parent locks one escape pod. Map the passages and find an opening move that works in either case. Change a passage and guide the parent out. | [Beast Academy, Fifteen](https://beastacademy.com/playground/fifteen) |
| **The Pocket Arcade**, 15 minutes | Ask the parent two questions and make a pocket game they could play on a train. Watch them try it and fix the part that got them stuck. Take the game on the next outing if they enjoy it. | [High Tech Elementary Chula Vista, Toy Story](https://www.hightechhigh.org/project/toy_story/) |
| **One Push, No Crossing**, 15 minutes | Push a paper puck once to topple a flag on the other side of a line without the puck crossing it. Fix the point where motion stops. Both players predict where it will stop and run it again. | [Exploratorium, Chain Reaction](https://www.exploratorium.edu/sites/default/files/tinkering/files/Instructions/chainreaction_guide_final_-_screen.pdf) |
| **One-Handed Room Service**, 15 minutes | Make a paper tray and deliver an item using one hand. The parent describes one thing they actually saw. The child chooses a revision and retries the same route to decide which tray to use. | [EL Education / Anser Charter, Austin's Butterfly](https://www.eleducation.org/resources/leaders-of-their-own-learning-chapter-4-models-critique-and-descriptive-feedback/) |

The museum guide adapts the discussion guide by Sarah Magid and Daniel Gorter, edited by the Prindle Institute and licensed under CC BY 4.0. The other five sessions credit their inspirations and use situations, dialogue and rules written for Little Agora. Each selected guide displays its sources. [Prindle attribution](https://www.prindleinstitute.org/books/the-dot/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [ClassDojo terms](https://www.classdojo.com/terms/) · [Beast Academy terms](https://beastacademy.com/terms)

## Earlier sessions and their sources

| Session | Source | Basis recorded for use |
|---|---|---|
| Save the Soccer Field | [DocsTeach, Analyzing a Photograph of a Suffrage Parade](https://docsteach.org/lesson/analyzing-a-photograph-of-a-suffrage-parade/) | Individual lesson, CC0 1.0 |
| The Invention With No Label | [DocsTeach, Patent Analysis: Thomas Edison's Lightbulb](https://docsteach.org/lesson/patent-analysis-thomas-edisons-lightbulb/) | Individual lesson, CC0 1.0 |
| Bet You Can't Get My Coat Off | [The Aesop for Children (1919), The North Wind and the Sun](https://www.read.gov/aesop/143.html) | [US public domain](https://www.loc.gov/item/19014083/) |
| Can You Fool My Pencil? | [IM K–12 Math, Grade 3 Unit 2 Lesson 4](https://im.kendallhunt.com/k5/teachers/grade-3/unit-2/lesson-4/lesson.html) | First edition, CC BY 4.0 |
| The Brownie Swap | [IM K–12 Math, Grade 3 Unit 5 Lesson 6](https://im.kendallhunt.com/k5/teachers/grade-3/unit-5/lesson-6/lesson.html) | First edition, CC BY 4.0 |
| The Cup Is Under Arrest | [USGS, Condensation and the Water Cycle](https://www.usgs.gov/water-science-school/science/condensation-and-water-cycle?page=1) | Original experiment informed by the agency's US public-domain explanation |
| One Change Before Launch | [NASA Glenn, Paper Rockets](https://www.grc.nasa.gov/www/K-12/rocket/TRCRocket/paper_rocket.html) | [US public-domain education guide](https://www.grc.nasa.gov/www/K-12/rocket/TRCRocket/Intro.html) |

The DocsTeach dedication covers the individual lessons. The general site has separate terms. The adaptations do not reproduce illustrations, videos or worksheets. Cards identify the original work, author or organization, terms and changes. [DocsTeach posting policy](https://docsteach.org/register/) · [Illustrative Mathematics terms](https://illustrativemathematics.org/terms-of-use/) · [USGS copyright](https://www.usgs.gov/faqs/are-usgs-reportspublications-copyrighted)

## Source collection and coaching

The source text markers in `discussion_sources.json` and `homeschool_sources.json` support on-demand checks of the source and rights notice. The collector checks robots.txt before visiting listed public pages. The reviewed English adaptations are distributed separately. Original pages are excluded from product files and model input.

```powershell
python -B scripts/capture-learning-guide-sources.py --out content/learning_guides/capture.json
```

The [November 17, 2026 capture](capture.json) includes SHA-256 hashes and rights URLs for four automatically retrieved sources. Two DocsTeach lessons and one fable returned HTTP 403 to the collector. Their sources and terms were checked through public browsing. An inaccessible page or missing marker is recorded as `UNVERIFIED`. New material requires review of terms and third-party content, and an opening, exploration and ending a family can use at home.

Parents can choose **Start a conversation → Browse guided sessions**. The three recommendations also include a guide. Only the selected guide enters `session.brief.v3`. Prepared investigations are optional. Claims about the child's actions require confirmed conversation evidence. The guide and its attribution stay distinct from family records, transcript evidence and verified factual sources.
