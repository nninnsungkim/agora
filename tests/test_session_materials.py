"""Material setup contract checks with explicitly authored provider responses."""
from base64 import b64encode
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
import json

from src.ede.reasoner import OpenAIReasoner
from src.ede.session_language import parent_prompt
from src.session_materials import inspect_materials, photo_digest
from src.session_starters import MATERIAL_PROMPT, ROUTE_INSTRUCTIONS, SessionWorkshop

IMAGE = 'data:image/jpeg;base64,' + b64encode(b'\xff\xd8\xff' + bytes(140) + b'\xff\xd9').decode()
SPACE_INTEREST = dict(record_kind='INTEREST_TOPIC', text='Likes making up spacecraft missions.',
                      basis='OBSERVED', source_refs=[dict(source_id='interest', revision=1)])
BLOCK_INTEREST = dict(record_kind='INTEREST_ACTIVITY', text='Likes experimenting with building blocks.',
                      basis='OBSERVED', source_refs=[dict(source_id='building', revision=1)])
PLAN = dict(title='Rescue ship', opening='Can you build a spaceship that can bring both astronauts home?',
            educational_opportunity='Choose a new way to carry both astronauts and test it.',
            session_guide=dict(minutes=15, materials=['Building blocks'],
                explore='Let the child build a first ship and tilt it to see what stays attached. Let them change one part.',
                wrap_up='Repeat the rescue and point to the change that helped.'))
BOOK = dict(title='The Very Hungry Caterpillar', author='Eric Carle')
BOOK_CLUE = 'The cover shows a green caterpillar with a red head.'
BOOK_URL = ('https://www.penguinrandomhouse.com/books/301943/'
            'the-very-hungry-caterpillar-by-eric-carle/9780399226908/')
BOOK_FACT = 'A caterpillar hatches from an egg, eats many kinds of food and becomes a butterfly.'
BOOK_PLAN = dict(title='What will it eat next?',
                 educational_opportunity='Use a detail in a picture to make a prediction, then check it on another page.',
                 opening='Let’s see what this little caterpillar finds to eat.',
                 session_guide=dict(minutes=10, materials=['The Very Hungry Caterpillar'],
                     explore='After it has eaten a few different things, ask: “What do you think it’ll eat next? What makes you think that?” Then turn the page together.',
                     wrap_up='After the ending, look back at the first picture. Ask: “What surprised you most about how it changed?”'))


class MaterialsProvider:
    model = 'AUTHORED_FIXTURE'

    def __init__(self, printed=None, *, book=None, observations=(), materials=None, plan=None):
        self.printed = printed
        self.book = book
        self.observations = list(observations)
        default_materials, default_plan = (['Book'], BOOK_PLAN) if book else (['Building blocks'], PLAN)
        self.materials = default_materials if materials is None else materials
        self.plan = default_plan if plan is None else plan
        self.calls = []

    def request(self, packet, **options):
        self.calls.append((deepcopy(packet), options))
        if options['task']=='SESSION_MATERIALS':
            return dict(visible_materials=self.materials, printed_product=self.printed, printed_book=self.book,
                        material_observations=self.observations)
        return dict(candidates=[deepcopy(self.plan)])


class CatalogFixture:
    def __init__(self, code='10696'):
        self.code = code
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return dict(notes=[dict(publisher='www.lego.com', url='https://www.lego.com/en-us/product/example',
            title=f'LEGO set {self.code}', facts=[f'LEGO {self.code} is a collection of building bricks.'])])


class BookLookupFixture:
    def __init__(self, **changes):
        self.note = dict(publisher='www.penguinrandomhouse.com', url=BOOK_URL,
                         title=f'{BOOK["title"]} by {BOOK["author"]}', facts=[BOOK_FACT])
        self.note.update(changes)
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return dict(notes=[self.note])


class SessionMaterialsTests(TestCase):
    def test_photo_and_child_interests_meet_only_at_session_planning(self):
        provider = MaterialsProvider(dict(brand='LEGO', code='10696'))
        catalog = CatalogFixture()
        workshop = SessionWorkshop(provider, catalog_search=catalog)
        request = dict(prompt='', request_id='materials-request')
        keywords = dict(with_materials=True, material_photo=IMAGE, material_digest=photo_digest(IMAGE),
                        context=[SPACE_INTEREST], child_id='child-1',
                        material_history=lambda material: [BLOCK_INTEREST] if 'Building blocks' in material['visible_materials'] else [])
        result = workshop.generate(request, **keywords)
        self.assertEqual(workshop.generate(request, **keywords), result)
        self.assertEqual(len(provider.calls), 2)
        recognition, recognition_options = provider.calls[0]
        self.assertEqual(recognition, dict(state_version=0))
        self.assertEqual(recognition_options['photo'], IMAGE)
        planning, planning_options = provider.calls[1]
        self.assertEqual(planning_options['task'], 'SESSION_CREATION')
        plan_prompt = MATERIAL_PROMPT.read_text(encoding='utf-8')
        self.assertEqual(planning_options['prompt'], parent_prompt(plan_prompt, 'en') + ROUTE_INSTRUCTIONS)
        self.assertIn('Write plain English for a parent at the table.', planning_options['prompt'])
        self.assertNotIn('child_context', planning)
        self.assertEqual([row['text'] for row in planning['material_child_context']], [BLOCK_INTEREST['text']])
        self.assertIn('catalogue_match', planning['material_context'])
        self.assertEqual(len(catalog.queries), 1)
        self.assertIn('LEGO', catalog.queries[0])
        self.assertIn('10696', catalog.queries[0])
        self.assertNotIn('spacecraft', catalog.queries[0])
        candidate, = result['candidates']
        brief = workshop.prepare({'id':candidate['item']['id']}, child_id='child-1',
                                 sources_current=lambda refs: refs==BLOCK_INTEREST['source_refs'])
        self.assertEqual(brief['origin'], 'MATERIAL_SESSION')
        self.assertEqual(brief['session_guide'], PLAN['session_guide'])
        self.assertEqual(brief['source']['publisher'], 'www.lego.com')
        self.assertNotIn(IMAGE, str(workshop.requests)+str(brief))

    def test_text_only_materials_require_no_image_or_catalog_for_generic_description(self):
        provider = MaterialsProvider()
        catalog = CatalogFixture()
        workshop = SessionWorkshop(provider, catalog_search=catalog)
        result = workshop.generate(dict(prompt='Some loose building bricks', request_id='materials-plain'),
                                   with_materials=True, context=[SPACE_INTEREST])
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(catalog.queries, [])
        self.assertNotIn('child_context', provider.calls[0][0])
        self.assertNotIn('material_child_context', provider.calls[0][0])
        self.assertEqual(result['candidates'][0]['brief']['session_guide'], PLAN['session_guide'])

    def test_book_cover_details_reach_planning_without_a_generic_interest(self):
        provider = MaterialsProvider(book=BOOK, observations=[BOOK_CLUE])
        seen_materials = []
        SessionWorkshop(provider).generate(dict(prompt='', request_id='materials-book'),
            with_materials=True, material_photo=IMAGE, material_digest=photo_digest(IMAGE),
            context=[SPACE_INTEREST], material_history=seen_materials.append)
        packet = provider.calls[1][0]
        self.assertEqual(packet['material_context']['printed_book'], BOOK)
        self.assertEqual(packet['material_context']['material_observations'], [BOOK_CLUE])
        self.assertEqual(seen_materials, [packet['material_context']])
        self.assertNotIn('material_child_context', packet)
        self.assertNotIn('child_context', packet)

    def test_one_cover_provides_story_evidence_and_source_to_the_session(self):
        provider = MaterialsProvider(book=BOOK, observations=[BOOK_CLUE])
        lookup = BookLookupFixture()
        workshop = SessionWorkshop(provider, catalog_search=lookup)
        result = workshop.generate(dict(prompt='Read with Riley', request_id='storybook'),
            with_materials=True, material_photo=IMAGE, material_digest=photo_digest(IMAGE),
            private_terms=['Riley'], context=[SPACE_INTEREST])
        packet = provider.calls[1][0]
        self.assertEqual(packet['material_context']['book_reference'], dict(facts=[BOOK_FACT]))
        self.assertNotIn('child_context', packet)
        self.assertEqual(len(lookup.queries), 1)
        self.assertIn('The Very Hungry Caterpillar', lookup.queries[0])
        self.assertIn('Eric Carle', lookup.queries[0])
        self.assertNotIn('Riley', lookup.queries[0])
        self.assertNotIn(IMAGE, str(packet))
        candidate, = result['candidates']
        brief = workshop.prepare({'id': candidate['item']['id']})
        self.assertEqual(brief['source']['kind'], 'BOOK_REFERENCE')
        self.assertEqual(brief['source']['url'], BOOK_URL)
        self.assertEqual(brief['session_guide'], BOOK_PLAN['session_guide'])

    def test_an_open_page_can_supply_a_clue_without_title_or_lookup(self):
        clue = 'On one page a small caterpillar is next to a leaf.'
        lookup = BookLookupFixture()
        provider = MaterialsProvider(materials=['Book'], observations=[clue])
        material, source = inspect_materials(provider, '', IMAGE, lookup, (), lambda: True)
        self.assertEqual(material, dict(visible_materials=['Book'], material_observations=[clue]))
        self.assertIsNone(source)
        self.assertEqual(lookup.queries, [])

    def test_wrong_book_or_empty_reference_keeps_the_visible_clue(self):
        for changes in (
                dict(title="The Very Hungry Caterpillar's ABC by Eric Carle", url='https://example.com/abc'),
                dict(title='The Very Hungry Caterpillar by Jane Doe', url='https://example.com/edition'),
                dict(facts=[]), dict(url='http://example.com/book')):
            with self.subTest(changes=changes):
                provider = MaterialsProvider(book=BOOK, observations=[BOOK_CLUE])
                lookup = BookLookupFixture(**changes)
                material, source = inspect_materials(provider, '', IMAGE, lookup, (), lambda: True)
                self.assertIsNone(source)
                self.assertEqual(material['material_observations'], [BOOK_CLUE])
                self.assertNotIn('book_reference', material)
                self.assertEqual(len(lookup.queries), 1)

    def test_missing_author_private_label_and_stale_request_skip_lookup(self):
        for book, private, current in (({**BOOK, 'author': None}, (), True),
                                      (BOOK, ['Eric'], True), (BOOK, (), False)):
            with self.subTest(book=book, private=private, current=current):
                lookup = BookLookupFixture()
                material, source = inspect_materials(MaterialsProvider(book=book), '', IMAGE, lookup, private,
                                                     lambda: current)
                self.assertEqual(material['printed_book'], book)
                self.assertIsNone(source)
                self.assertEqual(lookup.queries, [])

    def test_unbranded_materials_can_produce_direct_activity_guides_from_one_photo(self):
        cases = (
            ('String', 'One long piece of string coiled on a table.', 'A bigger pen',
             'Put the ends together to make a pen. Can you make room for more animals with the same string?',
             'Make a long skinny pen and a round one. Compare how many fingers fit inside each.',
             'Leave the shape that gives the animals the most room.'),
            ('Clay', 'A small block of clay sits on a flat surface.', 'A tower that stays up',
             'Can you make a tall tower that stands on its own?',
             'Try it first. If it tips, change the bottom and see whether it stands without making it shorter.',
             'Point to the bit that made it stand.'),
            ('Sand', 'A small pile of sand on a flat patch.', 'Two little hills',
             'Make two little hills from the same amount of sand. What do you think will happen if you press just one down?',
             'Press one down, then push the edge of each hill with a finger and watch how it moves.',
             'Make another hill however you like and see what happens.'),
        )
        for name, clue, title, opening, explore, wrap_up in cases:
            with self.subTest(material=name):
                plan = dict(title=title, opening=opening, educational_opportunity=wrap_up, session_guide=dict(
                    minutes=None, materials=[name], explore=explore, wrap_up=wrap_up))
                provider = MaterialsProvider(materials=[name], observations=[clue], plan=plan)
                lookup = CatalogFixture()
                workshop = SessionWorkshop(provider, catalog_search=lookup)
                result = workshop.generate(dict(prompt='', request_id='one-photo'), with_materials=True,
                    material_photo=IMAGE, material_digest=photo_digest(IMAGE), context=[SPACE_INTEREST])
                packet, _ = provider.calls[1]
                self.assertEqual(packet['material_context'], dict(visible_materials=[name],
                                                                  material_observations=[clue]))
                self.assertEqual(lookup.queries, [])
                self.assertNotIn('child_context', packet)
                self.assertNotIn('material_child_context', packet)
                candidate, = result['candidates']
                self.assertEqual(candidate['brief']['opening'], opening)
                self.assertEqual(candidate['brief']['session_guide'], plan['session_guide'])
                self.assertNotIn('source', candidate['brief'])

    def test_wrong_catalog_item_is_not_passed_to_the_plan(self):
        provider = MaterialsProvider()
        catalog = CatalogFixture(code='106960')
        result = SessionWorkshop(provider, catalog_search=catalog).generate(
            dict(prompt='LEGO set 10696', request_id='materials-named'), with_materials=True)
        self.assertEqual(len(catalog.queries), 1)
        self.assertNotIn('source', result['candidates'][0]['brief'])
        self.assertNotIn('catalogue_match', provider.calls[0][0]['material_context'])

    def test_file_urls_and_wrong_format_are_rejected(self):
        for value in ('https://example.com/image.jpg', 'data:image/png;base64,AAAA',
                      'data:image/jpeg;base64,!%zd', IMAGE * 4000):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                photo_digest(value)

    @patch.dict('os.environ', {'OPENAI_API_KEY':'offline-test'})
    def test_provider_transmits_multimodal_input_without_provider_storage(self):
        reasoner = OpenAIReasoner(allow_paid_api=True, stream=False, model='offline-test')
        payload = dict(status='completed', output=[dict(type='message', content=[
            dict(type='output_text', text='{"visible_materials":["blocks"],"printed_product":null}')])])

        class Response:
            headers = {}
            def __enter__(self): return self
            def __exit__(self, *args): return None
            def read(self): return json.dumps(payload)

        with patch('src.ede.reasoner.urlopen', return_value=Response()) as send:
            result = reasoner.request(dict(state_version=0), prompt='Identify materials.', output_schema={},
                                      max_output_tokens=1000, task='SESSION_MATERIALS', photo=IMAGE)
        wire = json.loads(send.call_args.args[0].data)
        self.assertFalse(wire['store'])
        self.assertEqual(wire['input'][0]['content'][1]['image_url'], IMAGE)
        self.assertEqual(result['visible_materials'], ['blocks'])
