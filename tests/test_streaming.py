"""Streamed assistant answers: the event stream, think blocks and batching."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import llm_client
from llm_client import LlmConfig, ThinkFilter, TokenSink, chat_completion, rpc_handler


def feed_all(pieces):
    f = ThinkFilter()
    return "".join(f.feed(piece) for piece in pieces) + f.flush()


class ThinkFilterTests(unittest.TestCase):
    def test_think_blocks_are_dropped_even_split_across_pieces(self):
        self.assertEqual(feed_all(["<thi", "nk>plan</th", "ink>Answer ", "here."]), "Answer here.")
        self.assertEqual(feed_all(["A <", "b> c"]), "A <b> c")
        self.assertEqual(feed_all(["Before<think>never closed"]), "Before")
        self.assertEqual(feed_all(["x < y"]), "x < y")


class TokenSinkTests(unittest.TestCase):
    def test_pieces_are_batched_and_flushed_at_close(self):
        now = [0.0]
        sent = []
        sink = TokenSink(sent.append, interval=0.05, size=10, clock=lambda: now[0])
        sink("<think>\nhm</think>\n\nOne")
        sink(" two")
        self.assertEqual(sent, [])
        now[0] = 0.06
        sink(" three")
        sink(" four and more")
        sink(".")
        sink.close()
        self.assertEqual("".join(sent), "One two three four and more.")
        self.assertEqual(sent[0], "One two three")


class StreamingServer:
    """A loopback OpenAI-style server that streams a fixed answer."""

    def __init__(self, pieces, *, stream=True):
        outer = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                if body.get("stream") and stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for piece in pieces:
                        chunk = {"choices": [{"delta": {"content": piece}}]}
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    payload = json.dumps({"choices": [{"message": {"content": "".join(pieces)}}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class HttpStreamingTests(unittest.TestCase):
    def test_tokens_arrive_and_the_whole_answer_is_returned(self):
        server = StreamingServer(["<think>x</think>", "The cost ", "was 2.4M ", "[Passage 1]."])
        self.addCleanup(server.close)
        seen = []
        config = LlmConfig(provider="llama_cpp", endpoint=server.endpoint)
        answer = chat_completion(config, [{"role": "user", "content": "q"}], on_token=seen.append)
        self.assertEqual(answer, "The cost was 2.4M [Passage 1].")
        self.assertEqual(len(seen), 4)
        self.assertTrue(server.requests[0]["stream"])

    def test_a_server_that_ignores_stream_still_answers(self):
        server = StreamingServer(["Plain answer."], stream=False)
        self.addCleanup(server.close)
        config = LlmConfig(provider="llama_cpp", endpoint=server.endpoint)
        self.assertEqual(chat_completion(config, [{"role": "user", "content": "q"}], on_token=lambda _t: None), "Plain answer.")

    def test_without_a_callback_nothing_is_streamed(self):
        server = StreamingServer(["Whole."])
        self.addCleanup(server.close)
        chat_completion(LlmConfig(provider="llama_cpp", endpoint=server.endpoint), [{"role": "user", "content": "q"}])
        self.assertNotIn("stream", server.requests[0])


class RpcStreamingTests(unittest.TestCase):
    def test_chat_emits_token_events_before_the_reply(self):
        def fake(config, messages, *, on_token=None, **kwargs):
            for piece in ["Hello ", "there."]:
                on_token(piece)
            return "Hello there."

        events = []
        with mock.patch.object(llm_client, "chat_completion", side_effect=fake):
            reply = rpc_handler({"action": "chat", "stream": True, "config": {"provider": "ollama"}, "question": "hi"}, emit=events.append)
        self.assertEqual(reply["answer"], "Hello there.")
        self.assertEqual("".join(e["text"] for e in events), "Hello there.")
        self.assertTrue(all(e["event"] == "token" for e in events))

    def test_no_events_unless_asked(self):
        events = []
        with mock.patch.object(llm_client, "chat_completion", return_value="A."):
            rpc_handler({"action": "chat", "config": {"provider": "ollama"}, "question": "hi"}, emit=events.append)
        self.assertEqual(events, [])

    def test_only_the_final_summary_request_streams(self):
        streamed = []

        def fake(config, messages, *, on_token=None, **kwargs):
            streamed.append(on_token is not None)
            return "Summary."

        with mock.patch.object(llm_client, "chat_completion", side_effect=fake):
            llm_client.summarize_document(LlmConfig(), "Paragraph. " * 3000, on_token=lambda _t: None, clock=lambda: 0.0)
        self.assertGreater(len(streamed), 2)
        self.assertEqual(streamed[-1], True)
        self.assertFalse(any(streamed[:-1]))


if __name__ == "__main__":
    unittest.main()
