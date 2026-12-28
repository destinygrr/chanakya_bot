"""Upstox V3 market-data WebSocket, 'full' mode = 5 bid/ask levels.
Own connection (TLS certificate verified); the SDK is used only to decode protobuf."""
import json
import queue
import threading
import time
import uuid

import websocket
from google.protobuf import json_format
from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as pb

URL = "wss://api.upstox.com/v3/feed/market-data-feed"


class DepthFeed:
    def __init__(self, token, url=URL):
        self.url, self.token = url, token
        self.key, self.ws, self.book = None, None, None
        self.updates = queue.Queue()
        self.stopping = threading.Event()
        self.thread = None

    def start(self):
        if not self.thread:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.ws:
            self.ws.close()

    def _run(self):
        while not self.stopping.is_set():  # reconnect until stopped
            self.ws = websocket.WebSocketApp(
                self.url, header={"Authorization": f"Bearer {self.token}"},
                on_open=lambda ws: self._send(), on_message=lambda ws, m: self._on_message(m),
                on_error=lambda ws, e: print(f"WebSocket error: {type(e).__name__}"))
            self.ws.run_forever(ping_interval=10, ping_timeout=5)
            self.stopping.wait(1)

    def subscribe(self, key):
        self.key, self.book = key, None
        self.updates = queue.Queue()
        self._send()

    def _send(self):
        if not (self.key and self.ws and self.ws.sock and self.ws.sock.connected):
            return  # on_open will subscribe
        msg = {"guid": uuid.uuid4().hex, "method": "sub",
               "data": {"mode": "full", "instrumentKeys": [self.key]}}
        self.ws.send(json.dumps(msg).encode(), opcode=websocket.ABNF.OPCODE_BINARY)

    def _on_message(self, raw):
        data = json_format.MessageToDict(pb.FeedResponse.FromString(raw))
        feed = data.get("feeds", {}).get(self.key)
        if not feed:
            return
        levels = (feed.get("fullFeed", {}).get("marketFF", {})
                  .get("marketLevel", {}).get("bidAskQuote", []))
        bids = [(float(x["bidP"]), int(x["bidQ"])) for x in levels if x.get("bidP") and x.get("bidQ")]
        asks = [(float(x["askP"]), int(x["askQ"])) for x in levels if x.get("askP") and x.get("askQ")]
        if not bids and not asks:
            return
        self.book = {"bids": bids, "asks": asks, "at": time.monotonic(), "source": "WEBSOCKET"}
        self.updates.put(self.book)

    def next(self, timeout):
        """Next update in arrival order, or None if the stream is silent."""
        try:
            return self.updates.get(timeout=timeout)
        except queue.Empty:
            return None

    def latest(self, max_age):
        b = self.book
        return b if b and time.monotonic() - b["at"] <= max_age else None
