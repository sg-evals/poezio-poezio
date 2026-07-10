"""
Defines the global config instance, used to get or set (and save) values
from/to the config file.

This module has the particularity that some imports and global variables
are delayed because it would mean doing an incomplete setup of the python
loggers.

TODO: get http://bugs.python.org/issue1410680 fixed, one day, in order
to remove our ugly custom I/O methods.
"""

import logging
import logging.config
import os
import sys

from configparser import RawConfigParser, NoOptionError, NoSectionError, SectionProxy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Union, cast, Any, TypedDict, TypeVar, Generic, final, Type

from poezio import xdg
from slixmpp import JID, InvalidJID

log = logging.getLogger(__name__)  # type: logging.Logger

ConfigValue = Union[str, int, float, bool]

ConfigDict = Dict[str, Dict[str, ConfigValue]]

USE_DEFAULT_SECTION = '__DEFAULT SECTION PLACEHOLDER__'

T = TypeVar('T', bound='PoezioTabSection')


@dataclass(slots=True)
class ConfigSection(Generic[T]):
    """
    A generic config section.

    TODO: move _tab_configs to the more specific PoezioConfig?
    """
    _tab_configs: dict[str, T] = field(init=False)
    # Filename: path to the config file, which will be used in i/o operations
    _file_name: Path | None
    # Name of the section: mandatory
    _section_name: str
    # Optional parent config
    _parent: T | None = None

    def __post_init__(self):
        self._tab_configs = {}

    def as_list(self) -> list[tuple[str, str]]:
        """Return all the config options of this section, as a list of string
        tuples"""
        raise NotImplementedError()

    def from_section(self, section: SectionProxy) -> list[str]:
        """Initialize the class from a configparser section"""
        raise NotImplementedError()

    @final
    def by_tabname(self: T, tabname: str) -> T:
        """Return a tab-specific config"""
        return self._tab_configs.get(tabname, self)

    @final
    def tabnames(self) -> list[str]:
        return list(self._tab_configs.keys())

    @final
    def add_tab_config(self: T, tabname: str, section: T) -> None:
        """Add a tab-specific config to the internal list"""
        self._tab_configs[tabname] = section
        section._parent = self


@final
@dataclass(slots=True)
class VariableConfigSection(ConfigSection):
    """
    Describes a variable config section.

    This config section can only contain string values, and the schema
    is not fixed, so any key can be set.

    It has therefore a specific interface to manipulate values.
    """
    items: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.items = {}

    def as_list(self) -> list[tuple[str, str]]:
        return list(self.items.items())

    def from_section(self, section: SectionProxy) -> list[str]:
        self.items = dict(section)
        return []

    def get_value(self, option: str) -> str | None:
        return self.items.get(option)

    def set_value(self, option: str, value: str, write: bool = True) -> None:
        self.items[option] = value
        if write:
            write_in_file(self._file_name, self._section_name, option, value)

    def del_value(self, option: str) -> None:
        self.items.pop(option, None)


@dataclass(slots=True)
class FixedConfigSection(ConfigSection):
    # When setting an attribute on the root config, the overridden attribute
    # is used in the children to avoid changing the values specifically set
    # in the children classes.
    _overridden: set[str] = field(init=False)

    def __post_init__(self):
        super().__post_init__()
        self._overridden = set()

    def is_overridden(self, option: str) -> bool:
        return option in self._overridden

    def as_list(self) -> list[tuple[str, str]]:
        return [
            (name, str(getattr(self, name)))
            for name in self._overridden
        ]

    @classmethod
    def init_from_parent(cls: Type[T], parent: T, section_name: str) -> T:
        # We need replace() and not asdict() because the objects have cycles
        # and asdict() goes depth-first before providing anything to the
        # dict_factory that can be provided.
        instance = replace(
            parent,
            _section_name=section_name,
            _parent=parent,
        )
        return instance

    def from_section(self, section: SectionProxy) -> list[str]:
        """
        Initialize the values for each attribute with the proper type, thanks
        to the type of the default values.
        """
        errors = []
        overridden = set()
        for option, value in section.items():
            try:
                current = getattr(self, option)
            except AttributeError:
                errors.append(
                    f'[{section.name}]: Unknown option "{option}"'
                )
                continue
            match current:
                case bool():
                    converted = section.getboolean(option)
                case int():
                    converted = section.getint(option)
                case float():
                    converted = section.gefloat(option)
                case str():
                    converted = value
                case tuple():
                    converted = tuple(i for i in value.split(':') if i)
            overridden.add(option)
            setattr(self, option, converted)
        self._overridden = overridden
        return errors

    def set_value(self, option: str, value: Any, write: bool = True) -> None:
        try:
            current_value = getattr(self, option)
        except AttributeError:
            raise ValueError(f'Config option {option} does not exist.')
        # Special case for boolean toggle
        if value == 'toggle' and isinstance(current_value, bool):
            value = not current_value
        elif type(value) is not type(current_value):
            raise ValueError(f'Config option {option} does not have this type')
        setattr(self, option, value)
        if write:
            match current_value:
                case float():
                    converted = str(value)
                case int():
                    # int() catches booleans too, and we want those lowercased
                    converted = str(value).lower()
                case str():
                    converted = value
                case tuple():
                    converted = ':'.join(value)
            write_in_file(self._file_name, self._section_name, option, converted)
        self._overridden.add(option)

        for config in self._tab_configs.values():
            if config.is_overridden(option):
                continue
            config.set_value(option, value, write=False)

    def reset_value(self, option: str, write: bool = True) -> None:
        val = None
        if self._parent:
            try:
                val = getattr(self._parent, option)
            except AttributeError:
                pass
        if val is None:
            bare_obj = self.__class__(_section_name=self._section_name)
            val = getattr(bare_obj, option)
        setattr(self, option, val)
        if option in self._overridden:
            self._overridden.remove(option)
        if write:
            remove_in_file(self._file_name, self._section_name, option)
        for config in self._tab_configs.values():
            if config.is_overridden(option):
                continue
            setattr(config, option, val)


@dataclass(slots=True)
class VarSection(FixedConfigSection):
    """Config section for the variable parts"""
    _section_name: str = 'var'

    def __post_init__(self):
        super().__post_init__()

    info_win_height: int = 2
    folded_roster_groups: tuple[str, ...] = tuple()


@dataclass(slots=True)
class PoezioSection(FixedConfigSection):
    """Main poezio config section"""
    _section_name: str = 'Poezio'

    def __post_init__(self):
        super().__post_init__()

    ack_message_receipts: bool = True
    add_space_after_completion: bool = True
    after_completion: str = ','
    alternative_nickname: str = ''
    auto_reconnect: bool = True
    autocolor_tab_names: bool = False
    autorejoin_delay: int = 5
    autorejoin: bool = False
    beep_on: tuple[str, ...] = ('highlight', 'private', 'invite', 'disconnect')
    ca_cert_path: str = ''
    certificate: str = ''
    certfile: str = ''
    ciphers: str = 'HIGH+kEDH:HIGH+kEECDH:HIGH:!PSK:!SRP:!3DES:!aNULL'
    connection_check_interval: int = 300
    connection_timeout_delay: int = 30
    create_gaps: bool = False
    custom_host: str = ''
    custom_port: str = ''
    default_nick: str = ''
    default_muc_service: str = ''
    device_id: str = ''
    nick_color_aliases: bool = True
    display_activity_notifications: bool = False
    display_gaming_notifications: bool = False
    display_mood_notifications: bool = False
    display_tune_notifications: bool = False
    display_user_color_in_join_part: bool = True
    enable_avatars: bool = True
    enable_carbons: bool = True
    enable_reactions: bool = True
    enable_css_parsing: bool = True
    enable_user_activity: bool = True
    enable_user_gaming: bool = True
    enable_user_mood: bool = True
    enable_user_nick: bool = True
    enable_user_tune: bool = True
    enable_vertical_tab_list: bool = True
    enable_xhtml_im: bool = True
    enable_smacks: bool = False
    eval_password: str = ''
    exec_remote: bool = False
    extract_inline_images: bool = True
    filter_info_messages: str = ''
    force_encryption: bool = True
    go_to_previous_tab_on_alt_number: bool = False
    group_corrections: bool = True
    hide_exit_join: int = -1
    hide_status_change: int = 120
    hide_user_list: bool = False
    highlight_on: str = ''
    ignore_certificate: bool = False
    ignore_private: bool = False
    image_use_half_blocks: bool = False
    information_buffer_popup_on: tuple[str, ...] = ('error', 'roster', 'warning', 'help', 'info')
    information_buffer_type_filter: str = ''
    jid: str = ''
    keyfile: str = ''
    lang: str = 'en'
    lazy_resize: bool = True
    log_dir: str = ''
    log_errors: bool = True
    mam_sync: bool = True
    mam_sync_limit: int = 2000
    max_lines_in_memory: int = 2048
    max_messages_in_memory: int = 2048
    max_nick_length: int = 25
    muc_history_length: int = 50
    notify_messages: bool = True
    open_all_bookmarks: bool = False
    password: str = ''
    plugins_autoload: str = ''
    plugins_conf_dir: str = ''
    plugins_dir: str = ''
    popup_time: int = 4
    private_auto_response: str = ''
    remote_fifo_path: str = './'
    request_message_receipts: bool = True
    rooms: str = ''
    roster_group_sort: str = 'name'
    roster_show_offline: bool = False
    roster_sort: str = 'jid:show'
    save_status: bool = True
    self_ping_interval: int = 600
    self_ping_timeout: int = 60
    send_chat_states: bool = True
    send_initial_presence: bool = True
    send_os_info: bool = True
    send_poezio_info: bool = True
    send_time: bool = True
    separate_history: bool = False
    server: str = 'anon.jeproteste.info'
    show_composing_tabs: str = 'direct'
    show_inactive_tabs: bool = True
    show_jid_in_conversations: bool = True
    show_muc_jid: bool = False
    show_roster_jids: bool = True
    show_roster_subscriptions: str = ''
    show_s2s_errors: bool = True
    show_tab_names: bool = False
    show_tab_numbers: bool = True
    show_timestamps: bool = True
    show_useless_separator: bool = True
    status: str = ''
    status_message: str = ''
    synchronise_open_rooms: bool = True
    theme: str = 'default'
    themes_dir: str = ''
    tmp_image_dir: str = ''
    unique_prefix_tab_names: bool = False
    use_bookmarks_method: str = ''
    use_log: bool = True
    use_remote_bookmarks: bool = True
    user_list_sort: str = 'desc'
    use_tab_nicks: bool = True
    tls_verify_cert: bool = True
    vertical_tab_list_size: int = 20
    vertical_tab_list_sort: str = 'desc'
    whitespace_interval: int = 300
    words: tuple[str, ...] = ('poezio',)


class PoezioTabSection(PoezioSection):
    """A tab-specific section"""

    def __post_init__(self):
        super().__post_init__()
        self.password = ''

    # E2EE
    encryption: str = ''
    # Not necessary as the poezio config already has a password, but this one
    # is for MUCs instead, so redefine it to make it clearer.
    password: str = ''


DEFAULT_CONFIG: ConfigDict = {
    'Poezio': {
        'ack_message_receipts': True,
        'add_space_after_completion': True,
        'after_completion': ',',
        'alternative_nickname': '',
        'auto_reconnect': True,
        'autocolor_tab_names': False,
        'autorejoin_delay': '5',
        'autorejoin': False,
        'beep_on': 'highlight private invite disconnect',
        'ca_cert_path': '',
        'certificate': '',
        'certfile': '',
        'ciphers': 'HIGH+kEDH:HIGH+kEECDH:HIGH:!PSK:!SRP:!3DES:!aNULL',
        'connection_check_interval': 300,
        'connection_timeout_delay': 30,
        'create_gaps': False,
        'custom_host': '',
        'custom_port': '',
        'default_nick': '',
        'default_muc_service': '',
        'device_id': '',
        'nick_color_aliases': True,
        'display_activity_notifications': False,
        'display_gaming_notifications': False,
        'display_mood_notifications': False,
        'display_tune_notifications': False,
        'display_user_color_in_join_part': True,
        'enable_avatars': True,
        'enable_carbons': True,
        'enable_reactions': True,
        'enable_css_parsing': True,
        'enable_user_activity': True,
        'enable_user_gaming': True,
        'enable_user_mood': True,
        'enable_user_nick': True,
        'enable_user_tune': True,
        'enable_vertical_tab_list': True,
        'enable_xhtml_im': True,
        'enable_smacks': False,
        'eval_password': '',
        'exec_remote': False,
        'extract_inline_images': True,
        'filter_info_messages': '',
        'force_encryption': True,
        'go_to_previous_tab_on_alt_number': False,
        'group_corrections': True,
        'hide_exit_join': -1,
        'hide_status_change': 120,
        'hide_user_list': False,
        'highlight_on': '',
        'ignore_certificate': False,
        'ignore_private': False,
        'image_use_half_blocks': False,
        'information_buffer_popup_on': 'error roster warning help info',
        'information_buffer_type_filter': '',
        'jid': '',
        'keyfile': '',
        'lang': 'en',
        'lazy_resize': True,
        'log_dir': '',
        'log_errors': True,
        'mam_sync': True,
        'mam_sync_limit': 2000,
        'max_lines_in_memory': 2048,
        'max_messages_in_memory': 2048,
        'max_nick_length': 25,
        'muc_history_length': 50,
        'notify_messages': True,
        'open_all_bookmarks': False,
        'password': '',
        'plugins_autoload': '',
        'plugins_conf_dir': '',
        'plugins_dir': '',
        'popup_time': 4,
        'private_auto_response': '',
        'remote_fifo_path': './',
        'request_message_receipts': True,
        'rooms': '',
        'roster_group_sort': 'name',
        'roster_show_offline': False,
        'roster_sort': 'jid:show',
        'save_status': True,
        'self_ping_interval': 600,
        'self_ping_timeout': 60,
        'send_chat_states': True,
        'send_initial_presence': True,
        'send_os_info': True,
        'send_poezio_info': True,
        'send_time': True,
        'separate_history': False,
        'server': 'anon.jeproteste.info',
        'show_composing_tabs': 'direct',
        'show_inactive_tabs': True,
        'show_jid_in_conversations': True,
        'show_muc_jid': False,
        'show_roster_jids': True,
        'show_roster_subscriptions': '',
        'show_s2s_errors': True,
        'show_tab_names': False,
        'show_tab_numbers': True,
        'show_timestamps': True,
        'show_useless_separator': True,
        'status': '',
        'status_message': '',
        'synchronise_open_rooms': True,
        'theme': 'default',
        'themes_dir': '',
        'tmp_image_dir': '',
        'unique_prefix_tab_names': False,
        'use_bookmarks_method': '',
        'use_log': True,
        'use_remote_bookmarks': True,
        'user_list_sort': 'desc',
        'use_tab_nicks': True,
        'tls_verify_cert': True,
        'vertical_tab_list_size': 20,
        'vertical_tab_list_sort': 'desc',
        'whitespace_interval': 300,
        'words': ''
    },
    'bindings': {
        'M-i': '^I'
    },
    'var': {
        'folded_roster_groups': '',
        'info_win_height': 2
    },
    'muc_colors': {}
}


class PoezioConfigParser(RawConfigParser):
    def optionxform(self, value: Any) -> str:
        return str(value)


def load_config(file_name: Path) -> PoezioConfigParser:
    parser = PoezioConfigParser()
    parser.read(file_name, encoding='utf-8')
    return parser


class Config2:
    """Config objects holder"""
    poezio: PoezioSection
    var: VarSection
    bindings: VariableConfigSection
    muc_colors: VariableConfigSection
    _file_name: Path | None = None
    official_sections = ('Poezio', 'var', 'bindings', 'muc_colors')

    def __init__(self, file_name: Path | None = None) -> None:
        if file_name:
            self._file_name = Path(file_name.resolve())
        self.poezio = PoezioSection(_file_name=self._file_name)
        self.var = VarSection(_file_name=self._file_name)
        self.bindings = VariableConfigSection(
            _file_name=self._file_name,
            _section_name='bindings',
        )
        self.muc_colors = VariableConfigSection(
            _file_name=self._file_name,
            _section_name='muc_colors',
        )
        if file_name:
            self.load()

    def load(self, file_name: Path | None = None):
        if file_name:
            self._file_name = file_name.resolve()
        if self._file_name is not None:
            cfg = load_config(self._file_name)
        else:
            cfg = None
        errors = []
        if cfg:
            for section, obj in (
                    ('Poezio', self.poezio), ('var', self.var),
                    ('bindings', self.bindings), ('muc_colors', self.muc_colors)
            ):
                if cfg.has_section(section):
                    errors.extend(obj.from_section(cfg[section]))
            for section in cfg.sections():
                if section in self.official_sections:
                    continue
                section_conf = PoezioTabSection.init_from_parent(
                    parent=self.poezio,
                    section_name=section,
                )
                section_conf.from_section(cfg[section])
                self.poezio.add_tab_config(section, section_conf)

    def to_dict(self) -> dict[str, list[tuple[str, str]]]:
        return_dict = {}
        return_dict['Poezio'] = self.poezio.as_list()
        return_dict['var'] = self.var.as_list()
        return_dict['bindings'] = self.bindings.as_list()
        return_dict['muc_colors'] = self.muc_colors.as_list()
        for tabname in self.poezio.tabnames():
            return_dict[tabname] = self.poezio.by_tabname(tabname).as_list()
        return return_dict


config2 = Config2(Path('1.cfg'))


class Config:
    """
    load/save the config to a file
    """

    configparser: PoezioConfigParser
    file_name: Path
    default: ConfigDict
    default_section: str = 'Poezio'

    def __init__(self, file_name: Path, default: ConfigDict | None = None) -> None:
        self.configparser = PoezioConfigParser()
        # This resolve() call is needed to make sure we follow symlinks if they
        # exist, instead of replacing the symlink with a new file on write.
        self.file_name = file_name.resolve()
        self.read_file()
        self.default = default or {}

    def optionxform(self, value: int | float | str | None) -> str:
        return str(value)

    def read_file(self) -> None:
        self.configparser.read(self.file_name, encoding='utf-8')
        # Check config integrity and fix it if it’s wrong
        # only when the object is the main config
        if self.__class__ is Config:
            for section in ('bindings', 'var'):
                if not self.has_section(section):
                    self.add_section(section)

    def get(self,
            option: str,
            default: Optional[ConfigValue] = None,
            section: str = USE_DEFAULT_SECTION) -> Any:
        """
        get a value from the config but return
        a default value if it is not found
        The type of default defines the type
        returned
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        if default is None:
            default = self.default.get(section, {}).get(option, '')

        res: Optional[ConfigValue]
        try:
            if isinstance(default, bool):
                res = self.configparser.getboolean(section, option)
            elif isinstance(default, int):
                res = self.configparser.getint(section, option)
            elif isinstance(default, float):
                res = self.configparser.getfloat(section, option)
            else:
                res = self.configparser.get(section, option)
        except (NoOptionError, NoSectionError, ValueError, AttributeError):
            return default

        if res is None:
            return default
        return res

    def _get_default(self, option: str, section: str) -> Any:
        if self.default:
            return self.default.get(section, {}).get(option)
        else:
            return ''

    def sections(self) -> list[str]:
        return self.configparser.sections()

    def options(self, section: str = '') -> list[str]:
        return self.configparser.options(section)

    def has_option(self, section: str, option: str) -> bool:
        return self.configparser.has_option(section, option)

    def has_section(self, section: str) -> bool:
        return self.configparser.has_section(section)

    def add_section(self, section: str) -> None:
        return self.configparser.add_section(section)

    def remove_section(self, section: str) -> bool:
        return self.configparser.remove_section(section)

    def get_by_tabname(self,
                       option: str,
                       tabname: JID,
                       fallback: bool = True,
                       fallback_server: bool = True,
                       default: str | int | float = ''):
        """
        Try to get the value for the option. First we look in
        a section named `tabname`, if the option is not present
        in the section, we search for the global option if fallback is
        True. And we return `default` as a fallback as a last resort.
        """
        if self.default and (not default) and fallback:
            default = self.default.get(self.default_section, {}).get(option, '')
        if tabname in self.sections():
            if option in self.options(str(tabname)):
                # We go the tab-specific option
                return self.get(option, default, tabname.full)
        if fallback_server:
            return self.get_by_servname(tabname, option, default, fallback)
        if fallback:
            # We fallback to the global option
            return self.get(option, default)
        return default

    def get_by_servname(self, jid: str | JID, option: str, default: str | int | float,
                        fallback: bool = True):
        """
        Try to get the value of an option for a server
        """
        try:
            server = JID(jid).server
        except InvalidJID:
            server = ''
        if server:
            server = '@' + server
            if server in self.sections() and option in self.options(server):
                return self.get(option, default, server)
        if fallback:
            return self.get(option, default)
        return default

    def getstr(self, option: str, section: str = USE_DEFAULT_SECTION) -> str:
        """
        get a value and returns it as a string
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        try:
            return self.configparser.get(section, option)
        except (NoOptionError, NoSectionError, ValueError, AttributeError):
            return cast(str, self._get_default(option, section))

    def getint(self, option: str, section: str = USE_DEFAULT_SECTION) -> int:
        """
        get a value and returns it as an int
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        try:
            return self.configparser.getint(section, option)
        except (NoOptionError, NoSectionError, ValueError, AttributeError):
            return cast(int, self._get_default(option, section))

    def getfloat(self, option: str, section: str = USE_DEFAULT_SECTION) -> float:
        """
        get a value and returns it as a float
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        try:
            return self.configparser.getfloat(section, option)
        except (NoOptionError, NoSectionError, ValueError, AttributeError):
            return cast(float, self._get_default(option, section))

    def getbool(self, option: str, section: str = USE_DEFAULT_SECTION) -> bool:
        """
        get a value and returns it as a boolean
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        try:
            return self.configparser.getboolean(section, option)
        except (NoOptionError, NoSectionError, ValueError, AttributeError):
            return cast(bool, self._get_default(option, section))

    def getlist(self, option: str, section: str = USE_DEFAULT_SECTION) -> list[str]:
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        return self.getstr(option, section).split(':')

    def set_and_save(self, option: str, value: ConfigValue,
                     section: str = USE_DEFAULT_SECTION) -> tuple[str, str]:
        """
        set the value in the configuration then save it
        to the file
        """
        # Special case for a 'toggle' value. We take the current value
        # and set the opposite. Warning if the no current value exists
        # or it is not a bool.
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        if isinstance(value, str) and value == "toggle":
            current = self.getbool(option, section)
            if isinstance(current, bool):
                value = str(not current).lower()
            else:
                if current.lower() == "false":
                    value = "true"
                elif current.lower() == "true":
                    value = "false"
                else:
                    return (
                        'Could not toggle option: %s.'
                        ' Current value is %s.' % (option, current or "empty"),
                        'Warning')
        value = str(value)
        if self.has_section(section):
            self.configparser.set(section, option, value)
        else:
            self.add_section(section)
            self.configparser.set(section, option, value)
        if not write_in_file(self.file_name, section, option, value):
            return ('Unable to write in the config file', 'Error')
        if isinstance(option, str) and 'password' in option and 'eval_password' not in option:
            value = '********'
        return ("%s=%s" % (option, value), 'Info')

    def remove_and_save(self, option: str,
                        section: str = USE_DEFAULT_SECTION) -> tuple[str, str]:
        """
        Remove an option and then save it the config file
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        if self.has_section(section):
            self.configparser.remove_option(section, option)
        if not remove_in_file(self.file_name, section, option):
            return ('Unable to save the config file', 'Error')
        return ('Option %s deleted' % option, 'Info')

    def silent_set(self, option: str, value: ConfigValue,
                   section: str = USE_DEFAULT_SECTION) -> bool:
        """
        Set a value, save, and return True on success and False on failure
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        if self.has_section(section):
            self.configparser.set(section, option, str(value))
        else:
            self.add_section(section)
            self.configparser.set(section, option, str(value))
        return write_in_file(self.file_name, section, option, str(value))

    def set(self, option: str, value: ConfigValue,
            section: str = USE_DEFAULT_SECTION) -> None:
        """
        Set the value of an option temporarily
        """
        if section == USE_DEFAULT_SECTION:
            section = self.default_section
        try:
            self.configparser.set(section, option, str(value))
        except NoSectionError:
            pass

    def to_dict(self) -> dict[str, dict[str, ConfigValue | None]]:
        """
        Returns a dict of the form {section: {option: value, option: value}, …}
        """
        res: dict[str, dict[str, ConfigValue | None]] = {}
        for section in self.sections():
            res[section] = {}
            for option in self.options(section):
                res[section][option] = self.get(option, "", section)
        return res


def write_in_file(file_name: Path, section: str, option: str,
                  value: ConfigValue) -> bool:
    """
    Our own way to save write the value in the file
    Just find the right section, and then find the
    right option, and edit it.
    """
    result = parse_file(file_name)
    if not result:
        return False
    else:
        sections, result_lines = result

    if section not in sections:
        result_lines.append('[%s]' % section)
        result_lines.append('%s = %s' % (option, value))
    else:
        begin, end = sections[section]
        pos = find_line(result_lines, begin, end, option)

        if pos == -1:
            result_lines.insert(end, '%s = %s' % (option, value))
        else:
            result_lines[pos] = '%s = %s' % (option, value)

    return write_entire_file(file_name, result_lines)


def remove_in_file(file_name: Path, section: str, option: str) -> bool:
    """
    Our own way to remove an option from the file.
    """
    result = parse_file(file_name)
    if not result:
        return False
    else:
        sections, result_lines = result

    if section not in sections:
        log.error(
            'Tried to remove the option %s from a non-'
            'existing section (%s)', option, section)
        return True
    else:
        begin, end = sections[section]
        pos = find_line(result_lines, begin, end, option)

        if pos == -1:
            log.error(
                'Tried to remove a non-existing option %s'
                ' from section %s', option, section)
            return True
        else:
            del result_lines[pos]

    return write_entire_file(file_name, result_lines)


def write_entire_file(file_name: Path, lines: list[str]) -> bool:
    """
    Write the config file, write to a temporary file
    before copying it to the final destination
    """
    try:
        filename = file_name.parent / f'.{file_name.name}.tmp'
        with os.fdopen(
                os.open(filename, os.O_WRONLY | os.O_CREAT, 0o600),
                'w',
                encoding='utf-8') as fd:
            for line in lines:
                fd.write('%s\n' % line)
        filename.replace(file_name)
    except Exception:
        success = False
        log.exception('Unable to save the config file.')
    else:
        success = True
    return success


def parse_file(file_name: Path) -> tuple[dict[str, list[int]], list[str]] | None:
    """
    Parse the config file and return the list of sections with
    their start and end positions, and the lines in the file.

    Duplicate sections are preserved but ignored for the parsing.

    Returns an empty tuple if reading fails
    """
    if file_ok(file_name):
        try:
            with file_name.open('r', encoding='utf-8') as df:
                lines_before: List[str] = [line.strip() for line in df]
        except OSError:
            log.exception(
                'Unable to read the config file %s',
                file_name,
            )
            return None
    else:
        lines_before = []

    sections: Dict[str, List[int]] = {}
    duplicate_section = False
    current_section = ''
    current_line = 0

    for line in lines_before:
        if line.startswith('['):
            if not duplicate_section and current_section:
                sections[current_section][1] = current_line

            duplicate_section = False
            current_section = line[1:-1]

            if current_section in sections:
                log.error('Error while reading the configuration file,'
                          ' skipping until next section')
                duplicate_section = True
            else:
                sections[current_section] = [current_line, current_line]

        current_line += 1
    if not duplicate_section and current_section:
        sections[current_section][1] = current_line

    return (sections, lines_before)


def find_line(lines: List[str], start: int, end: int, option: str) -> int:
    """
    Get the number of the line containing the option in the
    relevant part of the config file.

    Returns -1 if the option isn’t found
    """
    current = start
    for line in lines[start:end]:
        if (line.startswith('%s ' % option)
                or line.startswith('%s=' % option)):
            return current
        current += 1
    return -1


def file_ok(filepath: Path) -> bool:
    """
    Returns True if the file exists and is readable and writable,
    False otherwise.
    """
    val = filepath.exists()
    val &= os.access(filepath, os.R_OK | os.W_OK)
    return bool(val)


def get_image_cache() -> Optional[Path]:
    if not config.poezio.extract_inline_images:
        return None
    tmp_dir = config.poezio.tmp_image_dir
    if tmp_dir:
        return Path(tmp_dir)
    return xdg.CACHE_HOME / 'images'


def check_config() -> None:
    """
    Check the config file and print results
    """
    class ResultDict(TypedDict):
        missing: list[str]
        changed: list[tuple[str, Any, Any]]

    result: ResultDict = {'missing': [], 'changed': []}
    for option in DEFAULT_CONFIG['Poezio']:
        value = config.get(option)
        if value != DEFAULT_CONFIG['Poezio'][option]:
            result['changed'].append((option, value,
                                      DEFAULT_CONFIG['Poezio'][option]))
        else:
            value = config.get(option, default='')
            upper = value.upper()
            default = str(DEFAULT_CONFIG['Poezio'][option]).upper()
            if upper != default:
                result['missing'].append(option)

    result['changed'].sort(key=lambda x: x[0])
    result['missing'].sort()
    if result['changed']:
        print(
            '\033[1mOptions changed from the default configuration:\033[0m\n')
        for option, new_value, default in result['changed']:
            print(
                '    \033[1m%s\033[0m = \033[33m%s\033[0m (default: \033[32m%s\033[0m)'
                % (option, new_value, default))

    if result['missing']:
        print('\n\033[1mMissing options:\033[0m (the defaults are used)\n')
        for option in result['missing']:
            print('    \033[31m%s\033[0m' % option)


def create_global_config(filename: Path) -> None:
    "Create the global config object, or crash"
    try:
        global config
        config = Config(filename, DEFAULT_CONFIG)
    except Exception:
        import traceback
        sys.stderr.write('Poezio was unable to read or'
                         ' parse the config file.\n')
        traceback.print_exc(limit=0)
        sys.exit(1)


def setup_logging(debug_file: str = '') -> None:
    "Change the logging config according to the cmdline options and config"
    global LOG_DIR
    LOG_DIR = config.poezio.log_dir
    LOG_DIR = Path(LOG_DIR).expanduser() if LOG_DIR else xdg.DATA_HOME / 'logs'
    from copy import deepcopy
    logging_config = deepcopy(LOGGING_CONFIG)
    if config.poezio.log_errors:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            # We can’t really log any error here, because logging isn’t setup yet.
            pass
        else:
            logging_config['root']['handlers'].append('error')
            logging_config['handlers']['error'] = {
                'level': 'ERROR',
                'class': 'logging.FileHandler',
                'filename': str(LOG_DIR / 'errors.log'),
                'formatter': 'simple',
            }
            logging.disable(logging.WARNING)

    if debug_file:
        logging_config['root']['handlers'].append('debug')
        logging_config['handlers']['debug'] = {
            'level': 'DEBUG',
            'class': 'logging.FileHandler',
            'filename': debug_file,
            'formatter': 'simple',
        }
        logging.disable(logging.NOTSET)

    if logging_config['root']['handlers']:
        logging.config.dictConfig(cast(dict[str, Any], logging_config))
    else:
        logging.disable(logging.ERROR)
        logging.basicConfig(level=logging.CRITICAL)


class RootConfig(TypedDict):
    handlers: list[str]
    propagate: bool
    level: str


class LoggingConfig(TypedDict):
    version: int
    disable_existing_loggers: bool
    formatters: dict[str, dict[str, str]]
    handlers: dict[str, dict[str, str]]
    root: RootConfig


LOGGING_CONFIG: LoggingConfig = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {
            'format': '%(asctime)s %(levelname)s:%(module)s:%(message)s'
        }
    },
    'handlers': {},
    'root': {
        'handlers': [],
        'propagate': True,
        'level': 'DEBUG',
    }
}

# Global config object. Is setup for real in poezio.py
# config = Config(Path('/dev/null'))
config = config2

# the global log dir
LOG_DIR = Path()
