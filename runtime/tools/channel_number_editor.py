"""Channel-number editor state, independent of native screen navigation.

The host controller supplies the original Settings list/keyboard views. No
Back/Select replay, screen replacement, native channel Save or renumbering
exists here. Activation requires an explicit adapter-readiness check from
the caller; saved default/custom lists always retain the canonical UUIDs.
"""
from copy import deepcopy
import channel_numbers as numbers


class ChannelNumberEditor:
    def __init__(self, data, entries, activation_ready=lambda: False):
        self.data = data
        self.entries = deepcopy(list(entries))
        self.baseline = numbers.Crosswalk(self.entries)
        self.draft = numbers.read(data)
        self.activation_ready = activation_ready

    def custom(self):
        value = {**self.draft, 'mode': 'custom'}
        return numbers.Crosswalk(self.entries, value)

    def rows(self, offset=0, limit=200):
        return self.custom().page(self.baseline.by_id, offset, limit)

    def set_number(self, identity, value, swap=False):
        identity = numbers.channel_id(identity);value = numbers.number(value)
        current = self.custom()
        if identity not in current.by_id:
            raise ValueError('This channel is no longer in the original lineup.')
        proposed = deepcopy(self.draft)
        occupied = current.by_display.get(value)
        if occupied and occupied.id != identity:
            if not swap:
                raise ValueError('Channel number ' + numbers.label(value) + ' is already in use.')
            proposed['overrides'][occupied.id] = current.by_id[identity].display_number
        proposed['overrides'][identity] = value
        numbers.Crosswalk(self.entries, {**proposed, 'mode': 'custom'})
        self.draft = proposed

    def use_default(self):
        self.draft['mode'] = 'default'

    def use_custom(self):
        if not self.activation_ready():
            raise RuntimeError('The channel-number adapter has not passed its native validation.')
        self.custom()
        self.draft['mode'] = 'custom'

    def reset(self):
        self.draft = numbers.preferences()

    def save(self):
        if self.draft['mode'] == 'custom' and not self.activation_ready():
            raise RuntimeError('The channel-number adapter has not passed its native validation.')
        if self.draft['mode'] == 'custom':self.custom()
        return numbers.save(self.data, self.draft, self.entries)
