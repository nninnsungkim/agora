import unittest

from src.ede.prepared_cards import SCHOOLYARD_SHADE, active_investigations, choose_investigation
from tests.test_coaching_preparation import event


class PreparedSuggestionFrames(unittest.TestCase):
    def match(self, words):
        parent = dict(event('p', 'The shade shelter could stay on the playground side of the gate.',
                            role='PARENT', start=500), transcript_status='FINAL')
        child = dict(event('c', words, start=1000), transcript_status='FINAL')
        snapshot = dict(latest_turn=child, controls={}, now_ms=1110,
                        session_evidence=[parent, child], display_history=[])
        option = choose_investigation(snapshot, active_investigations(SCHOOLYARD_SHADE))
        return option and option['id']

    def test_child_proposes_an_action_and_explains_its_purpose(self):
        self.assertEqual(self.match("Couldn't we just put wheels on it so we can move it?"), 'school-shade-wheels')
        self.assertEqual(self.match("Maybe we could put it in the middle so both groups can use it."),
                         'school-shade-shared')

    def test_changed_purpose_role_qualification_and_reversal_abstain(self):
        for words in (
            "Couldn't we just put wheels on it? Actually, no. The gate's too narrow.",
            "Couldn't we put wheels on it if someone repairs the gate?",
            "Couldn't we put wheels on it so they can't move it?",
            "Maybe we could put it in the middle so only my group can use it.",
            "Maybe we could put it in the middle so the bus can drive over it.",
            "She said we could put it in the middle so both groups can use it.",
            "We couldn't put wheels on it so we can move it.",
        ):
            with self.subTest(words=words):
                self.assertIsNone(self.match(words))
