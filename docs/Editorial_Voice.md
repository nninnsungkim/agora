# Agora's editorial voice

Write for a family at a table. A button names the action. A status says what happened and, when useful, how to continue. A live question starts where a parent would start speaking. Put its source and any detail for the parent in the separate supporting fields.

| Surface | Editorial check |
| --- | --- |
| Account and setup | Use a verb on each button. Preserve who receives data, what is stored and how to change the choice. |
| Plan and background | Use a real question, comparison or example. State what the family can decide and leave room for the child's answer. |
| Live coaching | Read the line aloud. Remove the preamble when the child can hear the question directly. |
| Review | Name a moment the record supports. Keep the speaker, exact quote and uncertainty. |
| Project studio | Ask a short question when the child's choice matters. When a change ships, tell them what to try. |

Use plain English with contractions where they sound natural. Write Korean directly in everyday Korean. Use polite conversational endings for parents and familiar speech for a line a parent says to a child. Read both versions at narrow width. Keep titles, numbers, quotations, translations attributed to a source, and evidence IDs intact. Never introduce a fact, make an uncertain interpretation definite, or claim a parent used a card based on its display.

Apply this guide to new and revised interface copy. Generated plans, background, coaching, reviews and project replies receive voice direction in their existing generation requests. The application does not send text to a separate editor or apply string replacements to model evidence. The public UI's static translation table and authored examples are reviewed by a contributor.

The app loads the English or Korean profile once per process and includes it in the existing instruction. The English profile incorporates the editing pass, staged introductions, and forced triads from [Humanizer at a32f244](https://github.com/blader/humanizer/blob/a32f24407364c74c812b43c15926d638bee1e072/SKILL.md). The Korean profile applies the meaning anchors and four contextual entries (AST-01, AST-19, AST-63, AST-68) from [im-not-ai at 382d899](https://github.com/epoko77-ai/im-not-ai/blob/382d899021b4fa0d46b84d184292519a2969eeec/skills/humanize-korean/references/lexicon.json). The source notices accompany the two profiles. Runtime uses a bounded excerpt and Agora-specific instructions. This runs in the generation request and does not execute the repositories' installers, analyzers, or multi-pass grading workflow.
