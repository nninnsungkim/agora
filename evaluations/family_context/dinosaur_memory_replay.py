"""Offline citation-path rehearsal; responses and the 35-turn substitute are explicitly authored."""
import argparse
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

from src.ede.fast_card import generate
from src.family.compiler import prepare_output
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from tests.test_family_context import authored_event


# The original 35-turn dialogue.json named in the handoff is not bundled with this checkout.
MUSEUM = """There's room for the dinosaur bones at one place. Who gets to decide?
The people who dug them up.
Even if the bones were under someone's back yard?
Well, in our yard I'd want to see them first.
The diggers live a long way off.
Oh. I wouldn't see them if they took them home.
Who's missing from this?
The people down the road. They'd want a look.
What if the town museum hasn't got a lab?
Then, um, I don't know.
We can leave that part open. Would you want to draw the room?
Sure. This bit is where people walk in.
There's only one table. Where does it go?
By the door so little kids can see.
Only kids here, though?
Yeah. I was thinking of my class.
What about the other museum?
Maybe we split the bones.
Which bits would go together?
Wait. I don't want to break the tail.
If the tail stays together, what changes?
Hmm. That's hard.
Wait, what do scientists even do with the bones?
One thing they'd want to check is where the pieces touch.
So they might need both bits in the same place.
How would that change your drawing?
I'd move the table over and put the pieces in order.
Could the town visitors still see anything?
They could make a copy.
Would you tell them which one it was?
Yes, I'd write it big on the sign.
What if the copy had a tooth in the wrong spot?
Leave a little mark where we're not sure.
Which part do you want to show me first?
The mark. That's the important bit.""".splitlines()


class FixtureCoach:
    contract='guidance.v1.5'
    mode='AUTHORED_FIXTURE'
    fast_model=None

    def __init__(self, turn, wording):
        self.turn=turn
        self.wording=wording
        self.provider=self
        self.packets=[]
        self.used=False

    def reason(self,snapshot):
        output,self.card_kind=generate(self,snapshot)
        return output

    def request(self,packet,**_):
        ideas=packet.get('topic_links',{}).get('ideas',[])
        self.packets.append([row['source_id'] for row in ideas])
        if self.used or not ideas or packet['session_evidence'][-1]['turn_id']!=f't{self.turn}':
            return {'card':None}
        self.used=True
        return dict(card=dict(kind='ELICIT',message=self.wording,evidence_turn_ids=[f't{self.turn}'],
                              context_source_ids=[ideas[0]['source_id']]))


def replay(turns,topic,earlier,at_turn,wording):
    fixture=FixtureCoach(at_turn,wording)
    repo=Repository('sqlite:///:memory:',initialize=True)
    family=FamilyService(repo,'replay-family',reasoner=fixture)
    try:
        people=family.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Leo',child_id='leo'))['people']
        parent=next(p['id'] for p in people if p['kind']=='PARENT')
        repo.begin('replay-family','yesterday',parent,'leo',topic)
        past=repo.put_source('replay-family',external_key='yesterday:c',kind='TRANSCRIPT',subject_id='leo',
            session_id='yesterday',text_value=earlier,occurred_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),
            data=dict(speaker='CHILD',transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',asr_confidence=.99,
                      start_ms=1000,end_ms=5000),queue=False)
        repo.checkpoint('replay-family','yesterday',{},status='ENDED')
        repo.enqueue('replay-family','session:yesterday')
        job=repo.claim_job('replay-family')
        claim=dict(subject_id='leo',entity_id=None,kind='CHILD_IDEA',text=earlier,basis='EXPLICIT',
                   source_refs=[ref(past)],valid_from=None,valid_to=None)
        repo.publish(job,prepare_output(dict(entities=[],links=[],supersedes=[],claims=[claim]),
            repo.job_input(job),'replay-family:session:yesterday'),'AUTHORED_FIXTURE_NOT_AI')
        app=family.rehearsal
        clock=[0]
        app.now=lambda:clock[0]
        sid=app.begin_context(dict(adult_script_consent=True,child_id='leo',topic=topic))['session_id']
        for i,(role,text) in enumerate(turns,1):
            clock[0]=i*4000
            event=authored_event(sid,f't{i}',text,'CHILD' if role=='C' else 'PARENT')
            event.update(start_ms=clock[0]-3000,end_ms=clock[0])
            app.ingest(sid,event,include_diagnostics=False)
        cards=app.engine.state.display_history
        assert len(cards)==1 and cards[0]['context_sources']==[ref(past)],(cards,app.engine.state.decisions[-2:])
        return dict(turns=len(turns),packets=len(fixture.packets),
            packets_with_historical_idea=sum(bool(r) for r in fixture.packets),
            fixture_card=cards[0]['guidance']['message'],cited_current=cards[0]['guidance']['evidence_turn_ids'],
            cited_previous_session=past['session_id'],cited_previous_revision=cards[0]['context_sources'][0]['revision'])
    finally:
        family.close()
        repo.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('previous_23_turn_replay',type=Path,nargs='?',
                        default=Path(__file__).with_name('dinosaur_heads_authored_23.json'))
    args=parser.parse_args()
    original=json.loads(args.previous_23_turn_replay.read_text(encoding='utf-8-sig'))
    assert original['mode']=='AUTHORED_PROVIDER_LOGICAL_CLOCK' and len(original['turns'])==23
    # At 22–23 the child acknowledges being stuck and then asks a factual question.
    child_turns=set(range(2,23,2))|set(range(23,36,2))
    museum=[('C' if i in child_turns else 'P',text) for i,text in enumerate(MUSEUM,1)]
    print(json.dumps(dict(mode='OFFLINE_AUTHORED_PROVIDER_NO_BROWSER_NO_PAID_CALLS',
        substitute_35=replay(museum,'Dinosaur museum','I could put two dinosaur museum labels side by side.',18,
            'What would you put on your two museum labels if the bones went to different places?'),
        existing_23=replay(original['turns'],'Dinosaur head museum','I could draw a dinosaur museum label you can lift up.',8,
            'What could go under your lift-up label so visitors see why you put the question mark there?')),indent=2))
