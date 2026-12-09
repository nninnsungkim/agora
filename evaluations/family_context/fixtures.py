"""Entirely fictional English families. Educational interpretations remain DRAFT."""
FAMILIES = [
    dict(id='authored-river',parent='Alex',child='Mia',topic='Fair rules for a marble game',
        philosophy='I want Mia to compare competing ideas before I explain my answer.',
        observation='Mia is designing a marble game with her cousin. This is my observation, not a measured ability.',
        sessions=[
            [('PARENT','What would make your marble game fair?'),('CHILD','Everyone should get the same number of marbles.'),('PARENT','What matters about starting with the same number?')],
            [('CHILD','A new player could have more turns, so they get a chance.'),('PARENT','Would you keep that rule after they learn?'),('CHILD','Maybe only while they are new.')],
            [('CHILD','Winners should earn an extra turn because winning is hard.'),('PARENT','Last time you gave extra turns to new players.'),('CHILD','Oh. One helps people catch up and one is a prize.')],
            [('CHILD','I want the winner to get extra turns.'),('PARENT','What do you want that rule to do?'),('CHILD','I guess make people try, but my cousin might never catch up.')]],
        queries=['marble','fair game','new player','extra turns','winning','prize','compare competing ideas','cousin']),
    dict(id='authored-garden',parent='Robin',child='Leo',topic='Testing why seedlings grow differently',
        philosophy='When Leo is stuck, I want to offer a manageable experiment without giving him the conclusion.',
        observation='Leo is growing beans for a school project. He has not completed a controlled experiment yet.',
        sessions=[
            [('CHILD','The big seed will make a bigger plant.'),('PARENT','How could we find out?'),('CHILD','Plant a big one and a small one.')],
            [('PARENT','The small seed is near the window.'),('CHILD','Then it might grow more because of sunlight.'),('PARENT','How would that affect your comparison?')],
            [('CHILD','We could put both pots by the window and use the same water.'),('PARENT','What would still be different?'),('CHILD','The size of the seed, which is what we wanted.')],
            [('CHILD','This plant is taller, so the small seed wins.'),('PARENT','What else changed?'),('CHILD','I watered that pot more yesterday. Ugh, we have to start again.')]],
        queries=['seed','sunlight','window','water','pots','school project','manageable experiment','controlled experiment']),
    dict(id='authored-bridge',parent='Casey',child='Noah',topic='Building a paper bridge',
        philosophy='I value persistence, but I want to distinguish a useful new attempt from repeating a failed method.',
        observation='Noah likes making structures from paper and recently visited a pedestrian bridge.',
        sessions=[
            [('CHILD','More paper will always make the bridge stronger.'),('PARENT','What might happen if the paper is heavier?'),('CHILD','The middle might sag too.')],
            [('CHILD','Folding the paper helped more than stacking it.'),('PARENT','What changed when you folded it?'),('CHILD','The shape. It has those ridges now.')],
            [('PARENT','What would be a useful next test?'),('CHILD','Same amount of paper, different folds.'),('PARENT','What will you measure?'),('CHILD','How many coins it holds.')],
            [('CHILD','It fell again. I am just going to add more sheets.'),('PARENT','What did the last test tell us?'),('CHILD','That the folded one held more coins, but the end slipped.')]],
        queries=['paper bridge','folding','stacking','shape','ridges','coins','useful new attempt','pedestrian bridge'])]
