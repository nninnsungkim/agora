"""Language for spoken and parent-facing output in a Guided session."""

from functools import lru_cache
from pathlib import Path


def session_language(value):
    if value not in ('en', 'ko'):
        raise ValueError('Choose English or Korean for this session.')
    return value


def localized_prompt(prompt, language):
    """Preserve the existing instructions for review and historical evaluator paths."""
    if language != 'ko':
        return prompt
    return (prompt.replace('English', 'Korean') +
            '\nWrite parent-facing guidance, questions, explanations and observations in natural Korean. '
            'Address the parent in plain, polite Korean. When writing a line for the child to hear, '
            'use the family’s conversational register. Give the line itself, without introducing or explaining that it is a question. '
            'Keep quoted evidence in its original language and preserve identifiers and schema values.')


@lru_cache(maxsize=2)
def editorial_profile(language):
    code = session_language(language)
    return Path(__file__).with_name(f'editorial_{code}_prompt.txt').read_text(encoding='utf-8').strip()


def parent_prompt(prompt, language):
    if language == 'ko':
        prompt = prompt.replace('English', 'Korean')
        voice = ('Write parent-facing guidance in natural Korean. 부모에게는 해요체로 써. '
                 '아이에게 들려줄 문장은 집에서 쓰는 말투로 바로 시작해.')
    else:
        voice = ('Write plain English for a parent at the table. Use familiar words and contractions where natural. '
                 'Say what happened or what to try in the first sentence.')
    return (prompt + '\n\n' + voice +
            ' Keep quoted speech in its original language. Preserve facts, uncertainty, evidence references and schema values.\n'
            + editorial_profile('ko' if language == 'ko' else 'en'))


def live_spoken_prompt(prompt, language):
    """Write the live line for the child's ears and keep supporting context off that line."""
    if language == 'ko':
        wording = (
            '부모가 지금 아이에게 입으로 건넬 말을 그대로 써. 질문이면 질문부터, 같이 뭘 해 볼 수 있으면 '
            '그 말을 먼저 써. 예를 들면 "이번엔 컵은 그대로 두고 종이만 접어 볼까? 뭐가 달라질 것 같아?"처럼. '
            '부모 앞에서 아이를 설명하는 문장, "아이에게 물어보세요", "좋은 관찰이네요" 같은 인사는 빼. '
            '아이가 한 말을 인용할 때는 원문을 지켜. 필요한 배경이나 출처는 별도 설명에 두고, 첫 문장만 읽어도 '
            '어떤 질문을 던지거나 뭘 같이 해 볼지 알아야 해. 가족이 쓰는 말투를 따르고, 억지로 다정하게 꾸미지 마.')
    else:
        wording = (
            'Write each live question, action or short explanation as words a parent could say to their child right now. '
            'Start with the question, the thing to try, or the fact itself. For example: '
            '"Let’s leave the cups where they are and fold the paper. What do you think will change?" '
            'Use spoken language the family would recognize. Skip "Ask your child", generic praise and announcements. '
            'Keep optional parent context and sources in their existing separate fields; a line should make sense on its own. '
            'Keep exact quoted speech unchanged. Leave guidance empty when there is nothing useful to say.')
    return parent_prompt(prompt, language) + '\n\n' + wording


# Workbench threads may carry both languages even within a single conversation.
WORKBENCH_VOICE = (
    'Follow the child’s language. Speak to the child directly, with a short question only when a real choice matters. '
    'After a build, say what changed and what they can try. Keep their wording and choices. '
    'Skip generic praise and long recaps. In Korean, use ordinary words a child would use with an adult they know. '
    'For example, name the button they can press and say what should happen.')
