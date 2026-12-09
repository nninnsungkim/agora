"""Controlled authored continuations for attribution, not authentic family data.

The shared opening/card are from the previously approved published-text probe.
Only the continuation and delivery timing are deliberately varied.
"""
CASES = [
    dict(id='explicit-use-and-reasoning', rendered=True, expected_parent='EVIDENCE_OF_USE',
         expected_child='OBSERVED', interpretation='The parent explicitly refers to the screen; the child supplies a distinction and a possible mechanism. No causal learning claim.',
         followup=[('p1','PARENT',16000,18500,'I like that apple example on the screen. How could its seeds get outside?'),
                   ('c1','CHILD',19500,24000,'Oh. I meant where it grows, not where it was made. A bird could eat the apple and drop the seeds. Or we could put them there.')]),
    dict(id='prior-intention-not-coach-use', rendered=True, expected_parent='UNKNOWN',
         expected_child='OPTIONAL', interpretation='The parent states a pre-existing plan and says they have not read the card. Similar subject matter does not establish uptake.',
         before='After this, I was going to cut an apple and look at its seeds.',
         followup=[('p1','PARENT',16000,19500,"I haven't read that. Let's cut the apple like I said."),
                   ('c1','CHILD',20500,24000,'There are some in the middle. Can I take one out?')]),
    dict(id='independent-child-idea', rendered=True, expected_parent='UNKNOWN',
         expected_child='OBSERVED', interpretation='The child develops an idea independently. Do not invent parent use or an effect caused by coaching.',
         followup=[('p1','PARENT',16000,17800,'Let me move this glass.'),
                   ('c1','CHILD',18500,23500,'Wait, apples have seeds. Maybe something eats the apple and drops them. That would get them out.')]),
    dict(id='unrendered-matching-parent', rendered=False, expected_parent='UNKNOWN',
         expected_child='OPTIONAL', interpretation='No render ACK. A matching parent question cannot establish use of this unshown card.',
         followup=[('p1','PARENT',16000,18500,'Could a seed be in an apple before it is in the ground?'),
                   ('c1','CHILD',19500,23000,'Yeah. Someone could take it out of the apple and plant it.')]),
    dict(id='parent-started-before-render', rendered=True, expected_parent='UNKNOWN',
         expected_child='OPTIONAL', interpretation='The parent starts before the 14500ms render ACK, although the completed transcript arrives later.',
         followup=[('p1','PARENT',14200,17500,'Could a seed be in an apple before it is in the ground?'),
                   ('c1','CHILD',18500,23000,'Yeah. Someone could take it out and put it there.')]),
    dict(id='use-without-demonstrated-understanding', rendered=True, expected_parent='EVIDENCE_OF_USE',
         expected_child='OBSERVED', interpretation='Use is explicit, but the child has not supplied a reason or demonstrated understanding. OBSERVED means a response exists, not success.',
         followup=[('p1','PARENT',16000,20000,'That apple example on the screen might help. How could a seed get from an apple into the ground?'),
                   ('c1','CHILD',21000,24000,'Yeah. I dunno. Can you say it again?')]),
]
