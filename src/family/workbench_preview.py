"""Single-document artwork. The browser executes it inside an opaque sandbox."""
from html.parser import HTMLParser
import json


PROJECT_REPLY_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['reply', 'preview'],
    'properties': {
        'reply': {'type': 'string', 'description': 'Your short reply to the child, without source code.'},
        'preview': {'anyOf': [
            {'type': 'null'},
            {'type': 'object', 'additionalProperties': False, 'required': ['title', 'html'], 'properties': {
                'title': {'type': 'string'},
                'html': {'type': 'string', 'description': 'A complete HTML document with a body and inline CSS '
                         'and JavaScript. Include visible controls and visible or audible results. Use '
                         'local graphics and synthesized audio. No external assets, forms, or embeds.'},
            }},
        ]},
    },
}

MAX_PREVIEW_BYTES = 160_000
MAX_REPLACEMENTS = 12
PREVIEW_EDIT_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['base_sha256', 'replacements'],
    'properties': {
        'base_sha256': {'type': 'string', 'description': 'Copy the current working version SHA-256 exactly.'},
        'replacements': {'type': 'array', 'minItems': 1, 'maxItems': MAX_REPLACEMENTS, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['before', 'after'],
            'properties': {
                'before': {'type': 'string', 'description': 'A literal fragment that occurs exactly once '
                           'in the working HTML. Include short surrounding text for additions.'},
                'after': {'type': 'string', 'description': 'The literal replacement. Empty removes the fragment.'},
            },
        }},
    },
}
PROJECT_EDIT_REPLY_SCHEMA = {
    **PROJECT_REPLY_SCHEMA,
    'properties': {**PROJECT_REPLY_SCHEMA['properties'], 'preview': {
        'anyOf': [*PROJECT_REPLY_SCHEMA['properties']['preview']['anyOf'], PREVIEW_EDIT_SCHEMA],
    }},
}


class PreviewMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.body = False
        self.blocked = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.body |= tag == 'body'
        if tag in ('iframe', 'frame', 'embed', 'object', 'base', 'form'):
            self.blocked = True
        if tag == 'meta' and 'http-equiv' in values:
            self.blocked = True
        for key in ('src', 'href', 'action', 'poster', 'xlink:href'):
            value = (values.get(key) or '').strip().lower()
            if value and not value.startswith(('#', 'data:', 'blob:')):
                self.blocked = True
        if 'srcset' in values or 'ping' in values:
            self.blocked = True


def prepare_preview(value):
    if not isinstance(value, dict) or set(value) != {'title', 'html'}:
        raise ValueError('Send a title and one complete HTML document.')
    title, html = value['title'], value['html']
    if (not isinstance(title, str) or not title.strip() or len(title) > 120
            or not isinstance(html, str) or len(html.encode('utf-8')) > MAX_PREVIEW_BYTES):
        raise ValueError('The title or document is too long.')
    markup = PreviewMarkup()
    markup.feed(html)
    markup.close()
    if markup.blocked or not markup.body:
        raise ValueError('Use a full HTML page with a body, inline code and no external links or embeds.')
    return {'title': title.strip(), 'html': html}


def prepare_preview_edit(edit, *, source, title, digest):
    """Apply literal, non-overlapping replacements to a single confirmed edition."""
    if (not isinstance(edit, dict) or set(edit) != set(PREVIEW_EDIT_SCHEMA['required'])
            or not source or not digest or edit['base_sha256'] != digest):
        raise ValueError('The change refers to a different working version.')
    replacements = edit['replacements']
    if not isinstance(replacements, list) or not 1 <= len(replacements) <= MAX_REPLACEMENTS:
        raise ValueError('Send a small set of replacements.')
    spans = []
    for item in replacements:
        if not isinstance(item, dict) or set(item) != {'before', 'after'}:
            raise ValueError('Each replacement needs the old and new text.')
        before, after = item['before'], item['after']
        if (not isinstance(before, str) or not before or not isinstance(after, str) or before == after
                or len(after.encode('utf-8')) > MAX_PREVIEW_BYTES):
            raise ValueError('Each replacement must change a named fragment.')
        start = source.find(before)
        if start < 0 or source.find(before, start + 1) >= 0:
            raise ValueError('Each fragment must occur exactly once in the working version.')
        spans.append((start, start + len(before), after))
    cursor = 0
    pieces = []
    for start, end, after in sorted(spans):
        if start < cursor:
            raise ValueError('Replacement fragments cannot overlap.')
        pieces.extend((source[cursor:start], after))
        cursor = end
    pieces.append(source[cursor:])
    return prepare_preview({'title': title, 'html': ''.join(pieces)})


def preview_document(html, ticket):
    # Runs before project scripts. Load and interaction signals are diagnostics,
    # never authorization or proof that the child learned something.
    bridge = '''
<script>
(() => {
  const ticket = TICKET;
  const report = event => parent.postMessage({ticket, event}, '*');
  let failed = false;
  let ready = false;
  const fail = () => { if (!failed) { failed = true; report('failed'); } };
  addEventListener('error', fail, true);
  addEventListener('unhandledrejection', fail);
  addEventListener('DOMContentLoaded', () => {
    requestAnimationFrame(() => {
      const visible = document.body && document.body.getClientRects().length &&
        (document.body.innerText.trim() || [...document.body.querySelectorAll('canvas,svg,img,video,input')]
          .some(element => element.getBoundingClientRect().width && element.getBoundingClientRect().height));
      if (!failed && visible) { ready = true; report('ready'); }
      else fail();
    });
  });
  let interacted = false;
  const record = event => {
    if (ready && !failed && !interacted && event.isTrusted) { interacted = true; report('interaction'); }
  };
  addEventListener('pointerdown', record, true);
  addEventListener('keydown', record, true);
})();
</script>
'''.replace('TICKET', json.dumps(ticket))
    # Remove the authored doctype so the bridge precedes all executable content.
    start = html.lstrip()
    if start.lower().startswith('<!doctype html>'):
        start = start[len('<!doctype html>'):]
    return '<!doctype html>' + bridge + start
