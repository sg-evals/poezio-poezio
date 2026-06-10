"""
This plugin allows sending message retractions in a room as a moderator.
It requires XEP-0425 to be available on the room.

Command
-------

.. glossary::

    /moderate
        **Usage in a MUC tab:** ``/moderate <message time> [reason]``
"""

from slixmpp.exceptions import IqError, IqTimeout
from poezio.decorators import command_args_parser
from poezio.plugin import BasePlugin
from poezio.core.structs import Completion
from poezio.windows.inputs import Input
from poezio.ui.types import Message
from poezio.tabs import MucTab


DATETIME_FORMAT = '%Y-%m-%dT%H:%M:%S'


class Plugin(BasePlugin):
    """Message Moderation (XEP-0425) plugin"""

    def init(self) -> None:
        self.core.xmpp.register_plugin('xep_0425')

        self.api.add_tab_command(
            MucTab,
            name='moderate',
            handler=self.command_moderate,
            usage='<message time> [reason]',
            help='Moderate a message using its timestamp (using tab complete)',
            short='Moderate a message using its timestamp',
            completion=self.completion_moderate,
        )

    def completion_moderate(self, the_input: Input) -> Completion | None:
        """Datetime completion"""
        if the_input.get_argument_position() != 1:
            return None

        all_messages = self.api.get_conversation_messages()[:-100:-1]
        filtered_messages = filter(
            lambda m: isinstance(m, Message) and m.nickname and m.stanza_id,
            all_messages,
        )
        messages = list(map(lambda m: m.time.strftime(DATETIME_FORMAT), filtered_messages))

        if not messages:
            return None

        return Completion(the_input.auto_completion, messages, '')

    @command_args_parser.quoted(1, 1)
    async def command_moderate(self, args: list[str]) -> None:
        """Moderate a message in a chatroom"""
        if not args:
            return
        time, *reason_list = args
        reason = ' '.join(reason_list)

        found_msg = self.api.find_message(time, DATETIME_FORMAT)
        if not found_msg:
            self.api.information(
                f'Moderated message with timestamp “{time}” not found.',
                'Error',
            )
            return

        id_ = found_msg.stanza_id
        if id_ is None:
            self.api.information(
                f'Moderated message with timestamp “{time}” '
                'found but contained no “{urn:xmpp:sid:0}stanza-id” identifier.',
                'Error',
            )
            return

        # For logging
        nickname = found_msg.nickname
        namespace = self.core.xmpp.plugin['xep_0425'].namespace

        tab = self.api.current_tab()
        if not isinstance(tab, MucTab):
            return
        jid = tab.jid
        try:
            await self.core.xmpp.plugin['xep_0425'].moderate(jid, id_, reason)
        except IqError as exn:
            if exn.iq['error']['text']:
                text = f"\n{exn.iq['error']['text']}"
            else:
                text = ''

            if exn.iq['error']['condition'] == 'service-unavailable':
                self.api.information(
                    f'Room “{jid}” doesn\'t support “{namespace}”.{text}',
                    'Error',
                )
            elif exn.iq['error']['condition'] == 'item-not-found':
                self.api.information(
                    f'Room “{jid}”: Message to moderate not found.{text}',
                    'Error',
                )
            elif exn.iq['error']['condition'] == 'forbidden':
                self.api.information(
                    f'Room “{jid}”: Message moderation forbidden.{text}',
                    'Error',
                )

            return
        except IqTimeout:
            self.api.information(f'Received no reply querying “{jid}”…', 'Error')
            return

        self.api.information(
            f'Room “{jid}”: message from: “{nickname}” at “{time}” successfully retracted.',
            'Info',
        )
