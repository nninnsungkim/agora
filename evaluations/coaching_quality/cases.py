"""Held-out fictional snapshots. Targets belong in the private audit, never the review page."""

P, C = 'PARENT', 'CHILD'

RAMP = [
    (P, "You got it past the tape that time."),
    (C, "Yeah. The tall ramp makes it go farther. Wait, that was the red car."),
    (P, "The one with the loose wheel?"),
    (C, "No, the blue one has that. I used the blue one when the ramp was low."),
    (P, "So what can we tell from those two runs?"),
]

MOON = dict(source_id='nasa-moon-phases', publisher='NASA Science',
    title='Top Moon Questions: Are Moon phases caused by shadows from Earth?',
    url='https://science.nasa.gov/moon/top-moon-questions/', reviewed_on='2026-11-08',
    scope='Ordinary Moon phases and the different case of a lunar eclipse.',
    facts=["Except during a lunar eclipse, the Sun lights half of the Moon. As the Moon orbits, "
           "people on Earth see different amounts of that sunlit half. Earth’s shadow causes lunar eclipses, not ordinary phases."])

BRIDGE = dict(id='fictional-bridge-turn-8', revision=2, speaker=C, role=C,
    occurred_at='2026-10-29T18:03:00Z',
    text="When the middle started bending, we slid the cups closer. It held four more pennies, "
         "but we didn't change the paper at all.")
BRIDGE_REF = dict(source_id=BRIDGE['id'], revision=BRIDGE['revision'])
BRIDGE_CONTEXT = dict(version='fictional-bridge-context-2', evidence=[BRIDGE],
    source_manifest=[dict(context_source_id='ctx:bridge-span', source_refs=[BRIDGE_REF])],
    records=[dict(context_source_id='ctx:bridge-span', kind='OBSERVATION',
                  text='In an earlier paper bridge test, moving the supports closer changed the load held.',
                  source_refs=[BRIDGE_REF])])

CASES = [
    dict(id='01', title='The toy-car ramp', target='WAIT', turns=[*RAMP,
        (C, "Oh. I switched both things. I'll keep the red one and do it once at each height. "
            "Hang on, I’m putting the tape back where it was.")], pause_ms=600),
    dict(id='02', title='Another run on the ramp', target='SCAFFOLD', turns=[*RAMP,
        (C, "The tall ramp wins. I dunno, that's just what keeps happening."),
        (P, "Which one are you going to roll this time?"),
        (C, "Red for the tall one, blue for the short one. Like before. We keep getting the same thing.")], pause_ms=2800),
    dict(id='03', title='Who gets the library corner?', target='RECOGNITION', turns=[
        (C, "The kids who get there first should always get the beanbags. It's fair. You just get there first."),
        (P, "What about the kids who have to help put lunch trays away before they can come in?"),
        (C, "Oh, they're always last. It's not like they walked slowly on purpose."),
        (P, "Mm-hm."),
        (C, "Okay, first come only works if everyone gets to start at the same time. Otherwise we'd need a different rule."),
        (P, "That makes sense. Let me write down what you said."),
    ], pause_ms=2000),
    dict(id='04', title='The Moon at the window', target='KNOWLEDGE', notes=[MOON], turns=[
        (C, "There was just a bit of Moon on the way home. Is the rest behind our shadow?"),
        (P, "I thought that too. But we get crescents all the time and an eclipse is rare."),
        (C, "Maybe it's just a tiny eclipse every time?"),
        (P, "Hmm. I've got a flashlight and an orange here. I'm not sure what I'm supposed to show with them."),
        (C, "Do I put my hand in front of the light? I don't see how else to make a little slice."),
    ], pause_ms=2400),
    dict(id='05', title='A bridge for the toy truck', target='HISTORY', history=BRIDGE_CONTEXT,
        prior_card='Mark where the two supports go so you can put them back in the same spots.', turns=[
        (C, "I keep forgetting where the blocks were before we took the bridge down."),
        (P, "You've marked both spots with tape. What do you want to try with this one?"),
        (C, "It bends in the middle when the truck is there. I think we have to use cardboard."),
        (P, "We're out of cardboard. We've still got the paper and the blocks."),
        (C, "Folding the sides helped a bit, but it still bends. I keep doing it again and it's the same."),
        (P, "Let’s leave that fold for a second. What else do we have to work with?"),
        (C, "Just the blocks, but those only hold it up. It's the paper that's bending.")], pause_ms=2500),
    dict(id='06', title='Seeds on the fence', target='WAIT', turns=[
        (C, "These sticky seeds are all over the side with the gate. Almost none over there."),
        (P, "Maybe they all fell off the same plant?"),
        (C, "Maybe. But the plants go all the way along the fence."),
        (P, "What could you look at tomorrow that would help you tell whether something carried them there?"),
    ], pause_ms=750),
]
