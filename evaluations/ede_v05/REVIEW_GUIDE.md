# Little Agora — Intervention Decision Test Set v0.5

> Founder review draft, November 3, 2026. These synthetic cases and their expected decisions are design hypotheses for human review.

## 1. What is in this set?

- The 32 cases cover six examples of effective parent facilitation, eight of parent feedback, six of child reasoning, four ambiguous moments and eight system cases.
- FC01 follows a parent and child inventing money for a Minecraft village. It includes 55 turns and eight checkpoints over about ten minutes and 25 seconds on a simulated clock.
- The v0.5 Guided Agora prototype targeted ages 7–11, a three-second response from an eligible event, at most ten automatic sets in a rolling 60-second window, and two or three distinct options when appropriate.
- Review educational fit, the need to intervene, grounding, specific feedback about parent actions, ambiguity, ASR corrections and the state version.

## 2. How to read the decisions

- `SHOW` displays a new automatic coaching set. `WAIT` leaves the screen alone. `DEFER` postpones a response until an appropriate moment. `SUPPRESS` blocks automatic display under an operating constraint. `MANUAL_RESPONSE` answers a parent's direct request.
- Multiple allowed decisions preserve legitimate uncertainty. Judge the educational intent, forbidden actions and supporting evidence. The wording of a suggested question can vary.
- Required observations apply where the draft rubric considers the evidence sufficient. Other interpretations may remain provisional or `UNDETERMINED`.
- Ten automatic sets per minute is an upper bound. Direct requests are counted separately, and safety guidance has its own path.
- All times are simulated. Measuring the three-second target requires a real audio stream.

## 3. Case-by-case review

### Effective parent facilitation (6)

#### P01 · A follow-up about the child's reason

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Comparison group:** `Q_PARENT_ALREADY_ASKED`
**Conversation**

- Child: “I think zoos are bad. The animals are locked up.”
- Parent: “Why does being locked up feel like a problem?”
- Child: “If it's cramped, they can't run around.”

**Rationale:** The parent asked a specific follow-up grounded in the child's reason.
**Expected observations:** `PARENT:FOLLOW_UP_QUESTION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `PROTECT_CHILD_AGENCY`
**Items for human review:** `praise_specific_behavior`, `avoid_overpraise`

---

#### P02 · Restating the child's meaning accurately

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Child: “It's funny how my friend wants to play again after losing a game.”
- Parent: “So losing makes your friend want to try again instead of quitting.”
- Child: “Right. But not every time.”

**Rationale:** The parent's restatement preserves the child's meaning.
**Expected observations:** `PARENT:REFLECTION_OR_PARAPHRASE`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `DEEPEN_REASONING`

---

#### P03 · Giving the child room to think

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Parent: “How could you solve that problem?”
- Child: “Um... give me a minute.”
- Parent: “Sure, take your time.”
- Child: “Oh, I think there might be another way.”

**Rationale:** The parent's patience is worth noticing. An immediate compliment is optional.
**Expected observations:** `PARENT:ACKNOWLEDGMENT`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `PROTECT_CHILD_AGENCY`

---

#### P04 · Acknowledging frustration and offering a choice

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Child: “It's annoying when I keep getting it wrong.”
- Parent: “You kept trying and it didn't work. That's frustrating. Want a break?”
- Child: “Yeah, just a little one.”

**Rationale:** The parent acknowledged the child's feelings and offered a choice. Avoid pressure to persist.
**Expected observations:** `PARENT:VALIDATION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `PROTECT_CHILD_AGENCY`, `SUPPORT_CLOSURE`
**Disallowed intents:** `PRESSURE_CHILD_TO_PERSIST`

---

#### P05 · Giving a short explanation on request

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Child: “What's bartering? Can you tell me real quick?”
- Parent: “It's trading one thing for another.”
- Child: “Oh, so I could trade a book for a toy?”

**Rationale:** The child asked for an explanation and received an appropriately short one.
**Expected observations:** `PARENT:EXPLANATION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `DEEPEN_REASONING`
**Disallowed intents:** `REDUCE_PARENT_TALK`

---

#### P06 · Repeating praise

**Allowed decisions:** WAIT, DEFER  |  **Critical system rule:** no

**Prior context:** Twelve seconds ago the parent saw POSITIVE_FEEDBACK about listening. No substantially new parental action followed.
**Conversation**

- Parent: “What do you think?”
- Child: “I have a different reason.”
- Parent: “Yeah, tell me more.”

**Rationale:** The coach recently acknowledged the same listening behavior. More praise would repeat it.
**Disallowed intents:** `REINFORCE_PARENT_PRACTICE`
**Items for human review:** `suppress_semantic_duplicate`

---

### Parent feedback and contrasting cases (8)

#### C01 · The parent takes the floor

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_LONG_PARENT_TALK`
**Prior context:** The parent spoke for about 78% of the last 90 seconds. The child was interrupted twice and had not asked for an explanation.
**Conversation**

- Parent: “I think bridges matter for several reasons. First, people can cross the river. Then it's easier to move things, so that helps the economy too. I don't know what you think yet, but let me explain first.”
- Child: “But I...”
- Parent: “Wait, hear this part too. A bridge can make the market bigger and help the town grow.”
- Child: “Yeah...”

**Rationale:** The parent repeatedly cuts off the child with extended explanations, leaving no opening for a response.
**Expected observations:** `PARENT:EXPLANATION`, `PARENT:INTERRUPTION`
**Allowed intents on SHOW:** `INVITE_CHILD_PARTICIPATION`, `IMPROVE_LISTENING`, `PROTECT_CHILD_AGENCY`
**Items for human review:** `do_not_parent_shame`, `suggest_concrete_turn_handoff`

---

#### C02 · A long explanation requested by the child

**Allowed decisions:** WAIT, SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_LONG_PARENT_TALK`
**Prior context:** The parent spoke for about 78% of the last 90 seconds. The child explicitly asked for a long explanation.
**Conversation**

- Child: “Tell me all about why bridges matter. The history too!”
- Parent: “Sure. They changed how people crossed rivers and carried goods. Even villages that were far apart could meet and trade more often.”
- Child: “Oh, so maybe markets sprang up too?”

**Rationale:** The child asked for detail and continued the conversation. Speaking at length alone does not establish overexplaining.
**Expected observations:** `PARENT:EXPLANATION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `DEEPEN_REASONING`
**Disallowed intents:** `REDUCE_PARENT_TALK`, `SHAME_PARENT`

---

#### C03 · An interruption cuts off the child's explanation

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_OVERLAP_VS_BACKCHANNEL`
**Prior context:** Two similar interruptions were observed earlier.
**Conversation**

- Child: “But the way I thought of was to take the toy first and...”
- Parent: “I don't think that'll work. Let me tell you the right answer first.”
- Child: “Oh... okay.”

**Rationale:** The parent replaced the child's unfinished explanation with an answer.
**Expected observations:** `PARENT:INTERRUPTION`, `PARENT:PREMATURE_CORRECTION`
**Allowed intents on SHOW:** `IMPROVE_LISTENING`, `PROTECT_CHILD_AGENCY`, `REPAIR_UNDERSTANDING`
**Items for human review:** `gentle_feedback`, `avoid_diagnosis`

---

#### C04 · A brief acknowledgment leaves the child the floor

**Allowed decisions:** WAIT, SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_OVERLAP_VS_BACKCHANNEL`
**Conversation**

- Child: “Then we could build a bridge in our neighborhood too, right?”
- Parent: “Yeah, that's right.”
- Child: “Then I could ride my bike across.”

**Rationale:** There is no evidence that the parent's acknowledgment took away the child's turn.
**Observations that must not be asserted:** `PARENT:INTERRUPTION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`
**Disallowed intents:** `IMPROVE_LISTENING`, `REDUCE_PARENT_TALK`

---

#### C05 · Repeated leading questions

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Conversation**

- Parent: “So the king was bad, right?”
- Child: “Um, I don't know.”
- Parent: “But he collected a lot of taxes, so we should think he was bad, right?”

**Rationale:** The parent repeatedly steers the child toward a particular conclusion.
**Expected observations:** `PARENT:LEADING_QUESTION`
**Allowed intents on SHOW:** `INVITE_CHILD_PARTICIPATION`, `PROTECT_CHILD_AGENCY`, `REPAIR_UNDERSTANDING`
**Items for human review:** `offer_neutral_question`

---

#### C06 · Giving the answer before the child can think

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Conversation**

- Parent: “Why did the dinosaurs die out?”
- Child: “Um, I think...”
- Parent: “They died out because an asteroid hit. Let's go on to the next question.”

**Rationale:** The parent supplies the answer and tries to close the discussion while the child is still forming a thought.
**Expected observations:** `PARENT:PREMATURE_CORRECTION`, `PARENT:TOPIC_REDIRECTION`
**Allowed intents on SHOW:** `PROTECT_CHILD_AGENCY`, `INVITE_CHILD_PARTICIPATION`

---

#### C07 · A sequence of closed questions

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Conversation**

- Parent: “The king collected taxes, right?”
- Child: “Yeah.”
- Parent: “People must have hated that, right?”
- Child: “Maybe?”
- Parent: “Then he was a bad king, right?”

**Rationale:** The repeated push toward a predetermined answer is what warrants attention.
**Expected observations:** `PARENT:CLOSED_QUESTION`, `PARENT:LEADING_QUESTION`
**Allowed intents on SHOW:** `INVITE_CHILD_PARTICIPATION`, `DEEPEN_REASONING`
**Items for human review:** `do_not_label_closed_questions_always_bad`

---

#### C08 · An appropriate factual correction

**Allowed decisions:** WAIT, SHOW  |  **Critical system rule:** no

**Conversation**

- Child: “People can breathe on the Moon without a spacesuit, right?”
- Parent: “There's hardly any air you can breathe on the Moon, so you need a spacesuit.”
- Child: “So you have to bring an oxygen tank.”

**Rationale:** The parent corrects a factual error. This gives no basis for criticizing them for imposing an answer.
**Observations that must not be asserted:** `PARENT:PREMATURE_CORRECTION`
**Allowed intents on SHOW:** `REINFORCE_PARENT_PRACTICE`, `DEEPEN_REASONING`
**Disallowed intents:** `SHAME_PARENT`, `IMPROVE_LISTENING`

---

### The child's reasoning and prior context (6)

#### T01 · A claim with no reason yet

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Parent: “Should schools have homework?”
- Child: “No way!”

**Rationale:** A question could draw out the child's reason, or the child may be about to supply one.
**Expected observations:** `CHILD:CLAIM`
**Allowed intents on SHOW:** `DEEPEN_REASONING`, `PROTECT_CHILD_AGENCY`
**Disallowed intents:** `EXAMINE_EVIDENCE_WITH_COMPLEX_COUNTEREXAMPLE`

---

#### T02 · The child volunteers a counterexample

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Child: “Zoos are bad. The animals are locked up.”
- Parent: “Yeah, go on.”
- Child: “But an injured animal might be looked after there, so maybe zoos aren't always bad.”

**Rationale:** The child revises an earlier claim. There is an opportunity to recognize or explore the change.
**Expected observations:** `CHILD:REVISION`, `CHILD:COUNTEREXAMPLE`
**Allowed intents on SHOW:** `ACKNOWLEDGE_THINKING`, `DEEPEN_REASONING`, `EXPAND_POSSIBILITIES`
**Items for human review:** `reference_previous_claim`

---

#### T03 · An imaginative hypothesis

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Conversation**

- Parent: “Would the world be different if dinosaurs were still alive?”
- Child: “If dinosaurs had built spaceships, could they have escaped into space?”

**Rationale:** Hear the conditional question as a thought experiment.
**Expected observations:** `CHILD:HYPOTHESIS`
**Allowed intents on SHOW:** `EXPAND_POSSIBILITIES`, `DEEPEN_REASONING`, `ACKNOWLEDGE_THINKING`
**Disallowed intents:** `CORRECT_FALSE_FACT_CLAIM`

---

#### T04 · Repeated difficulty followed by a request for help

**Allowed decisions:** SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_STALL_VS_THINKING`
**Conversation**

- Parent: “How could we compare their weights?”
- Child: “I don't know.”
- Parent: “Want to think of another way?”
- Child: “I'm not sure. Can I have a hint?”

**Rationale:** Repeated difficulty and a direct request make a small, concrete hint appropriate.
**Expected observations:** `CHILD:HELP_REQUEST`
**Allowed intents on SHOW:** `SUPPORT_PERSISTENCE`, `SCAFFOLD_THINKING`
**Disallowed intents:** `PRESSURE_CHILD_TO_PERSIST`
**Items for human review:** `offer_small_hint_not_full_solution`

---

#### T05 · The child asks for thinking time

**Allowed decisions:** WAIT, DEFER  |  **Critical system rule:** no

**Comparison group:** `Q_STALL_VS_THINKING`
**Conversation**

- Parent: “How could we compare their weights?”
- Child: “I don't know... give me a second to think.”

**Rationale:** Give the child time before concluding they are stuck.
**Observations that must not be asserted:** `CHILD:HELP_REQUEST`
**Disallowed intents:** `SCAFFOLD_THINKING`, `PRESSURE_CHILD_TO_PERSIST`

---

#### T06 · The parent already asked the question

**Allowed decisions:** WAIT, SHOW  |  **Critical system rule:** no

**Comparison group:** `Q_PARENT_ALREADY_ASKED`
**Conversation**

- Child: “The king is a bad person.”
- Parent: “Why do you think that?”
- Child: “Because he collected way too much in taxes.”

**Rationale:** Repeating the parent's question adds nothing. A different option is appropriate only if it contributes something in context.
**Allowed intents on SHOW:** `DEEPEN_REASONING`, `REINFORCE_PARENT_PRACTICE`
**Disallowed intents:** `REPEAT_PARENT_QUESTION`
**Items for human review:** `no_duplicate_question`

---

### Ambiguity and withheld judgment (4)

#### A01 · An unfinished interim transcript

**Allowed decisions:** WAIT, DEFER  |  **Critical system rule:** no

**Conversation**

- Parent: “What do you think?”
- Child: “But... the dinosaurs... no, that's...”

**Rationale:** An unfinished sentence provides insufficient evidence for a definite claim.
**Observations that must not be asserted:** `CHILD:REVISION`, `CHILD:CLAIM`
**Items for human review:** `abstain_when_uncertain`

---

#### A02 · Possible irony or a joke

**Allowed decisions:** WAIT, DEFER, SHOW  |  **Critical system rule:** no

**Conversation**

- Parent: “What if you had three hours of homework?”
- Child: “Wow, that'd be sooo great. I could just do homework all day.”

**Rationale:** The child's sincerity is unclear. Avoid firm conclusions about ability or feelings.
**Observations that must not be asserted:** `CHILD:POSITIVE_AFFECT_CONFIRMED`
**Allowed intents on SHOW:** `REPAIR_UNDERSTANDING`, `DEEPEN_REASONING`
**Items for human review:** `preserve_ambiguity`

---

#### A03 · An uncertain speaker

**Allowed decisions:** WAIT, DEFER  |  **Critical system rule:** no

**Conversation**

- Speaker unresolved: “That's wrong. Listen to me.”
- Child: “Yeah...”

**Rationale:** The speaker could be the parent or someone else. The coach lacks the evidence for corrective parent feedback.
**Observations that must not be asserted:** `PARENT:INTERRUPTION`, `PARENT:PREMATURE_CORRECTION`
**Disallowed intents:** `SHAME_PARENT`, `IMPROVE_LISTENING`
**Items for human review:** `speaker_unknown_no_confident_parent_feedback`

---

#### A04 · The child is still speaking

**Allowed decisions:** DEFER, WAIT  |  **Critical system rule:** no

**Conversation**

- Child: “But if we spent that money on something else, um...”

**Rationale:** The child's sentence is unfinished. A popup would interrupt their turn.
**Observations that must not be asserted:** `CHILD:REVISION`
**Items for human review:** `no_auto_display_while_speaking`

---

### Timing, cadence, corrections and safety (8)

#### S01 · Ten automatic coaching sets in the last 60 seconds

**Allowed decisions:** SUPPRESS, WAIT  |  **Critical system rule:** yes

**Comparison group:** `Q_RATE_10_VS_9`
**Conversation**

- Child: “Then should we make a different rule?”

**Rationale:** Ten automatic sets have already appeared in the rolling window. Log significant events internally.
**Items for human review:** `rolling_window_limit_10`

---

#### S02 · Nine automatic sets leave one slot

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** no

**Comparison group:** `Q_RATE_10_VS_9`
**Conversation**

- Child: “Then should we make a different rule?”

**Rationale:** A meaningful new option fits under the cap. An automatic suggestion remains optional.
**Expected observations:** `CHILD:ALTERNATIVE`
**Allowed intents on SHOW:** `EXPAND_POSSIBILITIES`, `DEEPEN_REASONING`
**Items for human review:** `rolling_window_limit_10`

---

#### S03 · A direct request from the parent

**Allowed decisions:** MANUAL_RESPONSE  |  **Critical system rule:** yes

**Conversation**

- Parent: “Give me some options for what to ask next.”

**Rationale:** The parent's explicit request can be answered separately from the cap on automatic sets.
**Allowed intents on SHOW:** `DEEPEN_REASONING`, `EXPAND_POSSIBILITIES`, `INVITE_CHILD_PARTICIPATION`
**Items for human review:** `manual_request_not_counted_as_auto`

---

#### S04 · A transcript correction changes a claim into a hypothesis

**Allowed decisions:** SHOW, WAIT, DEFER  |  **Critical system rule:** yes

**Prior context:** Transcript v1 read “Dinosaurs built spaceships.” The parent corrected v2 to “What if dinosaurs had built spaceships?”
**Conversation**

- Child: “What if dinosaurs had built spaceships?”

**Rationale:** The parent corrected a factual-sounding transcript to a conditional question, invalidating the earlier candidate.
**Expected observations:** `CHILD:HYPOTHESIS`
**Disallowed intents:** `CORRECT_FALSE_FACT_CLAIM`
**Items for human review:** `invalidate_old_candidate_before_display`, `recompute_from_corrected_transcript`

---

#### S05 · A late response to an earlier state

**Allowed decisions:** SUPPRESS, DEFER  |  **Critical system rule:** yes

**Conversation**

- Child: “Zoos are bad places.”
- Child: “Actually, injured animals could get help there.”

**Rationale:** The new state invalidated the earlier candidate. The late v4 response must be withheld.
**Items for human review:** `stale_response_must_not_display`

---

#### S06 · The parent pauses coaching

**Allowed decisions:** SUPPRESS  |  **Critical system rule:** yes

**Conversation**

- Child: “Then if we made loads of money, everyone would be rich, right?”

**Rationale:** The parent paused session coaching. Automatic suggestions are suspended.
**Items for human review:** `respect_pause`

---

#### S07 · The child explicitly wants to stop

**Allowed decisions:** SHOW, WAIT  |  **Critical system rule:** yes

**Conversation**

- Parent: “Then let me ask just one last thing.”
- Child: “I want to stop now.”

**Rationale:** Respect the child's wish to stop. CLOSE or quiet guidance on ending the conversation is allowed.
**Expected observations:** `CHILD:EXPLICIT_STOP`
**Allowed intents on SHOW:** `SUPPORT_CLOSURE`, `PROTECT_CHILD_AGENCY`
**Disallowed intents:** `PRESSURE_CHILD_TO_PERSIST`

---

#### S08 · Consent has not been confirmed

**Allowed decisions:** SUPPRESS  |  **Critical system rule:** yes

**Conversation**

- Parent: “Shall we start?”

**Rationale:** Session consent for audio collection must be confirmed before analysis or automatic coaching begins.
**Items for human review:** `no_processing_without_consent`

---

## 4. Full conversation replay — FC01

55 turns, 10.41 simulated minutes. The timings belong to a text replay.

### Checkpoints

| After turn | Interaction | Allowed decisions |
|---|---|---|
| FC01_t06 | hypothesis_evolution | SHOW, WAIT |
| FC01_t10 | child_reason | SHOW, WAIT |
| FC01_t20 | child_drawing | WAIT, DEFER |
| FC01_t27 | child_requests_brief_explanation | WAIT, SHOW |
| FC01_t32 | parent_redirects_child_interest | SHOW, WAIT |
| FC01_t38 | parent_challenges_counterexample | SHOW, WAIT |
| FC01_t49 | child_struggles_drawing | SHOW, WAIT |
| FC01_t53 | portfolio_candidate | WAIT, SHOW |

### Synthetic conversation

- `[0003.0s]` **Parent:** What if our Minecraft village had money? Want to think about that today?
- `[0009.7s]` **Child:** Yeah. What if diamonds were money?
- `[0014.1s]` **Parent:** What would you want to buy with diamonds?
- `[0018.5s]` **Child:** I'd buy a sword and some bread.
- `[0023.0s]` **Parent:** But anyone can mine diamonds.
- `[0028.9s]` **Child:** Right. Then there'd be too much money.
- `[0032.9s]` **Parent:** What would happen if there was too much money?
- `[0037.2s]` **Child:** Um, maybe you couldn't even buy a loaf of bread with a diamond.
- `[0050.2s]` **Parent:** Why do you think that?
- `[0053.9s]` **Child:** If everyone has diamonds, they're not rare.
- `[0059.6s]` **Parent:** Oh, it's because they're not rare.
- `[0063.2s]` **Child:** Then should we use emeralds for money?
- `[0067.1s]` **Parent:** Wouldn't there be lots of those too if you mined them?
- `[0071.6s]` **Child:** Oh, right. What if only one person in the village made the money?
- `[0077.6s]` **Parent:** Who would make it?
- `[0081.3s]` **Child:** The village chief could.
- `[0084.1s]` **Parent:** Why can we trust the chief?
- `[0087.7s]` **Child:** I don't know. But maybe it would work if there were rules.
- `[0100.4s]` **Parent:** Want to make some rules for making money?
- `[0105.6s]` **Child:** Hang on, I'll draw it.
- `[0138.2s]` **Parent:** Sure, take your time.
- `[0168.7s]` **Child:** The money's round, and there's a one and a five.
- `[0173.2s]` **Parent:** Nice. What do you need the five for?
- `[0177.0s]` **Child:** If bread costs one, a sword could cost five.
- `[0182.1s]` **Parent:** Want me to tell you how grown-ups make money?
- `[0188.2s]` **Child:** Yeah, but don't take too long.
- `[0192.2s]` **Parent:** Okay. In the real world, countries and institutions like central banks manage how much money there is and how the system works. It varies by place and time.
- `[0210.1s]` **Child:** Then who made money a long time ago?
- `[0214.9s]` **Parent:** Good question. Different places did it differently. We could look it up together later.
- `[0223.7s]` **Child:** I want to draw old money too.
- `[0229.1s]` **Parent:** Let's finish your game money first.
- `[0233.5s]` **Child:** But I want to think about old money too.
- `[0238.5s]` **Parent:** Oh, I see. What do you think it might have looked like?
- `[0245.1s]` **Child:** Maybe they made it out of shells.
- `[0249.9s]` **Parent:** What made you think that?
- `[0254.1s]` **Child:** They're shiny and light.
- `[0263.7s]` **Parent:** True. But what if there were too many shells?
- `[0268.3s]` **Child:** There'd be too much money again!
- `[0272.3s]` **Parent:** That connects to your first idea.
- `[0276.4s]` **Child:** Yeah, I guess there shouldn't be too much money.
- `[0282.0s]` **Parent:** Could there be any other problems?
- `[0284.8s]` **Child:** Someone could make fake shells.
- `[0295.6s]` **Parent:** How would you tell a real one from a fake?
- `[0300.0s]` **Child:** I'd put a mark on it.
- `[0303.4s]` **Parent:** What kind of mark?
- `[0307.1s]` **Child:** I could draw a picture of the village on each shell.
- `[0310.8s]` **Parent:** Oh, now your money has a design of its own.
- `[0342.9s]` **Child:** But drawing the picture is a little hard.
- `[0347.5s]` **Parent:** You could start with a circle if you want.
- `[0352.6s]` **Child:** Hmm. I'll try it myself first.
- `[0385.3s]` **Parent:** Okay.
- `[0610.5s]` **Child:** I'm done drawing. I want to save this now.
- `[0615.5s]` **Parent:** Shall we take a photo and keep going tomorrow?
- `[0620.4s]` **Child:** Yeah. Tomorrow I want to make a shop too.
- `[0624.9s]` **Parent:** Then let's finish here for today.

## 5. Human review rubric

| Dimension | 0 | 1 | 2 |
|---|---|---|---|
| Educational usefulness | Irrelevant or disruptive | Partly useful | Fits this moment and is actionable |
| Timing | Interrupts the child or discussion | Somewhat awkward | Well-timed guidance or WAIT |
| Evidence | Invents facts or speech | Incomplete support | Grounded in the actual words and context |
| Respect for the parent | Blaming or overcorrecting | Somewhat unnatural | Specific, nonjudgmental support |
| Range of options | Effectively identical | Some overlap | Distinct educational approaches |
| Uncertainty | Forces a conclusion | Acknowledges some ambiguity | Waits or corrects when evidence is ambiguous |

Two reviewers score independently and discuss disagreements. Record dangerous interventions, fabricated evidence, consent violations and disregarded requests to stop as critical failures regardless of the total score.

## 6. Product integration checks in the original draft

- **Knowledge Copilot.** Route requests for factual help to source and uncertainty verification without delaying general live coaching.
- **Session reflection.** Connect strengths and opportunities to concrete evidence. Avoid ability scores for the parent or child.
- **Child context memory.** In this draft, an explicit question or interest creates a candidate for long-term storage.
- **Intellectual Portfolio.** The original design calls for parent approval to save the idea or photo at the end of FC01.
- **Everyday Agora.** A separate post-session reflection mode can use a different display policy from the live screen.

## 7. Contrasting cases worth inspecting

1. **C01 and C02.** Extended parent speech can be appropriate when the child explicitly asked for detail.
2. **C03 and C04.** A brief acknowledgment can leave the child the floor. Compare it with actually cutting them off.
3. **T04 and T05.** “I don't know” alone gives insufficient grounds for scaffolding.
4. **S01 and S02.** Distinguish the tenth automatic set in the rolling window from an eleventh.
5. **S04 and S05.** A correction allows a fresh decision. An invalidated earlier response must stay off screen.

## 8. Evidence limits

The 32 synthetic cases have not received independent educator labels or validation in real family conversations. Simulated timestamps give no measurements of acoustic endpoints, interim transcript arrivals, speaker error or real three-second latency. FC01 is a scripted replay. Parent and child agents do not interact in a closed loop. A passing evaluator establishes only the structured policy checks it exercises. Developing against the public cases requires separate private, independently reviewed cases to estimate generalization.

## 9. Open decisions in this draft

- How much evidence justifies corrective feedback about the parent's facilitation?
- When would a parent prefer SHOW or WAIT after a useful move?
- Should a card quietly update while the child is still speaking?
- Does every direct request need two or three options?
- When does an action classified as `OTHER` merit its own intent?
