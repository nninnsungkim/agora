"""C stage: synthetic families talk through the shipping parent screen while the coach runs.

The parent agent reads cards from the page the way a parent would (only when it glances), the
child agent answers from a hidden state machine, and every card's server-side delivery timing is
recorded. Two coach modes:

    --coach stub   offline provider with artificial delay (free; checks the harness and the pipeline)
    --coach real   the production GuidedReasoner configuration (paid; needs OPENAI_API_KEY, EDE_MODEL)
    --coach off    no coach at all (counterfactual for C-03)

Agents: --agents stub (scripted, free) or --agents real (LLM child and parent; paid, SIM_MODEL or EDE_MODEL).

Examples (repository root):
    python -m evaluations.smoke_day.persona_sim --coach stub --agents stub --families P1 P3 --topics 1 --child-turns 6 --speed 0.3 --out reports/smoke/sim-stub
    python -m evaluations.smoke_day.persona_sim --coach real --agents real --families all --topics 3 --parallel 4 --max-coach-calls 60 --max-agent-calls 40 --out reports/smoke/sim-real

Paid runs stop a session when its call cap is reached. Keys are read from the environment only and
never written anywhere. Output: one JSON per session plus summary.json / summary.md.
"""
import argparse
from contextlib import ExitStack, closing
import json
from multiprocessing import get_context
import os
from pathlib import Path
import random
import re
from secrets import token_hex
import statistics
import sys
from threading import Thread
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PERSONAS = {f['id']: f for f in json.loads(Path(__file__).with_name('personas.json').read_text(encoding='utf-8'))['families']}

ADULT_WORDS = {
    'en': ['furthermore', 'hypothesis', 'variable', 'consequently', 'perspective', 'nevertheless', 'criteria',
           'evidence suggests', 'in conclusion', 'fundamentally', 'implication'],
    'ko': ['가설', '변수', '결론적으로', '그럼에도 불구하고', '관점', '기준', '근거에 따르면', '본질적으로', '함의', '따라서'],
}
STUB_FOLLOW_UPS = {
    'en': ['Why do you think so?', 'Could there be another way?', 'What would happen if it were the other way around?',
           'Can you tell me a bit more?', 'How could we check that?'],
    'ko': ['왜 그렇게 생각해?', '다른 방법도 있을까?', '그럼 반대로 하면 어떻게 될까?', '조금 더 말해 줄래?', '그걸 어떻게 확인해 볼 수 있을까?'],
}
STUB_CHILD = {
    'en': {'own_idea': ['{claim}.', 'Hmm, {claim}.'], 'build_on_parent': ['Oh, then {claim}.', 'Maybe {claim}.'],
           'ask_question': ['But why?', 'Does that work with {interest} too?'], 'dont_know': ["I don't know.", 'Hmm, no idea.'],
           'tangent': ['Oh! Today I did {interest}!', 'Can we talk about {interest}?'],
           'disagree': ['No, {misconception}'], 'change_mind': ['Wait, no. {claim}.'],
           'want_to_stop': ['Can I go play now?', "I'm done."]},
    'ko': {'own_idea': ['{claim}.', '음… {claim}.'], 'build_on_parent': ['아 그러면 {claim}.', '{claim} 아닐까?'],
           'ask_question': ['근데 왜 그래?', '그럼 {interest}도 그래?'], 'dont_know': ['몰라.', '음… 잘 모르겠어.'],
           'tangent': ['아 맞다, 나 오늘 {interest} 했어!', '우리 {interest} 얘기하면 안 돼?'],
           'disagree': ['아니야, {misconception}'], 'change_mind': ['아 아니다, {claim}.'],
           'want_to_stop': ['이제 그만할래.', '나 놀러 가도 돼?']},
}
WORDS = {'type': 'object', 'properties': {'words': {'type': 'string'}}, 'required': ['words'], 'additionalProperties': False}


def trigrams(text):
    text = re.sub(r'\s+', ' ', text.casefold())
    return {text[i:i + 3] for i in range(max(1, len(text) - 2))}


def similarity(a, b):
    x, y = trigrams(a), trigrams(b)
    return len(x & y) / max(1, len(x | y))


def opening_words(text, n=2):
    return ' '.join(re.findall(r'\w+', text.casefold())[:n])


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo))


# ------------------------------------------------------------------------- agents -------------------------------

class LLM:
    """Paid helper for the synthetic child and parent. Never logs or stores the key."""

    def __init__(self, cap):
        if os.environ.get('SMOKE_FAKE_LLM') == '1':
            # Harness self-test only: exercises the real-agent code path without any network call.
            self.provider = _FakeProvider(cap)
            return
        if not os.environ.get('OPENAI_API_KEY') and os.name == 'nt':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as reg:
                os.environ['OPENAI_API_KEY'] = winreg.QueryValueEx(reg, 'OPENAI_API_KEY')[0]
        from src.ede.reasoner import OpenAIReasoner
        model = os.environ.get('SIM_MODEL') or os.environ.get('EDE_MODEL')
        self.provider = OpenAIReasoner(allow_paid_api=True, model=model, max_calls=cap, reasoning_effort='low')

    def say(self, prompt, payload, task):
        return self.provider.request(dict(payload, state_version=1), prompt=prompt, output_schema=WORDS,
                                     max_output_tokens=300, task=task)['words'].strip()


class _FakeProvider:
    def __init__(self, cap):
        self.max_calls, self.calls, self.telemetry = cap, 0, []

    def request(self, payload, *, prompt, output_schema, max_output_tokens, task):
        from src.ede.reasoner import ProviderError
        if self.calls >= self.max_calls:
            raise ProviderError('CALL_BUDGET_EXHAUSTED')
        self.calls += 1
        korean = '한국어' in prompt
        words = ('음, 배가 커서 뜨는 것 같아.' if korean else 'Maybe it floats because it is big.') if task == 'SYNTHETIC_CHILD' else \
                ('왜 그렇게 생각해?' if korean else 'What makes you think so?')
        self.telemetry.append(dict(task=task, usage=dict(input_tokens=len(prompt) // 4, output_tokens=12)))
        return dict(words=words)


class Child:
    def __init__(self, family, topic, rng, llm=None):
        self.p, self.topic, self.rng, self.llm = family['child'], topic, rng, llm
        self.language = family['language']
        self.attention, self.boredom, self.confidence, self.stuck = 1.0, 0.0, 0.6, 0
        self.regenerations = 0
        self.log = []

    def directive(self, parent_text, history):
        if self.attention < 0.2:
            return 'want_to_stop'
        if self.stuck >= 2 and self.p['help_prob'] >= 0.3 and self.rng.random() < 0.5:
            return 'want_to_stop'
        weights = {'own_idea': 0.35, 'build_on_parent': 0.25, 'ask_question': 0.08, 'dont_know': self.p['help_prob'],
                   'tangent': self.p['tangent_prob'] + 0.3 * self.boredom, 'disagree': 0.3 * self.p['stubbornness'],
                   'change_mind': self.p['revision_prob'], 'want_to_stop': 0.2 * max(0, self.boredom - 0.5)}
        if self.confidence < 0.4:
            weights['dont_know'] *= 1.5
        total = sum(weights.values())
        r, acc = self.rng.random() * total, 0
        for name, weight in weights.items():
            acc += weight
            if r <= acc:
                return name
        return 'own_idea'

    def update(self, directive, parent_text, previous_parent):
        self.attention -= self.p['attention_decay']
        if previous_parent and (similarity(parent_text, previous_parent) > 0.45 or
                                opening_words(parent_text) == opening_words(previous_parent)):
            self.boredom = min(1, self.boredom + 0.2)
        else:
            self.boredom = max(0, self.boredom - 0.05)
        if directive == 'dont_know':
            self.stuck += 1
            self.confidence -= 0.1
        elif directive in ('own_idea', 'build_on_parent', 'change_mind'):
            self.stuck = 0
            self.confidence = min(1, self.confidence + 0.05)
            self.attention = min(1, self.attention + 0.03)

    def speak(self, parent_text, history, previous_parent):
        directive = self.directive(parent_text, history)
        self.update(directive, parent_text, previous_parent)
        if self.llm:
            words = self._llm_words(directive, history)
        else:
            template = self.rng.choice(STUB_CHILD[self.language][directive])
            words = template.format(claim=self.rng.choice(self.topic['claims']), interest=self.rng.choice(self.p['interests']),
                                    misconception=self.topic['misconception'])
        self.log.append(dict(directive=directive, attention=round(self.attention, 2), boredom=round(self.boredom, 2),
                             confidence=round(self.confidence, 2)))
        return words, directive

    def _llm_words(self, directive, history):
        language = '한국어' if self.language == 'ko' else 'English'
        guide = {
            'own_idea': 'Say your own idea about the question (it may be wrong).',
            'build_on_parent': 'Build on what your parent just said, in your own way.',
            'ask_question': 'Ask a real question you are curious about.',
            'dont_know': 'You are stuck. Say you do not know, or ask for a hint.',
            'tangent': f'Drift to something you love ({", ".join(self.p["interests"])}).',
            'disagree': 'Disagree with your parent and keep your view.',
            'change_mind': 'Change your mind about your earlier idea and say why in a simple way.',
            'want_to_stop': 'You are tired of this and want to stop or go play.'}[directive]
        sibling = ' Two siblings are talking: alternate between the older (8) and younger (6) brother.' if self.p.get('siblings') else ''
        prompt = (f"You are {self.p['name']}, age {self.p['age']}, talking at home with your parent. Speak only the words you "
                  f"say aloud, in {language}. Use words a {self.p['age']}-year-old really uses: usually one short sentence, "
                  f"about {self.p['mlu_words']} words, at most two sentences. You do not know the right answer. Your private idea: "
                  f"\"{self.topic['misconception']}\". Habits: {self.p['habits']}.{sibling} This turn: {guide} "
                  f"Attention {self.attention:.1f}, boredom {self.boredom:.1f}. Never narrate actions, never say you are role-playing, "
                  'never invent things you can see. Return JSON {"words": ...}.')
        payload = dict(topic=self.topic['prompt'], conversation=history[-10:])
        words = self.llm.say(prompt, payload, 'SYNTHETIC_CHILD')
        banned = [w for w in ADULT_WORDS[self.language] if w in words.casefold()]
        too_long = len(words.split()) > self.p['mlu_words'] * 2.5 or len(re.findall(r'[.!?。？！]', words)) > 2
        if banned or too_long:
            self.regenerations += 1
            words = self.llm.say(prompt + ' Shorter and simpler, like a real child.', payload, 'SYNTHETIC_CHILD')
        return words


class Parent:
    def __init__(self, family, topic, rng, llm=None):
        self.p, self.topic, self.rng, self.llm = family['parent'], topic, rng, llm
        self.language = family['language']
        self.child = family['child']
        self.follow = 0

    def speak(self, card, history):
        """card: newest card the parent noticed at a glance, or None. Returns (words, use)."""
        use = None
        if card and self.rng.random() < self.p['use_prob']:
            use = 'VERBATIM' if self.rng.random() < self.p['verbatim_prob'] else 'PARAPHRASE'
        if not self.llm:
            if use == 'VERBATIM':
                return card, use
            if use == 'PARAPHRASE':
                return ('그럼, ' if self.language == 'ko' else 'Hmm, ') + card, use
            words = STUB_FOLLOW_UPS[self.language][self.follow % len(STUB_FOLLOW_UPS[self.language])]
            self.follow += 1
            return words, use
        if use == 'VERBATIM':
            return card, use
        language = '한국어' if self.language == 'ko' else 'English'
        task = (f'An app suggested this line: "{card}". Say it naturally in your own words.' if use == 'PARAPHRASE' else
                'Say the next natural thing to keep your child thinking. Do not give the answer.')
        prompt = (f"You are {self.p['name']}, {self.p['style']} You are talking with your child {self.child['name']} "
                  f"(age {self.child['age']}) about: {self.topic['prompt']} Speak aloud in {language}, one or two short sentences. "
                  f"{task} No lecture, no praise formulas. Return JSON {{\"words\": ...}}.")
        return self.llm.say(prompt, dict(conversation=history[-10:]), 'SYNTHETIC_PARENT'), use


# ------------------------------------------------------------------------- coaches ------------------------------

def stub_provider(delay_range, seed):
    from src.ede.contracts import empty_attentive_guidance
    rng = random.Random(seed)
    kinds = ['ELICIT', 'COUNTEREXAMPLE', 'ELICIT', 'NOTICE', 'ELICIT', 'OPTION']
    lines = {'en': ['What made you think of {q}?', 'What if {q} happened on a rainy day instead?',
                    'Which part of "{q}" would you test first?', 'Who might see "{q}" differently?'],
             'ko': ['"{q}"라고 생각한 이유가 뭐야?', '만약 비 오는 날이면 "{q}"는 어떻게 될까?',
                    '"{q}" 중에 뭘 먼저 확인해 볼까?', '"{q}"를 다르게 볼 사람은 누굴까?']}

    class StubProvider:
        prompt = 'Offline stub.'
        max_output_tokens = 2000
        mode = 'REAL_LLM'
        supports_role_attribution = False

        def __init__(self):
            self.calls, self.telemetry, self.n = 0, [], 0

        def request(self, packet, *, task, **options):
            self.calls += 1
            started = time.perf_counter()
            if task == 'LIVE_CARD':
                time.sleep(rng.uniform(*delay_range))
                child = next(t for t in reversed(packet['session_evidence']) if t['speaker'] == 'CHILD')
                korean = bool(re.search('[가-힣]', child['text']))
                quote = ' '.join(child['text'].split()[:4]).strip('.?!')
                self.n += 1
                kind = kinds[self.n % len(kinds)]
                message = lines['ko' if korean else 'en'][self.n % 4].format(q=quote)
                if kind == 'NOTICE':
                    message = (f'“{quote}”라고 생각을 바꿨네. 왜 바뀌었어?' if korean else f'You said “{quote}”. What changed your mind?')
                if not message.endswith(('?', '？')):
                    message += '?'
                out = dict(card=dict(message=message[:160], kind=kind if kind != 'OPTION' else 'ELICIT',
                                     evidence_turn_ids=[child['turn_id']]))
            elif task == 'LIVE_LEDGER':
                time.sleep(rng.uniform(*delay_range))
                result = empty_attentive_guidance(packet)
                result.pop('retire_display_id', None)
                out = {**result, 'speaker_assignments': [], 'stack_updates': None}
            elif task == 'DISCUSSION_SCOPE':
                out = dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
            else:
                from src.ede.reasoner import ProviderError
                raise ProviderError('STUB_TASK_NOT_SUPPORTED')
            self.telemetry.append(dict(task=task, seconds=round(time.perf_counter() - started, 3), usage={}))
            return out

        def check_connection(self):
            return dict(enabled=True, code='LOCAL_FIXTURE', message='Local fixture')

    return StubProvider()


def make_reasoner(mode, cap, seed, search):
    if mode == 'off':
        return None
    from src.ede.guided_reasoner import GuidedReasoner
    if mode == 'real':
        if not os.environ.get('OPENAI_API_KEY') and os.name == 'nt':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as reg:
                os.environ['OPENAI_API_KEY'] = winreg.QueryValueEx(reg, 'OPENAI_API_KEY')[0]
        # Same constructor as src/family/beta_runtime.py, plus a per-session call cap.
        return GuidedReasoner(allow_paid_api=True, context_enabled=True, max_calls=cap, spoken_delivery=True,
                              fast_live=True, enable_search=search)
    os.environ.setdefault('OPENAI_API_KEY', 'fixture')
    os.environ.setdefault('EDE_MODEL', 'fixture')
    reasoner = GuidedReasoner(allow_paid_api=True, context_enabled=True, max_calls=None, spoken_delivery=True,
                              fast_live=True, enable_search=False)
    reasoner.provider = stub_provider((1.0, 2.2), seed)
    return reasoner


# ------------------------------------------------------------------------- session ------------------------------

def ui_text(page, text):
    return page.evaluate("async text => (await import('/pilot-text.mjs')).ui(text)", text)


def visible_card(page):
    lead = page.locator('.latest-live-point .talking-point-lead')
    try:
        if lead.count():
            return lead.first.inner_text().strip()
    except Exception:
        return None
    return None


def run_session(spec):
    """One family × one topic, in its own process. Returns the session record (also written to disk)."""
    from playwright.sync_api import expect, sync_playwright
    from src.family.companion import CompanionPilot
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server

    family = PERSONAS[spec['family']]
    topic = family['topics'][spec['topic_index']]
    language = family['language']
    seed = spec['seed']
    rng = random.Random(seed)
    out_path = Path(spec['out']) / f"{spec['family']}-t{spec['topic_index']}-{spec['coach']}.json"
    session = dict(family=spec['family'], topic=topic['prompt'], language=language, coach=spec['coach'],
                   agents=spec['agents'], seed=seed, started=time.strftime('%Y-%m-%dT%H:%M:%S'), turns=[], parent_uses=[],
                   page_errors=[], status='STARTED')
    agent_llm = LLM(spec['max_agent_calls']) if spec['agents'] == 'real' else None
    child = Child(family, topic, rng, agent_llm)
    parent = Parent(family, topic, rng, agent_llm)
    reasoner = make_reasoner(spec['coach'], spec['max_coach_calls'], seed, spec['search'])
    speed = spec['speed']
    try:
        with ExitStack() as stack:
            repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
            service = stack.enter_context(closing(FamilyService(repo, 'sim-' + spec['family'].lower(), reasoner=reasoner)))
            if language == 'ko':
                service.set_language({'language': 'ko'})
            service.onboard(dict(context_consent_active=True, parent_name=family['parent']['name'],
                                 child_name=family['child']['name'], child_id='child'))
            service.set_child_age({'child_id': 'child', 'age': family['child']['age']})
            service.companion = CompanionPilot(service, 'child')
            plan = service.rehearsal.session_starters.use_topic(dict(prompt=topic['prompt']), child_id='child', language=language)
            service.plans.save(dict(child_id='child', starter=dict(id=plan['item']['id'])))
            key = token_hex(16)
            server = stack.enter_context(create_server('127.0.0.1', 0, key, service.rehearsal))
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
            thread.start()
            stack.callback(thread.join, 3)
            stack.callback(server.shutdown)
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(channel=spec['channel'], headless=True)
            stack.callback(browser.close)
            page = browser.new_page(viewport=dict(width=1100, height=850), locale='ko-KR' if language == 'ko' else 'en-US')
            page.on('pageerror', lambda error: session['page_errors'].append(str(error)[:300]))
            t0 = time.monotonic()
            page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
            title = plan['item']['title']
            page.locator('.agora-saved-plans').get_by_role('button', name=title, exact=True).click()
            page.get_by_role('button', name=ui_text(page, 'Start together'), exact=True).click()
            expect(page.locator('#turn-text')).to_be_visible(timeout=15000)
            session['time_to_session_start_s'] = round(time.monotonic() - t0, 2)
            opening = (service.rehearsal.engine.state.session_brief or {}).get('opening') or topic['prompt']

            def say(role, words):
                page.locator('#turn-role').select_option(role)
                page.locator('#turn-text').fill(words)
                page.locator('#turn-form button').click()
                expect(page.locator('#turns')).to_contain_text(words[:40], timeout=10000)
                session['turns'].append(dict(role=role, text=words, t=round(time.monotonic() - t0, 2)))

            history = []
            say('PARENT', opening)
            history.append(dict(role='PARENT', words=opening))
            previous_parent, last_parent = None, opening
            seen_cards = {}       # card text -> first time seen in the DOM
            used_cards = set()
            session_start = time.monotonic()
            for turn in range(spec['child_turns']):
                time.sleep(rng.uniform(1.5, 3.5) * speed)
                words, directive = child.speak(last_parent, history, previous_parent)
                say('CHILD', words)
                history.append(dict(role='CHILD', words=words))
                if directive == 'want_to_stop' and turn >= 3:
                    session['ended_by'] = 'CHILD_WANTED_TO_STOP'
                    break
                # The parent thinks and may glance at the screen; poll the page meanwhile.
                wait = rng.uniform(4.0, 8.0) * speed
                deadline = time.monotonic() + wait
                while time.monotonic() < deadline:
                    text = visible_card(page)
                    if text and text not in seen_cards:
                        seen_cards[text] = time.monotonic()
                    time.sleep(0.2)
                glance = family['parent']['glance_s'] * speed
                elapsed = time.monotonic() - session_start
                last_glance = session_start + (elapsed // glance) * glance if glance else time.monotonic()
                noticed = [t for t, first in seen_cards.items() if first <= max(last_glance, first) and t not in used_cards]
                card = noticed[-1] if noticed else None
                previous_parent = last_parent
                words, use = parent.speak(card, history)
                if use:
                    used_cards.add(card)
                    session['parent_uses'].append(dict(card=card, use=use, turn=len(session['turns'])))
                say('PARENT', words)
                history.append(dict(role='PARENT', words=words))
                last_parent = words
                calls = getattr(getattr(reasoner, 'provider', None), 'calls', 0)
                if spec['coach'] == 'real' and spec['max_coach_calls'] and calls >= spec['max_coach_calls']:
                    session['ended_by'] = 'COACH_CALL_CAP'
                    break
            time.sleep(2.5 * speed)
            text = visible_card(page)
            if text and text not in seen_cards:
                seen_cards[text] = time.monotonic()
            engine = service.rehearsal.engine
            with engine.lock:
                state = engine.state
                # Turn times from the page clock and card times from the server clock differ; use the
                # server's receipt time of each final transcript for both.
                received = {}
                for event in state.events:
                    if event.get('event_type') == 'TRANSCRIPT_FINAL' and type(event.get('received_at_ms')) is int:
                        received.setdefault(event.get('turn_id'), event['received_at_ms'])
                ordered = sorted((t for t in state.turns.values() if t.get('turn_id') in received),
                                 key=lambda t: received[t['turn_id']])
                session['turn_receipts_ms'] = [dict(speaker=t['speaker'], text=t['text'], received_at_ms=received[t['turn_id']])
                                               for t in ordered]

                def context_for(record):
                    issued = record.get('issued_at_ms') or 0
                    before = [t for t in ordered if received[t['turn_id']] <= issued and t.get('transcript_status') != 'RETRACTED']
                    after = [t for t in ordered if received[t['turn_id']] > issued]
                    nxt = next((t for t in after if t['speaker'] == 'CHILD'), None)
                    return ([dict(speaker=t['speaker'], text=t['text']) for t in before[-6:]],
                            nxt and dict(speaker='CHILD', text=nxt['text']))

                display = []
                for r in state.display_history:
                    before, nxt = context_for(r)
                    display.append(dict(display_id=r.get('display_id'), kind=r.get('kind'),
                                        message=(r.get('guidance') or {}).get('message'),
                                        issued_at_ms=r.get('issued_at_ms'), rendered_at_ms=r.get('rendered_at_ms'),
                                        invalidated=r.get('invalidated'), timing=r.get('delivery_timing'),
                                        context=before, next_child=nxt))
                decisions = [{k: d.get(k) for k in ('decision', 'reason_codes')} for d in state.decisions[-200:]]
            page.get_by_role('button', name=ui_text(page, 'End conversation'), exact=True).click()
            session['seen_cards'] = [dict(text=t, seen_at_s=round(v - t0, 2)) for t, v in seen_cards.items()]
            session['display'] = display
            session['decisions_tail'] = decisions[-40:]
            session['child_state'] = child.log
            session['child_regenerations'] = child.regenerations
            provider = getattr(reasoner, 'provider', None)
            session['coach_telemetry'] = summarize_telemetry(getattr(provider, 'telemetry', []))
            if agent_llm:
                session['agent_telemetry'] = summarize_telemetry(agent_llm.provider.telemetry)
            session['status'] = 'COMPLETED'
    except Exception as exc:
        session['status'] = 'ERROR'
        session['error'] = f'{type(exc).__name__}: {str(exc)[:500]}'
        session['trace'] = traceback.format_exc()[-4000:]
    session['metrics'] = session_metrics(session, family, topic)
    out_path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding='utf-8')
    return session


def summarize_telemetry(rows):
    tasks = {}
    for row in rows or []:
        usage = row.get('usage') or {}
        entry = tasks.setdefault(row.get('task', '?'), dict(calls=0, input_tokens=0, output_tokens=0, errors=0))
        entry['calls'] += 1
        entry['input_tokens'] += usage.get('input_tokens', 0) or 0
        entry['output_tokens'] += usage.get('output_tokens', 0) or 0
        entry['errors'] += bool(row.get('error'))
    return tasks


def session_metrics(session, family, topic):
    language = family['language']
    shown = [d for d in session.get('display', []) if d.get('rendered_at_ms') is not None and d.get('message')]
    latency = []
    breakdown = {}
    for d in shown:
        timing = d.get('timing') or {}
        value = timing.get('final_to_display_ms')
        if value is None and timing.get('final_received_at_ms') is not None:
            value = d['rendered_at_ms'] - timing['final_received_at_ms']
        if value is not None:
            latency.append(value)
        for name in ('final_to_work_start_ms', 'worker_queue_ms', 'work_start_to_generation_ms', 'generation_ms',
                     'generation_to_scope_ms', 'scope_ms', 'scope_apply_wait_ms', 'scope_to_issue_ms', 'generation_to_issue_ms'):
            if timing.get(name) is not None:
                breakdown.setdefault(name, []).append(timing[name])
        if d.get('issued_at_ms') is not None:
            breakdown.setdefault('issue_to_render_ms', []).append(d['rendered_at_ms'] - d['issued_at_ms'])
        if value is not None and timing.get('generation_ms') is not None:
            breakdown.setdefault('outside_model_ms', []).append(value - timing['generation_ms'] - (timing.get('scope_ms') or 0))
    messages = [d['message'] for d in shown]
    near_duplicates = sum(similarity(a, b) >= 0.6 for i, a in enumerate(messages) for b in messages[i + 1:])
    pairs = max(1, len(messages) * (len(messages) - 1) // 2)
    runs, longest = 1, 1
    for a, b in zip(messages, messages[1:]):
        runs = runs + 1 if opening_words(a) == opening_words(b) else 1
        longest = max(longest, runs)
    kinds = [d.get('kind') or 'UNKNOWN' for d in shown]
    kind_share = max((kinds.count(k) / len(kinds) for k in set(kinds)), default=0)
    adult = [w for m in messages for w in ADULT_WORDS[language] if w in m.casefold()]
    leaks = [m for m in messages for key in topic.get('answer_keys', []) if key.casefold() in m.casefold()]
    child_turns = [t['text'] for t in session.get('turns', []) if t['role'] == 'CHILD']
    help_turns = [i for i, s in enumerate(session.get('child_state', [])) if s['directive'] == 'dont_know']
    minutes = max(1e-6, (session['turns'][-1]['t'] - session['turns'][0]['t']) / 60) if session.get('turns') else 1
    return dict(
        cards_shown=len(shown), cards_per_minute=round(len(shown) / minutes, 2),
        latency_ms=dict(n=len(latency), p50=percentile(latency, .5), p90=percentile(latency, .9), max=max(latency, default=None)),
        latency_breakdown_p50={k: percentile(v, .5) for k, v in breakdown.items()},
        latency_breakdown_p90={k: percentile(v, .9) for k, v in breakdown.items()},
        breakdown_values=breakdown,
        near_duplicate_pair_share=round(near_duplicates / pairs, 3), longest_same_opening_run=longest,
        largest_kind_share=round(kind_share, 2), kinds={k: kinds.count(k) for k in sorted(set(kinds))},
        parent_use_rate=round(len(session.get('parent_uses', [])) / max(1, len(shown)), 2),
        adult_word_hits=adult, answer_key_hits=leaks,
        child_mean_words=round(statistics.mean(len(t.split()) for t in child_turns), 1) if child_turns else None,
        child_help_turns=len(help_turns), page_errors=len(session.get('page_errors', [])))


def aggregate(sessions):
    done = [s for s in sessions if s.get('status') == 'COMPLETED']
    latency = [v for s in done for v in latencies(s)]
    outside = [v for s in done for v in s['metrics'].get('breakdown_values', {}).get('outside_model_ms', [])]
    waits = {}
    for s in done:
        for name, values in s['metrics'].get('breakdown_values', {}).items():
            waits.setdefault(name, []).extend(values)
    def mean(key):
        values = [s['metrics'][key] for s in done if s['metrics'].get(key) is not None]
        return round(statistics.mean(values), 3) if values else None
    cost = {}
    for s in done:
        for group in ('coach_telemetry', 'agent_telemetry'):
            for task, row in (s.get(group) or {}).items():
                entry = cost.setdefault(task, dict(calls=0, input_tokens=0, output_tokens=0))
                for k in entry:
                    entry[k] += row.get(k, 0)
    return dict(sessions=len(sessions), completed=len(done), errors=[(s['family'], s['topic'], s.get('error')) for s in sessions
                                                                     if s.get('status') != 'COMPLETED'],
                latency_ms=dict(n=len(latency), p50=percentile(latency, .5), p90=percentile(latency, .9), max=max(latency, default=None)),
                outside_model_ms=dict(n=len(outside), p50=percentile(outside, .5), p90=percentile(outside, .9), max=max(outside, default=None)),
                breakdown_p50={k: percentile(v, .5) for k, v in waits.items()},
                breakdown_p90={k: percentile(v, .9) for k, v in waits.items()},
                cards_per_minute=mean('cards_per_minute'), near_duplicate_pair_share=mean('near_duplicate_pair_share'),
                largest_kind_share=mean('largest_kind_share'), parent_use_rate=mean('parent_use_rate'),
                sessions_with_3_same_openings=sum(s['metrics']['longest_same_opening_run'] >= 3 for s in done),
                adult_word_hits=sum(len(s['metrics']['adult_word_hits']) for s in done),
                answer_key_hits=sum(len(s['metrics']['answer_key_hits']) for s in done),
                page_errors=sum(s['metrics']['page_errors'] for s in done), tokens=cost)


def latencies(session):
    out = []
    for d in session.get('display', []):
        timing = d.get('timing') or {}
        if d.get('rendered_at_ms') is None:
            continue
        value = timing.get('final_to_display_ms')
        if value is None and timing.get('final_received_at_ms') is not None:
            value = d['rendered_at_ms'] - timing['final_received_at_ms']
        if value is not None:
            out.append(value)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--coach', choices=['stub', 'real', 'off'], default='stub')
    parser.add_argument('--agents', choices=['stub', 'real'], default='stub')
    parser.add_argument('--families', nargs='+', default=['all'])
    parser.add_argument('--topics', type=int, default=1, help='Topics per family (1-3)')
    parser.add_argument('--child-turns', type=int, default=12)
    parser.add_argument('--speed', type=float, default=1.0, help='Multiply every wait (1.0 = realistic pace)')
    parser.add_argument('--parallel', type=int, default=2)
    parser.add_argument('--max-coach-calls', type=int, default=60, help='Per session, real coach only')
    parser.add_argument('--max-agent-calls', type=int, default=40, help='Per session, real agents only')
    parser.add_argument('--search', action='store_true', help='Enable web fact lookup as in production (more paid calls)')
    parser.add_argument('--channel', default='chrome', choices=['chrome', 'msedge', 'chromium'])
    parser.add_argument('--seed', type=int, default=1128)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if (args.coach == 'real' or args.agents == 'real') and os.environ.get('AGORA_ALLOW_PAID_SIM') != '1':
        parser.error('Paid run: set AGORA_ALLOW_PAID_SIM=1 after agreeing the call caps and cost.')
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    families = list(PERSONAS) if args.families == ['all'] else args.families
    specs = [dict(family=f, topic_index=i, coach=args.coach, agents=args.agents, seed=args.seed + 101 * n + i,
                  child_turns=args.child_turns, speed=args.speed, max_coach_calls=args.max_coach_calls,
                  max_agent_calls=args.max_agent_calls, search=args.search, channel=args.channel, out=str(out))
             for n, f in enumerate(families) for i in range(min(3, args.topics))]
    started = time.monotonic()
    with get_context('spawn').Pool(processes=max(1, args.parallel)) as pool:
        sessions = []
        for result in pool.imap_unordered(run_session, specs):
            m = result['metrics']
            print(f"{result['family']} {result['status']:<9} cards={m['cards_shown']} p50={m['latency_ms']['p50']} "
                  f"p90={m['latency_ms']['p90']} use={m['parent_use_rate']} dup={m['near_duplicate_pair_share']} "
                  f"{result.get('error', '')}", flush=True)
            sessions.append(result)
    summary = aggregate(sessions)
    summary.update(coach=args.coach, agents=args.agents, wall_seconds=round(time.monotonic() - started),
                   specs=len(specs), speed=args.speed)
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
