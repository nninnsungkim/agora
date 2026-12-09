import unittest

from evaluations.coaching_loop.lunch_full_metrics import (
    blank_intervals,
    classify_glance,
    first_frames,
    first_view_times,
    gap_report,
    source_phase,
)


def card(i, t):
    return {"n": i, "paint_s": t}


def item(id_="a", full=True, partial=True):
    return {"id": id_, "message": "point " + id_, "fully_in_viewport": full, "in_viewport": partial}


class LunchFullMetricsTests(unittest.TestCase):
    def test_gaps_ignore_late_paint_and_include_tail(self):
        result = gap_report([card(1, 35), card(2, 105), card(3, 1018)])
        self.assertEqual([s["duration_s"] for s in result["all"]], [35, 70, 903])
        self.assertEqual(result["longest_between_cards"]["duration_s"], 70)
        self.assertEqual(result["longest_including_boundaries"]["kind"], "TAIL")
        self.assertEqual(gap_report([])["all"][0]["duration_s"], 1008)
        self.assertIsNone(gap_report([card(1, 14)])["longest_between_cards"])

    def test_equal_paints_are_distinct_cards_and_a_return_is_not_new(self):
        screen = {
            "transitions": [
                {"frame_ms": 3, "stack": [item("a"), item("b")]},
                {"frame_ms": 5, "stack": []},
                {"frame_ms": 7, "stack": [item("a")]},
            ]
        }
        self.assertEqual({k: v[0] for k, v in first_frames(screen).items()}, {"a": 3, "b": 3})
        self.assertEqual(gap_report([card(1, 3), card(2, 3)])["longest_between_cards"]["duration_s"], 0)

    def test_offscreen_render_and_same_slot_revision_differ(self):
        old = {"display_id": "a", "stack_id": "slot", "guidance": {"message": "point a"}}
        new = {"stack_id": "slot"}

        def grade(stack):
            return classify_glance({"stack": stack, "hidden": False}, old, {"b": new})

        self.assertEqual(grade([item("a", False, False)]), "BELOW_FOLD")
        self.assertEqual(grade([item("a", False, True)]), "PARTIAL")
        self.assertEqual(grade([item("b")]), "REVISED")
        self.assertEqual(grade([]), "ABSENT")
        self.assertEqual(classify_glance(None, old, {}), "NOT_CAPTURED")
        self.assertEqual(classify_glance({"hidden": True, "stack": [item("a")]}, old, {}), "HIDDEN_PAGE")

    def test_actual_first_partial_and_full_exposure_can_lag_paint_or_never_happen(self):
        screen = {
            "transitions": [
                {"frame_ms": 3, "stack": [item("a", False, False), item("b", False, False)]},
                {"frame_ms": 5, "stack": [item("a", False, True), item("b", False, False)]},
                {"frame_ms": 7, "stack": [item("a"), item("b", False, False)]},
            ]
        }
        self.assertEqual(first_view_times(screen), ({"a": 5}, {"a": 7}))

    def test_measured_blank_not_opening_before_observer(self):
        hist = {
            "transitions": [
                {"frame_ms": 500, "stack": []},
                {"frame_ms": 2500, "stack": [item("a")]},
                {"frame_ms": 5000, "stack": []},
            ]
        }
        self.assertEqual(
            blank_intervals(hist, lambda t: t, 9000, lambda s: not s),
            [{"start_s": 0.5, "end_s": 2.5, "duration_s": 2}, {"start_s": 5, "end_s": 9, "duration_s": 4}],
        )
        self.assertEqual(source_phase(995000), "CLOSING_MUSIC")
        self.assertEqual(source_phase(1008001), "AFTER_EPISODE")
