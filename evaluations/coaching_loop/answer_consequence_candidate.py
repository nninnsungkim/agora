"""Study a proposed question's usefulness in the existing coaching call."""
from src.ede.contracts import obj


def progress_schema(schema):
    fields = {}
    for name, field in schema['properties'].items():
        if name == 'context_update':
            fields['inquiry_progress'] = {
                **obj(
                    family_question={
                        'type': 'string',
                        'description': 'In one sentence, name the unresolved puzzle in the family’s own exchange. What remains unexplained even if you accept what each speaker has said?',
                    },
                    what_an_answer_settles={
                        'type': 'string',
                        'description': 'Name one concrete thing the family could distinguish, explain, decide or test about that puzzle after hearing the child’s answer. Consider different plausible answers; leave the choice with the child. Do not predict the child’s words or report learning.',
                    },
                ),
                'type': ['object', 'null'],
                'description': 'Plan the next move by its consequence for the family’s live question. Ask something whose answer can make the stated progress. If an answer would only teach a neighboring topic or repeat what is known, choose a more useful move or wait. Use null when no such question is called for. The family can change direction.',
            }
        fields[name] = field
    return obj(**fields)


def wrap_provider(provider):
    """Change one generation contract on the evaluation instance; leave the core output intact."""
    send = provider.request

    def request(packet, **options):
        schema = options.get('output_schema', {})
        if options.get('task') != 'COACHING' or 'stack_updates' not in schema.get('properties', {}):
            return send(packet, **options)
        output = send(packet, **{**options, 'output_schema': progress_schema(schema)})
        return {key: value for key, value in output.items() if key != 'inquiry_progress'}

    provider.request = request
