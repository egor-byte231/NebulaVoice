"""Regression tests for deleted call command messages."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

# Isolate the sender from the other bot features and Telegram credentials.
class TelegramBadRequest(Exception):
    pass


def load_sender():
    source = ast.parse(Path(__file__).with_name("nebulla_call.py").read_text())
    fn = next(node for node in source.body
              if isinstance(node, ast.AsyncFunctionDef) and node.name == "send_call_message")
    scope = dict(TelegramBadRequest=TelegramBadRequest, ReplyParameters=SimpleNamespace)
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "nebulla_call.py", "exec"), scope)
    return scope["send_call_message"]


class CallReplyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.send = load_sender()
        self.bot = SimpleNamespace(send_message=AsyncMock(return_value="sent"))
        self.msg = SimpleNamespace(bot=self.bot, chat=SimpleNamespace(id=-100123),
                                   message_id=16210, is_topic_message=True,
                                   message_thread_id=42)

    async def test_reply_allows_missing_original(self):
        self.assertEqual(await self.send(self.msg, "call", parse_mode="HTML"), "sent")
        args, kwargs = self.bot.send_message.await_args
        self.assertEqual(args, (-100123, "call"))
        self.assertEqual(kwargs["message_thread_id"], 42)
        self.assertEqual(kwargs["reply_parameters"].message_id, 16210)
        self.assertTrue(kwargs["reply_parameters"].allow_sending_without_reply)
        self.assertEqual(kwargs["parse_mode"], "HTML")

    async def test_missing_reply_retries_in_same_topic_without_reply(self):
        self.bot.send_message.side_effect = [
            TelegramBadRequest("Bad Request: message to be replied not found"), "sent"]
        markup = object()
        self.assertEqual(await self.send(self.msg, "call", parse_mode="HTML",
                                         reply_markup=markup), "sent")
        self.assertEqual(self.bot.send_message.await_count, 2)
        args, kwargs = self.bot.send_message.await_args
        self.assertEqual(args, (-100123, "call"))
        self.assertEqual(kwargs, dict(message_thread_id=42, parse_mode="HTML",
                                      reply_markup=markup))

    async def test_other_bad_requests_are_not_retried(self):
        self.bot.send_message.side_effect = TelegramBadRequest("Bad Request: chat not found")
        with self.assertRaises(TelegramBadRequest):
            await self.send(self.msg, "call")
        self.bot.send_message.assert_awaited_once()

    async def test_ordinary_chat_does_not_set_topic(self):
        self.msg.is_topic_message = False
        await self.send(self.msg, "call")
        self.assertIsNone(self.bot.send_message.await_args.kwargs["message_thread_id"])


if __name__ == "__main__":
    unittest.main()
