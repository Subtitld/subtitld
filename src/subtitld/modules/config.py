import json
from pathlib import Path

from subtitld.modules import subtitle_styles, timeline_style
from subtitld.modules.session import PATH_SUBTITLD_USER_CONFIG_FILE

# The timeline's zoom, in pixels a second: the wheel, the buttons and the
# keys all stay within it.
TIMELINE_ZOOM_MIN = 10.0
TIMELINE_ZOOM_MAX = 490.0


class Config(dict):
    def __init__(self, filepath=PATH_SUBTITLD_USER_CONFIG_FILE):
        self.filepath = Path(filepath)
        
        if self.filepath.exists():
            try:
                with open(self.filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except json.JSONDecodeError:
                data = json.loads('{}')
        else:
            data = json.loads('{}')

        self.load_defaults()

        super().__init__(data)

        # The preview's look used to be kept in videoplayer; it is Classic's now.
        subtitle_styles.migrate(self)
        # The quality check's values before presets become a preset of the user's.
        from subtitld.modules.quality_check import presets as quality_presets
        quality_presets.migrate(self)

        # A zoom out of range draws the timeline too narrow to see (0 makes
        # it vanish), and it was saved: the keys used to go past the limits.
        zoom = self.get('timeline_zoom')
        if not isinstance(zoom, (int, float)) or isinstance(zoom, bool) or zoom <= 0:
            self['timeline_zoom'] = 100.0
        else:
            self['timeline_zoom'] = min(TIMELINE_ZOOM_MAX, max(TIMELINE_ZOOM_MIN, float(zoom)))

        # The shot changes grid used to be called the scenes grid.
        timeline = self.get('timeline')
        if isinstance(timeline, dict) and timeline.get('grid_type') == 'scenes':
            timeline['grid_type'] = 'shot_changes'

        # The timeline's colours used to be loose in it; they are its style now.
        timeline_style.migrate(self)

    def __getitem__(self, key):
        return super().get(key, False)  # returns False if not found
    
    def save(self):
        with open(self.filepath, 'w', encoding='utf-8') as f:
            json.dump(self, f, indent=4)

    def load_defaults(self):
        self.setdefault('timeline_zoom', 100.0)
        self.setdefault('playback_speed', 1.0)
        self.setdefault('repeat_activated', False)
        self.setdefault('playback_repeat_duration', 10.0)
        self.setdefault('playback_repeat_times', 3)
        self.setdefault('timeline', {})
        self.setdefault('interface_splitters', {})
        self.setdefault('shortcuts', {})
        self.setdefault('default_new_subtitle_duration', 10.0)
        self.setdefault('new_subtitle_start_from_last', False)
        self.setdefault('new_subtitle_and_play', False)
        self.setdefault('new_subtitle_to_next_start', False)
        self.setdefault('quality_check', {})
        self.setdefault('default_values', {})
        self.setdefault('videoplayer', {})
        self.setdefault('subtitle_style', {})
        # 'video_engine' (modules.video_engine): 'off' for QMediaPlayer in the
        # preview, 'on' for our own engine where it is not the default. Not
        # set unless someone chose, and no setting shows it.
        # Mark categories of the user's (modules.cue_kinds) and the title theme picked (modules.title_themes).
        self.setdefault('marks', {})
        self.setdefault('title_theme', {})
        self.setdefault('export', {})
        self.setdefault('autosave', {})
        self.setdefault('transcription', {})
        self.setdefault('translation', {})
        self.setdefault('dubbing', {})
        self.setdefault('record', {})
        self.setdefault('audio_effects', {})
        self.setdefault('video_manipulation', {})
        self.setdefault('subtitldcc', {})
        # Run from an AppImage: whether it may add itself to the applications menu ('yes'/'no', unset until asked).
        self.setdefault('appimage', {})
        # A locale file's name ('pt_BR'), or '' to follow the system's language.
        self.setdefault('interface_language', '')
        # Spell checking as the user types (modules.spelling).
        self.setdefault('spelling', {'enabled': True})
        # Review (modules.review): the name notes are signed with when not signed in to subtitld.cc.
        self.setdefault('review', {})

    @staticmethod
    def get_valid_keys():
        return {
            'timeline_zoom',
            'playback_speed',
            'repeat_activated',
            'playback_repeat_duration',
            'playback_repeat_times',
            'timeline',
            'interface_splitters',
            'shortcuts',
            'default_new_subtitle_duration',
            'new_subtitle_start_from_last',
            'new_subtitle_and_play',
            'new_subtitle_to_next_start',
            'quality_check',
            'default_values',
            'videoplayer',
            'subtitle_style',
            'marks',
            'title_theme',
            'export',
            'autosave',
            'transcription',
            'translation',
            'dubbing',
            'record',
            'audio_effects',
            'video_manipulation',
            'subtitldcc',
            'appimage',
            'interface_language',
            'spelling',
            'review',
            'video_engine',
        }

    @staticmethod
    def validate_config_keys(config_data):
        valid_keys = Config.get_valid_keys()
        invalid_keys = set(config_data.keys()) - valid_keys
        return len(invalid_keys) == 0, invalid_keys

        