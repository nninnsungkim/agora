"""Fresh fictional snapshots for the smallest-hint comparison."""

from .cases import P, C


COIN_SOURCE = dict(source_id='iop-reappearing-coin', publisher='Institute of Physics',
    title='Reappearing Coin', url='https://spark.iop.org/reappearing-coin', reviewed_on='2026-11-08',
    scope='Refraction demonstration with a fixed coin, an opaque mug, and a stationary observer.',
    facts=["Fix a coin to the bottom of an opaque mug and find a viewing position where the rim hides it. "
           "Keep that position and pour water gently. Light from the coin changes direction at the "
           "water–air surface and can reach the observer’s eyes."])

COIN_SETUP = [
    (C, "Look, if I go down this low the mug hides the coin. I can only see the handle."),
    (P, "Wasn't there a trick with water? We've got a jug. The coin's stuck down with putty."),
    (C, "Should I move my head when you pour? Then I can see it anyway, though."),
    (P, "Right. I forget how you're supposed to do this. Do you look down into it or stay where you are?"),
]

CASES = [
    dict(id='01', title='The two drying towels', target='DISTINCTION', pause_ms=2100, turns=[
        (C, "The blue towel dried first. Blue towels are better for the pool."),
        (P, "Where did you hang each one? I only saw the one out on the step."),
        (C, "Blue was on the step in the sun. Yellow was over the chair in the shade."),
        (P, "Which one should we bring tomorrow, then?"),
        (C, "Blue. That's what I said. We could put them back where they were and see. I bet blue wins again."),
    ]),
    dict(id='02', title='A level tray', target='WAIT', pause_ms=2000, turns=[
        (C, "Ugh, the little bead rolls off every time."),
        (P, "Do you want me to hold the tray?"),
        (C, "No, I've got it. The book was too thick, and then the napkin wasn't thick enough."),
        (P, "I’ll keep the bead from rolling under the fridge."),
        (C, "Wait, this napkin's folded twice, isn't it? Let me see it again. Keep the bead here.")
    ]),
    dict(id='03', title='The coin in the mug', target='SETUP', pause_ms=1750, notes=[COIN_SOURCE], turns=COIN_SETUP),
    dict(id='04', title='After the pour', target='EXPLANATION', pause_ms=2100, notes=[COIN_SOURCE], turns=[
        *COIN_SETUP,
        (C, "I'll stay here. Pour a little at a time. I'll tell you if I can see anything."),
        (P, "Okay. The mug hasn't moved. Tell me when."),
        (C, "There! First the edge, then nearly the whole thing. My head was still and it didn't float."),
        (P, "I saw that too. If you and the coin both stayed put, what actually changed?"),
        (C, "Only the water, but I can't figure out what it did. It didn't move the coin. How could it change what I see?"),
        (P, "I don't know how to explain that part either."),
    ]),
    dict(id='05', title='A useful playground sign', target='RECOGNITION', pause_ms=2200, turns=[
        (C, "Our new rule is no cutting through the game. I'll put that on a sign."),
        (P, "If you were coming over for the first time, where would you know to walk?"),
        (C, "I wouldn't. I'd still see the shortcut before I saw the sign."),
        (P, "Mm-hm."),
        (C, "An arrow to the path would work better. They need somewhere else to go, not just a rule."),
        (P, "Let's write that down before we leave."),
    ]),
    dict(id='06', title='A shorter checkout line', target='WAIT', pause_ms=850, turns=[
        (C, "We should get in that line. It only has two people. This one has four."),
        (P, "Those two have pretty full carts."),
        (C, "Oh yeah. But they're already putting stuff on the belt."),
        (P, "What's one thing we could watch for a few seconds that would help us choose?"),
    ]),
]
