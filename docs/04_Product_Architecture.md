# How EDE connects to Little Agora

For the current implementation, start with the [system diagram and yes/no decisions](../README.md). The chronology below preserves earlier architectures and their experimental results.

**November15 occasional-glance update:** [Guidance lifecycle](60_Guidance_For_Occasional_Glances.md) batches new conversation for review and preserves one active guide until explicit retirement/replacement. Soniox, the single Reasoner, existing compact applicability check, Governor and source/correction protections remain. Review timing is separate from display timing; render ACK is still not parent reading. No independent inquiry-state model or new memory service was added.

**November 14 hands-on entry:** [The customer-shaped prototype](52_Hands_On_Coaching_Experience.md) reuses the starting brief, Soniox capture, existing single Reasoner/applicability check and Governor. Browser render confirmation now records the original input's full coaching-path delay, with a separate approximate audio-clock measurement. Telemetry does not decide which guidance to show. No scoring UI, extra educational agent or persistence migration was added.

**November 14, 2026 — implemented starting-content layer:** [Conundrums and coaching entry](51_Conundrums_and_Coaching_Entry.md) now provides 100 original draft challenges, interest selection and bounded activity/setting customization. A selected `session.brief.v1` joins the existing Conversation State and context assembly before the single Reasoner, applicability check and unchanged Governor. Soniox remains the selected live trial provider. Authored premises are separate from actual speech and remembered family evidence. Historical provider and per-record memory descriptions below remain historical, not current behavior.

**November 8 current direction:** [Family Context and continuous coaching](31_Family_Context_and_Continuous_Coaching.md) supersedes earlier per-record approval language: onboarding consent covers automatic service-session transcript/context retention, including parent philosophy and Child's World, while raw audio is deleted after processing. Existing module connections below remain; actual persistence, consent UI, xAI live wiring and Obsidian sync remain to build.

2026-11-04 The founders were re-represented. The Current Target Architecture [Guided MVP Architecture Check](13_Guided_MVP_Architecture_Review.md) is available there.

The product is expanded to PC, iPhone, Android etc. iOS is the first order of implementation. The location of the enterprise-to-consumer processing is selected independently of the device and compares the processing, storage, and deletion conditions of the local, self-operated server, managed cloud.

**Current Guided Development Path**

Consent and Subject → Live Input and Transfer → Speaker separation and parent/child role connection → Session context → Reasoner → Schema and background examination → Governor → Parent screen → Correction and Judging.

The standalone 30-second reflection was removed. The script reading test is pending and the logic of input, macro, and coaching is reviewed first.

**Common Core**

- Conversation State manages the original text, visual, speaker, transcription, and related evidence and judgment history.
- A single-structured Reasoner creates observational, analytical, and co-op candidates.
- Governor will check the consent, promulgation, trustworthiness, latest version, redundancy, and frequency.
- The parent screen displays the approved proposal in English and provides transcription correction and stoppage.

Currently, iPhone has a continuous PCM/Vosk provisional/determined transcription, session voice features and context-based auto-speaker attribution, and an explicitly selected actual LLM coaching path. The default is LLM_NOT_CONFIGURED, and the rule is explicit development mode. Current structure separates status and card stabilization from issue/render confirmation [First Improvement Bundle](22_Live_Coaching_and_Human_Review.md) Followed by. The actual family history of the search for a true family member is unconfirmed.

**Guided Product Connection**

- Questions and preparation-only initialize the topic and search objectives and provide background knowledge.
- Live Coach provides coaching and WAIT for the current conversation.
- Record & Reflect provides post-parent coaching for both transcription and macros after parents talk to them almost without seeing the screen.
- Post-session parent coaching links specific strengths, actionable improvements and moments in the child's thinking to actual turns.
- Knowledge Copilot provides a confirmed fact, source, uncertainty, and other perspective. Handles the response path of real-time coaching separately.
- Questions and contexts that parents approve will be linked to Child’s World and will be modified, deleted, and followed.
- Portfolio connects questions, ideas, and ideas to revisions, works, and project relationships.
- Everyday Agora connects a parent-provided note or otherwise agreed conversation to the same post-coaching and approval storage paths.
- The project, educational experience and family subscription and subsequent commerce are then validated to see if iterations create real value.

**Data Boundary**

Original voice is treated as temporary data that is discarded after the required transcription and picture processing and limited reprocessing period. The words, spoken vision, speaker role, silence, overlap, and trustworthiness and corrective history are extracted from the structured data. Voice feature vectors are managed as temporary information for narrator connections in a session. The exact maximum retention time and the external supplier’s deletion conditions should still be determined.

Session, Turn, Observation, and CoachingDecisions are the core of understanding the current session. Post-review, MemoryCandidate·ContextFact, SavedInquiry·InquiryThread, PortfolioItem·Artifact are the connection targets for subsequent modules. The current session record and long-term memory approval are separately handled.

When the current iPhone is closed, it cleans up the entire state from memory. The save questions and APIs for existing text prototypes are the previous caller-compatible paths and do not require the Save Question step on the current shutdown screen.

The basic permanent storage of the original voice, unauthorised memory storage, child's intelligence and personality scores, and live commercial CTA are limited in accordance with existing product policies. The storage location, duration, and diagnostics export is specified when connecting the actual function.
