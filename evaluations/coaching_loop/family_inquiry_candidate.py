"""Reproduce the rejected family-quotation experiment on one evaluation provider."""

from src.ede.contracts import obj


def _with_family_inquiry_anchor(schema):
    fields = {}
    for name, field in schema['properties'].items():
        if name == 'context_update':
            fields['family_inquiry_anchor'] = {
                **obj(turn_id={'type': 'string'}, quote={'type': 'string', 'minLength': 1, 'maxLength': 200}),
                'type': ['object', 'null'],
                'description': (
                    'Select the short, exact words in the current confirmed family exchange that best '
                    'express what they want to figure out. A spoken puzzle, disagreement or observation '
                    'can carry a question. Use the child’s new direction if the inquiry shifts. Null if '
                    'the question has been settled or no live inquiry is evident. When offering guidance, '
                    'choose a move whose answer would advance that inquiry; keep a coach-invented '
                    'possibility separate from what the family actually raised.'),
            }
        fields[name] = field
    return obj(**fields)


def anchor_provider(provider):
    """Install after the evaluation recorder so it captures the original wire response."""
    send = provider.request

    def request(packet, **options):
        schema = options.get('output_schema', {})
        if options.get('task') != 'COACHING' or 'stack_updates' not in schema.get('properties', {}):
            return send(packet, **options)
        output = send(packet, **{**options, 'output_schema': _with_family_inquiry_anchor(schema)})
        return {key: value for key, value in output.items() if key != 'family_inquiry_anchor'}

    provider.request = request
