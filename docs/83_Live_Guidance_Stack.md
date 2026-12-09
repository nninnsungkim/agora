# Live coaching options for parents

A conversation can open several lines of inquiry. When the parent glances at the Guided session, they can see questions and short explanations that still apply. New suggestions appear below the existing ones. The item the parent was reading stays in place, with its source turns expanded if they were open. The parent can continue talking without selecting or marking an item complete.

## Who should keep the museum map?

This authored English example illustrates delivery behavior.

| Conversation | Parent screen |
|---|---|
| The child says the museum repaired the map and should get to keep it. | *If a neighbor fixed your bike, who would own it afterward?* This puts repair and ownership in a different setting. |
| The child mentions visitors. | *Museums can exhibit borrowed maps. Who should get to see this one if it goes home?* Adds a way to separate ownership from access. The first question remains. |
| The child briefly points out a sea monster on the map. | Both questions stay in place. |
| The child says fixing a bike does not change who owns it. | The repair and ownership question has been addressed and comes down. The other stays. |
| The child says rolling the map would break the paper. | The access item changes in place to *Could a copy travel while the fragile original stays put?* |

## Coaching decisions and delivery

- The existing Reasoner reads the current conversation and all open items together. It can add one independent idea, retain the current items, retire a specific item or revise one in place. Prefer questions that still matter several turns later.
- The two prepared routes show their current move and its condition. If a parent has just asked the prepared question, the route can wait. The prepared follow-up appears once the same Reasoner advances that route using a confirmed child turn. The other route keeps its current move.
- A recording review export samples the full lead at first paint and approximately 30 seconds later. It reports `FULL`, `PARTIAL`, `ABSENT` or `UNOBSERVED` when the later sample could not run. The sample measures screen geometry. Parent attention and educational usefulness require separate observation.
- The parent ends the session with End. If the child finishes or declines an activity, the coach can quietly retire the affected points by display ID. An unrelated question stays in place. A spoken refusal can withhold a nudge for that moment; when the child opens a new inquiry, guidance grounded in that inquiry can appear. [Saved response replay and session control check](../reports/planned-coach-quality-20261125/activity-scope-after/REPORT.md)
- The request points to the unresolved question, the child's ideas and the parent's contributions from the last grounded working note, then identifies the confirmed turns that follow it. It also highlights up to three earlier child turns, eligible adjacent parent turns and up to two related earlier parent turns. These pointers help the coach read the child's idea alongside what the parent already asked or explained. Recent turns with insufficient evidence receive separate pointers. Full original speech and per-turn eligibility remain available. The existing model interprets the exchange and makes the coaching decision in the same call.
- When a parent has already asked an on-screen question, retire it and retain their words as evidence. Attributing an independent idea to the child requires new confirmed child speech. If a child develops an idea in response to the parent, cite the parent's question and the following child turn. A claim quoted from a book, a brief acknowledgment or ambiguously attributed speech cannot establish independent thinking.
- The existing feedback loop can record the child's later response even after the suggestion leaves the screen. Removal by itself cannot establish that the parent read the card or that the child learned. Existing safeguards cover self-corrections during generation, topic changes, transcript corrections, withdrawal of consent and the end of participation.
- Revisions to the same item require Governor approval. While pre-display checks are pending, the screen keeps the existing wording if it is still valid. Display confirmation completes the update. Actual reading and use are separate outcomes.
- The existing scope request can identify which displayed questions have been answered and which suggested insights the family has already reached. It checks each stack item against reliable speech newer than the evidence that produced it. The server retires each addressed item when the exact wording and cited turn still match. A question that remains open stays visible, and removal does not require a successor. If the request also checks a fresh draft, that draft keeps its normal commit before the addressed items are removed. This adds no model request or review stage.
- Reuse Soniox transcription and the existing topic check. During active discussion the decision cadence is approximately 20 seconds. The display ceiling is 10 automatic sets per rolling 60 seconds. Maintaining the stack adds no separate model call.

## Verification and execution

In a replay of the real school lunch discussion from the beginning, Edge displayed 8 cards before the change and 6 afterward. In a supplemental replay from 09:32, the updated coach displayed one question linking evidence 2 minutes and 47 seconds apart. None of the four model runs chose to retire an individual stack item. When saved responses were reconstructed on screen, only the first two cards in either full replay were readable without scrolling 10 or 30 seconds later. The report separates actual screen samples from reconstructed results. [Comparison and failures](../reports/school-lunch-stack-20261122/REPORT.md)

In the customer-facing session worker test, the parent spoke again while a response was in flight. The worker retained two items, retired one and revised the remaining item in place. A separate Edge check confirmed three display acknowledgments, two concurrent items, addition while source evidence was expanded, retention of the previous text while approval was pending and clearing after consent withdrawal. Both tests used authored responses. They cannot establish actual model judgment, speech-end-to-display latency or parent uptake.

The Python suite ran 820 checks, with 819 passing and one optional check skipped. All 43 JavaScript checks and 6 original evaluation harness checks passed, and the original 32 scenarios passed format validation. An iOS bundle was built. A separate check confirmed that a response prepared before source deletion cannot reintroduce deleted text into diagnostics on late arrival.

On Windows, open the [voice app launcher](../scripts/windows-agora-companion.cmd), choose a session and turn coaching on. With family-library and browser-test dependencies installed, reproduce the local checks with:

```powershell
python -m unittest tests.test_live_stack_flow tests.test_stack_delivery_guards tests.test_guidance_stack_state tests.test_stack_reasoner
python -m evaluations.coaching_loop.stack_screen
```

## Remembering the inquiry and choosing when to explain

Guided live coaching helps the parent take the child's thinking one step further. The parent speaks with the child. The coach does not score the child's abilities. The following behavior was added on 2026-11-22.

| Stage | Who decides what? |
|---|---|
| Listen | Soniox supplies provisional and confirmed text with speaker IDs. The server tracks the version and time of each turn. A speaker number identifies a voice, not a family role. When necessary the model infers roles from the conversation. |
| Remember | Within the existing coaching call, the model writes a short open question and identifies source turns for the child's ideas and what the parent has already asked or explained. The server validates speaker, confirmation and current inquiry scope for each ID. This memo can change even when no guidance appears. The next request receives the memo's last covered position and all subsequent source text within the input window. |
| Select help | The same model reads the session brief, original turns, relevant permitted family records, the parent's phrasing, previous suggestions and prepared investigations or sources. It may give the child room to form a question, or offer a concept the parent can explain once the child has already predicted an answer. The four capabilities guide judgment without requiring turn classifications or an aggregate score. |
| Prepare information | When a fact needs checking, the model can request search in the existing call. The server schedules a separate job if search is enabled and participation, source and budget conditions permit it. New speech does not block the job when its original evidence remains intact. Results retain a link to the turn that motivated the search. The next coaching judgment considers them alongside the latest conversation. |
| Display | During activity, 20 seconds is a target for checking. Reliable child speech can start preparation earlier. The coach can wait when it has nothing useful to add. The Governor checks consent, evidence, repetition and display limits. If the parent already asked a question or explained a concept, the coach can propose retiring that item. Display confirmation establishes what appeared. Evidence of reading or use requires a separate observation. |

The model's weights stay fixed during a conversation. The app updates the source turns and session memo supplied to the next request. The memo is a session interpretation. It does not become a permanent attribute of the child. Corrections, speaker changes and confirmed topic changes invalidate it. On server restart, the coach can infer it again from original speech. The server can discard an inaccurately sourced or attributed memo independently of the parent-facing text. A valid ID cannot prove that the model interpreted the statement correctly.

Remembering an earlier thought helps prevent asking the child to make the same contribution twice. If the child proposes a principle, its exceptions and limits can still be worth exploring. For a follow-up question already on screen, compare the thinking it invites with what the child actually said. If the child is already exploring the exception, avoid adding an equivalent suggestion.

**An explanation can stand alone.** If both the guidance and plan cite the turn that called for search, and the server has a valid source, the parent can receive an explanation without assigning the child another task. The implementation removes a case in which an empty next action incorrectly triggered checks intended for praise of the parent.

**Validation scope.** The change was implemented and its syntax checked. At the founder's request, behavioral and performance experiments were put on hold. Card content, latency and learning effects have not been measured for this change.

## Windows parent workspace

Run `scripts/windows-agora-companion.cmd`, choose a session, enable live coaching and start recording. In the Windows Astryx workspace the left column shows the transcript once and, when available, the open question supported by the conversation. The center presents a question the parent can say aloud, with optional context and evidence available on expansion. The knowledge section appears when it has a source. Families can turn on **Look up relevant facts** for one session to allow the existing search provider to check a topical question. A verified excerpt and source can appear while the coach waits.

**Ask Agora** answers an explicit parent question using eligible turns, current displayed guidance and available verified facts. After a child contribution, **Help them ask a question** uses that same private conversation to suggest a brief invitation for the child to frame their own question. The private thread lives in session memory. It is omitted from the transcript, family history and export. Ordinary new speech preserves the thread. A correction to evidence used by the chat clears it. The chat shares the existing model request budget.

Parents can start from a home recommendation, use **Start my topic** with their own wording, or request **Suggest openings** on that topic. Choosing a topic puts the opening in the center, with an optional follow-up when available. The parent can begin while preparation runs. After a reliable child contribution or the first live card, the opening yields to the live conversation. The coach uses its supported open question to focus on what participants are exploring. After a confirmed pivot, prior guide material and unshown drafts from the previous inquiry stay out of the active plan. The opening is setup material and never earns a coaching delivery receipt.

Manual **Pause** stops the microphone. The Windows Soniox path can hold the same connection for up to two minutes, within its existing time and cost limits, so **Resume** can reuse its speaker labels. Paused connection time counts toward the budget. If the connection expires or fails, the app identifies speakers on a new connection and shows a reconnection notice. The product does not retain audio or enroll a voiceprint for this. [Soniox keepalive](https://docs.soniox.com/stt/rt/connection-keepalive)

## When a running draft loses its evidence

The live stack checks newer confirmed speech against the current draft and visible points. Brief acknowledgments and clear continuations with no wording that suggests the advice was addressed pass without a scope request. Possible results, changes to a premise, and ambiguous shifts still go through the existing scope request. A confirmed change of inquiry hides the old stack even when no new advice is ready. A contradicted premise can retire an individual point within the same inquiry. The transcript stays available to the next coaching judgment. The local shortcut is deliberately conservative and requires separate model evaluation on natural conversation.

A brief facilitator handoff or logistical question skips review when it shares no meaningful terms with the current points or nearby discussion. An explicit, reliable announcement that a different exercise or a role-play is starting sets a boundary at final transcript receipt. A tentative or deferred activity stays in the existing semantic path when needed. The boundary retires guidance from the earlier task and fences drafts based on it. Both paths reuse the existing checks and keep original speech available to the next coaching request.

The recording review includes per-card `delivery_timing` and per-slot `scope_checks`. Follow the same turn from `final_received_at_ms` through worker start, generation completion, any scope decision and the browser render acknowledgment. `browser_display_measurements` adds the browser's paint opportunity, whether the lead was visible in the viewport at that frame, and a speech-end estimate when the provider word time can be aligned to the capture clock. A skipped check has a status and no measured duration. A draft prepared before transcription finishes can have a negative final-to-work offset. Headless Edge on a text replay can measure receipt through browser display. It has no microphone-to-transcript interval.

In the paced Guided stack, a confirmed change of inquiry or a reliable correction to an attributed source turn can invalidate an in-flight draft. The worker may start one replacement in that cadence slot while the obsolete request finishes. The obsolete result has no path to the stack or session memory. A follow-up in the same inquiry keeps its draft. Each request has its own model-output metadata and shares the provider budget. At most two requests can be in flight on this worker. The existing Governor controls delivery.

When an identified child starts answering a confirmed parent question, the existing worker can use its next request to prepare a short conditional question from earlier confirmed turns. The preview starts the work without entering the model input. The worker holds the draft until a reliable final from the same speaker confirms a short expression of uncertainty. Any additional completed speech, correction, permission change, or substantive answer invalidates this shortcut. A substantive answer can use the existing replacement path. An eligible draft still passes the existing Governor and browser admission path. The child's final is the timing anchor, and the words that support the draft retain their original evidence IDs.

In the controlled topic-change comparison, the new turn was confirmed at 5.100 seconds. A serial worker started the replacement at 12.200 seconds and received the simulated display acknowledgement at 15.250 seconds. With overlap the corresponding times were 5.200 and 8.250 seconds. Both conditions issued two authored provider requests and delivered the same card. The clock and acknowledgement were controlled in the test. Live provider latency, browser paint and educational value require separate measurements. [Reproducible comparison](../tests/test_coaching_supersession.py)

