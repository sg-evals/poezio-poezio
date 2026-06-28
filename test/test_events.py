import asyncio
from pytest import fixture
from poezio.events import EventHandler

@fixture(scope="function")
def eh():
    return EventHandler()


def test_no_trigger(eh):
    # No handlers registered
    assert eh.trigger('muc_ban') is None

    # Event does not exist
    assert eh.trigger('toto_toto') is None

    # Same for async
    assert asyncio.run(eh.trigger_async('toto_toto')) is None


def test_register_bad_event(eh):
    assert eh.add_event_handler('dfslfsd', lambda x: x) is False


def test_event_trigger(eh):

    cb_result = {'called': False, 'args': [], 'kwargs': {}}
    def cb(*args, **kwargs):
        cb_result['called'] = True
        cb_result['args'] = args
    eh.add_event_handler('muc_join', cb)
    eh.trigger('muc_join', 'toto')

    assert cb_result == {'called': True, 'args': ('toto',), 'kwargs': {}}


def test_event_handler_del(eh):
    cb_result = {'called': False, 'args': [], 'kwargs': {}}
    def cb(*args, **kwargs):
        cb_result['called'] = True
        cb_result['args'] = args
    assert eh.add_event_handler('muc_join', cb)
    eh.del_event_handler('muc_join', cb)
    eh.trigger('muc_join', 'toto')
    assert cb_result == {'called': False, 'args': [], 'kwargs': {}}


def test_event_handler_all(eh):
    cb_result = {'called': False, 'args': [], 'kwargs': {}}
    def cb(*args, **kwargs):
        cb_result['called'] = True
        cb_result['args'] = args
    eh.add_event_handler('muc_join', cb)
    eh.add_event_handler('muc_ban', cb)
    eh.del_event_handler(None, cb)
    eh.trigger('muc_join', 'toto')
    eh.trigger('muc_ban', 'toto')
    assert cb_result == {'called': False, 'args': [], 'kwargs': {}}


def test_trigger_async(eh):
    cb_result = {'called': False, 'args': [], 'kwargs': {}}
    async def cb(*args, **kwargs):
        cb_result['called'] = True
        cb_result['args'] = args
    eh.add_event_handler('muc_join', cb)
    asyncio.run(eh.trigger_async('muc_join', 'toto'))
    assert cb_result == {'called': True, 'args': ('toto',), 'kwargs': {}}


def test_trigger_async_but_sync(eh):
    cb_result = {'called': False, 'args': [], 'kwargs': {}}
    def cb(*args, **kwargs):
        cb_result['called'] = True
        cb_result['args'] = args
    eh.add_event_handler('muc_join', cb)
    asyncio.run(eh.trigger_async('muc_join', 'toto'))
    assert cb_result == {'called': True, 'args': ('toto',), 'kwargs': {}}


def test_handler_priority(eh):
    called = []
    def cb1(*args, **kwargs):
        called.append('cb1')
    def cb2(*args, **kwargs):
        called.append('cb2')
    def cb3(*args, **kwargs):
        called.append('cb3')

    eh.add_event_handler('muc_join', cb3, priority=2)
    eh.add_event_handler('muc_join', cb1, priority=100)
    eh.add_event_handler('muc_join', cb2, priority=50)
    eh.trigger('muc_join', 'toto')
    assert called == ['cb1', 'cb2', 'cb3']
