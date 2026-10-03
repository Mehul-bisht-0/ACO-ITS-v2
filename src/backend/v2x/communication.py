from collections import Counter, deque
from dataclasses import asdict
import heapq
import random


class CommunicationLayer:
    """Bounded seeded broker scheduled exclusively by simulation time."""
    def __init__(self, config, seed=42, event_sink=None):
        self.config = config
        self.rng = random.Random(seed)
        self.handlers = {}
        self.queue = []
        self.sequence = 0
        self.counters = Counter()
        self.events = deque(maxlen=100)
        self.event_sink = event_sink

    def subscribe(self, message_type, callback):
        self.handlers.setdefault(message_type, []).append(callback)

    def _event(self, outcome, message=None, **extra):
        self.sequence += 1
        event = {'id': self.sequence, 'outcome': outcome, **extra}
        if message is not None:
            event.update({'type': type(message).__name__, 'message': asdict(message)})
        self.events.append(event)
        self.counters[outcome] += 1
        if self.event_sink:
            self.event_sink('v2x', **event)

    def send(self, message, now):
        self._event('sent', message)
        if self.rng.random() < self.config.loss:
            self._event('dropped', message, reason='packet_loss')
            return False
        if len(self.queue) >= self.config.queue_limit:
            self._event('dropped', message, reason='queue_full')
            return False
        heapq.heappush(self.queue, (now + self.config.delay, self.sequence, message))
        return True

    def advance(self, now):
        while self.queue and self.queue[0][0] <= now:
            _, _, message = heapq.heappop(self.queue)
            if now - message.timestamp > self.config.lifetime:
                self._event('expired', message)
                continue
            self._event('delivered', message)
            for handler in self.handlers.get(type(message), ()):
                outcome = handler(message)
                if isinstance(outcome, dict) and outcome.get('status') in ('rejected', 'failed'):
                    self._event('rejected', message, reason=outcome.get('reason'))

    def snapshot(self):
        counts = dict(self.counters)
        for name in ('sent', 'delivered', 'dropped', 'expired', 'rejected'):
            counts.setdefault(name, 0)
        return {'enabled': True, 'pending': len(self.queue), 'counters': counts,
                'events': list(self.events)}

    def finish(self):
        while self.queue:
            _, _, message = heapq.heappop(self.queue)
            self._event('dropped', message, reason='simulation_ended')
