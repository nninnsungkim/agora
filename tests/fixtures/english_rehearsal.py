"""Legacy deterministic fixture for transport tests; never a product reasoner."""

import re

from src.ede.reasoner import blank_reasoning, proposal


HELP_REQUEST = re.compile(r"\b(give me a hint|need a hint|could you help me|can you help me)\b", re.I)
THINKING = re.compile(r"\b(still thinking|let me finish|give me a moment)\b", re.I)
STOP = re.compile(r"\b(i want to stop|i don't want to continue|can we stop)\b", re.I)


class EnglishRehearsalReasoner:
    mode = "ENGLISH_OFFLINE_RULES"

    def reason(self, snapshot):
        result = blank_reasoning(snapshot, "Give the conversation room to continue.")
        turns = snapshot["session_evidence"]
        if not turns:
            return result

        current = turns[-1]
        text = current["text"].strip()
        evidence = [current["turn_id"]]
        earlier = turns[-2] if len(turns) > 1 else None
        actions = []
        tag = ""
        why = ""
        opportunity = "CHILD_THINKING"
        if current["speaker"] == "CHILD" and STOP.search(text):
            tag = "CHILD:PARTICIPATION_CHECK_NEEDED"
            why = "A stop expression needs context and a willingness check. This rule cannot infer either."
            actions = [proposal(snapshot, "CHECK_WILLINGNESS",
                                "Check whether they want a break or would like a smaller step.", evidence)]
        elif (current["speaker"] == "CHILD" and HELP_REQUEST.search(text)
              and not re.search(r"\b(no hint|don't|do not|not yet)\b", text, re.I)):
            tag = "CHILD:HELP_REQUEST"
            why = "The child explicitly asked for a hint."
            actions = [
                proposal(snapshot, "SCAFFOLD_THINKING", "Offer one small starting step.", evidence,
                         "What is one thing we already know?"),
                proposal(snapshot, "EXPAND_POSSIBILITIES", "Try a different way to represent the idea.", evidence,
                         "Could you show it with a drawing or an example?"),
            ]
        elif (earlier and current["speaker"] == "PARENT" and earlier["speaker"] == "CHILD"
              and THINKING.search(earlier["text"])
              and re.search(r"\b(i'll tell you the answer|let me give you the answer)\b", text, re.I)):
            tag = "PARENT:ANSWER_OFFER_AFTER_REQUEST_FOR_TIME"
            why = "The parent offered the answer after the child asked for time."
            opportunity = "PARENT_COACHING"
            evidence.insert(0, earlier["turn_id"])
            actions = [proposal(snapshot, "PROTECT_CHILD_AGENCY", "Give them a moment to finish their idea.",
                                evidence, kind="CORRECTIVE_FEEDBACK")]
        elif (earlier and current["speaker"] == "CHILD" and earlier["speaker"] == "PARENT"
              and re.search(r"\bdid i get that right\b", earlier["text"], re.I)
              and re.search(r"^yes\b.*\bthat's what i mean\b", text, re.I)):
            tag = "PARENT:REFLECTION_CONFIRMED"
            why = "The parent checked their understanding and the child confirmed it."
            opportunity = "PARENT_COACHING"
            evidence.insert(0, earlier["turn_id"])
            actions = [proposal(snapshot, "REINFORCE_PARENT_PRACTICE",
                                "You checked your understanding and gave your child room to confirm it.",
                                evidence, kind="POSITIVE_FEEDBACK")]

        if actions:
            result.update(recommendation="SHOW", proposals=actions)
            result["observations"] = [dict(tag=tag, status="OBSERVED", evidence_turn_ids=evidence,
                                           alternative_interpretations=[])]
            result["opportunity"].update({"class": opportunity, "why_now": why, "why_not_wait": why,
                                          "supporting_evidence": evidence, "confidence": "MEDIUM"})
        return result
