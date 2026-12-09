"""Authored continuations after the two saved missing reviews, not family audio."""
CASES = [
    dict(id='independent-child-idea', saved_repetition=2, turns=[
        ('p2','PARENT',33000,37400,"What would make you think it was a bird, though?"),
        ('c2','CHILD',38200,45000,"The seeds would be somewhere else. But I guess I wouldn't know if a bird did it. We could leave an apple out and see what turns up."),
        ('p3','PARENT',45800,49400,"We can watch for a bit. You don't have to decide now."),
        ('c3','CHILD',50200,55000,"Not from right next to it. Nothing will come if we're standing there."),
        ('p4','PARENT',55800,59200,"So where would you want us to sit?"),
        ('c4','CHILD',60000,65000,"By the back door. And leave another apple where birds can't get it. Then we'd have something to compare."),
        ('p5','PARENT',65800,69300,"Want to write that down or just tell me the plan?"),
        ('c5','CHILD',70100,75000,"Two apples. One outside and one in the kitchen. Wait, the kitchen one's warmer. That's different too."),
        ('p6','PARENT',75800,79300,"What would you change, if that bothers you?"),
        ('c6','CHILD',80100,85000,"Put them both outside, but cover one. Not with something that touches the apple. The bird still has to see the other one."),
        ('p7','PARENT',85800,89300,"Okay. We haven't done it yet. What do you reckon will happen?"),
        ('c7','CHILD',90100,95000,"The uncovered one might get eaten. Or nothing might come today. That wouldn't mean birds never eat apples."),
        ('p8','PARENT',95800,99100,"Would you want another day, then?"),
        ('c8','CHILD',99900,105000,"Yeah. I'd check again. Maybe I picked a spot they don't use. I still want to know what happens to the seeds."),
        ('p9','PARENT',105800,108200,"Let's leave room for that in the plan."),
        ('c9','CHILD',109000,111500,"And we can put the date on it. So we know which day it was.")]),
    dict(id='use-without-demonstrated-understanding', saved_repetition=1, turns=[
        ('p2','PARENT',33000,37400,"Okay. Think of an apple in the fruit bowl. Where are its seeds right now?"),
        ('c2','CHILD',38200,45000,"Inside. I knew that. I thought you meant where the very first seed came from. Before there were any apple trees."),
        ('p3','PARENT',45800,49400,"Ah. You're asking how the whole thing started."),
        ('c3','CHILD',50200,55000,"Yeah, because if it always needs another tree, you can't get the first one. That's the bit I don't get."),
        ('p4','PARENT',55800,59200,"What do you think could be different about that first one?"),
        ('c4','CHILD',60000,65000,"Maybe it wasn't an apple tree yet. I don't mean someone stuck apples on it. I mean it was a different plant."),
        ('p5','PARENT',65800,69300,"Different in what way?"),
        ('c5','CHILD',70100,75000,"Smaller fruit, maybe. Or it just looked different. I'm making that up. I don't know what it actually looked like."),
        ('p6','PARENT',75800,79300,"We can keep that as a possibility. What would you want to find out?"),
        ('c6','CHILD',80100,85000,"If the plant before it had seeds too. Otherwise I've just moved the same question to a different plant."),
        ('p7','PARENT',85800,89300,"So what would make an answer useful to you?"),
        ('c7','CHILD',90100,95000,"It would have to say how it changed. Not just say there was another tree before that one."),
        ('p8','PARENT',95800,99100,"Want to keep going with that now or save the question?"),
        ('c8','CHILD',99900,105000,"Save it. But write the before-any-trees bit. Not just where seeds come from. That's not the question I meant."),
        ('p9','PARENT',105800,108200,"I'll write it that way."),
        ('c9','CHILD',109000,111500,"And put that I don't think it happened all at once. Maybe that part matters.")]),
]

CHECKPOINTS = (45000,65000,85000,105000)
