"""Offer source-linked sessions for official reports, observations and data stories."""

import re
from unicodedata import combining, normalize
from urllib.parse import urlsplit


NASA = {'www.nasa.gov', 'science.nasa.gov', 'www.jpl.nasa.gov', 'nasa.gov'}
NOAA = {'www.noaa.gov', 'www.fisheries.noaa.gov', 'fisheries.noaa.gov', 'noaa.gov'}
FIDE = {'www.fide.com', 'fide.com'}


def _words(text):
    unaccented = ''.join(char for char in normalize('NFKD', text) if not combining(char))
    return ' '.join(re.findall('[a-z0-9]+', unaccented.lower()))


def _data_inquiry(story, host, title_words):
    """Use a reported dataset as a starting point for a hypothetical sampling decision."""
    if not title_words.intersection({'survey', 'census', 'data', 'measurements', 'counts'}):
        return None
    if title_words.intersection({'accreditation', 'webinar', 'registration', 'vacancy', 'showcase',
                                 'security', 'privacy', 'procurement'}):
        return None
    if host in NASA:
        publisher, interests = 'NASA', ('space', 'technology')
    elif host in NOAA:
        publisher, interests = 'NOAA', ('nature',)
    elif host in FIDE:
        publisher, interests = 'FIDE', ('games',)
    else:
        return None
    headline = ' '.join(story['title'].split())
    if not 12 <= len(headline) <= 120:
        return None
    return _activity(
        headline, 'discussion', interests, f'{publisher} published the article “{headline}”.',
        'Imagine you could collect just ten observations for this story. Which ten would you choose? '
        'What might your ten miss?',
        'Let the child pick how to sample. Choose a different set together. '
        'Could both sets be accurate and give different impressions? Open the source if you want to check what was measured.',
        'Invite the child to put one sentence next to their numbers telling a reader what they can and cannot conclude.',
        'news-sampling', 'A count depends on which cases were included.',
        'Try one case the proposed sample would leave out and let the child decide whether it matters.',
        'The child is already testing the limits of the sample or has followed a different question.',
    )


def _activity(title, kind, interests, fact, opening, explore, wrap_up,
              investigation_id, distinction, move, skip_when, *, minutes=10, materials=()):
    return dict(
        title=title, kind=kind, interests=list(interests), fact=fact, opening=opening,
        session_guide=dict(minutes=minutes, materials=list(materials), explore=explore, wrap_up=wrap_up),
        prepared_investigations=[dict(id=investigation_id, distinction=distinction,
            move=move, skip_when=skip_when)],
    )


def _distant_robot():
    return _activity(
        'Two Days to Hear Back', 'conundrum', ('space', 'inventions', 'technology'),
        "NASA's Voyager 1 update discusses its one-light-day milestone. A light-day is the distance light travels in 24 hours.",
        "Imagine your space robot spots a bright flash that won't last. Asking Earth and getting an answer takes about two days. "
        "Can it change course on its own?",
        "Let the child decide what the robot may do without asking. Play a robot following their rule. "
        "Then offer a second flash with one difference: this time the robot has just enough power to send its report home. "
        "Does their rule still let it turn? If they say it should wait every time, try an opportunity that will disappear before a reply. "
        "If they already set limits, ask the child to give you a case that comes right up to their limit.",
        "The child gives the robot one standing instruction. Read it back as the robot and try it on a new case the child invents.",
        'news-robot-authority',
        'A robot can take an action immediately or ask for permission, and a standing rule can limit what it risks.',
        "After the child gives a rule, change just one thing about the same decision, such as how much power remains.",
        "The child is still choosing a first action, has already tested their rule, or has moved to another question.",
    )


def _telescope(telescope):
    return _activity(
        'The Telescope Has One Turn Left', 'conundrum', ('space', 'inventions'),
        f'NASA published an update about the first images from the {telescope} telescope.',
        "Pretend you get the last turn with a space telescope. Do you spend it looking closely at one strange dot "
        "or take a wide picture to see what else is out there?",
        "Ask what might be in a picture that would make the child's choice worthwhile. Then play someone who has to point the telescope. "
        "Share one invented clue that bears on their choice, such as someone finding other dots nearby that look just like it. "
        "Let them keep their plan, change it, or set a rule for when to swap approaches.",
        "The child gives the telescope team one instruction and says what they want to find in the picture.",
        'news-telescope-evidence',
        'More detail about one spot answers a different question from more coverage of the sky.',
        "If they can say why they prefer one picture, offer one clue that makes the other picture useful and see whether it changes their priority.",
        "The child already says what each picture could tell them or asks a different question.",
    )


def _mars_rover(rover):
    return _activity(
        'The Rock That Might Remember Rain', 'discussion', ('space', 'nature'),
        f'NASA described rocks examined by the {rover} rover as clues for studying ancient water on Mars.',
        "Pretend a Mars rover sends you a photo of a pale rock. Two scientists disagree about whether it tells us anything about water long ago. "
        "What else would you ask the rover to check?",
        "Try the child's idea first. If they use the color as proof, offer an invented clue: two rocks look alike, "
        "but only one contains a material that often forms where water is present. "
        "If they already want a better clue, ask what they would look for in nearby rocks to tell whether the evidence is local or widespread. "
        "Let the child decide exactly what a result could establish and what would still be open.",
        "The child makes a one-sentence museum label for the rock that says what they found and what they would test next.",
        'news-mars-evidence-limit',
        'Color can suggest what to look at without proving what the rock is made of or how it formed.',
        "After the child names a clue, ask for two explanations that could fit it and one extra observation that might separate them.",
        "The child is already proposing a check that separates possible explanations, or is exploring a new question.",
    )


def _fish_moved():
    return _activity(
        'Did the Fish Move, or Did We Just Find It?', 'discussion', ('animals', 'nature'),
        'NOAA Fisheries discussed how El Niño can affect local fisheries and where some marine species are found.',
        "Say a fish that you usually spot in warmer water turns up at a new beach. Did the fish move here, "
        "or did people only just notice it? You get one free day on a research boat. Where would you look?",
        "Hear the child's plan, then give them an invented result. A second boat looked once at the old beach and saw no fish. "
        "The boat at the new beach looked every morning for a week and spotted one. "
        "If that seems conclusive to the child, ask what difference in the boats' schedules could matter. "
        "If they already spot that issue, let them design a fairer comparison between the two beaches.",
        "The child chooses one place and one thing to record on the next trip. Let them say what result would make them change their mind.",
        'news-fish-observation-effort',
        'A change in what observers see can come from the search effort or from a change in where fish are.',
        "When comparing sightings, name how often each group looked and let the child suggest what to keep the same next time.",
        "They are already checking comparable observations, or are asking about a different part of the story.",
    )


def _chess_clock():
    return _activity(
        'Who Wins When the Clock Changes?', 'conundrum', ('games', 'teams', 'community'),
        'FIDE reported on the Fast Classic stage of the Total Chess pilot.',
        "You're inventing a tournament. One player wins almost every speedy game and another wins when there's time to think. "
        "How would you decide who takes the trophy?",
        "Let the child propose a scoring rule before revealing any invented results. Then tell them who won a fast match and a slow match. "
        "If they count each win equally, try a schedule with three fast matches and one slow match. "
        "If they pick a favorite format, switch roles and have them make the case for the other player's chances. "
        "Let them keep or change the rule, then choose how to settle a tie.",
        "The child announces the rule for the next tournament. Choose two new imaginary results and score them using that rule.",
        'news-chess-schedule-weight',
        'Equal points per game can still give one style more influence when there are more games in that style.',
        "If they want equal points for every win, change the number of fast games while keeping the players' strengths the same.",
        "The child already accounted for the schedule or chose to reward one format on purpose and can explain it.",
    )


def make_activity(story):
    """Return a fresh activity dictionary for a normalized official story, or None."""
    url = urlsplit(story['url'])
    if url.scheme != 'https' or url.username or url.password:
        return None
    title = _words(story['title'])
    text = f"{title} {_words(story.get('summary') or '')}"
    host = url.hostname
    if host in NASA:
        if 'voyager 1' in title and re.search(r'\bone light day\b|\b1 light day\b', title):
            return _distant_robot()
        if re.search(r'\bfirst (?:images|pictures|light)\b', title):
            for name, label in (('roman', 'Roman Space'), ('webb', 'James Webb Space'), ('hubble', 'Hubble Space')):
                if re.search(rf'\b{name}\b', title):
                    return _telescope(label)
        if (re.search(r'\brocks?\b', title) and re.search(r'\b(?:ancient water|aqueous|hydrated silica)\b', text)):
            for name in ('Perseverance', 'Curiosity'):
                if re.search(rf'\b{name.lower()}\b', title):
                    return _mars_rover(name)
    if host in NOAA and re.search(r'\bel nino\b', title) and re.search(r'\bfisheries\b', text):
        return _fish_moved()
    if (host in FIDE and 'budapest' in title
            and 'total chess world championship tour pilot' in text
            and re.search(r'\bfast classic(?:al)?\b', text)
            and re.search(r'\b(?:groups?|group stage)\b', text)):
        return _chess_clock()
    # New observations can start an inquiry before a bespoke lesson has been written.
    # Use the publisher's headline verbatim rather than inferring findings from it.
    if (host in NASA | NOAA and
            re.search(r'\b(?:observes?|observed|discovers?|discovered|detects?|detected|maps|measures?|measured)\b', title)
            and re.search(r'\b(?:planet|moon|star|galaxy|asteroid|ocean|coral|reef|whales?|ice|currents?)\b', title)
            and not re.search(r'\b(?:register|registration|personnel|vacancy|media advisory|webinar)\b', title)):
        headline = story['title']
        return _activity(
            headline, 'mystery', ('space',) if host in NASA else ('nature',),
            f"{story['publisher']} published “{headline}”.",
            "If you could see just one observation behind this headline, what would you ask the researchers to show you?",
            "Let the child say what evidence they would look for. Open the original story and find one "
            "observation together. Does it answer their question, or leave a different one open?",
            "Ask which detail they would show someone who had only seen the headline.",
            'news-observation', 'A headline leaves out the observations behind a claim.',
            'Invite the child to compare their expected evidence with one detail in the linked source.',
            'The family has already compared the evidence or would like to explore a different question.')
    return _data_inquiry(story, host, set(title.split()))
