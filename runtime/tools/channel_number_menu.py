"""Channel Numbers in the firmware's original native list.

Each submenu changes the existing list model and returns ``stay``. Leaving
the root uses its original Back event; no remote-key replay or re-entry job
is created. A bounded digit picker edits arbitrary supported major/minor
numbers without introducing a replacement keyboard or screen renderer.
"""
import json
from pathlib import Path
from channel_number_editor import ChannelNumberEditor
import channel_numbers as numbers
from jellyfin_server_menu import ServerMenu


def read_lineup(data):
    path = Path(data) / 'jellyfin/import-channels.json'
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('Channel lineup is too large.')
    entries = json.loads(path.read_text(encoding='utf-8'))
    numbers.Crosswalk(entries)
    return entries


class ChannelNumberMenu(ServerMenu):
    def __init__(self, data, firmware, restart, entries=None, activation_ready=None):
        super().__init__(data, firmware, restart)
        entries = read_lineup(data) if entries is None else entries
        if activation_ready is None:
            from channel_number_activation import ready
            activation_ready = lambda: ready(data, entries)
        self.editor = ChannelNumberEditor(data, entries, activation_ready)
        self.native_mode = 'wifi'
        self.page = self.root
        self.title = 'Channel Numbers'
        self.page_rows = []
        self.view_generation = 0
        self.message = ''
        self.edit_id = None
        self.edit_pair = [1, 0]
        self.root()
        # This owned list uses the original Wi-Fi widget, but its SSID,
        # security and signal headings do not describe these menu rows.
        # Change only the bound session resource before the widget assembles.
        self.preview_heading(True, '')

    def display(self, title, rows, back=None):
        self.native_mode = 'wifi'
        self.view_generation += 1
        self.title, self.page_rows, self.back_action = title, rows, back

    def root(self):
        mode = self.editor.draft['mode']
        rows = [('Default Channel Numbers' + (' (selected)' if mode == 'default' else ''), self.use_default),
                ('Custom Channel Numbers' + (' (selected)' if mode == 'custom' else ''), self.use_custom),
                ('Edit Custom Channel List', self.channels),
                ('Save Changes', self.save), ('Cancel Changes', self.close)]
        if self.message:rows.insert(0, (self.message, lambda: None))
        self.display('Channel Numbers', rows)

    def use_default(self):
        self.editor.use_default();self.message = '';self.root()

    def use_custom(self):
        try:self.editor.use_custom();self.message = ''
        except (ValueError, RuntimeError):self.message = 'Custom numbers are not ready to use.'
        self.root()

    def channels(self, page=0):
        try:rows = self.editor.rows(page * 100, 100)
        except ValueError:
            self.display('Custom Channel List', [('A channel number is used more than once.', lambda: None),
                ('Restore Default Numbers', self.reset), ('Back', self.root)], self.root);return
        choices = [(numbers.label(row.display_number) + '  ' + row.name, lambda identity=row.id: self.edit(identity, page)) for row in rows]
        if page:choices.insert(0, ('Previous Channels', lambda: self.channels(page - 1)))
        if (page + 1) * 100 < len(self.editor.baseline.by_id):choices.append(('More Channels', lambda: self.channels(page + 1)))
        choices.append(('Back to Channel Numbers', self.root))
        self.display('Edit Custom Channel List', choices, self.root)

    def reset(self):
        self.editor.reset();self.message = '';self.channels()

    def edit(self, identity, page=0):
        row = self.editor.custom().by_id[identity]
        self.edit_id, self.edit_page = identity, page
        self.edit_pair = list(row.display_number)
        self.edit_form()

    def edit_form(self):
        row = self.editor.baseline.by_id[self.edit_id]
        choices = [('Number: ' + str(self.edit_pair[0]) + ('.' + str(self.edit_pair[1]) if self.edit_pair[1] else ''), lambda: self.digits(0)),
                   ('Edit Main Number', lambda: self.digits(0)),
                   ('Edit Subchannel Number', lambda: self.digits(1)),
                   ('Use This Number', self.accept_number),
                   ('Restore Default: ' + numbers.label(row.native_number), self.restore_number),
                   ('Cancel', lambda: self.channels(self.edit_page))]
        self.display(row.name, choices, lambda: self.channels(self.edit_page))

    def digits(self, part):
        digits = str(self.edit_pair[part]).zfill(5)
        places = ('Ten Thousands', 'Thousands', 'Hundreds', 'Tens', 'Ones')
        choices = [(places[index] + ': ' + digits[index], lambda index=index: self.choose_digit(part, index)) for index in range(5)]
        choices.append(('Done: ' + str(self.edit_pair[part]), self.edit_form))
        self.display('Main Channel Number' if part == 0 else 'Subchannel Number', choices, self.edit_form)

    def choose_digit(self, part, index):
        def proposed_number(value):
            digits = list(str(self.edit_pair[part]).zfill(5));digits[index] = str(value)
            return int(''.join(digits))
        def choose(value):
            self.edit_pair[part] = proposed_number(value)
            self.digits(part)
        limit = 65535 if part == 0 else 32767
        choices = [(str(value), lambda value=value: choose(value)) for value in range(10) if proposed_number(value) <= limit]
        choices.append(('Back', lambda: self.digits(part)))
        self.display('Choose Digit', choices, lambda: self.digits(part))

    def restore_number(self):
        self.edit_pair = list(self.editor.baseline.by_id[self.edit_id].native_number)
        self.accept_number()

    def accept_number(self, swap=False):
        try:self.editor.set_number(self.edit_id, self.edit_pair, swap)
        except ValueError:
            occupied = self.editor.custom().by_display.get(tuple(self.edit_pair))
            choices = [('Choose a Different Number', self.edit_form)]
            if occupied and occupied.id != self.edit_id:
                choices.insert(0, ('Swap Numbers with ' + occupied.name, lambda: self.accept_number(True)))
            self.display('Number Already in Use' if occupied else 'Enter a Valid Channel Number', choices, self.edit_form)
            return
        self.channels(self.edit_page)

    def save(self):
        try:
            previous = numbers.read(self.data)
            # Publish before committing preferences. An incomplete candidate
            # never changes the old process's immutable display/input table.
            from channel_number_activation import publish
            publish(self.data, self.editor.entries, self.editor.draft)
            self.editor.save()
        except (OSError, ValueError, RuntimeError):
            self.message = 'Unable to save channel numbers.';self.root();return
        changed = previous != self.editor.draft
        if changed and 'custom' in (previous['mode'], self.editor.draft['mode']):
            self.display('Applying Channel Numbers', [('Please wait...', lambda: None)])
            self.restart();return
        self.display('Channel Numbers Saved', [('Done', self.close)])

    def close(self):
        self.preview_heading(False)
        self.native_mode = 'close'

    def native_snapshot(self):
        rows = [dict(id=str(index), text=text, checked=False, action=action)
                for index, (text, action) in enumerate(self.page_rows)]
        signature = self.view_generation, self.native_mode, self.title, tuple(row['text'] for row in rows)
        if signature != self.native_signature:self.native_revision += 1;self.native_signature = signature
        self.native_rows = rows
        return self.native_revision, self.native_mode or 'close', self.title, rows

    def native_action(self, mode, revision, index, action):
        if mode != 2 or self.native_mode != 'wifi':return 'stay'
        if action == 'back':
            # Native Exit also reports back, including a TiVo-key departure
            # from a subpage. Restore the real Wi-Fi resource on every such
            # event; this already-assembled custom widget keeps its heading.
            self.preview_heading(False)
            if self.back_action:self.back_action();return 'stay'
            self.close();return 'back'
        if action != 'select' or revision != self.native_revision or not 0 <= index < len(self.native_rows):return 'stay'
        self.native_rows[index]['action']()
        return 'back' if self.native_mode == 'close' else 'stay'


def open_menu(data, firmware, restart):
    import jellyfin_server_menu
    try:menu = ChannelNumberMenu(data, firmware, restart)
    except (OSError, ValueError, KeyError):return False
    jellyfin_server_menu._menu = menu
    return True
