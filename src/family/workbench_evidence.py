"""Index a workbench message without copying its text into family memory."""
from sqlalchemy import select, update

from .models import entities, sources, workbench_chats as chats, workbench_outputs as outputs
from .models import workbench_projects as projects, workbench_turns as turns
from .repository import now, ref, stable

KIND = 'WORKBENCH_MESSAGE'


def message_id(family, turn, identifier):
    return stable(family, 'workbench-message', turn, identifier)


def register(connection, family, child, chat, turn, project, preview, inputs, timestamp):
    if not project or not preview:
        return
    identifiers = [message_id(family, turn, message['id']) for message in inputs if message.get('text')]
    known = set(connection.scalars(select(sources.c.id).where(sources.c.family_id == family,
                                                               sources.c.id.in_(identifiers))))
    for message in inputs:
        identifier = message_id(family, turn, message['id'])
        if identifier in known or not message.get('text'):
            continue
        connection.execute(sources.insert().values(id=identifier, family_id=family, external_key='workbench:'+identifier,
            kind=KIND, subject_id=child, session_id=None, text='', revision=1, deleted=False,
            occurred_at=timestamp, recorded_at=now(), data=dict(project_id=project, preview_id=preview,
                chat_id=chat, turn_id=turn, message_id=message['id'], author='CHILD')))


def _message(connection, row):
    data = row['data']
    if data.get('author') != 'CHILD' or data.get('message_id') is None:
        return None
    query = select(turns.c.inputs, projects.c.title).join_from(turns, chats, chats.c.id == turns.c.chat_id).join(
        projects, projects.c.id == chats.c.project_id).join(entities, entities.c.id == turns.c.child_id).where(
        turns.c.id == data.get('turn_id'), turns.c.chat_id == data.get('chat_id'),
        turns.c.family_id == row['family_id'], chats.c.family_id == row['family_id'],
        projects.c.family_id == row['family_id'], projects.c.id == data.get('project_id'),
        turns.c.child_id == row['subject_id'], chats.c.child_id == row['subject_id'],
        projects.c.child_id == row['subject_id'], entities.c.kind == 'CHILD', entities.c.active.is_(True),
        entities.c.family_id == row['family_id'], turns.c.status == 'COMPLETE')
    record = connection.execute(query).first()
    if record:
        message = next((item for item in record.inputs if item['id'] == data['message_id'] and item.get('text')), None)
        if message:
            return message, record.title
    return None


def resolve(connection, row, *, usable=True):
    original = _message(connection, row)
    if not original:
        return None
    message, title = original
    data = row['data']
    if usable:
        current = connection.scalar(select(outputs.c.turn_id).join(chats, chats.c.id == outputs.c.chat_id).where(
            outputs.c.family_id == row['family_id'], chats.c.family_id == row['family_id'],
            chats.c.child_id == row['subject_id'], chats.c.project_id == data['project_id'],
            outputs.c.turn_id == data.get('preview_id'), outputs.c.html.is_not(None),
            outputs.c.ready_at.is_not(None)))
        if not current or 'corrected_text' in data:
            return None
    return dict(row, text=data.get('corrected_text', message['text']), data=dict(data, project_title=title))


def erase_message(connection, row):
    data = row['data']
    inputs = connection.scalar(select(turns.c.inputs).where(turns.c.family_id == row['family_id'],
        turns.c.child_id == row['subject_id'], turns.c.chat_id == data['chat_id'], turns.c.id == data['turn_id']))
    if inputs:
        remaining = [dict(item, text='') if item['id'] == data['message_id'] else item for item in inputs]
        connection.execute(update(turns).where(turns.c.id == data['turn_id']).values(inputs=remaining))
        if inputs[0]['id'] == data['message_id']:
            others = connection.scalars(select(turns.c.inputs).where(turns.c.chat_id == data['chat_id'],
                turns.c.family_id == row['family_id'], turns.c.child_id == row['subject_id']
                ).order_by(turns.c.created_at, turns.c.id))
            oldest = next((item['text'] for group in others for item in group if item.get('text')), '')
            connection.execute(update(chats).where(chats.c.id == data['chat_id']).values(
                title=' '.join(oldest.split())[:80]))


def backfill(connection, family, child):
    """Only older receipts with an exact recorded prior or produced edition are eligible."""
    joined = turns.join(chats, chats.c.id == turns.c.chat_id).outerjoin(outputs,
        (outputs.c.turn_id == turns.c.id) & (outputs.c.family_id == family))
    query = select(turns.c.id, turns.c.inputs, turns.c.created_at, turns.c.chat_id,
        chats.c.project_id, outputs.c.preview_id).select_from(joined).where(
        turns.c.family_id == family, turns.c.child_id == child, turns.c.status == 'COMPLETE',
        chats.c.family_id == family, chats.c.child_id == child, chats.c.project_id.is_not(None)
    ).order_by(turns.c.created_at.desc(), turns.c.id).limit(16)
    for turn in connection.execute(query).all():
        if turn.inputs:
            version = turn.inputs[0].get('base_preview_id') or turn.preview_id
            register(connection, family, child, turn.chat_id, turn.id, turn.project_id,
                     version, turn.inputs, turn.created_at)


def recent(repo, family, child):
    if not child:
        return []
    with repo.transaction() as connection:
        repo._family(connection, family)
        repo._person(connection, family, child, 'CHILD')
        query = select(sources).where(sources.c.family_id == family, sources.c.subject_id == child,
            sources.c.kind == KIND, sources.c.deleted.is_(False)).order_by(sources.c.occurred_at.desc(),
            sources.c.id).limit(24)
        return [record for row in connection.execute(query).mappings() if (record := resolve(connection, row))]


def reference(row):
    return {**ref(row), 'project_id': row['data']['project_id'], 'preview_id': row['data']['preview_id']}
