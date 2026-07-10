"""
Test the config module
"""

import os
import tempfile
from pathlib import Path

import pytest

from dataclasses import dataclass
from poezio import config
from slixmpp import JID


@pytest.fixture(scope="module")
def config_obj():
    file_ = tempfile.NamedTemporaryFile(delete=False)
    conf = config.Config(file_name=Path(file_.name))
    yield conf
    del conf
    os.unlink(file_.name)


@pytest.fixture(scope="function")
def tmpconfig():
    file_ = tempfile.NamedTemporaryFile(delete=False)
    try:
        yield Path(file_.name)
    finally:
        os.unlink(file_.name)


@pytest.fixture(scope="module")
def conf():
    file_ = tempfile.NamedTemporaryFile(delete=False)
    conf = config.Config2(file_name=Path(file_.name))
    try:
        yield conf
    finally:
        del conf
        os.unlink(file_.name)


class TestConfigSimple(object):
    def test_get_set(self, config_obj):
        config_obj.set_and_save('test', value='coucou')
        config_obj.set_and_save('test2', value='true')
        assert config_obj.get('test') == 'coucou'
        assert config_obj.get('test2') == 'true'
        assert config_obj.get('toto') == ''

    def test_file_content(self, config_obj):
        with open(str(config_obj.file_name), 'r') as fd:
            data = fd.read()
        supposed_content = '[Poezio]\ntest = coucou\ntest2 = true\n'
        assert data == supposed_content

    def test_get_types(self, config_obj):

        config_obj.set_and_save('test_int', '99')
        config_obj.set_and_save('test_int_neg', '-1')
        config_obj.set_and_save('test_bool_t', 'true')
        config_obj.set_and_save('test_bool_f', 'false')
        config_obj.set_and_save('test_float', '1.5')

        assert config_obj.get('test_int', default=0) == 99
        assert config_obj.get('test_int_neg', default=0) == -1
        assert config_obj.get('test_bool_t', default=False) == True
        assert config_obj.get('test_bool_f', default=True) == False
        assert config_obj.get('test_float', default=1.0) == 1.5

    def test_remove(self, config_obj):
        with open(str(config_obj.file_name), 'r') as fd:
            data = fd.read()

        supposed_content = ('[Poezio]\ntest = coucou\ntest2 = true\n'
                            'test_int = 99\ntest_int_neg = -1\ntest_bool_t ='
                            ' true\ntest_bool_f = false\ntest_float = 1.5\n')

        assert data == supposed_content

        config_obj.remove_and_save('test_int')
        config_obj.remove_and_save('test_int_neg')
        config_obj.remove_and_save('test_bool_t')
        config_obj.remove_and_save('test_bool_f')
        config_obj.remove_and_save('test_float')

        with open(str(config_obj.file_name), 'r') as fd:
            data = fd.read()

        supposed_content = '[Poezio]\ntest = coucou\ntest2 = true\n'

        assert data == supposed_content


    def test_toggle(self, config_obj):
        config_obj.set_and_save('test2', value='toggle')
        assert config_obj.get('test2') == 'false'
        config_obj.set_and_save('test2', value='toggle')
        assert config_obj.get('test2') == 'true'

    def test_get_set_default(self, config_obj):
        assert config_obj.get('doesnotexist', 'toto@tata') == 'toto@tata'
        assert config_obj.get('doesnotexist2', '1234') == '1234'

class TestConfigSections(object):
    def test_set_section(self, config_obj):
        config_obj.set_and_save('option1', 'test', section='NotPoezio')
        config_obj.set_and_save('option2', 'test2', section='NotPoezio')

        assert config_obj.get('option1', section='NotPoezio') == 'test'
        assert config_obj.get('option2', section='NotPoezio') == 'test2'

    def test_file_content(self, config_obj):
        with open(str(config_obj.file_name), 'r') as fd:
            data = fd.read()
        supposed_content = ('[Poezio]\ntest = coucou\ntest2 = true\n'
                            '[NotPoezio]\noption1 = test\noption2 = test2\n')
        assert data == supposed_content

class TestTabNames(object):
    def test_get_tabname(self, config_obj):
        config_obj.set_and_save('test', value='value.toto@toto.com',
                                section='toto@toto.com')
        config_obj.set_and_save('test2', value='value2@toto.com',
                                section='@toto.com')

        assert config_obj.get_by_tabname('test', JID('toto@toto.com')) == 'value.toto@toto.com'
        assert config_obj.get_by_tabname('test2', JID('toto@toto.com')) == 'value2@toto.com'
        assert config_obj.get_by_tabname('test2', JID('toto@toto.com'), fallback=False) == 'value2@toto.com'
        assert config_obj.get_by_tabname('test2', JID('toto@toto.com'), fallback_server=False) == 'true'
        assert config_obj.get_by_tabname('test_int', JID('toto@toto.com'), fallback=False) == ''


def test_config_roundtrips(tmpconfig: Path):
    @dataclass(slots=True)
    class MySection(config.FixedConfigSection):
        _section_name: str = 'mysection'
        opt1: str = 'coucou'
        opt2: int = 1
        opt3: tuple[str] = ('a', 'b')
        opt4: bool = True

    sect = MySection(_file_name=tmpconfig)
    sect.set_value('opt4', False)
    sect.set_value('opt3', ('f', 'c', 'k', 'a', 'i'))

    cfg = config.load_config(tmpconfig)
    proxy = cfg['mysection']
    sect2 = MySection(_file_name=tmpconfig)
    sect2.from_section(proxy)
    assert not sect2.opt4
    assert sect2.opt3 == ('f', 'c', 'k', 'a', 'i')

    # Check the raw value of the file produced
    with open(str(tmpconfig), 'r') as fd:
        data = fd.read()
    supposed_content = '[mysection]\nopt4 = false\nopt3 = f:c:k:a:i\n'
    assert data == supposed_content

    sect.set_value('opt4', True)

    with open(str(tmpconfig), 'r') as fd:
        data = fd.read()
    supposed_content = '[mysection]\nopt4 = true\nopt3 = f:c:k:a:i\n'
    assert data == supposed_content


def test_config_children(tmpconfig: str):
    @dataclass(slots=True)
    class MySection(config.FixedConfigSection):
        _section_name: str = 'mysection'
        opt1: str = 'coucou'
        opt2: int = 1
        opt3: tuple[str] = ('a', 'b')
        opt4: bool = True

    sect = MySection(_file_name=tmpconfig)
    sect.set_value('opt1', 'toto')

    child = MySection.init_from_parent(sect, section_name="a@b")
    sect.add_tab_config('a@b', child)

    # Check that the child has picked up the value from the parent
    assert child.opt1 == "toto"

    child.set_value('opt2', 12)

    # Check that we can set another value on the child without affecting
    # the parent.
    assert child.opt2 == 12
    assert sect.opt2 == 1

    sect.set_value("opt1", "titi")

    # Check that the value propagates correctly
    assert child.opt1 == "titi"
    assert sect.opt1 == "titi"

    # Check that the file is written correctly
    with open(str(tmpconfig), 'r') as fd:
        data = fd.read()
    supposed_content = '[mysection]\nopt1 = titi\n[a@b]\nopt2 = 12\n'
    assert data == supposed_content

    child.reset_value("opt2")
    assert child.opt2 == 1

    # Check that the file is written correctly
    with open(str(tmpconfig), 'r') as fd:
        data = fd.read()
    supposed_content = '[mysection]\nopt1 = titi\n[a@b]\n'
    assert data == supposed_content


def test_simple_set_get(conf: config.Config2):
    """
    Simple set value test: check that writing errors out when it should
    """
    conf.poezio.set_value("jid", "coucou@coucou")
    conf.poezio.set_value("force_encryption",   False)
    conf.poezio.set_value("self_ping_interval", 10)
    conf.poezio.set_value("information_buffer_popup_on", ('error', 'coucou'))
    conf.bindings.set_value("M", "/exc kick paco")
    with pytest.raises(ValueError):
        conf.poezio.set_value("information_buffer_popup_on", 1)

    assert conf.poezio.jid == "coucou@coucou"
    assert not conf.poezio.force_encryption
    assert conf.poezio.self_ping_interval == 10
    assert conf.poezio.information_buffer_popup_on == ('error', 'coucou')
    assert conf.bindings.get_value("M") == "/exc kick paco"

    # bogus option name
    with pytest.raises(AttributeError):
        conf.poezio.tototototototo
