"""Live PSO signal timing for SUMO traffic lights.

One small swarm per junction (vectorised together) searches the green time of
each green phase. Yellow and all-red phases are never changed. A plan is scored
by a deterministic queue model over one cycle: the average number of waiting
vehicles plus a penalty for vehicles still queued when their green ends. Longer
green for one approach means longer red for the others, so the best plan is an
interior split instead of the maximum green everywhere.
"""
import math

import numpy as np


def plan_waits(signals, plans=None):
    """Expected red-light wait (s) for a car arriving at a random time, per (from_edge, to_edge).

    For a movement with red time R in a cycle C the mean wait is R^2 / (2C).
    """
    plans = plans or {}
    waits = {}
    for tls, signal in signals.items():
        durations = plans.get(tls) or tuple(duration for duration, _ in signal.phases)
        cycle = sum(durations)
        if cycle <= 0:
            continue
        for index, source, target, _ in signal.links:
            green = sum(duration for duration, (_, state) in zip(durations, signal.phases)
                        if index < len(state) and state[index] in 'Gg')
            red = cycle - green
            key = (source, target)
            waits[key] = min(waits.get(key, math.inf), red * red / (2 * cycle))
    return waits


class SignalPSO:
    def __init__(self, signals, config, seed=42):
        self.config = config
        self.rng = np.random.default_rng(seed)
        self.signals = {tls: signal for tls, signal in sorted(signals.items()) if len(signal.green_phases) >= 2}
        self.ids = list(self.signals)
        self.dims = [(j, tls, phase) for j, tls in enumerate(self.ids) for phase in self.signals[tls].green_phases]
        self.green_set = {tls: frozenset(signal.green_phases) for tls, signal in self.signals.items()}
        dims, count = len(self.dims), len(self.ids)
        self.dim_signal = np.array([j for j, _, _ in self.dims], dtype=int)
        self.dim_to_signal = np.zeros((dims, count))
        self.dim_to_signal[np.arange(dims), self.dim_signal] = 1.0
        self.fixed = np.array([sum(duration for i, (duration, _) in enumerate(signal.phases)
                                   if i not in self.green_set[tls]) for tls, signal in self.signals.items()])
        lanes, columns = [], []
        for j, tls in enumerate(self.ids):
            signal = self.signals[tls]
            by_lane = {}
            for index, source, _, lane in signal.links:
                by_lane.setdefault(lane, (source, set()))[1].add(index)
            for lane, (edge, indices) in sorted(by_lane.items()):
                column = np.zeros(dims)
                for d, (owner, _, phase) in enumerate(self.dims):
                    if owner == j:
                        state = signal.phases[phase][1]
                        chars = {state[i] for i in indices if i < len(state)}
                        column[d] = 1.0 if 'G' in chars else 0.5 if 'g' in chars else 0.0
                if column.any():
                    lanes.append((j, lane, edge))
                    columns.append(column)
        self.lanes = [lane for _, lane, _ in lanes]
        self.lane_edges = [edge for _, _, edge in lanes]
        self.lane_signal = np.array([j for j, _, _ in lanes], dtype=int)
        self.serve = np.array(columns).T if columns else np.zeros((dims, 0))
        self.lane_to_signal = np.zeros((len(lanes), count))
        self.lane_to_signal[np.arange(len(lanes)), self.lane_signal] = 1.0
        self.edge_lanes = {}
        for i, edge in enumerate(self.lane_edges):
            self.edge_lanes.setdefault(edge, []).append(i)
        low, high = config.min_green, config.max_green
        self.default = np.clip([self.signals[tls].phases[phase][0] for _, tls, phase in self.dims], low, high)
        self.best = self.default.copy()
        self.positions = self.rng.uniform(low, high, (config.particles, dims))
        self.positions[0] = self.default
        self.velocities = self.rng.uniform(-5, 5, (config.particles, dims))
        self.memory = self.positions.copy()
        self.history = []
        self.last_score = None

    def fitness(self, positions, queue, arrival):
        """Cost per particle and junction: mean waiting vehicles + residual queue penalty."""
        config = self.config
        cycle = (positions @ self.dim_to_signal + self.fixed)[:, self.lane_signal]
        green = np.minimum(np.maximum(0.0, positions - config.lost_time) @ self.serve, cycle)
        red = cycle - green
        flow = config.saturation_flow - arrival
        start = queue + arrival * red
        drain = np.where(flow > 0, np.minimum(green, start / np.maximum(flow, 1e-9)), green)
        area = queue * red + 0.5 * arrival * red ** 2 + start * drain - 0.5 * flow * drain ** 2
        residual = np.maximum(0.0, start - flow * green)
        lane_cost = area / np.maximum(cycle, 1e-9) + config.residual_weight * residual
        return lane_cost @ self.lane_to_signal

    def optimize(self, queue, arrival):
        """Return {tls: phase durations} for the next interval, given lane queues and arrival rates."""
        if not self.dims:
            return {}
        config = self.config
        queue, arrival = np.asarray(queue, float), np.asarray(arrival, float)
        low, high = config.min_green, config.max_green
        dims = len(self.dims)
        # Keep the current plan and SUMO's original plan in the swarm: the result never scores worse.
        self.positions[0], self.positions[-1] = self.best, self.default
        memory_score = self.fitness(self.memory, queue, arrival)
        limit = (high - low) / 2
        for _ in range(config.iterations + 1):
            scores = self.fitness(self.positions, queue, arrival)
            improved = scores < memory_score
            self.memory = np.where(improved[:, self.dim_signal], self.positions, self.memory)
            memory_score = np.minimum(scores, memory_score)
            leader = np.argmin(memory_score, axis=0)
            best = self.memory[leader[self.dim_signal], np.arange(dims)]
            r1, r2 = self.rng.random(self.positions.shape), self.rng.random(self.positions.shape)
            self.velocities = np.clip(config.inertia * self.velocities
                                      + config.cognitive * r1 * (self.memory - self.positions)
                                      + config.social * r2 * (best - self.positions), -limit, limit)
            self.positions = np.clip(self.positions + self.velocities, low, high)
        self.best = best
        self.last_score = float(memory_score[leader, np.arange(len(self.ids))].sum())
        self.history.append(round(self.last_score, 3))
        del self.history[:-100]
        return self.plans()

    def plans(self):
        result = {}
        for (_, tls, phase), duration in zip(self.dims, self.best):
            durations = result.setdefault(tls, [duration for duration, _ in self.signals[tls].phases])
            durations[phase] = round(float(duration), 1)
        return {tls: tuple(durations) for tls, durations in result.items()}
