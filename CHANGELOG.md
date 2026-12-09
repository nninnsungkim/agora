# Changelog

## Public preview verification

- Run the exported JavaScript test files explicitly on Node 22.
- Export the application and development tests with the full bilingual
  catalog and preserve the recorded publisher permissions and source credits.

## Native desktop release candidate

- Build a Windows NSIS local test installer and add separate, signed
  Windows and macOS release configurations for a permanent account host.
- Apply Figma SDS tokens and shared primitives to account, planning,
  live coaching and workbench. Keep Pretendard for English and Korean.
- Share hosted daily cost admissions across planning, speech, model
  requests and allocated project turns. Keep unpriced holds in the ledger.
- Add native download slots, a versioned catalog rights inventory and
  device smoke checks.

## Hosted desktop launch preparation

- Add bilingual install and microphone help for the Agora web app.
- Use operators' private invitations and recorded consent verification for hosted admission. Keep that journal separate from household snapshots.
- Add integrity-checked backup and restore commands that do not replace existing directories or reopen an older snapshot after a guarded privacy change.
- Add a local health check and document staging, provider limits and recovery.

## Retiring prepared coaching cards

- Drop a prepared question when a reliable child final supplies its reviewed answer sequence. The existing scope request can also retire a prepared point during a substantive change of subject before any replacement is available.

## Reusable public lesson preparation

- Load vetted, bilingual comparisons and small trials for pinned catalog editions. Link known factual questions to the existing publisher readings and reuse the stock material without a preparation model request.
- Keep household plan bindings and live eligibility checks. A missing or mismatched bundle follows the existing preparation path.

## Localized Workbench edits

- Let Codex return literal replacements for the selected working edition. Match its source hash, reject ambiguous or overlapping replacements, and validate the rebuilt page inside the existing preview flow.
- Keep previous editions available. New projects and broad redesigns can still use full documents. An explicit next request after a rejected edit uses the full-document path.

## Editing a reviewed session plan

- Apply an explicitly scoped first-question or materials replacement to the reviewed version. Use a small structured rewrite for requests such as shortening the first question.
- Rebuild a complete plan when the parent changes its educational purpose. Keep the previously approved version available until the parent saves the review.

## Live coaching request selection

- Keep standalone parent listening cues in the transcript while reusing the existing coaching decision, including when it chose to wait. Preserve the normal scope check for answers, corrections and changes to the inquiry.
- Let a confirmed child request for help or explicit revision start the existing coaching work when only a parent listening cue follows. Keep the usual cadence for routine speech.

## Workbench connection reuse and usage receipts

- Prefer the idle Codex connection that holds the previous completed turn for the same chat. Other chats can still run in parallel. Rebuild the native thread from stored history and its confirmed artwork when the connection or source no longer matches.
- Check for erased messages across the full conversation before dispatch and before saving a completed result. Keep provider token deltas in new turn receipts and mark partial counts when available. Older receipts keep their original meaning.

## Workbench companion check-ins

- Ask whether to revisit an artwork after the child tries a working edition. Let the child confirm a suggested time for tomorrow or pass. A due invitation opens the same conversation and selected editions.
- Offer optional Windows alerts while the workbench is running in the background. Alerts omit the child's words and the project name.

## Windows adult Codex trial

- Add one launcher for the native Codex workbench and the live family session path, with its own saved Windows profile. The launcher checks the isolated Codex App Server profile before opening Edge and displays the adult-rehearsal notice.

## Workbench project reminders

- Children can confirm a local reminder from the workbench composer or the explicit reminder control. It opens the original conversation and its selected working editions without starting a Codex task.
- Pending reminders survive a restart. A confirmed time is announced once in a foreground workbench during delivery hours. Children can reschedule, dismiss, or clear reminders for a project.

## 2026-12-04 — Desktop rehearsal candidates

- Package the local workbench and family session experience for Windows x64, Apple Silicon, and Intel Mac. Include pinned runtimes, a versioned Windows installer, a macOS app bundle, and checksums for the release files.
- The desktop rehearsal uses local sample projects and speech without requesting microphone access or sending external requests. Its data stays in a separate local profile.
- Parents can delete a workbench project from family project history. This revokes saved previews and removes dependent evidence and plans. Minimal dispatch receipts preserve the turn allowance without retaining project dialogue or code.

## 2026-12-04 — Workbench projects in family sessions

- The existing Explore feed can suggest a session based on a child's own workbench message and its saved edition, including work the child has not exhibited. Only an explicit return request sends it into the continue row.
- The normal plan opens the original message and a sandboxed preview of the referenced edition. Direct and assisted edits can retain the reference. A replacement topic drops it. Saved plans and both coaching paths use the same child and source checks when reopened.
- A corrected or erased message invalidates old recommendations and dependent plans. Family session speech and reflections stay with the family session and do not modify the workbench.

## 2026-12-04 — Workbench projects and family gallery

- Keep multiple projects and conversations on the same PC. Reopen original messages and saved versions after a restart. A project can have one active edit while a separate project runs on a second Codex connection.
- Choose a working version to edit or share. The family gallery keeps the chosen version until the child replaces or removes it. Parents can open the original project conversations and associated versions through read-only project history.
- Opening a project, playing a saved version and managing the gallery make no model requests. Existing local workbench conversations are linked to their first saved project on first use.

## 2026-12-04 — Workbench browser projects

- Codex can return an interactive single-document project alongside its reply. Agora saves an immutable version, opens it in a script-only browser sandbox, and links the version from the original conversation turn.
- A project that fails to render shows its failure in the workbench and leaves the last working version available. The workbench records reply receipt, preparation, first successful render and first interaction separately.

## 2026-12-04 — Local workbench conversation

- A parent can open a child-scoped workbench on the Windows local family host. The workbench keeps typed requests and Codex replies in the family database. A scoped tab can look up a request, direct or stop an active turn, and recover saved dialogue after a restart. Duplicate requests reuse the saved turn.
- Added the Codex App Server adapter for adult rehearsal with a fictional family. The text-only connection disables command execution and uses an isolated runtime directory. The rehearsal counts admitted turns and records reported token usage. It does not establish a dollar spending ceiling.
- In PowerShell, run `./scripts/start-family-voice.ps1 -Workbench` to open the local workbench. Real adult rehearsal also requires `-AdultCodexRehearsal`, a separate `-DataPath` for a fictional family, and a Windows user `OPENAI_API_KEY`.
- The App Server now starts in a private, temporary Codex profile. Text turns use a named read-only permission profile and open without an execution environment. The installed Windows Codex completed a reply, accepted steering, and honored Stop in Edge against a loopback Responses fixture. OpenAI authenticated the configured key for model listing. Generation against the paid endpoint remains unverified.

## 2026-12-01 — Reusable comparisons and experiments

- New session preparation produces concrete comparisons and small trials that can fit different child responses. A clear match to confirmed speech can display through the existing Governor. The live coach can use the prepared material on its normal request when the family refers to a shared object or idea in different words. Facts still resolve to source text attached to the plan.
- [Implementation and Windows Edge replay](reports/reusable-session-material-20261201/REPORT.md)

## 2026-12-01 — Prepared counterexamples and clues

- A session plan can prepare a two-case comparison that changes one condition, or a small clue tied to a specific unresolved question. Confirmed speech can release a matching move through the existing delivery rules without another model request. Already addressed or ambiguous options stay quiet.
- [Verification and source limits](reports/prepared-live-opportunities-20261201/REPORT.md)

## 2026-11-29 — Fast coaching during a continuing inquiry

- Fast cards can use the background ledger, source-linked earlier thoughts, practice preferences and recent rendered wording. Stable child previews may prepare one private draft per slot. A compatible final passes through normal validation and delivery.
- Session preparation can supply conditional moves, a bilingual glossary and reading-linked questions. Windows supports a local multilingual matcher. Session-end metrics distinguish observable use, missing observations, speech-to-paint timing and attributable text cost.
- Actual card comparisons, reversal checks, new-topic misses and evaluation coverage are recorded in the [Windows verification report](reports/fast-coach-20261129/REPORT.md).

## 2026-11-27 — Featured conundrums

- The Windows home can open ten prepared conundrums in English or Korean, one per topic. Each plan has two conditional paths. Adapted plans carry their credits, rights links and change notices through the plan editor and saved sessions. [Collection and sources](content/conundrums/README.md)

## 2026-11-26 — First-session walkthrough

- Plans show repeated opening and activity text once. Distinct activities stay visible and saved plan content stays intact.
- A lost connection during review clears the loading message and lets the parent try again. The completed session stays available, and the review labels the file action as a download.

## 2026-11-26 — Guided sessions and invite recovery

- A prepared follow-up appears when the coach advances its route using confirmed speech. The recording review export measures whether the full lead is visible at first paint and roughly 30 seconds later.
- If optional coaching or review fails its connection check, the parent can explicitly start transcription only. The live session pauses capture when the browser goes offline and can resume in the same tab. The parent can finish even if the final audio flush fails.

## 2026-11-26 — Projects

- Projects can start from the family's own idea or an earlier conversation. The parent can set milestones, capture attempts without a recording, leave feedback on a specific version, and confirm a finished result. Project history exports to Markdown. [Family projects](docs/86_Family_Projects.md)

## 2026-11-26 — Bilingual reading and live wording

- Plans, live cards and reviews share a locally served Pretendard typeface. Korean uses word-based wrapping, with emergency breaks for text too wide for the viewport. The web pilot uses independently written English and Korean controls for planning and review.
- The family voice coach asks for a line the parent can say aloud, with support kept in separate evidence and explanation fields. The narrow Edge walkthrough checks the downloaded font, line wrapping and absence of horizontal overflow in both languages.

## 2026-11-26 — Browser invitation for one family

- The Windows host can serve the family pilot through a temporary HTTPS link. The invited browser exchanges the link once for an expiring cookie. The host keeps provider keys and the invited household has a separate store. [Web pilot](docs/85_Friend_Web_Pilot.md)

## 2026-11-25 — Plan, guide and revisit a conversation

- The Windows home opens the selected question or activity in the plan editor. A saved version can be reopened and started with its original sources, age preference and time settings. Closing a review can lead straight into editing a follow-up from the child's question and verified transcript references.
- Live preparation keeps optional directions close at hand and can reuse a source-safe prepared question after a matching confirmed final. The existing coach keeps a brief source-linked note of hypotheses, attempts and unresolved questions. The screen defers changes to a point whose earlier evidence is expanded while its wording remains valid.
- The replay tools can hold identical provider responses for different real wall-clock delays. They report delivery and visibility evidence separately from parent ratings. [Workflow](docs/84_Planned_Guided_Conversation.md)

## 2026-11-25 — Activities from everyday materials and book photos

- Photo planning now selects up to three source-bound records for play preference, relevant experience and topic. The opening can build on something the child has already tried, with an easier entry and an optional twist in the parent guide. One vision request and one planning request serve an ordinary photo session.
- A materials photo can supply visible features of an ordinary object, such as a length of string, clay or a pile of sand. Session creation proposes a concrete use and an optional next thing to try using what the family has on hand. Parents can preview the activity before starting it.
- Photo recognition captures visible book clues. With lookup enabled, a cited reference matched to the printed title and author gives session creation concrete story material. The book reference stays linked to the reading guide.
- Reading guides invite a short question when the relevant scene comes up. When a reference is unavailable, the guide can use a visible picture or something to look for together on the page.

## 2026-11-23 — Measured joint and parallel investigations on the recorded adult lesson

- Replayed the same 493 Soniox events in Edge and compared a joint question/counterexample request against two concurrent requests. Collected independent evidence for provider cost, painted wording, later visibility and whether the conversation still offered a use for a point. The comparison runs outside the production scheduler. [Primary comparison and eligible-source follow-up](reports/question-counterexample-20261123/REPORT.md)

## 2026-11-23 — Start fresh coaching while an obsolete request finishes

- A confirmed change of inquiry or a reliable correction to evidence in a running draft can release its place in the Guided worker. The replacement uses the same provider budget and display checks. An ordinary follow-up keeps the draft.
- In a controlled replay, the same corrected course of discussion produced one card with two requests in each condition. The time from the new confirmed turn to simulated display acknowledgement was 10.15 seconds with serial generation and 3.15 seconds with overlap. [Worker behavior and evidence limits](docs/83_Live_Guidance_Stack.md#when-a-running-draft-loses-its-evidence)

## 2026-11-23 — Inquiry continuity and the Windows session feed

- Reuse a scope judgment across a pending draft and the visible point when their evidence intervals join. Simple floor handoffs can keep the current point, leaving the scope budget available for changes in the inquiry.
- In a controlled worker replay, an ordinary follow-up required one scope call where it previously required three. In a second replay, a parent's “Go on” after display left the generation count at one instead of two by 20.8 seconds. The child's next substantive answer triggered generation with both turns available. These checks use authored responses and a controlled clock.
- Use the first Soniox role-assignment request to prepare an optional role-independent question from completed words. The coaching Reasoner receives the private draft after attribution. The existing Governor controls delivery.
- Rank three startable session ideas from child-specific history, interests, activities, actual prior session selections and shared public feeds. Source-linked selections carry the original revisions into preparation and coaching. Parents can inspect family evidence or the news source on the Windows home screen.
- On November 23 the public feeds returned 20 articles, two eligible for the new data inquiry. Edge displayed the NOAA recreational fishing data article with a fictional family's other choices and opened the sampling question shown on the home screen.

## 2026-11-22 — Coaching architecture and documentation refactor

- Consolidated existing live-coach decisions and documented the current components, data flow and yes/no decisions. Repository-authored Markdown is in English and source data preserve original wording. This refactor carries no claim of improved latency or educational quality.

## 2026-11-22 — Inquiry memory and source-grounded knowledge coaching

- The existing Guided coaching call can remember open questions, the child’s ideas and turns in which the parent has already contributed. In the same request the model can select a fact for the parent to explain, a next investigation or waiting.
- A child’s earlier idea can be developed further. Stack decisions now see the thinking that the question in the recent coaching plan invites, distinguishing mention of its premise from a child already addressing the follow-up.
- Search preparation can continue after new speech when the original evidence is still valid. Results retain the motivating turn ID and are read alongside the current discussion at the next coaching decision.
- The server handles corrections, topic changes, consent withdrawal and late responses. Behavioral testing was paused. Only syntax was checked. [Operation and validation scope](docs/83_Live_Guidance_Stack.md#remembering-the-inquiry-and-choosing-when-to-explain)

## 2026-11-22 — Difference between coaching and questions that connect the child's previous remarks

- The same old child's comments are presented with the original ID next to the current question. The stack identifies the questions that parents have already asked, the child’s first straw, and the answers that the child has developed after the question.
- After payment recovery, the actual model and Edge confirmed 8 chapters before, 6 chapters after, and 3 chapters after and after the 09:32 replacement. The updated condition produced 1 card that introduced a comparison by citing two turns 167 seconds apart. The supplement preserves the actual screen in the baseline for +10·+30 seconds. The other side of the record is the record of the resurrection. [Real card, show delay, verification range](reports/school-lunch-stack-20261122/REPORT.md)

## 2026-11-22 — See multiple questions and knowledge in live coaching

- In the Guided session, parents can see suggestions that are still available. Retire each item the child has already addressed using their actual words as evidence. If its premise changes, revise the item in its original position.
- Reuse existing Reasoner and Governor. During the conversation, the response was verified by adding, maintaining, removing, modifying, and withdrawing the actual Edge screen. [Implementation and validation scope](docs/83_Live_Guidance_Stack.md)

## 2026-11-22 — Offline regression, quality review, development/verification separation

- Reuse existing parser, engine, metadata verification, and person review screens `evaluations.coaching_loop.benchmark` Added start. The company has passed 28 actual responses (Engine 12, parsing 2, metadata 14) and 77 existing tests. 0 new paid calls, network requests or model generations.
- Separates the code stability PASS and the person quality NOT_REVIEWED, and verifies the data, response, and package hash of the review export. When the watch goes missing, it fails even if the text is the same. It does not create quality scores or learning effects in technical grades.
- Separated the 7 development families from the 2 source conversations reserved for validation. Block cross-leaking of derivative conversations/same student/tuttor/session. The original text is 42-64 minutes of math and has not yet been reviewed for language and fitness.
- Fixed sleep competitions for existing snapshot tests with real event synchronization. 17 passes related to final reinforcement, excluding 1 choice of 797 passes after the initial total failure log retention. Soniox Governor 101 files are the same. [Procedure](docs/82_Evaluation_Workflow.md) · [Regression results and scope](reports/eval-process-20261122/REPORT.md).

## 2026-11-21 — Prepare real coaching workers for final follow-up

- Checkpoint added an evaluation tool that was distinct from direct reasoning. Restore the archive state of the two existing cases, and the actual CoachingJobs determines the call, verification, and storage during streaming. The product source, Soniox, Governor, remains the same.
- Before creating and sending existing subject verification, we checked the shared book, call count in progress, error and miscommit retention. 69 focused checks and 781 Python checks passed, with 1 optional check skipped. All 6 original harness checks and all 32 input records validated.
- The actual model has not yet been called up for new cost approval. The resulting fixture success is not counted as the actual model follow-up observation performance. [Test Preparation and Conditions](reports/feedback-worker-20261121/PLAN.md).

## 2026-11-21 — Record of follow-up observations that were missed as conversations continued

- Neither case of the amendment was observed until four subsequent judgments. Display the candidate speech ID of the unobserved opportunity rendered in the existing request, and serialize the review in the same output before the plan. It does not combine observational use and success with code.
- There is no active instruction and no observation. Without new coaching, you can record your child’s independent thinking, uncertainty, and questions clearly. Soniox, Governor, cadence and worker are unchanged. This added no review stage or model call.
- 19 of 20 actual requests answered, 1 stream error. The clarification of the question was recorded with the original statement at 51.035 seconds in the first modification and 48.901 seconds in the further revision. The final instructions do not result in the two cases being re-executed together, but the last failure and subsequent record retention were distinguished.
- 773 Python checks passed and 1 optional check was skipped. The 6 original harness checks and 32 data records validated. The actual family effect, voice and screen delay was not measured. [Structure](docs/81_Continuous_Followup_Recording.md) · [Real time, real record.](reports/feedback-continuing-20261121/review.html) · [Failure and limitations](reports/feedback-continuing-20261121/REPORT.md).

## 2026-11-21 — Validate the utilization and response of existing feedback loops

- The child first blocked the error of linking the words to the subsequent response of the later parent. Independent child observation without normal speech overlap and parent connection is permitted. Wrong add-on evaluation only, except for existing isolation routes.
- Do not create duplicate observations for the same opportunity and parent/child evidence just because the wording changed. New rules and regulations will be eliminated. The Soniox Governor/Prompt/Reasoner cycle/review phase was maintained.
- In the actual 12 sessions of the 6 terms and conditions x 2, 4 of the 7 reviews were saved, 3 incorrect attributions were excluded from the existing render verification, 5 none. The observation did not exaggerate the understanding, cause and effect, but the actual use and learning effect of the family is unverified. The new time-repair is offline. Python 745 passes, with one exception. [Structure and terminology](docs/80_Coaching_Use_and_Child_Response_Audit.md) · [Actual responses, turn evidence and limitations](reports/feedback-loop-20261121/REPORT.md).

## 2026-11-21 — Present and previous points of discussion when parents are back on the screen

- Display the range of conversations in the current argument, and compare the previous phrase in What changed for actual approved replacements. Do not misplace other drafts and WAITs with information about the current card changes.
- It is the same with the home and the home. If removed without new guidance, it will not restore the old text, and will also exclude any history that has been invalidated from the list. Retain Soniox, Governor, cadence, model, prompt and the existing review stages.
- All 9 authored lifecycle tests passed in actual Edge, along with 735 Python checks and 41 JS checks. The suite skipped 1 optional Python check. The new paid call is 0 times and the model quality, 20 seconds transfer rate and parental use effect were not measured this time. [Implementation](docs/79_Coaching_For_Returning_Attention.md) · [Screen·Check·Limit](reports/glance-delivery-20261121/REPORT.md).

## 2026-11-21 — Connect to a real start to prepare for an asynchronous exploration of the selected session

- Preview and start text questions, prepare three exploration directions for a session selected in Companion's Start together. The start does not wait, it passes as an optional material between existing coaching tasks. Reuse the provider and call budget and retain Soniox, the Governor and the existing number of review stages.
- Reuse of duplicate selection, cancel the queue operation, separate child and source, correct and delete, cancel the consent and check the invalidation of restart. The number of exposures is maintained after applying unmarked plan and selection ID.
- The first 10 of the 18 sessions were not funded by coaching after the preparation. In the additional 8 calls, all 5 actual coaching requests received the preparation pool. The results were 4 valid WAITs, 1 basic card and 0 explicit preparation selections. The first step is to increase the speed of creation. Python 719 runs, 718 passes, 1 selection, JS 36 passes. [Implementation](docs/78_PreSession_Preparation_Flow.md) · [Real data, card, call book and limit](reports/session-preparation-20261121/REPORT.md).

## 2026-11-21 — Replacement of the quest by continuity and comparison

- The creation and the existing topic confirmation are used together with the original material. The actual subject boundary is maintained by original and version verification except for the old goal.
- The existing comparison is matched to the remaining value of the current card and the lost value obtained by replacement. The same or weaker ALTERNATIVE is maintained in periodic paths. Retain Soniox, Governor, model, screen and the existing review stages.
- With the same two source conversations, 32 actual model calls and Edge, the false t2 split disappeared. The original perspective remained for about 49 seconds instead of being replaced by the flower explanation. The knowledge of the past was inextricably altered, and the best value of the late screen was not known. Python 681 passes with one exception. [Real card/maintenance/replacement point/limit](reports/inquiry-retention-20261121/REPORT.md).

## 2026-11-21 — Reuse until subject confirmation results from the same exploration are delivered

- A successful SAME result retains the exact source prefix and versions. For a non-extending 3-second window, subsequent speech alone cannot force reconfirmation or discard the draft. Re-read the text and make a review of the stars. Retain correction, consent, evidence and explicit-pivot checks alongside Soniox, the Governor, the prompt, the model and the screen.
- Same open parent–child two original texts, 20 new actual models·Edge confirmed the subject 10→8 times, Mark 2→4 chapters. The same rapid and deep improvement of the draft is not unconfirmed, and there are still excessive, weak replacements and budget cuts. 665 of Python 666 passes, 1 choice excluded. [Implementation](docs/76_Scope_Confirmation_Reuse.md) · [Real cards and limits](reports/scope-release-20261121/REPORT.md).

## 2026-11-21 — Real Parents–Continuous Coaching Assessment with Children’s Original Text

- Instead of virtual conversation and math tutoring, two cases of child-inquiry were used to explore real parents published in CC BY. Preserve original wording, speakers and fillers. Separate estimated transcript timing from actual screen measurements. Only the evaluation adapter and independent verification tools have been modified.
- Each card was shown in the actual 20th edition of Edge, but the stronger draft was put on hold and left with initial guidance from the existing subject. It differentiated user value, delivery bottlenecks and budget limits, and maintained the Soniox, Governor, and Coaching prompts and product code. [Original and real screen results](reports/parent-child-replay-20261121/REPORT.md).

## 2026-11-21 — Preparing for early exploration and context for source-linked conversations

- Family context search conveys relevant questions and forward-to-back responses in the same parent/child end session. Maintaining the current confidence level, consistency, and text budget. Compiler's existing summary preserves the learners' practical attempts and unresolved points.
- The early coaching request also forwards the existing preparation exploration pool and puts the selection in a single generation before planning. Retain Soniox, Governor, UI, coaching prompt, model and number of review stages.
- The 18 approved real-text tests confirmed different representations of the preparatory format, but the depth advantage of Compile and general speed and learning improvement are not proven. Initial assessment errors and interruption requests were reported. [Real answer, testing.](reports/inquiry-context-fix-20261121/REPORT.md).

## 2026-11-18 — Reduced initial role requests based on actual sound

- The same 90.5 second public meeting audio source was compared to the actual Soniox default, OpenAI, Edge. When all roles are uncertain, ask for a small role contract in the same model instead of full coaching. When the role is set, use the existing production/verification.
- In the 31st real-world response, the role assignment and the cards were zero on both sides. The request median is 2,499ms → 2,272ms, and the actual creation/indication delay is unverified. The new role/existing scope operation also reflects the number of diagnostic responses. [Real answers and limitations](reports/soniox-coach-display-20261118/ACTUAL_REPORT.md).

## 2026-11-17 — Create and revise a complete session from one prompt

- Generated choices keep a short spoken opening and can include a full parent guide with expected duration, materials, exploration and wrap-up. The selected draft accepts a follow-up edit in the same editor and goes directly into the current session path.
- Companion shows a selected guide at recording setup. Drafts remain setup material for the existing coach, with source revision checks and the original parent intent carried through a revision. [Usage and test scope](docs/56_Short_Ideas_and_Coaching_Diagnosis.md#%EB%B6%80%EB%AA%A8%EA%B0%80-%EC%A7%81%EC%A0%91-%EB%A7%8C%EB%93%9C%EB%8A%94-%EC%84%B8%EC%85%98--2026-11-17).

## 2026-11-17 — Timely recommendations

- Ready to explore adds up to two English sessions from recent official NASA, NOAA and FIDE stories. Each card has a dated source, opening, branching exploration and wrap-up. Recommendations use existing local child interests and a shared daily public-feed refresh.
- The existing session keeps its chosen starting point when the feed changes. Unsupported or stale stories are skipped. [Feature and browser verification](docs/72_Timely_Session_Recommendations.md).

## 2026-11-17 — Six guided sessions drawn from alternative schools and home learning

- Added a door-rule debate, a one-mark museum, a moon-base escape, a pocket arcade, a one-push machine and a paper-tray delivery. Each includes a first move, options tied to what the child does and a concrete ending.
- The Prindle discussion guide is credited as a CC BY 4.0 adaptation. Five original sessions link to the education cases that inspired them. [Activities and credits](content/learning_guides/README.md).

## 2026-11-17 — Playable guided sessions

- Rewrote all seven guided sessions around a choice the child can try immediately. The parent plays the other side, reveals a clue, or responds to an actual result. Sessions end with a verdict, a rematch, a new deal, or a final launch.

## 2026-11-17 — Source-adapted guided sessions

- Added seven complete English discussion, story, math, science and design sessions with preparation, exploration and wrap-up. Each includes source credit and optional investigations for the existing coach. The guide shelf opens from the conversation picker and one guided session appears in the default choices.
- Captured four source pages directly and reviewed three access-limited pages through public browsing. [Session catalog, source rights and capture record](content/learning_guides/README.md).

## 2026-11-17 — Build on the child's thinking and keep in-scope cards

- Scheduled coaching uses source IDs for the current inquiry so the same generation can build on a child's specific idea or supply a starting point when it is missing. The existing scope worker can also confirm whether the screen's current card still fits. Edge checks an unpainted scheduled delivery before rendering it.
- Four paired Edge replays used 25 approved text requests and displayed six cards. A same-topic follow-up kept the original card through replacement. A confirmed implicit pivot removed its old card in 4.176s without a successor. Two scheduled slots had no displayed card. [Actual cards and measurements](reports/paired-inquiry-20261117/REPORT.md).

## 2026-11-17 — Start the first discussion check earlier

- The first check starts when a ready draft has new reliable completed speech. A second check remains available near the same 20-second deadline. Matched actual-model Edge replays displayed 8→10 cards and 2→4 within 20 seconds of the previous display or dialogue start. The amended run captured one old-topic towel card after the display race. [Measurements and exact cards](reports/early-scope-20261117/REPORT.md).

## 2026-11-17 — Windows companion and recording performance

- Deferred history and catalog work from the Messages startup path, batched source validation, and used a compact acknowledgement for browser PCM uploads. Coaching health reads transcript eligibility without rebuilding the model packet. [Local measurements](docs/71_Windows_Companion_Pilot.md#local-performance-pass--2026-11-17).

## 2026-11-17 — Live companion replies and adult recording handoff

- Short replies use the existing OpenAI session creator with a bounded fictional context packet. The selected question opens the existing Soniox recording and live coach after adult consent. The recording stays separate from fictional history. [Windows usage and verification](docs/71_Windows_Companion_Pilot.md).

## 2026-11-17 — Windows companion pilot

- The Windows app window opens a local inbox with a source-linked invitation from fictional family history. A brief reply revises the question and the chosen invitation starts an existing text session. The offline pilot uses the public MIT Untitled UI composer and button primitives. [Usage and checks](docs/71_Windows_Companion_Pilot.md).

## 2026-11-17 — Starting points from family history

- Three choices appear together, with room for a source-linked continuation. Twelve authored mysteries, perspective questions, making ideas, and experiments complement the existing 100 conundrums. A brief idea from the parent can generate three openings using a small relevant packet for the selected child. [Implementation and test scope](docs/56_Short_Ideas_and_Coaching_Diagnosis.md#family-history-and-starting-points--2026-11-17).

## 2026-11-17 — Review a completed conversation

- The parent can request coaching after ending a conversation. A separate model task reads the completed transcript in sequence and returns grounded feedback on what worked, what to try next, and an idea worth revisiting when supported. Each point includes original transcript quotes.
- The adult Soniox prototype offers an option for coaching after recording, independent of live coaching. The server keeps the review with the latest finished session in memory and clears it when the session is replaced, its transcript changes, or consent is withdrawn. [Implementation and test scope](docs/70_Completed_Conversation_Coaching.md).

## 2026-11-17 — Build on a proposed test in scheduled coaching

- The existing check can cite a turn that already supplied the pending draft's main contribution. One refresh can build on the child's test while the current card stays visible. A bounded wait for a child to finish responding can put the proposal in the first draft.
- Both real Edge replays delivered eight of ten scheduled cards. The towel card used the child's test and discussed its measurement. The newspaper card developed the child's idea of reaching people who already had the paper. The fog replacement missed after using both checks, and the cold-spoon slot was still pending at capture. [Actual cards, timing, and limitations](reports/recap-fix-20261117/REPORT.md).

## 2026-11-16 — Check implicit changes of inquiry before scheduled delivery

- When reliable completed speech arrives after a draft was prepared, the existing Reasoner checks whether the family is still pursuing the same inquiry. An ordinary follow-up leaves the card in place. A confirmed change retires the old card, discards any draft built before the change and permits one refresh for the original deadline. The check uses the same worker and can delay a slot. Soniox, Governor and the 20-second deadline grid are unchanged.
- Both cue-free real-model replays kept the overtaken draft off-screen. Eight of ten in-conversation slots displayed. One false reset withheld a fog card, and one school-paper slot exhausted the evaluation's scope budget. After a confirmed change, the check now reads only the current inquiry. In two additional paid checks on the saved follow-ups, the fog hypothesis changed from a false reset to a continuation and the school-paper follow-up remained a continuation. [Exact cards, timing and validation limits](reports/implicit-discussion-scope-20261116/REPORT.md).

## 2026-11-16 — Refresh drafts overtaken by an explicit new question

- A reliable completed change of question or scenario retires the old scheduled card and invalidates any draft that predates the change. The existing worker can prepare one replacement for the original slot. A late replacement keeps its original deadline, and repeated changes cannot start an unbounded loop. Soniox, Governor and the 20-second cadence policy are preserved.
- On the same two scripted conversations, the old draft stayed off screen in both passing traces. Window fog refreshed at 63.884s, 3.602s after deadline. School-paper correction refreshed at 62.350s, 2.086s after deadline, on the rerun after fixing a quoted-headline edge case. Both later slots stayed on the original grid. The original school-paper failure remains available for review. [Exact cards and browser timing](reports/discussion-timing-20261116/REPORT.md).

## 2026-11-16 — Keep prepared investigations from repeating after a shift

- The existing scheduled call now sees evidence-linked contributions already displayed and starts from the newest completed question. An acknowledged prepared ID leaves the available list and cannot count as a fresh card again under that ID. The model still judges semantic overlap. Soniox, Governor and the 20-second cadence stay in place.
- Four fresh browser runs on two new fictional discussions used all 24 authorized calls. All 20 due slots rendered and 17 arrived within one second after deadline. All four slot-three requests missed a pivot that arrived while they were in flight, so old-topic cards still rendered around 60s. All eight later cards followed the new question when it entered model context. Prepared and current each gave three strong cards. [Actual cards, timing and limitations](reports/investigation-transfer-20261116/REPORT.md).
- 482 Python tests passed with one optional skip. 34 JavaScript tests and six original harness tests passed. All 32 original synthetic cases validated, and the review displayed all 20 exact cards at desktop and mobile widths.

## 2026-11-16 — Three-way coaching context comparison

- Added an evaluation-only replay of the current input, clearer conversation context, and clearer context with prepared investigations. Used identical AI-story and garden-vote timelines, the same Terra model and prompt, and the existing 20-second delivery and Governor.
- All 42 approved text-only calls rendered their cards in Edge. All 36 slots due during discussion rendered within 0.509s after their deadlines. Six cards appeared after the scripted source. Three further tail attempts were blocked before dispatch by the budget cap. Soniox and Governor hashes matched.
- Prepared and current each earned six strong cards out of 12 during discussion in assistant review. Preparation surfaced a concrete authorship test and brought the ballot distinction forward by 39.785s. Clearer context varied by topic. [Exact cards and timing](reports/investigation-comparison-20261116/REPORT.md).

## 2026-11-16 — Scheduled fresh talking points

- Implemented the founder's explicit20-second fresh-card requirement with one deadline scheduler, adaptive preparation lead, unchanged Governor and render-ACK accounting. Maintained Soniox startup attribution, transcript/correction/consent safeguards and historical non-scheduled mode. No added reviewer.
- Scheduled generation uses completed qualified evidence while newer speech is partial; excludes unfinished words and leaves live state unchanged. Stops consuming new-delivery slots on old-draft rechecks. Records due misses before idle suspension.
-50 actual approved text requests:36full-source calls/29modelcards,13focused calls/13cards,1partial-speech probe/card. Full-source worst gap60.221s; quality remains mixed. Probe rendered20.010s but its post-capture formatter failed; metrics recovered offline, raw failure retained. No full-session rerun of final input-scope fix.
-480Python passed/one optional skip,34JS,six original harness,32valid cases. [All actual outputs, timing, quality assessment and limitations](reports/cadence-20261116/REPORT.md).

## 2026-11-16 — Real 11:26 conversation and no-successor removal

- Replayed120 original human tutoring turns/1377 partial-final events with38 approved real model calls and actual Edge display. Seven model cards; strongest retained195.817s through10 keeps. Later OUTDATED/null clears the old math card without a successor; empty38.420s through11 more source turns.
- Measured7.671s removal after reviewed evidence and18.671s from the first logistics question. Full model-card display5.110–15.964s, median6.915s. All production hashes including Soniox/Governor unchanged; no additional review stage.
- Preserved failures: late fixed Governor closing message and an evaluation adapter idle-cleanup exception after source completion. Fixed only evaluation detachment and server-error recording;24 focused checks pass, no new paid full replay of that fix. [All actual cards, screenshots, timing and limits](reports/authentic-retirement-20261116/REPORT.md).

## 2026-11-16 — Real browser removal without a successor

- Verified the existing implementation with six actual Terra calls and an authored continuing conversation in Edge. One fresh card appears, is retained while relevant, and disappears4.187s after the wrong worksheet is identified; the actual response has null guidance and evidence-backed OUTDATED.
- Five later turns and three later null calls follow; no active guidance returns through100.031s. All9 finals/148 events exact; no output, API, browser or feed errors.22 focused offline tests pass. The105s sample was not reached and is not claimed.
- Added evaluation-only case/wrapper and optional scheduled screenshots. All production hashes including Soniox/Governor unchanged; no new review stage. [Exact card, screenshots, timing and limitations](reports/retirement-gap-20261116/REPORT.md).

## 2026-11-16 — Complete retirement-boundary retest

- Ran the prepared task/givens distinction without further production edits:37 of40 newly authorized real text calls, same10:13 area dialogue from empty history,6 displayed cards and29 valid keeps.
- The four-region investigation survives both revised answers and the tutor's hint, with8 valid keeps over155.327s. Old-square guidance disappears7.472s after the new rectangle (previously about74s); replacement ACK follows3ms later. Full display4.290–9.145s, median7.570s.
- All106 final turns/1123 events exact. Soniox/Governor and protected runtime components unchanged, no extra review call. One rejected null locked-role change; no API/feed/browser failure. Twelve exact before/after messages verified desktop/mobile. No observed empty interval at final retirement because a valid successor was ready; no-successor mechanics remain offline evidence. [Final results](reports/area-retirement-final-20261116/REPORT.md). Three new calls unused.

## 2026-11-16 — Retire outdated guidance independently

- Existing single-call comparison assesses task fit before replacement benefit. OUTDATED can remove without a successor; source/version/consent checks remain. Normalize only exactly empty optional learning metadata. Soniox, Governor, presentation helper, core contract and engine unchanged; no new review stage.
- First37-call area replay reduces stale-square exposure after the rectangle transition to9.692s, with7 actual cards/27 valid keeps. It also removes a useful check too early on an answer revision; that failure is retained. Full display5.422–9.924s.
- Refined the existing distinction between task/givens and attempted answers.30 focused checks pass after refinement; another full model replay awaits cost authorization. Full466 Python passes/one optional skip,34JS,six harness,32valid;13 exact before/after messages and the actual empty interval verified. No audio or learning claim. [Implementation](docs/68_Retire_Outdated_Guidance.md) · [First-run evidence and pending validation](reports/area-retirement-20261116/REPORT.md).

## 2026-11-16 — Compare the value of replacing guidance

- Expose the active card's stored learning intent; move its existing comparison ahead of successor planning. Require a stated replacement advantage for EXTENDS, using the same model response and existing delivery helper. Soniox, Governor, core contracts, engine and scheduler unchanged; no new review stage.
- Same area source,37 fresh real requests:6 painted cards,25 valid keeps,106 finals/1123 events exact. The old t71 recap failure becomes a valid keep; a fresh four-part check stays130s. Full display6.145–11.210s, median8.739s. A later unit-coverage card still repeats prior advice and remains too long into a new rectangle; report exposes this limitation.
- Five null outputs fail existing validation (four empty learning updates, one locked role); no non-null draft lost.464 Python passes/one optional skip,34JS,six harness,32valid;all15 before/after actual cards verified in desktop/mobile review. No audio or learning-effect claim. [Implementation](docs/67_Comparative_Card_Retention.md) · [Actual comparison](reports/area-retention-20261116/REPORT.md).

## 2026-11-16 — Transcript ingestion and focused cards

**2026-11-16 · Transcript ingestion and focused replacements [direct request]:** Removed per-partial full coaching/checkpoint work; every input event/version remains live, while final/corrected evidence and durable controls/delivery still save. Added actual card lifecycle to generation context and replaced the cumulative carry-forward instruction with a focused next-step task. Soniox, Governor, core contracts, deterministic replacement checks and scheduler unchanged; no new review layer. Same two public tutoring excerpts, fresh73 real text calls:225 final turns/2132 events exact,23 painted cards,18 with new finalized speech before display. Input-queue p95:8.213s/7.488s to32ms/32ms; full-card median12.191s→8.830s and6.255s→7.713s. Baseline process overlap limits causal timing claims; same-state offline burst4509ms→126ms isolates processing cost. No obsolete exercise tails observed, but a weaker area recap still replaces a stronger check. One null response rejected for attempting to change a locked source role; no useful card lost.462 Python pass/one optional skip,34JS,six harness,32 valid. No audio/STT accuracy or learning claim. [Implementation](docs/66_Transcript_Ingestion_and_Focused_Cards.md) · [Actual comparison and limits](reports/stream-focus-20261116/REPORT.md).

**2026-11-15 · Real-model replay of permitted published tutoring text [direct request]:** Founder authorized actual model calls and selected permitted sources only; APT/DIALLS remain excluded. Inspected three contiguous CC BY TutorMoments excerpts (10:00,10:05,10:13), preserving source wording/roles and timestamp intervals, estimating only partial-word arrivals. Tutor/student roles are explicitly mapped to facilitator/learner interface slots, not relabeled as an actual family. The initial manual-event HTTP harness timed out in all three runs after43 paid calls; its misleading COMPLETED labels are overridden by source-completeness checks in the report. Added an evaluation-only provider-event queue at the existing live ingestion boundary. Fresh fraction/area replays used61 calls, ingested all225 final turns, rendered14 cards and retained guidance44 times;11 cards survived additional completed speech before display. Source-end-to-render delay4.028–25.152s; ingestion spikes13.6/13.8s mean no speed pass. Concrete representations/corrections can help, but fraction cards repeatedly carry old grid/denominator content into newer problems. One61-word card was withheld by the unchanged60-word Governor cap; the existing compact applicability check subsequently dropped it. Total104 paid requests,831347 input/20623 output tokens; dollar billing unverified, no automatic API retries/audio/search/private family records.34 focused tests and two real-speed authored browser fixtures passed; earlier accelerated-fixture failures remain. Production source/prompt/Soniox/Governor hashes unchanged. Two complete tutoring sources, not15 diverse parent-child conundrums; no human ratings or learning-effect evidence. [Actual cards and timeline](reports/authentic-conversations-20261115/replay-review.html) · [Measurements](reports/authentic-conversations-20261115/replay-summary.json) · [Assessment](reports/authentic-conversations-20261115/quality-assessment.json) · [Exact commands and failures](reports/authentic-conversations-20261115/execution-record.json).

**2026-11-15 · Authentic-conversation source screening [direct request]:** Reduced the intended evaluation from 50 to 15 conversations, keeping the minimum 10-minute requirement and topic diversity. The founder explicitly selected source suitability/usage review before execution. Inspected 14 public APT transcript documents and one age-group-B English DIALLS source locally: nine published turn-start spans exceed ten minutes; six need longer originals or end-time confirmation. This is structural and sampled-content screening, not full annotation or a cleared corpus. Identified mixed clock conventions, backward source timestamps, residual personal disclosures, classroom/parent-role mismatch, visual-source dependence and provisional history categories. DIALLS is CC BY-NC-SA; APT commercial/external-processing permission is not cleared. Additional TutorMoments metadata audit found missing language/age fields and a sampled role-label problem; its synthetic replay subset was not used. No paid model calls, audio downloads, coaching performance results or production/Soniox/Governor changes. [Source inventory](reports/authentic-conversations-20261115/source-review.html) · [Machine-readable audit](reports/authentic-conversations-20261115/source-audit.json).

**2026-11-15 · Evidence-linked card replacement [direct request]:** Added a comparison inside the existing generation call, not another reviewer. An unresolved card stays unless a successor carries its insight forward or later evidence shows it addressed/outdated; rejected extensions no longer retire the old card before Governor admission. Current model output adds nullable guidance_change delivery metadata, stripped before unchanged guidance.v1.5 validation/Governor; Soniox, core guards and manual participation paths remain. Full Python suite451 run/450pass/one skip,34JS,six original harness,32cases valid; later evaluation regression14passed. Corrected authored browser fixtures each displayed2cards, retained6times and held4recaps. Fresh16 authorized calls:13rendered/3valid retains/no output or delivery errors; full final-receipt-to-render5.103–8.056s, median6.092s. All11 replacements were model-labeled EXTENDS, including shallow updates; the real hold branch and reliable quality ranking remain unproven. Garden final preserves the objection-versus-vote issue, but the prior needs/preferences insight was not regenerated. No old cards, audio, private records, search or retries. All16 calls spent. [Implementation](docs/65_Insight_Retention.md) · [Exact responses and limits](reports/insight-retention-20261115/REPORT.md).

**2026-11-15 · Fresh full-session conundrum test [direct request]:** Tested the updated coach from the first streamed word on the unchanged AI-story dialogue and a new school-garden vote, with empty histories and no replayed cards. All sixteen authorized requests completed: eleven browser-confirmed cards, four accepted null/retains, one AI null output rejected for EMPTY_LEARNING_UPDATE (not an accepted WAIT or a useful card lost to new speech). Full source-final-receipt-to-render delay 4.390–7.361s, median5.367s. Both final t15 requests produced displayed replacements. A garden card survived a new completed parent turn after request completion and before commit. Six later screen samples matched exactly. Insight was mixed: staged judging and needs/preferences added useful distinctions; several cards recapped or narrowly extended the child, and the garden's stronger card was replaced before the final glance. No child/character confusion observed. All63 protected runtime/prompt/original files, including Soniox/Governor, unchanged; only evaluation streaming/review support changed. 22 focused tests and authored browser fixtures passed. No audio, family data, search, retries or human outcome evidence. All16 calls spent. [Actual responses, delays and limitations](reports/fresh-conundrums-20261115/REPORT.md).

**2026-11-15 · Full-session conundrum comparison prepared:** Added an evaluation-only streamed opening so every turn enters through the event endpoint, without preloaded transcript or archived guidance. Prepared the original AI story and a new school-garden vote; current prompt/model/Soniox/Governor and all 63 protected files unchanged. 22 focused tests and both authored browser fixtures passed; all fifteen turns reached each fixture's final request, with six exact review samples. Full-delay labels are visible in the review. No new paid call or new quality result; requested up to sixteen fresh calls because the prior allowance is exhausted. [Prepared protocol and offline evidence](reports/fresh-conundrums-20261115/REPORT.md).

**2026-11-15 · AI-story generation improvement [direct request]:** Generate a contribution beyond the family's existing ideas and distinguish the participating child from scenario characters. Replaced the educational-task paragraph, clarified attribution and reused the existing plan description; no new output fields, reviewer or gate. Soniox/Governor/engine/context/delivery unchanged. Used the two remaining authorized calls after five explicitly archived prefix responses on the same continuing AI-story discussion. Both fresh cards rendered unchanged at full source-receipt-to-display delays of 5.224s/6.463s: a contrasting example about edits versus pre-writing decisions, then a request/draft trace distinguishing proposal from selection. Correct child/Mia attribution in both; final card visible at 114s. This is a focused incremental improvement, not general quality or learning evidence; a similar final idea existed in an older withheld draft. 438 Python run/437 pass/one skip, 34 JS, six original harness, 32 cases valid. No audio, family data, search or retries. Paid allowance exhausted. [Implementation](docs/64_AI_Story_Generation.md) · [Actual responses and limits](reports/ai-story-generation-20261115/REPORT.md).

**2026-11-15 · Optional metadata isolation [direct request]:** Keep valid passive coaching when an auxiliary learning-review or child-work annotation fails. Only contracts/engine changed: strict schema first, discard allowlisted invalid annotations with original-output diagnostics, then all existing core validators and the unchanged Governor. No prompt/model/Soniox or new-reviewer change. Four archived failed outputs now validate with exact messages preserved. Fresh same-conundrum run: 14/16 authorized text calls, ten browser-confirmed cards, four null/retained decisions, two attention annotations discarded, zero rejected outputs. Full source-receipt-to-render delay 3.865–6.650s. Map updates to safety-decision rules at 114s; AI story remains repetitive and incorrectly attributes the child's idea to fictional Mia. Delivery recovery does not establish content accuracy or learning benefit. 435 Python run/434 pass/one skip; 34 JS; six original harness; 32 original cases valid; six exact review samples. No audio, family records, search or retries. Two calls unused. [Implementation](docs/63_Optional_Coaching_Metadata_Isolation.md) · [Actual results and limitations](reports/metadata-isolation-20261115/REPORT.md).

**2026-11-15 · Conundrum coaching and educational assessment [direct request]:** Founder questioned screen use during making activities and requested realistic parent-child conundrum discussions with occasional glances, plus Ad Astra/Montessori-informed assessment. This narrows the current coaching experiment, not the long-term project vision. Two original fictional English cases (AI story prize, rescued map), unchanged Terra/low prompt/runtime/Soniox/Governor: 14 of 16 authorized calls completed, seven browser-confirmed cards, three WAITs and four invalid outputs. Three outputs misattributed already-started parent speech to earlier coaching; one put a parent turn in child-attention evidence. Offline validation reproduced the exact failures. Two overtaken invalid outputs surfaced a stale-state reason with INVALID_REASONER_OUTPUT; these are not ordinary append-only delivery failures. At 35/75/114s, some useful distinctions survived, but others had become recaps; both final reviews failed. Assessment is by the assistant using public educational principles, not an accredited expert/human outcome evaluation. No audio, family records, search or retries. Thirty-one protected runtime files unchanged; fixture/browser checks passed. No new full regression run. Two calls unused. [Actual outputs, educational assessment and failure evidence](reports/conundrum-glances-20261115/REPORT.md).

**2026-11-15 · Passive talking-point delivery [latest direct request]:** New speech alone must not invalidate guidance intended for later reading. The existing coach now validates an original source snapshot and dependency fence, keeps its original state version, and allows added partial/final speech. Governor timing gates now distinguish a passive reference from an immediate intervention; consent, correction/speaker changes, source/fact checks, rate limits and render ACK remain. Soniox is unchanged. Same two fictional continuing conversations and Terra/low: 14 of 16 authorized calls completed, six browser-confirmed cards, eight keep decisions, zero stale-state rejection. First displays 5.822s/3.918s from source receipt; replacements 8.270–13.433s. Camera's third card arrived after the final scripted turn. Both final reviews included t15. Delivery is established for this replay; content depth remains mixed, especially bridge's third card. 425 Python run/424 pass/one skip, 34 JS, six original harness, 32 valid. No audio, family data, search, retries or human outcomes. Two calls remain unused. [Implementation](docs/62_Passive_Talking_Point_Delivery.md) · [Actual outputs and limits](reports/reference-delivery-20261115/REPORT.md).

**2026-11-15 · Action-first talking points and harder dialogue test [latest direct request]:** Founder asked for interview-style usable actions/knowledge before observations, then requested more realistic fictional speech. The existing prompt and customer renderer now put the contribution first, fold exact cited evidence underneath, retain DOM state, and expose cited speech beyond the transcript window. Soniox/Governor/contracts/engine/relevance/scheduler remain unchanged. Four controlled fixture cards rendered; the rewritten accelerated fixture failed one lifecycle expectation. The newly authorized real run used14/16 requests (six generation/eight applicability), **zero cards displayed**. Twelve decisions became stale; bridge ended with WAIT and camera's last draft was held by CHILD_PURSUING_NEXT_STEP. No budget exhaustion. Bridge feed lag max32ms; camera max8.670s, so its timing is confounded. No live retention/replacement or quality improvement claim.413 Python run/412 pass/one skip,34JS,six harness,32valid. No audio, family data, search, retries or human ratings. [Implementation](docs/61_Action_First_Talking_Points.md) · [Failures and exact outputs](reports/talking-points-20261115/REPORT.md).

## 2026-11-15 · Guidance for occasional parent glances

- Keep one useful guide through ongoing speech and WAIT. Require the existing explicit retirement field before automatic replacement; preserve replacement intent through the existing relevance check. Log current RETAIN separately from stale/error persistence.
- Batch ordinary review starts at a tunable15-second minimum. Input gates do not delay initial attribution; dispatch uses fresh clock/controls. No timer-only calls, new reviewer, model promotion or Soniox/Governor changes.
- Twelve authorized real fictional-text calls produced four actual browser cards across two continuing conversations. First delivery17.844s/17.622s, replacement from relevant final8.349s/4.775s; three current retention decisions. Quality remains mixed, and final follow-up reviews were stale/capped. No human or child outcome claim.
- 412 Python run/411 pass/one skip,31 JavaScript, six original harness and32-case validation. Initial scheduling/harness failures are retained in the report. [Implementation](docs/60_Guidance_For_Occasional_Glances.md) · [Evidence and exact messages](reports/durable-guidance-20261115/REPORT.md).

## 2026-11-15 · Astra low/high diagnosis and current architecture

- Four explicitly approved text-only calls used the same Astra/current prompt/evidence/schema/60-word instruction, with25,000 tokens available to both effort levels. All completed; no retries or live changes.
- High offered loyalty-limits, but fresh low did too. No clear high quality win. Low8.432/12.688s versus high40.187/29.358s, provider time only. Estimated model cost$0.190398, invoice unverified. All four authorized calls used.
- Added source-linked architecture with stage decisions and educational purpose, distinguishing current Soniox rehearsal from optional family memory/search. All96 runtime/UI/config hashes unchanged; actual-message browser checks passed. [Results](reports/astra-effort-20261115/REPORT.md) · [Architecture](docs/59_Live_Coach_Architecture_2026-11-15.md).

## 2026-11-15 · Model versus task, without production changes

- Completed eight explicitly approved fictional-text calls: Terra/Astra × current coaching/inquiry design, two samples each. Same two-turn evidence, schema, low effort and60-word cap. No authored answer, prior output, search, audio or retry.
- Terra stayed with perspective reversal; Astra made identity-hidden rule-design exercises under both tasks. More concrete inquiry, but the same fairness axis; no demonstrated task gain or broad quality winner. All responses retained; no promotion.
-96 runtime/UI/config hashes unchanged, including prompt, model selection, Soniox and Governor. Four offline harness tests and desktop/mobile actual-message checks passed. No live delivery or human benefit claim. Eight-call allowance exhausted. [Actual outputs and diagnosis](reports/model-task-factorial-20261115/REPORT.md).

## 2026-11-15 · Less constrained generation and shared model input

- Reduced coaching prompt from1,295 to702 words. Permit stable general knowledge and explicit hypothetical investigations; preserve evidence requirements for disputed/current/specific claims and child agency. Remove normal10–35-word instruction, retain60-word automatic maximum.
- Shared runtime/evaluation context adds server-owned lookup capability and removes irrelevant compact-input diagnostics. No transcript truncation. Ignore exact repeated text role assignments without allowing invented/changed identities. Clarify schema field meanings; no new reviewer or base-contract fields.
- Eight authorized real requests used. Country insight unchanged; bridge proposal concrete but unpaired; allegation left unresolved; independent-work output caused a wrong closure. Preserve both initial validation failures and that closure. Subsequent ambiguity guard suppresses the saved contradictory output offline, not a newly verified model WAIT.
- Soniox/Governor/contracts/relevance hashes unchanged.404 Python run/403 pass/one optional skip;20 JS,six original harness,32-case data validation; review desktop/mobile checks pass. No live display or human benefit claim. [Implementation](docs/58_Less_Constrained_Coaching.md) · [Actual results](reports/coach-simplification-20261115/REPORT.md).

## 2026-11-15 · Different-insight generation test: no improvement

- Six newly approved fictional-text calls compare current coaching, problem finding and within-call alternative selection, two samples each. Same two-turn packet, Terra/low, schema and short output budget; only one educational-task paragraph changes.
- All six proposals and their structured plans retain perspective reversal. No experimental response demonstrates a different insight; no promotion or live changes. Request times4.097–5.613s are generation only, not display delay. Six-call allowance exhausted.
- Verified all six raw messages in desktop/mobile review, valid evidence/state, exact controls and96 unchanged runtime/UI/config hashes. Soniox and Governor preserved; no human ratings or family benefit claim. [Actual outputs and limits](reports/insight-task-comparison-20261115/REPORT.md).

## 2026-11-14 · Compare short cards with fuller educational responses

- Completed four explicitly authorized fictional-text requests: two samples per task, identical two-turn evidence and Terra/low settings. Only the final response-task wording and diagnostic message character allowance differ.
- Current cards: 23/20 words at 5.171s/4.960s. Fuller responses: 129/137 words at 5.731s/5.747s. Fuller responses explain how to examine the child's reasoning without forcing agreement; all four retain the same perspective-reversal approach. Agent assessment only, no promotion.
- All four actual outputs are visible verbatim in the side-by-side page. Browser desktop/mobile checks pass; 96 runtime/UI/config hashes unchanged, including Soniox and Governor. No live delivery test or new production behavior. [Outputs and exact controls](reports/card-vs-fuller-20261114/REPORT.md).

## 2026-11-14 · Locate the insight-quality bottleneck before more changes

- Reanalyzed12 saved live requests, the earlier24-call diagnosis and15-call model comparison. Both latest raw drafts reached the browser unchanged; no deeper withheld draft was found. Only4.3–4.8s of the13s delay was guidance generation.
- Initial drafts used two turns without a starter, family history or verified knowledge. The adult rehearsal also disables search and Family Context. Current relevance checks preserve applicability, not intellectual depth. Model ceiling and task/context causality remain unresolved.
- No runtime, prompt, Soniox or Governor edits and no new paid calls. Offline audit assertions passed; the proposed generation-only comparison is not yet executed or approved. [Evidence and diagnosis](reports/insight-bottleneck-20261114/REPORT.md).

## 2026-11-14 · Reduce live-coach startup and stale-draft churn

- Wait for a second reliable completed turn before initial Soniox role inference; preserve source-valid initial attribution across append-only speech.
- Retire an obsolete unshown draft after a source-valid overtaken DROP and generate for the latest snapshot; useful drafts still require a current compact check and the unchanged Governor. Soniox and coaching prompt/model unchanged.
-398 Python run /397 passed /one optional skip;20 JS,six harness and32-case validation passed. After fresh authorization,12 actual text requests in two continuing-dialogue repetitions delivered one card each at13.498s/13.081s, retaining drafts through two newer turns. Browser ACK confirmed; no real audio or human ratings. Later continuation hit each diagnostic six-call cap. [Implementation](docs/57_Live_Coaching_Startup_and_Draft_Lifecycle.md) · [Actual cards, timing and limits](reports/live-coach-fix-20261114/REPORT.md).

## 2026-11-14 · Three short ideas and observable coaching failures

- Replaced long session/parent-guide generation with three short candidates; only the chosen idea reaches coaching.
- Added text-free request/card/gate/error status and summary retention through normal end, with explicit deletion on forget/withdrawal. Soniox and Governor unchanged.
- Four authorized real coaching calls reproduced zero cards; one separate creation call returned three short choices.390 Python run/one skip,20 JS,six harness and32-case validation; fixture UI passed. [Failure and limits](reports/coaching-startup-20261114/REPORT.md) · [Generation](reports/short-session-candidates-20261114/REPORT.md).

## 2026-11-14 · Develop the interest into a substantive session

- Made Create a session primary; expanded creation from a thin opening to ready-to-read material and an optional parent guide, while preserving original intent and optional direct-topic use.
- Kept Soniox, live coaching and Governor. Creation alone uses medium effort; v3 brief follows existing state/context/export paths.
- Five actual text requests, including retained weak results. Final NVIDIA example preserves geopolitical stakes; no measured engagement or live coaching improvement. 387 Python run/one skip;12 focused,20 JS,six original harness and32-case validation passed. [Results](reports/interest-sessions-20261114/REPORT.md).

## 2026-11-14 · Follow the family's topic instead of forcing a conundrum

- Replaced rigid generated scenarios with optional free-form openings; added zero-call direct-topic setup and kept the conundrum catalog optional.
- Preserved original parent intent separately from AI text in the existing coach context, checkpoint and export. Soniox, coaching model/prompt and Governor unchanged.
- Three real fictional-text opening requests,386 Python run/one optional skip,20 JS,six original harness and32-case validation; fixture UI checks passed. [Current behavior](docs/54_Parent_Led_Session_Entry.md) · [Results and limits](reports/session-openings-20261114/REPORT.md).

## 2026-11-14 · Create a challenge from a parent prompt or keywords

- Added explicit generation, preview and selection in the existing conundrum picker; generated drafts flow through server-owned IDs into the existing session brief and coach.
- Preserved Soniox/coaching/Governor. Shared request budget, no automatic retries, duplicate-request reuse, active-session guard and withdrawal cleanup.
- Three real fictional-text generations succeeded; customer-flow browser fixtures and regressions passed. [Actual evidence and limitations](reports/generated-conundrums-20261114/REPORT.md).

## 2026-11-14 · Hands-on conundrum and live coaching experience

- Added a customer-shaped challenge-first Windows browser entry, visible microphone/privacy controls, stable real coaching cards, earlier-card history, and a text-only export. No scoring workflow or invented demo conversation.
- Added original-final-receipt → render-ACK timing and a separately labeled browser sample-clock speech-to-card estimate. New speech and automatic role assignment do not hide elapsed time. Missing or unreliable measurements remain unavailable.
- Preserved Soniox, prompt/model, Governor and adult participation gates. [Usage](docs/52_Hands_On_Coaching_Experience.md) · [Executed checks and limitations](reports/experience-20261114/REPORT.md).

## 2026-11-14 · Original conundrums and a starting brief for the existing coach

- Added 100 authored, fictional scenarios and a generated Markdown edition, each with a concrete decision, competing perspectives, optional complication and small test. Added explicit interest matching, three entry activities, and six bounded alternate settings.
- Connected the existing browser setup, text session and isolated Soniox trial to server-owned `session.brief.v1` content. Existing state checkpoint/restore and adult review export preserve the selected version. Briefs stay separate from transcript and knowledge evidence; selecting one does not start recording or request coaching.
- Preserved Soniox, Governor, model/prompt/output contracts, existing consent gates and live applicability checks. No extra review layer, automatic child profiling, or paid calls. [Architecture and limits](docs/51_Conundrums_and_Coaching_Entry.md) · [Executed checks](reports/conundrums-20261114/REPORT.md).

## 2026-11-14 · Compare stronger generation with the live pipeline held fixed

- Added evaluation-only Terra/Astra generation selection, a fixed Terra applicability checker, paired continuing-dialogue replay and a sixteen-request shared durable cap. Production code, prompt, schema, Soniox, Governor and default model are unchanged.
- Fifteen real fictional-text requests completed; four browser cards. Bridge13.632s/Terra versus13.414s/Astra; fairness10.059s versus10.016s. No clear quality or timing win; retain Terra. A later Astra fairness request exceeded capture time, with prior full card measurements preserved.
- Fixed transient Windows/OneDrive replacement locks in the evaluation journal with bounded local-write retries only. Persistent journal failure prevents dispatch; no API retries.
-22 focused tests, six original harness and original32-case validation passed. Actual side-by-side review verified in Edge with blank human ratings, visible source conversations, display timing, retained capture failure and working export. [Results](reports/model-comparison-20261114/REPORT.md).

## 2026-11-14 · Improve generation and complete changed-speech judgment

- Preserve the single Reasoner, Soniox, Governor and v1.5 fields. Generate the existing evidence-linked plan before parent wording; revise four prompt paragraphs without topic-specific examples or another review layer.
- Twelve actual fictional-text calls on the four continuing conversations: bridge drafts improved but no card arrived; fairness still mostly recap, displayed at 9.119s; roof comparison displayed at 8.042s. Retain exact outputs, local budget stops and timing limits; no successful depth claim.
- After the run, queue one fresh generation following a current compact DROP. Null generation does not loop; stale/invalid/withdrawn checks cannot trigger replacement. Add per-request compute settings so medium generation can retain low-effort applicability. The eight separately authorized focused calls completed: bridge delivered at 18.218s, fairness remained recap. Its later call exceeded capture time; keep the saved screenshot and missing-timing disclosure. Medium effort is not promoted; runtime generation stays low.
- Final regression: 356 Python passed, one optional PostgreSQL skip; 28 JavaScript, six original harness and original 32-case validation passed. Focused browser fixture: eight authored requests, two cards. A deliberate timeout fixture verifies prior actual browser observations survive capture failure; no model-quality claim. Review page shows failure and screenshot evidence separately from full timing.
- [Implementation and test scope](docs/50_Generation_Quality_and_Replacement.md) · [Actual results and command log](reports/generation-quality-20261114/REPORT.md).

## 2026-11-14 · Remove mandatory second educational review from the default coach

- Default to direct current generation plus compact applicability after changed speech. Keep the existing Reasoner, Governor, Soniox and generation prompt. Retain old full-review modes only for explicit comparisons; preserve the quality-first 30-second candidate expiration bound.
- Added current-response/changed-speech/silence regressions and exercised the Soniox fixture through the new default. Reused the browser replay and durable request accounting with `--fresh-only --simple-review`.
- Exactly 12 new authorized text calls: two actual cards at 9.253s/9.962s full render ACK, one resolved-action drop, one no-guidance case. Checks median 2.021s; content remains mixed. No causal speed, human usefulness or child-benefit claim.
- 345 Python passed/one optional skip, 28 JS, six original harness and 32-case validation. [Implementation](docs/49_Single_Judgment_Coaching.md) · [Report](reports/simple-coaching-20261114/REPORT.md).

## 2026-11-14 · Compact experimental review selection and server assembly

- Moved v1.5 plan/source construction into the server; the reviewer selects content, intended action, safeguards and attention. Preserved WAIT, participation/source/version guards, Soniox, Governor and generation prompt. Prior reviewer remains default.
- Ran exactly12 newly authorized fictional-text requests on the four unchanged continuing conversations. Zero cards; real outputs and failures preserved. Median generation4.075s/review6.114s does not establish faster delivery. Added fresh-only budgeted replay and kept durable dispatch accounting.
- Fixed the observed capitalization-only contribution-excerpt false rejection after the run. Exact transcript quotes and semantic metadata remain untouched; offline revalidation is separately labeled. Corrected fresh-only review-page sections and added compact-response timing lineage checks.
-342Python passed/one optional skip,28JS,six original harness and32case validation. Browser review shows all four conversations with blank human ratings. [Implementation](docs/48_Compact_Review_and_Server_Assembly.md) · [Report](reports/review-assembly-20261114/REPORT.md).

## 2026-11-13 · Evidence review experiment; failed promotion

- Added quote-grounded progress/intention/unresolved assessment and explicit message-added-value validation within the existing review call. Preserved legitimate thinking-space WAIT, current-state/source/participation checks, Soniox, Governor and generation prompt.
- Real tests exposed unresolved selection and execution-contract errors. Final four continuing replays displayed zero cards. Preserve prior deep review as default; new reviewer requires explicit `EDE_EVIDENCE_REVIEW=1`. No successful quality-fix claim.
-23 recorded responses plus up to3 interrupted attempts remain within the founder's26-total ceiling. Added durable pre-dispatch request accounting and regressions. Saved initial failures, revised outputs and independent unblinded AI review separately. [Implementation](docs/47_Evidence_Based_Nudge_Review.md) · [Report](reports/review-evidence-20261113/REPORT.md).
- Final regression:333Python passed/one optional skip,28JS,six original harness;32originalcasesvalid,C06unchanged. Prior-review default and experimental opt-in are separately tested; no remaining safe paid-call allowance.

## 2026-11-13 · Deeper nudges with fresh value review

- Implemented the founder's quality-first, problem-first direction inside the existing single worker. Automatic drafts receive a current KEEP/REFRAME/WAIT/DROP review before attention admission and the unchanged Governor. Preserve original evidence/clocks, coherent reframed metadata and prior-card follow-up; prevent WAIT/plan-only loops. Soniox unchanged.
- Used exactly24 newly authorized fictional-text requests across four continuing conversations, with actual parent UI/render ACK. Updated displayed two cards at12.654s/11.374s; baseline zero. Fixed setup pauses, unequal dispatch snapshots and request caps limit interpretation. Bridge adds modest value; fairness is largely recap; AI-claim help may have been missed. No human benefit or consistently deep coaching claim.
- Regression:321Python passed/one optional PostgreSQL skip;28JS and six original harness passed. Original32valid, offlineC06unchanged,55replay turns/eight checkpoints retained. Added an actual-output review page with independent unblinded AI assessment kept separate from empty human ratings. [Implementation](docs/46_Deeper_Nudges_and_Delayed_Insight.md) · [Full report](reports/deep-nudges-20261113/REPORT.md).

## 2026-11-13 · Record educational ambition and delayed-coaching proposal

- Recorded the founder's problem-first, first-principles and invention-oriented philosophy alongside existing educational foundations. Distinguished product ambition from claims of proven effectiveness or knowledge of private parenting.
- Recorded the proposal to trade strict real-time delivery for deeper, potentially delayed parent insight and future exploration. Separated enduring insight from stale action advice; no runtime/prompt/SLO change or paid calls in this discussion.

## 2026-11-13 · Measure a fresh insight through actual browser delivery

- Added a fixed continuing-dialogue browser harness with fresh generation, real customer DOM/render ACK, screenshots and full opportunity-to-display timing. No production, Soniox, Governor or prompt changes.
- Exactly six newly authorized paid text requests: both conditions delivered one card. The relevance arm preserved the first message through three new utterances. Full delay 5.919s versus regeneration 8.356s; both used a predeclared setup pause, not uninterrupted rapid speech. Initial generation/cache differences prevent attributing the whole difference to relevance checking.
- Regression: 304 Python passed/one optional PostgreSQL skip; 28 JS and six original harness passed, original 32 cases valid. New tests distinguish full delay from check duration and exact insight reuse from coincidentally repeated wording. [Actual outputs, screenshots and limitations](reports/coaching-delivery-20261113/REPORT.md).

## 2026-11-13 · Preserve insights with relevance-only checks

- Added compact KEEP/WAIT/DROP checks using the existing provider, model, worker and shared budget. Source-valid insights survive new words; current approvals reference unchanged messages and keep original/check versions separate. Soniox, Governor, output guidance and source/consent/ASR guards remain.
- Six remaining authorized calls tested new words during checks against archived actual insights. Median2.826s, range2.516–3.899s; current decisions WAIT/DROP/DROP and zero real-model cards rendered. No regeneration, new audio, search or retries. The maximum24-call authorization is exhausted.
- Enabled checks for v1.5 with an explicit disable switch. Final regression301passed/one optional PostgreSQL skip;28JS and original six harness passed; originalC06unchanged. [Exact results and limits](reports/coaching-relevance-20261113/REPORT.md).

## 2026-11-13 · Test coaching during continuing conversation

- Added optional, evidence-fenced reuse of unshown analysis in the existing single Reasoner path; unchanged Soniox, Governor and v1.5 output. New speech can preserve hypotheses, while correction/role/source changes, withdrawal and closure invalidate them. No stale card can be displayed or reversioned.
- Ran 18 authorized real fictional-text requests with word events continuing during model calls. Twelve responses became stale; four updated requests reused analysis. Median request time was 4.04 s baseline / 4.35 s updated, with no clear quality improvement. Analysis reuse remains opt-in, not default. Six authorized requests remain unused.
- Added a timed side-by-side review with actual delivered cards and separate withheld drafts. Original C06 remains; no human learning or audio latency claim. [Actual evidence and checks](reports/coaching-moving-20261113/REPORT.md).
- Final regression: 290 Python passed/one optional PostgreSQL test skipped; 28 JavaScript and six original harness passed. Synthetic Soniox/coaching browser and moving-review/export checks passed.

## 2026-11-13 · Diagnose coaching quality before further changes

- Audited actual provider inputs, raw responses, previous founder ratings and evaluation confounds; no production code, Soniox, Governor or live prompt changes.
- New bounded authorization consumed exactly 24 fictional-text requests: six frozen moments across current setup, expanded context references, alternative model and simpler task. All completed. Context formatting did not clearly change the approach; Astra chose parent observations in two revision moments but was slower. The simpler task's median request was 2.36s versus 4.28s, but it twice mistook a story character for the child. No variant promoted and no remaining paid-call authorization.
- Added an isolated diagnostic runner, frozen protocol, exact request/output audit and blind review page. Structural/source-ID checks and Edge review/export checks passed. Human preference, continued-conversation timing and child benefit remain unmeasured. [Findings and limitations](reports/coaching-diagnosis-20261113/REPORT.md).

## 2026-11-13 · Attention admission and compact coaching requests

- Added v1.5 admission using current child-work evidence and source-linked parent/child exchanges, preserving Soniox and the Governor. Retained grounded child-change recognition, correction/identity guards and raw held proposals. Compact input preserves every final word, avoids duplicate fields and keeps stable transcript prefixes; queued jobs refresh learning before dispatch.
- 281 Python tests: 280 passed/one skipped; 28 JS and six original harness passed. Original 32 valid; legacy C06 unchanged/55 replay turns and eight checkpoints retained. Synthetic Soniox browser check passed.
- Authorized matched test: 12 baseline +12 current real text calls, all completed. Median request 4.06→3.73s, card median5.24→4.33s; both7cards/5WAIT. No real candidate was held by the new gate and no parent-reflection frame was selected. Timing judgment and parent insight are not established as improved. [Implementation](docs/43_Coaching_Admission_and_Efficiency.md) · [Actual comparison](reports/coaching-admission-20261113/REPORT.md).

## 2026-11-13 · Live coaching feedback loop

- Simplified the live prompt from 2,465 to 978 words. Added `guidance.v1.4` plans and evidence-linked follow-up within the existing single Reasoner; parent-facing guidance, Soniox and Governor policies remain unchanged. Separated rendering, inferred parent use, observed child response and unknown outcomes; added revision/correction/consent fences and diagnostic exports. Retained explicit v1.2/v1.3 compatibility.
- 254 Python tests: 253 passed/one skipped; 28 JS and six original harness tests passed. Original 32 valid, offline 31/32 with existing C06, full replay 55 turns/8 checkpoints retained.
- Authorized real test: 24 fictional-text calls completed, ten cards/fourteen waits/twelve follow-up reviews. Three premature cards against draft silence windows; median request 3.99s, p95 6.19s. No human ratings, real parent uptake, child benefit or audio-to-card latency claimed. [Implementation](docs/42_Live_Coaching_Feedback_Loop.md) · [Results and review](reports/coaching-loop-20261113/REPORT.md).

## 2026-11-12 · Connect Soniox to live coaching

- Enabled consent-scoped OpenAI coaching in the Soniox adult recording trial without replacing the single Reasoner/Governor. Added an explicit uncalibrated native-word eligibility policy, preserved native speaker IDs, withheld low-confidence role guesses, and kept existing state/correction/participation/rate/render safeguards.
- Show live cards alongside the transcript; export decisions, cards, attribution changes, delivery and model timing. Added a key-free connection preflight so a known coaching network failure stops before microphone access.
- 237 Python tests: 236 passed, one skipped; 28 JS, original six harness and 32-case validation passed. Injected browser test displayed and acknowledged a card during recording. Actual Soniox zero-audio auth passed; one real OpenAI attempt failed with a connection reset and zero responses. Real live coaching and three-second device latency remain unverified. [Exact scope and checks](docs/41_Soniox_Live_Coaching.md).

## 2026-11-12 · Soniox in the actual conversation screen

- Connected Soniox default semantic endpointing to the existing recording interface and selected it in the Windows launcher. Added provisional speaker/text revisions, finalized subword assembly, overlap-preserving timing, visible failures and final drain; no voiceprint or identity guesser.
- Added 200 ms trial batching, optional device noise suppression and complete text-only review export. Retained ASR/Governor safeguards, server-side keys and in-memory adult-trial boundaries. No coaching model or family persistence is enabled in this launch.
- Real zero-audio authentication and 20-second public-adult adapter check passed. Full Python: 229 passed/one skipped; JS: 28 passed; original six harness passed/32 scenarios valid; Soniox and xAI synthetic browser checks passed. Actual microphone word/speaker accuracy remains unestablished. [Details](docs/40_Soniox_Live_Conversation_Trial.md).

## 2026-11-12 · Soniox endpoints and actual app-path diagnosis

- Tested three Soniox endpoint configurations on fixed public child-reading and adult-meeting sources. Default endpointing reduced finalization delay without adding total reference errors on these clips; speaker merging remains. Added isolated endpoint configuration and bounded comparison tools.
- Compared actual xAI responses directly and through the browser worklet, HTTP transport, server state and UI. Valid source comparison: 24.4% versus 25.0% comparable WER; all 90 packet hashes and final word/speaker data preserved. Excluded a flawed two-clock test source and retained its evidence. No physical microphone, family quality or production provider promotion claimed. [Full evidence](reports/real-speech-pipeline-20261112/REPORT.md).
- Passed 34 targeted Python, 6 original harness and 13 JavaScript tests; validated original 32 synthetic cases. Preserved retention/ASR/coaching safeguards and deleted temporary audio after analysis.

## 2026-11-12 · Actual Soniox / xAI public speech pilot

- Completed ten matched, real-time-paced public-audio sessions under the $1 pilot cap. Preserved native transcripts, event timing, source hashes and distinct reading-reference versus adult-meeting scores. Soniox improved meeting word recovery but merged speakers and finalized more slowly in the tested configuration; no child-quality or production-provider promotion is claimed. [Results and limits](reports/real-soniox-pilot-20261112/REPORT.md).
- Added isolated pilot preparation/analysis tools and an optional xAI benchmark filler setting. Production microphone, coaching and family-retention gates remain unchanged. Prepared audio is deleted after the pilot; no private family data or coaching calls were involved.

## 2026-11-11 · Diagnose failed live transcription dry runs

- Read both founder-supplied comparison exports and recorded the failed outcome. Corrected partial speaker attribution being presented as a whole-line label, UTF-8 speaker offsets and stale export state after failed finalization. Added microphone selection, input-level feedback and capture/arrival diagnostics. No recognizer promotion or verified word-accuracy improvement is claimed. [Evidence and remaining limits](reports/transcription-dry-run-20261111/REVIEW.md).

## 2026-11-11 · Same-audio xAI / Moonshine live comparison

- Added an isolated adult recording mode with two independent recognizer workers, bounded audio queues, interim/final transcript columns, input-hash checks, timing/backlog diagnostics and explicit JSON export. Moonshine Medium Streaming English runs on this Windows PC; xAI remains the existing cloud comparator. Coaching and Family Context persistence are off in this mode. Stopping releases capture buffers; New conversation clears comparison text. [Setup, limits and test evidence](docs/38_Live_Transcription_Comparison.md).

## 2026-11-11 · Selected xAI transcription in the Windows experience

- Switched the default Windows recording route from local Vosk to the selected xAI streaming provider, with the founder's key-scoped console ZDR confirmation for adult rehearsal and explicit-false blocking. Requested filler removal at the provider and cleaned hesitation tokens in the visible transcript. Released unused capture reservations so a short pause can resume within the development budget. [Current recording behavior](docs/37_Windows_Live_Recording.md)

## 2026-11-11 · Windows live microphone experience

- Opened the Windows rehearsal directly to live microphone capture. The recording controls, transcript and coaching share one session screen. Stopping capture leaves the result visible. [Windows live recording](docs/37_Windows_Live_Recording.md)

## 2026-11-11 · Windows recording playback

- Replaced authored sample playback with a user-selected audio recording in the Windows test window. English speech was decoded locally during playback. The existing coaching pipeline could receive transcript text when the user opted in for an authorized adult recording.

## 2026-11-11 · Windows coaching practice

- Added an Edge app-window launcher for a fictional guided conversation, a stable parent coaching panel, and a collapsible streaming transcript. The practice launcher limits live coaching to four model requests. [Practice guide and measured result](reports/windows-practice-20261111/REPORT.md)

## 2026-11-11 · Coaching for originality

- The live coach looks for ideas that open a new possibility in the child's inquiry. It can help parents recognize a specific contribution, leave room for independent exploration, or offer a single opening for the child to generate a new approach. The six-case originality comparison isolates the new instructions for review. [Comparison guide](evaluations/coaching_quality/README.md)

## 2026-11-10 · Project step correction

- The web history can remove a mistaken project step while retaining its original conversation. The Windows test launcher can reopen a previous fictional family workspace by its Vault path.

## 2026-11-10 · Word-by-word transcript and coaching replay

- Forwarded xAI-shaped interim transcript events through the live preview, retained the finalized-evidence gate, and added a shared timeline for transcript updates, coaching decisions and card delivery in development diagnostics. [Synthetic timing trace](reports/live-word-timing-20261110/TIMELINE.md)

## 2026-11-10 · Five-day project replay

- A resumed project can send two dated, source-linked prior steps to the coach. The prompt distinguishes observed results from planned steps and asks the coach to carry forward the finding that changes the next move. The history skips new project suggestions from sessions attached to an existing project and shows the three most recent steps. [Five-day dialogue and checks](docs/36_Five_Day_Family_Replay.md)

## 2026-11-10 · Guided coaching and Family Context verification

- Preserved the calendar date of imported Vault observations in the web and iPhone record lists. The live context selector counts simple English singular and plural forms together, so `footprint` and `footprints` can connect an explicit continuation to its source. The web history keeps an open project expanded while its evidence refreshes. [Verification results](reports/family-live-review-20261110/REPORT.md) · [Direct test walkthrough](reports/family-live-review-20261110/WALKTHROUGH.md)

## 2026-11-10 · Windows preparation for native iPhone testing

- Added the SDK 58 development client and internal iOS profile, an isolated Family Context and Obsidian test launcher, and an xAI retention probe that sends no audio. The native app and diagnostics explain paused audio and withheld coaching. [Runbook](docs/35_Windows_iPhone_Native_Readiness.md)

## 2026-11-10 · Obsidian Local Vault and Exploration Project

- Added Markdown import, session-specific summaries and timestamp transcription, child context and automatic renewal of project notes. You can select a candidate from the web archive to start the project and record attempts, modifications, and results. Local Vault coaching is explicitly focused on the underlying rationale. [How to run](docs/34_Obsidian_Vault_and_Inquiry_Projects.md)

## 2026-11-09 · Table Session Design Proposal

- We have compiled a method to verify face-to-face creation, reading, conundrum circle, interest-based collection, session variation, and the utility of preparatory cards and Live. Design for product review and implementation and family verification are separate. [Designing a table session](docs/33_Tabletop_Session_Design.md)
- The founders presented daily brief conversations, creating and selective Amazon preparation purchases, nearby event notifications, following inquiry threads and personalization of two axes in their designs. [Search Structure](docs/33_Tabletop_Session_Design.md#%EB%A7%A4%EC%9D%BC%EC%9D%98-%EB%8C%80%ED%99%94%EC%97%90%EC%84%9C-%EC%9D%B4%EC%96%B4%EC%A7%80%EB%8A%94-%ED%83%90%EA%B5%AC)

## 2026-11-08 · Smallest useful hint comparison

- Added a second prompt experiment based on the founder’s review. Six new snapshots test naming a distinction, preserving productive effort, giving a practical setup, saving the explanation for later, and recognizing a specific parent move in one sentence.
- Completed 12 real model requests. The Governor authorized eight cards and recorded four deliberate waits. Human ratings are pending. [Round two review and results](reports/coaching-smallest-hint-20261108/REPORT.md).

## 2026-11-08 · Blind coaching prompt comparison

- Added an isolated experiment for the next useful move: compare the unresolved gap, the parent’s practical gain, and the value of waiting. The live prompt, schema, Reasoner, and Governor remain unchanged.
- Ran 12 real model attempts on six fictional English snapshots with matched inputs and no live search. The Governor authorized eight cards and recorded four deliberate waits. The founder preferred the current prompt in three pairs, tied both waits, and rejected both cards in one pair. The experimental prompt did not meet the advancement criteria. [Run and founder review](reports/coaching-comparison-20261108/REPORT.md).

## 2026-11-08 · Recorded with connection to the Family Context Compiler

- Added automatic text storage based on PostgreSQL/Alembolic, background Compile from source, relationship/time history, professional search, withdrawal of consent and correction/delete propagation.
- Browser and Expo's parent boxes, followed by optional Obsidian Markdown export. `coaching.context.v3` and  `guidance.v1.3` Keep existing engine, governor and legacy contracts.
- xAI has prepared a direct streaming and parent voice memo route. Maintain family voice hold and existing ASR safety devices.
- Verified the flow with actual PostgreSQL and a browser. A fictional English-speaking family was used for 5 real Compiler requests and 3 real coaching calls. There is no evidence of human review or educational effectiveness. [Implementation](docs/32_Family_Context_Compiler.md) · [Validation](reports/family-context-20261108/COMPILER_REPORT.md).

## 2026-11-08 · Family Context under ongoing onboarding consent

- Recorded the latest direct requirement: remember parent philosophy and child context alongside session history, automatically under onboarding consent without recurring per-record approval; retain text/context and delete raw audio after processing.
- Migrated active state/model input to family_context and context_consent_active, with coaching.context.v2 and unchanged guidance.v1.2 output. Updated the prompt's philosophy, attribution and uncertainty handling. Legacy reopened questions project into the new hook; existing saved-question storage/API remains.
- Context withdrawal hides direct records, clears the working interpretation/card and invalidates pending candidates. Full persistent deletion and all derived-history cleanup remain unimplemented; no erasure guarantee is claimed.
- Designed the xAI → evidence → relevant Family Context → one coach/Governor path with optional Obsidian Markdown view. No vault, sync, ongoing storage, onboarding UI, private-audio upload or paid model call was enabled.
- 151 Python tests and six original harness tests pass; 32 original cases valid, unchanged C06 failure, 55 turns/eight replay checkpoints retained. New prompt educational performance/human outcomes remain unverified. See docs/31 and reports/family-context-20261108/REPORT.md.

## 2026-11-08 · Remove retired experiments and simplify coaching context

- Removed 23 retired files (alternate STT providers, one-off comparison/setup/probe scripts, obsolete tests/dependencies) and moved the keyword-based English coach into test fixtures. Removed live rules CLI and alternate-recognizer flags; preserved original evaluations, human review and product/question-storage code. A hash-verified local recovery archive and removal manifest retain reproducibility.
- Removed hardcoded knowledge-catalog retrieval and runtime hooks while preserving citation validation, general asynchronous search and its privacy/cache/budget safeguards. Extracted shared speech errors and made the optional WebSocket dependency explicit.
- Added one evidence-preserving coaching-context projection, clarified the educational prompt and allowed all four platform identifiers in render ACK. Current versioned state/Schema/Governor remain; no forced output categories or second agent.
- Designed an optional Obsidian Markdown review/export boundary for the clarified parent–child session histories and parent-approved memories; saving a history and approving a derived memory remain distinct. No vault, plugin, automatic persistence/import or sync was enabled. Actual xAI continuous microphone integration is still pending.
- Final checks: 149 Python tests, 16 JS tests, six original harness tests and SDK 58 iOS export pass. Original 32 cases are valid; unchanged C06 fails its DRAFT expectation, 55 turns/8 checkpoints retained. Saved xAI replay scores reproduce without new calls. New prompt educational performance unverified; zero new paid calls, family uploads or human ratings. See docs/30 and reports/cleanup-20261108/REPORT.md.

## 2026-11-08 · Cross-platform xAI decision and coaching priority

- Recorded the direct requirement for Android, iOS, Mac and Windows compatibility, with iOS first, and selected xAI Grok Voice Transcribe 2.0 for the integrated voice path.
- Shifted the next-work plan from recognizer comparisons to valuable live coaching and human review through a shared backend. Documented existing xAI integration, reliability, retention and platform-validation gaps without claiming a runtime switch or four shipped clients.
- Documentation-only update: no runtime changes, new paid calls or device experiments; prior 172-test result remains historical and was not rerun. See docs/29.

## 2026-11-08 · Actual xAI transcription experiment

- Implemented opted-in public-only REST and paced streaming clients, conservative cost reservations, redacted telemetry, final-word/speaker state conversion and no invented confidence/fallback.
- Completed nine actual requests/sessions. Clean pair WER 1.85%; AMI REST 21.29%/47.17%, streaming 23.69%/49.33%. Preserved raw events and fixed empty-flush and timestamp-order aggregation; one short post-fix stream verified the corrected adapter.
- Full regression: 172 passes. Estimated usage $0.033; temporary audio removed. STT ZDR headers were absent; retention, parent/child quality and full coaching latency remain unverified. No default live provider, family experiment, coaching architecture or product-vision change. See docs/28.

## 2026-11-07 · Local STT comparison and reliable final transcription

- Added pinned local Parakeet/Whisper setup, reproducible unchanged-audio comparisons, word-error traces, CPU controls and actual live-event replay probes. Revised Whisper reduced total AMI word errors from 719 to 467; the failed 124.17% repetitive-output case remains in reports.
- Added selectable stronger final recognition around existing Vosk endpoints/voice evidence, correct capture-clock word offsets, bounded PCM cleanup, explicit confidence kinds, missing-file guards and observable repetition/error handling. No default live-provider promotion or architecture rebuild.
- Full regression: 157 passes; 32 valid original scenarios and six harness passes. Zero new paid calls/audio uploads/human ratings. Public temporary WAVs removed; source/model provenance retained.
- Researched the user's xAI proposal; it is a leading next-test candidate, with STT-specific ZDR and actual performance still to verify. See docs/26–27.

## 2026-11-07 · Accuracy upgrade and coaching model comparison

- Switched GuidedReasoner's default and active live-coaching probe to gpt-6.1-terra / low, retaining explicit configuration overrides. A four-case matched comparison with Mini and Astra produced clearer grounded guidance with lower latency than Astra. Twelve real outputs were saved; first-four timing/usage telemetry was lost to a reporting bug and not fabricated or re-requested.
- Added explicitly opted-in cloud file JSON/SSE and committed-turn WebSocket speech adapters, English/verbatim configuration, bounded request/error handling, and audio-buffer cleanup. These are experimental adapters, not an integrated iPhone microphone replacement.
- Made 9 real speech requests/sessions using licensed adult AMI audio. Best tuned design WER was 23.5% versus the 51.3% Vosk baseline; the same tuned research request was not executed after a source timeout. Four unhinted long requests returned empty text. Meaning-changing errors remain; 100% accuracy was not achieved.
- Kept ASR reliability and confidence safeguards intact, preserved all original evaluation data, and separated assistant review from human evaluation and causal benefit. Raw audio was not retained after the public tests.
- Final full regression passed 138 tests, including 10 cloud-speech tests. Original data validation/harness passed; original offline C06 failure and 55 WAIT / 8 checkpoints remain unchanged. Details and exact commands are in docs/25.
- Updated reporting language to English following the user's explicit override; historical Korean source documents were retained.

## 2026-11-07 · Validation of educational standards and actual public adult voice

- Curiosity, Originity, Critical Thinking, Persistence. The four lenses do not become fixed ability scores, output categories or a mandatory checklist.
- The current Vosk and automatic voice-profile path processed 2 official CC BY 4.0 AMI adult meetings for 3 minutes each. The actual WER is 51.3% / 62.8%, totaling 56.7%, and has identified mixed intervals, core words, and negative context errors. The original WAV and header voice were deleted after processing.
- The same time reference transcription and ASR+ speaker assistance added an adult context to secure the actual LLM 8 response. WAIT 5 / Approval of issuance 3, Actual participant delivery, render ACK · causal impact measurement is 0. The risk of partial value, repeat, and redirection of the proposal was recorded in agent review.
- We have added a stable basis ID, double check, and minimal word editing tool, except for ASR before future remarks and arrival. It passed all 128 Python tests and three subsequent tools. 32/55, operating coaching/critical values, and Wi-Fi device hold.
- The reproduction instructions, source, limit, agent/person evaluation classifications were documented in docs/24, and the original results were recorded in reports/real-audio-ami-20261107. It does not translate word error rate as mean accuracy, family performance, or independent education pass rate.

## 2026-11-06 · Event-based coaching·Parents speaking·Search for if necessary

- The sales coaching official data was reviewed and the continuous input, event judgment, and atomic card marking were separated. The provider SSE received and connected app adaptive view confirmation/cunk response, and does not display pre-validated tokens.
- In guidance.v1.2, we added a short-based connection operation context, search request, and resolution card withdrawal. Parent guidance Three fields/null and existing v1.1/original v0.5 evaluation contracts were maintained.
- Use only recent trusted parent comments as a stylistic example within the session. Avoid mixing multi-zat and some misquotes, and indicate a short, direct, and incidental task redundancy. Blocks automatic 60-word over and internal ID exposure.
- The basic manual money note lookup was removed and only the essential facts were made to search for general purpose asynchronous. Controls in-flight deduplication, cache hits, failure caching, a 30-second interval, a default budget of 4 per session and restarting after cancellation. The existence of the source and independent assertions.
- The transfer was immediately preceded by a reconfirmation of consent, suspension, and revision and supplemented with the ASR-based protection of executable metadata. Do not replace actual API failure with rule-based coaching.
- We analyzed 20 review of the founder completion of the previous response provided. This version distinguishes from human evaluation and the exact test and actual execution records are in accordance with docs/23. No Wi-Fi devices and family voice tests have been resumed.
- Successful export of SDK 58 iOS, passing 125 Python, 16 JavaScript, 6 original harnesses. Collected 11 actual coaching LLM responses and 1 search response. The team documented and addressed an initially undeclared source, 1 attempted second retirement of an already retired card, unnecessary interventions and generic phrasing. The final evaluation and the actual re-run of the new person is 0. The original offline C06 failure is maintained.

## 2026-11-05 · Human review screen body display modified

- Collapsed the instructions and reviewer controls so the conversation and actual model response are visible on the first screen. Reviewer input is checked upon completion of the opinion.
- It removed empty text that relied solely on JavaScript, and included 20 examples that could be read in the generated HTML itself. Fixed the original link and prepared a readable Markdown version.
- The actual response and unchecked status were maintained. We have confirmed the first case, next and previous indications in the actual Edge and do not report the model as a new execution or human evaluation.

## 2026-11-05 · Real-time status·Card stabilization and people preparation

- Implemented the first set of architectural improvement plans. It separates the temporary transcription renewal and correction invalidation, and it complements the version increase removal and end session block of existing card retention and same control.
- Added guided.view.v1 and certified render ACK. Without reporting the server issue as a real indication, ACK maintains a 10 set limit of 60 seconds of rolling even for loss, expiration, and withdrawal. The existing v0.5 simulation contract and guidance.v1.1 training contract were preserved.
- Connected iPhone display ordering, session boundaries, delivery expiration and ACK retries, and added a coaching preview to PC diagnostics. Real and 3-second performance is unverifiable.
- We have prepared to export offline HTML and explicit human evaluation JSON that reviews the actual 20 responses with conversation and background. The new API call/person review is 0, and the data is not a new run of the changed runtime.
- The following is a list of the most common types of stoicism. Do not use thematic manual material notes as an extension to the product solution. The report was published in Docs/22.
- 95 Pythons, 15 JavaScripts, 6 existing harnesses, 32 inputs available, and SDK 58 iOS export success. The existing offline 31/32·55 WAIT and checkpoint 8/8 are maintained. It is different from the actual LLM.

## 2026-11-05 · 1A·2B confirmation and first knowledge connection

- The key knowledge and use method were shared (1A) and the 2B direct choice was made to actively suggest new perspectives and thought experiments in stagnant conversations. Maintain a single reasoner or governor.
- Added 3 notes about money, exchange and banks based on verified public primary sources. The choice is local data search, not the full list of regular web searches or automatic fact checking.
- We added knowledge_source_ids to the safetyguards in guidance.v1.1 and linked the link to the known information hold and server-owned source link to allow only the provided data references. The previous 32-year-old guidance rule was maintained.
- Received 20 real API responses: 12 independent snapshots and 8 sequential reassessments. Confirmed source linking, reassessment after automatic multi-speaker attribution, history and correction. Semantic repetition, length and excessive causal interpretation remain issues. The gpt-5.4 comparison covered 2 cases. The default model stayed the same.
- It has passed 82 Python, 8 JavaScript, 6 existing harness, and SDK 58 iOS export. The 32 previous offlines are 31 PASS, the existing C06 1 FAIL, and 55 turns are 55 WAIT and 8/8 checkpoints. The real difference between the parent and the model.
- For the detailed contract, commands, actual responses, failures and limitations, see docs/21_Knowledge_and_Inquiry.mdrecorded. The Wi-Fi voice test has not been resumed.

## 2026-11-05 · Practical Coaching Values and API Retest

- Reading the latest user environment settings produced 16 additional real API responses. There was no error in this operation. All 12 cases were printed, but no educational performance was reported.
- They have recorded the demand for significant insights, informed parental behavior, and ongoing suggestions. The answer was that meaningful change would be made in conversation, and the lack of knowledge-type or offer-aggression was different.
- It complemented the prompt's uniformly productive conversation→null phrase. When the speaker changes, only the coaching of the previous role is abandoned, and the trial is recorded after the revision. The inconsistent ear refuses.
- Connected the optional reasoning_effort request and evaluation setting. Ran 4 real low-effort cases. The default value has not been changed automatically. The prompt and settings changes are not controlled comparisons, and detailed the participation boundary, coaching length, and child screen household issues.
- Python has 75. Search for knowledge is still unconnected. Retesting the revised child-screen prohibition with an actual model, multi-speaker reassessment, continuing sessions and parent review remain open.

## 2026-11-05 · First real LLM judgment and content review

- 8 of the 12 actual API requests received a completed response. We have seven contract verifications and six more recent valid cases. It has identified 1 failure and 4 credit errors and does not report educational pass rates.
- In the actual response, we checked the waiting selection and the meaningful redundant, long, abstract coaching. The development 12-case review criteria, execution instructions, and agent analysis were documented in docs/19 and evaluations/guided_judgment.
- The reconfirmation of the already-fit speaker attribution was removed and calculated, but it retained null/version protection and conflicting role rejection of the actual change. Complemented the record of the pre-validation model output, anonymous session ID, and input snapshot of the secure code diagnosis and evaluation of HTTP errors.
- Python has 73. The remaining six are completed with credit_balance_exhausted. The user said that the charging organization and the key are different. It is a true human assessment of the three-second mark.

## 2026-11-05 · Implementation status·Next plan summary updated

- docs/00_Current_State.mdThe old manual role of the single-talk recording description has been updated to the current continuous transcription, automatic attribution, and integration guidance structure.
- We differentiated performance from API connection blocking and actual implementation, fixture/compatibility testing, and organized the development sequence of the actual judgment verification → Guided MVP → Repeated exploration.

## 2026-11-05 · Integrated education guidance agreement

- Maintaining a single state, Reasoner, asynchronous operation, and Governor, simplifying the actual LLM output to a nullable guidance. Use natural message, background ID, and confidence, and minimum executable safety metadata.
- The integration of parents and children, the intended benefit and observed change, and prompt, parse, and verifying indicators that reflect previous guidance.
- Set the Guided default to LLM_NOT_CONFIGURED. The rule development mode explicitly selects only and does not fallback to actual API failures. The existing evaluation contract was preserved as a separate compatible path.
- Python 69, JavaScript 8, SDK 58 iOS export success. The actual adapter/server HTTP/Governor integration was checked for a fixture parent response.
- The actual API returned 0 model responses after a TLS connection reset on the corporate or school network/security setup. The actual performance of the training API contract was not verified.

## 2026-11-05 · UX and scalability review of tests and attempts to connect real LLM

- Starting or resuming the conversation now begins listening in one action. The transcript starts collapsed. The development capture limit was adjusted to 15 minutes and the session event/promotional capacity was limited separately.
- The knowledge validation candidate complemented Governor to prevent him from blocking independent thinking questions. Complemented HTTP path to clean up and respond to small authentication failure requests.
- Prepared the Guided default model and a real API evaluation tool for 6 authored English cases. The API failed to reset the connection even in external execution, and the actual model response was 0.
- 58 Python and 8 JavaScript SDKs, 58 iOS export. Distinguish this check from validation of product value, actual LLM behavior, family audio and device UX.
- Connecting the product perspective to the priority, measurement, and subsequent modules docs/17_Test_UX_and_Extensibility.mdrecorded.

## Discussion Coaching direction and multi-party automatic speaker implementation

- Connected the Vosk speaker model to in-session speaker matching. We have prioritized the nearest speech and continuity hypothesis, and added a path for the structured LLM to automatically renew its role and speech in context. Allows multiple parents, kids, and other participants to remove the app's manual role-setting and verification panel.
- Added a single LLM structured speaker attribution/coaching adapter, asynchronous single operation/latest standby, delay result and invalidation after correction. The actual call must have API cost approval and server-side settings. Actual LLM performance remains unmeasured.
- Changed the stop rule to check willingness to participate. Added English instructions to look for arguments, counterexamples, small challenges and useful knowledge. The search for knowledge is unconventional.
- After passing 56 Python and 8 JavaScript tests, the test performed synthetic adult voice connection tests of the actual speaker model. The real family voice test was suspended.

## 2026-11-04 · English script preparation and speaker verification

- He wrote 32 spoken and operated notes for adult English scripts, which were aimed at at at least five minutes. No real audio collection was performed.
- Two voice preliminary exams, two actual speaker assessments, manual role designations and automatic speaker recognition were distinguished.
- Later, the automatic saving of voice fingerprints was recorded as an undecided review. The storage function or existing consent and retention policy has not changed.
- Keep the Wi-Fi device connection pending and 30 seconds of recall deletion.

## 2026-11-04 · Guided MVP architecture inspection

- Guided.turn.v1 Implemented common transcription events, version and duplicate checks, certified event/diagnosis APIs, PC diagnostic screen and iPhone development panel. Low-trust finals are separated from the party.
- Vosk recorded word time and confidence, added server request and client-owned voice buffers. Physical elimination is marked as unverified.
- First, we have implemented iOS and specified the direction of the device extension such as PC and Android. Without requiring local execution, the original voice erasure and text and structured context archiving were organized around the center of data policy.
- Removed the independent 30-second retrospective from the iPhone app and local text screen. The iPhone Shutdown API performs session shutdown and memory cleanup without creating a question candidate.
- Paused the script-reading test and ordered development as live transcription, speaker separation, context recording and then real coaching.
- The current implementation path, the unknown function, the limitations of logic and the following validation criteria were recorded in the architecture diagram.

## First iPhone English experiment

- Upgraded the Expo Go rehearsal to SDK 58 to match the iPhone runtime.
- Added a Windows-to-iPhone Expo Go rehearsal with microphone capture, local English transcription, automatic EDE coaching and WAIT, transcript correction, and a short end-of-session reflection.
- Separated rehearsal role labels, offline coaching decisions, and device frame timing from model and speaker recognition evaluation.

## · iOS PRD understanding draft

- The product requirements drafted the end of the session with an iOS experience for parents, automatic coaching, and reading the founder script.

## 2026-11-03 · Baseline v0.1

- Imported the original takeover into the work repository and recorded the latest product decisions and implementation scope in the development report.
- Implemented version control dialogue status, single-structured Reasoner, decisive Intervention Governor, and transcription and speaker correction.
- The engine was connected to 32 existing synthetics and a 55-turn replay. Distinguish between example responses, offline rule execution, and actual provider calls.
- We connected today's questions, coaching, 30 seconds of reflection, one question saved, modified, deleted, and next session on the local text screen.
- The founder's latest decisions remain unchanged. Voice/STT, real model quality, 3-second real-time, family pilot is follow-up verification.
