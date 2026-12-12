"""Independent native UI theme/layout preferences and regional defaults.

The firmware renderer consumes OPENTE3_UI_THEME and OPENTE3_UI_LAYOUT from
environment(config) at session startup. Unset preferences follow the saved
appliance country; selecting either setting stores an explicit override.
"""

THEMES = (('blue', 'Blue'), ('wine_red', 'Wine Red'))
LAYOUTS = (('tivo_central', 'TiVo Central (US)'), ('home_live', 'Home & Live (UK)'))


def resolve(config=None, *, country_path=None):
    if config is None:
        from debian_config import read_settings
        config = read_settings()
    from subtitle_style import uk_region
    uk = uk_region(country_path)
    defaults = {'theme': 'wine_red' if uk else 'blue',
                'layout': 'home_live' if uk else 'tivo_central'}
    for key, choices in (('theme', THEMES), ('layout', LAYOUTS)):
        saved = config.get('appearance', key, fallback='').strip().casefold()
        if saved in dict(choices):defaults[key] = saved
    return defaults


def environment(config=None, *, country_path=None):
    values = resolve(config, country_path=country_path)
    return {'OPENTE3_UI_THEME': values['theme'], 'OPENTE3_UI_LAYOUT': values['layout']}


def set_choice(config, key, value):
    choices = {'theme': THEMES, 'layout': LAYOUTS}
    if key not in choices or value not in dict(choices[key]):
        raise ValueError('Unknown native appearance preference')
    if not config.has_section('appearance'):config.add_section('appearance')
    config.set('appearance', key, value)

