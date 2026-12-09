# Planning a Guided conversation

Parents can start from an idea, a recommendation, a material, or a point in a completed review. The Windows app opens that choice in the plan editor. Parents can adjust time, difficulty and materials, review the change, save, and start the recorded version. The optional age is a child setting. The plan stores the time and difficulty the parent chose.

The editor starts preparation for the selected plan. Saving and starting remain available while it works. A draft and its saved alias can share the same preparation if the child, content revision, and source bindings match. The saved version includes any preparation ready when the parent saves. If optional preparation is still running, the editor can prepare it again on reopen; the saved plan text stays fixed.

## Coaching focus and the two paths

Before a session, the parent can set percentages for curiosity, creativity, critical thinking and persistence, or leave the suggested mix alone. A custom mix totals 100. It guides the choice of questions and activities. It is neither a delivery quota nor an assessment of the child. The plan preview shows two openings and a conditional follow-up for each. Changing only the percentages uses no model request. The parent can undo the change. Editing or saving the preview binds the reviewed preparation version, so a late result cannot silently replace it.

The live workspace shows the question path above the activity path. A parent can use either by reading it. The existing Reasoner can advance or retire one step using eligible, finalized evidence. A parent asking the opening can leave a path waiting for the child's answer. An answered or abandoned step can disappear while the other path remains available. The existing Governor still decides which newly generated guidance may be issued. Display of a prepared path does not by itself count as a rendered model card.

The reference column lists specific facts with publisher links. A supported new question can switch the article without waiting for another coaching card. A topic without verified material can have an empty reference column. An online lookup uses the existing permission and provider path. Only the parent ends the session.

## In the conversation

In the plan editor the parent can read both paths, their openings, and the circumstances in which a follow-up might help. A selected public source can supply background. General knowledge in a hypothetical plan is guidance for the parent. The service has a separate verification path for specific facts.

For prepared automatic suggestions, a specific confirmed child claim can match one saved cue by wording. Partial speech may stage the question. A changed final, ambiguity about the role, a withdrawal, covered material, or a confirmed inquiry shift can prevent that suggestion from appearing. The existing Reasoner handles paraphrases and unprepared situations through the ordinary coaching path. Soniox supplies the transcript and the Governor admits the resulting live points.

The working note can contain the open question, ideas and contributions, and up to four source-linked hypotheses, attempts, or unanswered points. It retains the boundary of evidence that the decision assessed. A response can include up to two complementary directions in addition to the primary point. Each has an independent display ID, evidence and retirement. They use one automatic exposure set for the rolling limit. The parent sees an action, evidence and a short explanation when available. A pending refinement waits while the earlier wording's evidence is expanded. An invalidated point can still disappear immediately.

The parent ends the session. A request to stop an activity clears the relevant presentation while the conversation stays available. If the connection drops during review, the parent can retry from the review screen. In the review, **Plan a follow-up** opens the next editable plan from the selected question and exact saved evidence. The normal child, source revision, and consent checks apply to the new plan. **Download session record** downloads a local copy of the session data.

## Verification

Use the fixed transcript and injected-delay procedure in [the evaluation workflow](82_Evaluation_Workflow.md). Text playback leaves microphone capture and ASR outside the measured interval. Visibility and useful coaching are separate claims. A viewport replay records what is present for a returning glance, and a human rating is needed to establish usefulness, burden, or use.

The first-session Edge walkthrough can also inject a review connection failure and verify that the evidence-linked follow-up survives a reload. Use `python -B scripts/check-friend-pilot-ui.py --language ko --width 900 --long-lines --verify-follow-up --out .local/full-walkthrough/ko`. Add `--local-tls CERT KEY` to exercise the invite gate with a local test certificate and no public tunnel. These runs use authored provider responses and audio packets.

The Windows checks `scripts/check-inquiry-routes-ui.py --out <directory>` and `scripts/check-inquiry-screen.py` cover the save/restart/record/review workflow and the English and Korean viewports, respectively. They use local provider fixtures and make no paid requests.

[Plan restart and start in Edge](../reports/planning-entry-current-20261125/result.json) · [Three choices in Edge](../reports/planned-to-live-20261125/choices.json) · [Fixed transcript with 0, 3 and 8 seconds of additional delay](../reports/coaching-delay-20261125/REPORT.md) · [Activity retirement without a replacement](../reports/planned-to-live-20261125/retirement/C-control.json)
