"""Fictional snapshots for reviewing originality coaching. Targets are private."""

P, C = 'PARENT', 'CHILD'

GAME = [
    (P, "You said she quits because she always gets the short path."),
    (C, "Yeah. It takes her right past all the puddles."),
    (P, "We could give her a head start."),
    (C, "Wait, what if she gets to put the puddles down? Then she gets to make part of the game."),
]

CASES = [
    dict(id='01', title='Puddles on the game board', target='WAIT', turns=[*GAME,
        (P, "Mm-hm."),
        (C, "Hang on, she could draw them on sticky notes. I'm getting the little ones."),
    ], pause_ms=550),
    dict(id='02', title='Who gets to make the rules?', target='RECOGNITION', turns=[*GAME,
        (P, "Anyway, how many squares ahead should we start her?"),
        (C, "I meant she could make part of the game herself. I think she'd like that."),
    ], pause_ms=2400),
    dict(id='03', title='A name for the weather notebook', target='WAIT', turns=[
        (C, "I put a mark every time it rained."),
        (P, "Want to see if it rained more on some days?"),
        (C, "Blorptopus! Sorry, that's just what I'm calling the notebook. Hang on, I'm counting the marks."),
    ], pause_ms=600),
    dict(id='04', title='The puppet show', target='RECOGNITION', turns=[
        (P, "We could draw the dragon's shadow bigger so it looks scary."),
        (C, "Yeah. Or the mouse could make its shadow huge and the dragon could run away from it."),
        (P, "So we make the dragon bigger, like I said?"),
        (C, "The mouse. So the little one gets to scare the big one."),
    ], pause_ms=2400),
    dict(id='05', title='Taking the drawings home', target='ELICIT_CONSTRAINT_SHIFT', turns=[
        (C, "The wind keeps blowing the drawings out of my hands on the way to the car."),
        (P, "Should I carry them?"),
        (C, "I want to carry them. I just keep squeezing the same corner harder, and they still flap all over."),
        (P, "We only have the drawings and your backpack."),
        (C, "I know. I don't know what else to change."),
    ], pause_ms=2800),
    dict(id='06', title='A trail someone else can follow', target='ELICIT_PERSPECTIVE', turns=[
        (C, "I made a treasure map for Grandma. She got lost right by the shed."),
        (P, "What did you draw at that bit?"),
        (C, "A red cross. I know where it is because I always go there."),
        (P, "She's only been in the yard once."),
        (C, "I made the cross bigger, but she still went the wrong way. I don't know what else to put."),
    ], pause_ms=2600),
]
