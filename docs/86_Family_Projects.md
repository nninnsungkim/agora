# Family projects

The Projects tab tracks an investigation or something the child wants to make over several days. The parent can start with an idea the family already has or use a suggestion grounded in an earlier conversation. They set a goal and decide what would count as finished.

Home can show one prepared entry challenge when a child has no active project. Each invitation includes a first try, a decision to stretch the child, and a finish condition someone can check. One offer may remain visible for four days. After the first offer, a later offer requires a parent-confirmed result from a prepared challenge or a finished project with a reached practice milestone, newer than the last offer. A reached milestone narrows the eligible follow-on challenges to the same practice goal in another setting. An explicit finish can unlock a candidate on the next home visit. Dismissal, expiry and time alone do not issue another. The pilot catalog is finite, and a child may see no candidate. An active project takes the place of the invitation; if a parent recorded a blocker, the link helps them return to that work.

Project outcomes and milestone focus determine when an automatic offer can appear and which challenges qualify. A current, parent-reported activity preference from the Vault can choose among those challenges. A hobby, age or transcript summary alone does not qualify a child for a new offer. A reached milestone records what the family reported about a specific attempt.

| In a family project | GitHub pattern |
|---|---|
| A small goal with an optional target date | A milestone |
| What the child tried, what happened, and what they want to try next | A version history |
| A parent's observation or suggestion attached to one version | A review comment |
| A parent's explicit confirmation that the result met the family's criterion | Closing the work |

A parent can pick one optional practice goal for a milestone. The app gives them a question they can say aloud. Curiosity asks the child to choose what to find out. Creativity invites a change that keeps the part the child cares about. Critical thinking asks what observation would distinguish two ideas. Persistence gives the child a choice of a smaller step, help, or returning later. The family can move between these behaviors naturally as the work develops.

Parent-recorded attempts carry their own date and attribution. Existing transcript-backed attempts retain their exact source and revision. Feedback stays with the version it refers to. Only an explicit, confirmed result completes a project. Removing an invalidated version also removes the advice specific to it and recomputes the status and milestone evidence. Family storage withdrawal erases project data from the service.

During a consented live session, **Turn an idea into a project** lists recent confirmed child turns. The parent chooses what the child wants to pursue, writes the goal and finish condition, and saves the project with that exact turn revision. They can keep talking. The session is linked to one project, and the quote is removed from the project view and export if its source revision is no longer current. That leaves the goal the parent wrote intact.

When the family returns to an active project, **Suggest two next steps** uses the existing configured model with up to three recent attempts, up to two feedback notes per attempt, and the project goal and finish condition. Each option includes a concrete action, words a parent can say aloud, and evidence IDs checked by the server. Options are temporary. Changing a contributing attempt, comment, language, or choice prevents an old option from being saved. The parent records the direction the child picked, or writes down the child's own idea. A direction is stored alongside the attempt and never creates a new attempt. Only the parent can confirm that the project met its finish condition.

A child can have one active project. A parent can pause it, resume it if the slot is free, or revise the finish condition with its earlier wording retained. On legacy histories with several unfinished projects, the most recently started or explicitly resumed project occupies the slot. The other projects and their versions remain available as paused work. A correction that reopens an older project never creates two active projects.

Each version can hold one private photo or UTF-8 text file up to 768 KiB, plus the parent's description of the work. The parent can download the exact file from that version. Model prompts use parent descriptions, comments, and whether an attached file changed. The contents of photos stay in the family store. The server can include short text excerpts, diffs and at most one relevant Vault record only when the operator has verified the provider's Zero Data Retention configuration and enables `AGORA_PROJECT_ARTIFACT_ZDR_VERIFIED=1`. A direction still needs a current attempt or comment as evidence. The project model receives the latest explicit blocker when one exists. At least one returned direction must cite it, and a new version clears the current blocker while keeping the original note in history. Families can reduce the scope without losing the original goal or finish criterion.

Project notes use the existing family identity, project IDs and transactions. On PostgreSQL, apply migrations through `0007_project_work`. The local SQLite host creates the new tables on startup. The ordinary Family Context ZIP and configured Obsidian vault both export project Markdown. Attachments are downloaded from their version in Projects.

Recording is optional for project work. A version contains the parent's account of what the child tried, and a completion records the family's confirmation. The app does not derive a capability score or a claim of learning from those records.

[GitHub milestones](https://docs.github.com/en/issues/using-labels-and-milestones-to-track-work/about-milestones) · [GitHub review comments](https://docs.github.com/en/pull-requests/get-started/reviewing-pull-requests-quickstart)
