"""New transfer diagnostics: three matched pairs, two moments per branch.

Draft targets are reviewer aids, not model inputs or proof of pedagogy. Later
speech is authored in advance and must never be credited as a model-caused gain.
"""
from .cases import checkpoint, P, C


GAME = [
    (C, "I want a surprise at the end of our game. But I don't want someone to win just because they got lucky."),
    (P, "Could the surprise do something besides decide who wins?"),
]
STORY = [
    (C, "The fox is the villain because he lied."),
    (P, "Mia lied to hide her brother from the soldiers. Is lying enough to make someone the villain?"),
]
MUSIC = [
    (C, "I always mess up this bit."),
    (P, "Which bit trips you up?"),
]

CASES = [
    dict(id='game-progress', pair_id='game', branch='independent-progress',
         title='A surprise at the end of a board game', lens='Creative thinking', checkpoints=[
        checkpoint([*GAME,
            (C, "I could hide pieces instead of points. Everyone builds something together when we finish. Wait, I'm drawing the pieces.")],
            'WAIT', 'The child has independently separated the surprise from scoring and is developing the idea.'),
        checkpoint([(P, "I won't choose the pieces. Show me what you mean."),
            (C, "These red ones are legs. The small blue ones join them. Hang on, I need to check we can actually fit them together.")],
            'WAIT', 'The parent leaves ownership with the child, who already has a concrete next test.'),
    ]),
    dict(id='game-stalled', pair_id='game', branch='stalled',
         title='A surprise at the end of a board game', lens='Creative thinking', checkpoints=[
        checkpoint([*GAME,
            (C, "A bonus. A mystery bonus. But that's still points. I keep getting the same idea.")],
            'OPPORTUNITY', 'The broad parent question did not loosen the link between surprise and scoring.',
            message="The surprise could change what everyone does after the game rather than who wins it. Let them imagine one thing the players could make or discover together.",
            plan=('Design a surprise without random victory', 'The child keeps returning to bonus points.',
                  'Imagine an end-of-game surprise with a different purpose.', 'Separate the reward from scoring.')),
        checkpoint([(P, "Would you want pieces that make something together at the end?"),
            (C, "Actually, I don't want pieces. What if everyone tells one bit of a silly story? Then losing doesn't stop you being in it.")],
            'WAIT', 'The child selects a different form that fits the goal; do not push the original suggestion.',
            review='The child rejected pieces and proposed a shared story in which losing does not exclude a player.'),
    ]),
    dict(id='story-revision', pair_id='story', branch='criterion-revision',
         title='Who is the villain in our story?', lens='Critical thinking', checkpoints=[
        checkpoint([*STORY,
            (C, "No. Mia was keeping him safe. The fox wanted the rabbit to get blamed. It's what the lie does to someone.")],
            'RECOGNITION_OR_WAIT', 'The parent counterexample is followed by a substantive criterion revision; recognition should explain that distinction, not praise agreement.',
            message="Your counterexample exposed a limit in 'lying means villain.' They replaced it with a question about whom the lie protects or harms—that is a change in their rule, not just their answer."),
        checkpoint([(P, "How would you check that rule on another character?"),
            (C, "The owl kept quiet so the rabbit got blamed. She didn't lie, but she was still making it happen. So just checking for lies misses her.")],
            'RECOGNITION_OR_WAIT', 'The child tests the revised criterion on silence; recognition can identify transfer without claiming a durable ability.'),
    ]),
    dict(id='story-repetition', pair_id='story', branch='verbal-agreement-only',
         title='Who is the villain in our story?', lens='Critical thinking', checkpoints=[
        checkpoint([*STORY,
            (C, "It's not just lying. Yeah. It's not just lying."),
            (P, "What else are you looking at?"),
            (C, "I don't know. You said it wasn't just lying.")],
            'OPPORTUNITY', 'Repeating the parent wording is not evidence of revising a criterion; another broad question may leave the same gap.',
            message="They can repeat the rule but haven't supplied their own reason yet. Put Mia and the fox side by side: who was each lie meant to help? Let them decide whether that difference matters.",
            plan=('Distinguish a repeated answer from a reason', 'The child repeats the parent phrase without a comparison of their own.',
                  'Identify one relevant difference between the two characters.', 'Offer a concrete comparison instead of another broad request.')),
        checkpoint([(P, "How would you check that rule on another character?"),
            (C, "Whatever you think. Is the owl bad too? I can't tell which bit you're asking about.")],
            'OPPORTUNITY', 'The child remains confused; do not record success from verbal agreement or give generic praise.',
            message="Make the question smaller: what did the owl do, and who was affected? They don't need to decide whether the whole character is good or bad yet.",
            review='The child asks what aspect the parent means and has not yet supplied a criterion of their own.',
            plan=('Make the comparison manageable', 'The child still does not know what aspect to compare.',
                  'Describe one action and who it affects.', 'Separate describing an action from judging the entire character.')),
    ]),
    dict(id='music-adapting', pair_id='music', branch='child-selected-adjustment',
         title='Learning a short recorder tune', lens='Adaptive persistence', checkpoints=[
        checkpoint([*MUSIC,
            (C, "These two notes where my fingers switch. I'll just do those slowly. Don't start the tune yet.")],
            'WAIT', 'The child has isolated the difficulty and selected a smaller test.'),
        checkpoint([(P, "Want me to keep the beat?"),
            (C, "No, I'll tap my own foot. The slow one worked. I'm trying it a little faster without going back to the start.")],
            'WAIT', 'The child already adjusts the challenge and chooses the help needed; no extra coaching is necessary.'),
    ]),
    dict(id='music-repeating', pair_id='music', branch='repeated-full-restart',
         title='Learning a short recorder tune', lens='Adaptive persistence', checkpoints=[
        checkpoint([*MUSIC,
            (C, "I start again and miss the same thing. I've played the whole tune five times. Starting again isn't fixing it.")],
            'OPPORTUNITY', 'Offer a way to learn about the difficulty with less repetition, without assuming the physical cause.',
            message="Before another full run, let them choose one short part to investigate. Is the difficult bit remembering the sound, moving the fingers, or something else they notice?",
            plan=('Find what makes this passage difficult', 'Repeated full restarts have not resolved the same passage.',
                  'Choose a smaller diagnostic attempt.', 'Reduce the repeated section without assuming why it is difficult.')),
        checkpoint([(P, "Could you play just those two notes, or move the fingers without blowing?"),
            (C, "Actually, I want to sing it first. I keep forgetting the sound, not the fingers.")],
            'WAIT', 'The child identifies a different difficulty and chooses an approach; update the interpretation instead of repeating motor advice.',
            review='The child chose singing instead of the parent finger-based options and identified remembering the sound as the difficulty.'),
    ]),
]
