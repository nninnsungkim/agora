"""Three prepared challenges. Each has an entry point, a stretch and a test."""
from datetime import datetime, timedelta

from sqlalchemy import select

from .context_evidence import specific_terms
from .models import links, project_offers
from .repository import stable
from .vault_context import vault_records


OFFER_WINDOW = timedelta(days=4)

# Ordered transfer opportunities. A reached milestone is a parent-recorded event,
# not a score or a conclusion about the child's overall ability.
PRACTICE_MATCHES = {
    'CURIOSITY': ('INVESTIGATE',),
    'CREATIVITY': ('MAKE', 'STORY'),
    'CRITICAL_THINKING': ('INVESTIGATE', 'STORY', 'MAKE'),
    'PERSISTENCE': ('MAKE', 'STORY', 'INVESTIGATE'),
}

ACTIVITY_TERMS = {
    'MAKE': frozenset('build building assemble assembling design designing craft crafting 조립 만들기 설계'.split()),
    'INVESTIGATE': frozenset('experiment experimenting test testing measure measuring observe observing 측정 관찰 실험'.split()),
    'STORY': frozenset('write writing story storytelling retell retelling narrative 이야기 글쓰기 소설'.split()),
}

# The starting brief is deliberately small. The child decides how to solve its problem.
CHALLENGES = {
    'MAKE': {
        'en': ('Build a game someone can learn without you',
               'Make a tiny tabletop game for someone who has never played it.',
               'Draw the board on scrap paper and watch someone try their first turn.',
               'Redesign one clue on the board so the player can work out the next move without a spoken hint.',
               'A new player can take the first turn without you explaining it and can say what they are trying to do.'),
        'ko': ('설명 없이 시작할 수 있는 게임',
               '처음 보는 사람도 할 수 있는 작은 보드게임을 만든다.',
               '종이에 게임판을 그리고, 한 사람이 첫 차례를 어떻게 시작하는지 지켜본다.',
               '말로 알려주지 않아도 다음 행동을 알아낼 수 있게 게임판의 단서 하나를 바꾼다.',
               '처음 보는 사람이 설명 없이 첫 차례를 시작하고 무엇을 하면 되는지 자기 말로 설명한다.'),
    },
    'INVESTIGATE': {
        'en': ('Find out where a wet dishcloth dries fastest',
               'Give someone at home a tested recommendation on where to dry a dishcloth.',
               'Pick two easy-to-reach spots and predict what will dry first. Start with two similar cloths.',
               'Swap the cloths on the second trial. Decide which difference you can rule out and what you still cannot tell.',
               'Show the two trials, recommend a spot, and name one thing your comparison did not settle.'),
        'ko': ('젖은 행주가 어디서 더 빨리 마를까?',
               '집에서 행주를 어디에 널면 좋을지 직접 확인해 가족에게 알려준다.',
               '손이 닿는 두 곳을 고르고 어느 쪽이 먼저 마를지 예상한다. 비슷한 행주 두 장으로 시작한다.',
               '두 번째에는 행주 자리를 바꾼다. 무엇 때문에 차이가 났는지, 아직 모르는 건 무엇인지 판단한다.',
               '두 번의 비교를 보여주고 추천할 자리를 고른 뒤, 이번 실험으로 알 수 없었던 점 한 가지를 설명한다.'),
    },
    'STORY': {
        'en': ('Write a fair-play mystery',
               'Make a short mystery someone else can solve from clues you left before the ending.',
               'Invent one small disappearance. Sketch two possible explanations before writing the ending.',
               'Try the draft on a reader. Change one clue so they can back up a guess without giving the ending away.',
               'A new reader can point to an earlier clue that supports the ending and explain why the other possibility fits less well.'),
        'ko': ('읽는 사람이 풀 수 있는 추리 이야기',
               '결말 전에 남겨둔 단서로 다른 사람이 풀어볼 수 있는 짧은 추리 이야기를 만든다.',
               '작은 물건 하나가 사라진 상황을 만들고, 결말을 정하기 전에 가능한 설명 두 가지를 적는다.',
               '초안을 한 사람에게 읽혀 본다. 결말을 바로 알려주지 않으면서도 추측에 근거를 댈 수 있게 단서 하나를 고친다.',
               '처음 읽는 사람이 결말을 뒷받침하는 앞부분의 단서를 찾고, 다른 설명이 덜 맞는 이유를 말할 수 있다.'),
    },
}


def describe_offer(row, language):
    title, goal, first_try, stretch, finish = CHALLENGES[row['template']][language]
    return dict(id=row['id'], child_id=row['child_id'], kind=row['template'], title=title, goal=goal,
                first_try=first_try, stretch=stretch, finish_when=finish)


def available(row, timestamp):
    elapsed = datetime.fromisoformat(timestamp) - datetime.fromisoformat(row['offered_at'])
    return not row['closed'] and row['template'] in CHALLENGES and timedelta() <= elapsed < OFFER_WINDOW


def completion_evidence(project):
    if not project or project['status'] != 'COMPLETED':
        return None
    milestones = {row['id']:row['focus'] for row in project['milestones']
                  if row['met'] and row['focus'] in PRACTICE_MATCHES}
    focus = next((milestones[step['milestone_id']] for step in reversed(project['steps'])
                  if step.get('milestone_met') and step.get('milestone_id') in milestones), None)
    if not (focus or project.get('challenge')):
        return None
    return dict(occurred_at=project['steps'][-1]['evidence']['occurred_at'], focus=focus)


def next_offer(connection, family, child, language, timestamp, *, completion=None, issue=True):
    from .inquiry import valid_sources

    def linked_offer(row):
        if row['id'] != stable(family, 'project-offer', child, row['template'], 'vault'):
            return describe_offer(row, language)
        relation = connection.execute(select(links.c.source_refs).where(links.c.family_id == family,
            links.c.id == stable(family, 'offer-evidence', row['id']), links.c.active.is_(True))).scalar_one_or_none()
        if not valid_sources(connection, family, relation):
            return None
        return dict(describe_offer(row, language), source_refs=relation)

    past = connection.execute(select(project_offers).where(project_offers.c.family_id == family,
        project_offers.c.child_id == child).order_by(project_offers.c.offered_at.desc())).mappings().all()
    matched = PRACTICE_MATCHES[completion['focus']] if completion and completion['focus'] else tuple(CHALLENGES)
    def has_new_evidence(after):
        return (completion and datetime.fromisoformat(after) < datetime.fromisoformat(completion['occurred_at'])
                <= datetime.fromisoformat(timestamp))

    if past:
        last = past[0]
        if available(last, timestamp):
            if len(past) == 1 or (has_new_evidence(past[1]['offered_at']) and last['template'] in matched):
                current = linked_offer(last)
                if current or not issue:
                    return current
                # Reuse the same visible window when its personalized evidence disappears.
                # A new ID prevents a client from starting the superseded brief.
                prior_templates = {row['template'] for row in past[1:]}
                fallback = next((name for name in matched if name not in prior_templates), None)
                if fallback:
                    identifier = stable(family, 'project-offer', child, fallback)
                    connection.execute(project_offers.update().where(project_offers.c.id == last['id'])
                                       .values(id=identifier, template=fallback))
                    return describe_offer(dict(last, id=identifier, template=fallback), language)
        if not has_new_evidence(last['offered_at']):
            return None
    if not issue:
        return None
    seen = {row['template'] for row in past}
    eligible = [name for name in matched if name not in seen]
    if not eligible:
        return None
    template, preference = eligible[0], None
    for record, _ in vault_records(connection, family, child, timestamp, kinds=('INTEREST_ACTIVITY',),
                                   terms=set(), limit=3, stated_only=True):
        terms = specific_terms(record['text'])
        compatible = [name for name in eligible if terms & ACTIVITY_TERMS[name]]
        if len(compatible) == 1:
            template, preference = compatible[0], record['source_refs']
            break
    suffix = ('vault',) if preference else ()
    row = dict(id=stable(family, 'project-offer', child, template, *suffix), family_id=family, child_id=child,
               template=template, offered_at=timestamp, closed=False)
    connection.execute(project_offers.insert().values(**row))
    if preference:
        connection.execute(links.insert().values(id=stable(family, 'offer-evidence', row['id']), family_id=family,
            from_id=row['id'], to_id=preference[0]['source_id'], relation='PROJECT_OFFER_PREFERENCE',
            basis='INFERRED', source_refs=preference, active=True, origin_job='PROJECT_OFFER'))
    return linked_offer(row)
