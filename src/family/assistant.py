"""Optional model-backed history questions; deterministic retrieval remains observable."""
from pathlib import Path
import os
from ..ede.contracts import obj, arr, validate
from ..ede.reasoner import OpenAIReasoner

S={'type':'string'}
PLAN_SCHEMA=obj(query=S,since={'type':['string','null']},until={'type':['string','null']})
ANSWER_SCHEMA=obj(answer={'type':['string','null']},source_ids=arr(S))


class HistoryAssistant:
    def __init__(self,*,allow_paid_api=False,max_calls=40):
        kwargs=dict(allow_paid_api=allow_paid_api,max_calls=max_calls,
                    model=os.environ.get('EDE_MODEL') or 'gpt-6.1-terra',reasoning_effort='low',max_output_tokens=1500)
        self.planner=OpenAIReasoner(**kwargs,prompt_path=Path(__file__).with_name('search_prompt.txt'),output_schema=PLAN_SCHEMA)
        self.reader=OpenAIReasoner(**kwargs,prompt_path=Path(__file__).with_name('answer_prompt.txt'),output_schema=ANSWER_SCHEMA)
    def plan(self,question,*,language='en'):
        if not isinstance(question,str) or not 1<=len(question)<=500: raise ValueError('Provide a short question.')
        result=self.planner.reason(dict(question=question,language=language,state_version=0));validate(result,PLAN_SCHEMA);return result
    def answer(self,question,sources,*,language='en'):
        result=self.reader.reason(dict(question=question,sources=sources,language=language,state_version=0));validate(result,ANSWER_SCHEMA);return result
