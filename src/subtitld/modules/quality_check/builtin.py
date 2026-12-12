"""The presets Subtitld comes with, from the style guides as they read on
2026-12-09.

Only what a guide says is here: a rule a guide gives no figure for is left
out of its preset (an absent rule is not checked). Each preset names its
source. Where a guide gives limits for children's programmes or for
subtitles for the deaf and hard of hearing (SDH), they are its variants.

Netflix: the Timed Text Style Guide of each language (reading speed,
characters per line, line treatment) and its Subtitle Timing Guidelines
(gaps, shot changes, durations; written for 24 fps, "half a second" is 12
frames). The General Requirements give 5/6 of a second as the shortest
event; the timing page's "20 frames" is the same at 24 fps.

Amazon: the Prime Video Subtitling Guidelines, the general one; Amazon's
guides per language need a sign-in to its partner site.

BBC: the Subtitle Guidelines 1.2.5 (March 2026), which count words, not
characters, and give no shortest or longest subtitle.

DCMP: the Captioning Key, which gives no characters per line.
"""

NETFLIX_TIMING = 'https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394'
NETFLIX_ARTICLE = 'https://partnerhelp.netflixstudios.com/hc/en-us/articles/{}'
AMAZON = 'https://videocentral.amazon.com/support/delivery-specifications/prime-video-subtitling-guidelines'
BBC = 'https://www.bbc.co.uk/accessibility/forproducts/guides/subtitles/'
DCMP = 'https://dcmp.org/learn/captioningkey'

FORMAT = 'subtitld.quality-preset'
FORMAT_VERSION = 1
VERSION = '26.12.1'


def _preset(preset_id, name, languages, source, rules, variants=None, description=''):
    return {'format': FORMAT, 'format_version': FORMAT_VERSION, 'id': preset_id, 'name': name,
            'version': VERSION, 'author': 'Subtitld', 'licence': 'CC-BY-4.0', 'languages': list(languages),
            'source': source, 'description': description, 'rules': rules, 'variants': variants or {}}


def _netflix_timing():
    return {
        'duration': {'minimum': {'seconds': 0.8334}, 'maximum': {'seconds': 7}},
        'gap': {'minimum': {'frames': 2}, 'close_under': {'seconds': 0.5}},
        'overlap': {},
        'shot_changes': {'start_after': {'seconds': 0.5}, 'start_before': {'seconds': 0.5},
                         'end_before': {'seconds': 0.5}, 'end_after': {'seconds': 0.5},
                         'end_gap': {'frames': 2}, 'crossing': False},
    }


# language codes, name, article, characters per line, CPS adult, CPS
# children, SDH CPS adult, SDH CPS children, SDH characters per line, and
# whether narrow characters count half.
_NETFLIX = (
    (('en', 'en-us'), 'English (USA)', '217350977', 42, 20, 17, None, None, None, False),
    (('ar',), 'Arabic', '215517947', 42, 20, 17, 23, 20, None, False),
    (('zh-hans', 'zh', 'zh-cn'), 'Chinese (Simplified)', '215986007', 16, 9, 7, 11, 9, 18, False),
    (('zh-hant', 'zh-tw', 'zh-hk'), 'Chinese (Traditional)', '215994807', 16, 9, 7, 11, 9, 18, False),
    (('cs',), 'Czech', '115002884887', 42, 17, 13, 20, 17, None, False),
    (('nl',), 'Dutch', '215350158', 42, 17, 13, 20, 17, None, False),
    (('fr', 'fr-fr'), 'French (France)', '217351577', 42, 17, 13, 20, 17, None, False),
    (('de',), 'German', '217351587', 42, 17, 13, 20, 17, None, False),
    (('hi',), 'Hindi', '115003196707', 42, 22, 18, 25, 20, None, False),
    (('id',), 'Indonesian', '216009727', 42, 17, 13, 20, 17, None, False),
    (('it',), 'Italian', '215349898', 42, 17, 13, 20, 17, None, False),
    (('ja',), 'Japanese', '215767517', 13, 4, None, 7, None, 16, True),
    (('ko',), 'Korean', '216001127', 16, 12, 9, 14, 11, None, True),
    (('pl',), 'Polish', '216787928', 42, 17, 13, 20, 17, None, False),
    (('pt-br', 'pt'), 'Portuguese (Brazil)', '215600497', 42, 17, 13, 20, 17, None, False),
    (('ru',), 'Russian', '215346638', 42, 17, 13, 20, 17, None, False),
    (('es', 'es-419', 'es-es'), 'Spanish', '217349997', 42, 17, 13, 17, 13, None, False),
    # The Turkish guide states no characters per line: its font is sized
    # "to fit 42 characters across the screen".
    (('tr',), 'Turkish', '215342858', 42, 17, 13, 20, 17, None, False),
    (('uk',), 'Ukrainian', '115002229068', 42, 17, 13, 20, 17, None, False),
    (('vi',), 'Vietnamese', '220447048', 42, 17, 13, 20, 17, None, False),
)


def _netflix_presets():
    presets = []
    for languages, name, article, cpl, cps, kids, sdh, sdh_kids, sdh_cpl, half in _NETFLIX:
        rules = {
            'reading_speed': {'cps': cps, 'wpm': 0},
            'line_length': {'characters': cpl, 'width_percent': 0, 'half_width': half},
            'lines': {'maximum': 2},
            **_netflix_timing(),
            'line_breaks': {},
            'spelling': {},
            'glossary': {},
        }
        if languages[0] == 'en':
            # "Text should usually be kept to one line, unless it exceeds
            # the character limitation."
            rules['join_lines'] = {}
        if languages[0] == 'ja':
            rules['duration'] = {'minimum': {'seconds': 0.5}, 'maximum': {'seconds': 7}}
        variants = {}
        if kids:
            variants['children'] = {'reading_speed': {'cps': kids}}
        if sdh:
            variants['sdh'] = {'reading_speed': {'cps': sdh}}
            if sdh_cpl:
                variants['sdh']['line_length'] = {'characters': sdh_cpl}
        if sdh_kids:
            variants['sdh+children'] = {'reading_speed': {'cps': sdh_kids}}
            if sdh_cpl:
                variants['sdh+children']['line_length'] = {'characters': sdh_cpl}
        presets.append(_preset(f'netflix.{languages[0]}', f'Netflix · {name}', languages,
                               NETFLIX_ARTICLE.format(article), rules, variants))
    return presets


_INDIAN = ('hi', 'bn', 'gu', 'kn', 'ml', 'mr', 'pa', 'ta', 'te', 'ur', 'or', 'as')


def _amazon_presets():
    def rules(cps):
        return {
            'reading_speed': {'cps': cps, 'wpm': 0},
            'line_length': {'characters': 42, 'width_percent': 0, 'half_width': False},
            'lines': {'maximum': 2},
            'join_lines': {},
            'duration': {'minimum': {'seconds': 0.8334}, 'maximum': {'seconds': 7}},
            'gap': {'minimum': {'frames': 2}, 'close_under': {'frames': 0}},
            'overlap': {},
            'shot_changes': {'start_after': {'frames': 3}, 'start_before': {'frames': 3},
                             'end_before': {'frames': 3}, 'end_after': {'frames': 3},
                             'end_gap': {'frames': 2}, 'crossing': False},
            'spelling': {},
            'glossary': {},
        }
    general = rules(17)
    general['line_breaks'] = {}
    japanese = rules(4)
    japanese.pop('line_length')
    return [
        _preset('amazon.general', 'Prime Video', ('*',), AMAZON, general, {'children': {'reading_speed': {'cps': 13}}}),
        _preset('amazon.ja', 'Prime Video · Japanese', ('ja',), AMAZON, japanese),
        _preset('amazon.indian', 'Prime Video · Indian languages', _INDIAN, AMAZON, rules(22),
                {'children': {'reading_speed': {'cps': 18}}}),
    ]


def _bbc_presets():
    def rules():
        return {
            # 160-180 words per minute.
            'reading_speed': {'cps': 0, 'wpm': 180},
            'lines': {'maximum': 2},
            # A gap left for a pause is a second at least, else none.
            'gap': {'minimum': {'frames': 0}, 'close_under': {'seconds': 1}},
            'overlap': {},
            # Subtitles change with the shots; one that ends a few frames
            # before a cut ends on it, one 12 frames or more before stays.
            'shot_changes': {'start_after': {'frames': 0}, 'start_before': {'frames': 0},
                             'end_before': {'frames': 11}, 'end_after': {'frames': 0},
                             'end_gap': {'frames': 0}, 'crossing': True},
            'line_breaks': {},
            'spelling': {},
            'glossary': {},
        }
    broadcast = rules()
    broadcast['line_length'] = {'characters': 37, 'width_percent': 0, 'half_width': False}
    online = rules()
    online['line_length'] = {'characters': 0, 'width_percent': 68, 'half_width': False}
    return [
        _preset('bbc.broadcast', 'BBC · Broadcast', ('en', 'en-gb', 'cy', 'gd'), BBC, broadcast),
        _preset('bbc.online', 'BBC · Online', ('en', 'en-gb', 'cy', 'gd'), BBC, online,
                {'vertical': {'line_length': {'width_percent': 90}, 'lines': {'maximum': 3}}}),
    ]


def _dcmp_presets():
    return [_preset('dcmp.captioning-key', 'DCMP Captioning Key', ('en', 'en-us'), DCMP, {
        # Upper-level educational media; 140 and 130 for younger viewers.
        'reading_speed': {'cps': 0, 'wpm': 160},
        'lines': {'maximum': 2},
        'duration': {'minimum': {'frames': 40}, 'maximum': {'seconds': 6}},
        'overlap': {},
        'line_breaks': {},
        'spelling': {},
        'glossary': {},
    }, {'middle_level': {'reading_speed': {'wpm': 140}}, 'lower_level': {'reading_speed': {'wpm': 130}}})]


def _subtitld_presets():
    # What Subtitld checked before presets, for any language.
    return [_preset('subtitld.classic', 'Subtitld classic', ('*',), '', {
        'reading_speed': {'cps': 21, 'wpm': 140},
        'line_length': {'characters': 42, 'width_percent': 0, 'half_width': False},
        'lines': {'maximum': 2},
        'duration': {'minimum': {'seconds': 0.7}, 'maximum': {'seconds': 7}},
        'overlap': {},
        'spelling': {},
        'glossary': {},
    })]


def presets():
    """Every built-in preset, a new copy each call."""
    return _netflix_presets() + _amazon_presets() + _bbc_presets() + _dcmp_presets() + _subtitld_presets()
