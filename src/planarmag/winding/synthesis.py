"""Deterministic layer-sequence and connection-graph synthesis (V0.2 foundation).

Topology-only module: it does not size copper, solve fields/current sharing or
approve insulation, thermal or manufacturing rules.  Every output is a
research-stage topological description (hardware status: NOT_RELEASED).

Layer-sequence model
--------------------
``WindingLayerConfig`` declares one winding: a single uppercase ``symbol`` used
in sequence strings, ``layer_count`` copper layers, ``turns_per_layer`` series
turns per copper layer, ``connection`` (``"series"`` across layers, or
``"parallel"`` = 并绕 layers sharing terminals) and ``polarity`` (+1/-1 applied
to every layer edge of the winding).

Templates
~~~~~~~~~
* ``"block"``       -- windings concatenated in declaration order, e.g.
  ``PPPPSSSS`` for 4 primary layers followed by 4 secondary layers.
* ``"interleaved"`` -- deterministic round-robin in declaration order, e.g.
  ``PSPSPSPS`` for 4P/4S and ``PSPSP`` for 3P/2S.  When one winding runs out of
  layers the remaining windings continue in declaration order
  (4P/2S -> ``PSPSPP``).
* ``"custom"`` (alias ``"split"``) -- an explicit sequence string such as
  ``PSSP``; every symbol count must equal the declared ``layer_count``.

Repeated symbols are successive copper layers of that winding (``P1``, ``P2``,
...).  Parallel (并绕) connection is declared by
``WindingLayerConfig.connection == "parallel"``; ``WindingSummary`` reports the
resulting series/parallel structure.

Connection-graph contract (matches ``check_winding_graph``)
-----------------------------------------------------------
* Every declared ``LayerSpec`` has exactly one ``kind="layer"`` edge with
  ``edge_id = f"E_{layer_id}"``, its own ``layer_id``, the owning
  ``winding_id``, ``turns = turns_per_layer >= 1`` and ``polarity = +/-1``.
* Series winding: layers are chained in stack order from ``terminal_a`` to
  ``terminal_b``.  Between consecutive layers an explicit ``kind="via"`` edge
  (``turns=0``, ``polarity=1``, ``layer_id=None``) joins the landing node of
  layer k (``<SYMBOL>_J<k>_lo``) to the start node of layer k+1
  (``<SYMBOL>_J<k>_hi``).  ``expected_turns = layer_count * turns_per_layer``.
* Parallel winding: every layer is its own branch directly between
  ``terminal_a`` and ``terminal_b`` with identical turns and polarity.
  ``expected_turns = turns_per_layer``.
* Windings never share nodes.  Terminal names default to ``<SYMBOL>_A`` /
  ``<SYMBOL>_B``.  ``LayerSpec.order_index`` is the 0-based global stack
  position; ``net_start``/``net_end`` mirror the layer edge endpoints.

Dowell FoilLayer conversion assumptions (``to_foil_layers``)
------------------------------------------------------------
1. One turn per copper layer (``turns_per_layer == 1``).  A multi-turn spiral
   planar layer is not silently approximated: the conversion raises
   ``ValueError`` because the 1-D ``FoilLayer`` contract models one foil sheet
   per copper layer and closed-window current bookkeeping would otherwise
   diverge from the total ampere-turn condition.
2. Signed RMS terminal current per winding is either supplied explicitly or
   derived for a two-winding transformer from one reference winding using
   equal and opposite ampere-turns: ``N_ref * I_ref + N_other * I_other = 0``,
   with ``N = |terminal path turns|``.
3. Series-connected layers of a winding each carry the full winding terminal
   current.  Parallel (并绕) layers are assumed to share the terminal current
   equally: ``I_layer = I_winding / n_parallel_layers``.
4. Closed 1-D magnetic window: ``sum(I_layer / width) = 0`` over the layer
   stack (same condition as ``foil_layer_sequence_loss``).  With one turn per
   layer this is equivalent to total ampere-turn balance ``sum(N_w * I_w) = 0``.
   Lists that do not close are rejected here rather than producing a
   misleading loss result.
5. ``thickness_m`` and ``width_m`` are uniform across layers in this
   foundation version; they are caller inputs, not extracted from geometry.

Limitations (not modelled here)
-------------------------------
* Via edges are topological: for interleaved series windings a transition may
  physically pass through other layers; clearances, antipads and insulation
  belong to geometry and are NOT checked.
* Each winding is entirely series or entirely parallel; general series-parallel
  matrix windings, centre taps and unequal current sharing are out of scope.
* Dot convention between separate windings / core phase is not represented by
  the checker; ``polarity`` only orients layer edges relative to the winding's
  own terminals.
* No impedance, leakage inductance, current-sharing solve or thermal claim.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from planarmag.core.models import (
    ConnectionEdge,
    ConnectionGraph,
    ConnectionNode,
    LayerSpec,
    Provenance,
    SourceKind,
    ValidationStatus,
    WindingSpec,
)
from planarmag.winding.graph import check_winding_graph

if TYPE_CHECKING:  # pragma: no cover - typing only
    from planarmag.solvers.dowell.engine import FoilLayer

_SIDES = ("primary", "secondary", "auxiliary")
_CONNECTIONS = ("series", "parallel")
_TEMPLATES = ("block", "interleaved", "custom")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _default_provenance() -> Provenance:
    return Provenance(
        source_kind=SourceKind.CALCULATED,
        source_ref="planarmag.winding.synthesis",
        version="0.2.0",
        validation_status=ValidationStatus.UNVALIDATED,
        note="Deterministic topological layer-sequence/connection-graph synthesis; hardware NOT_RELEASED.",
    )


# ---------------------------------------------------------------------------
# Inputs and outputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WindingLayerConfig:
    """Per-winding layer configuration.

    ``connection="series"`` chains all ``layer_count`` layers in stack order
    (total turns = ``layer_count * turns_per_layer``).
    ``connection="parallel"`` puts all ``layer_count`` layers in parallel
    between the same terminals (total turns = ``turns_per_layer``, one parallel
    branch per layer).
    """

    symbol: str
    winding_id: str
    name: str
    side: str
    layer_count: int
    turns_per_layer: int = 1
    connection: str = "series"
    polarity: int = 1
    terminal_a: str | None = None
    terminal_b: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or len(self.symbol) != 1 or not ("A" <= self.symbol <= "Z"):
            raise ValueError(f"symbol must be a single uppercase ASCII letter A-Z, got {self.symbol!r}")
        for fname in ("winding_id", "name"):
            value = getattr(self, fname)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{fname} must be a non-empty string, got {value!r}")
        if self.side not in _SIDES:
            raise ValueError(f"side must be one of {_SIDES}, got {self.side!r}")
        if not _is_int(self.layer_count) or self.layer_count < 1:
            raise ValueError(f"layer_count must be an integer >= 1, got {self.layer_count!r}")
        if not _is_int(self.turns_per_layer) or self.turns_per_layer < 1:
            raise ValueError(f"turns_per_layer must be an integer >= 1, got {self.turns_per_layer!r}")
        if self.connection not in _CONNECTIONS:
            raise ValueError(f"connection must be one of {_CONNECTIONS}, got {self.connection!r}")
        if not _is_int(self.polarity) or self.polarity not in (-1, 1):
            raise ValueError(f"polarity must be +1 or -1, got {self.polarity!r}")
        for fname in ("terminal_a", "terminal_b"):
            value = getattr(self, fname)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{fname} must be None or a non-empty string, got {value!r}")
        if self.resolved_terminal_a == self.resolved_terminal_b:
            raise ValueError(
                f"winding {self.winding_id!r}: terminal_a and terminal_b resolve to the same node "
                f"{self.resolved_terminal_a!r}"
            )

    @property
    def resolved_terminal_a(self) -> str:
        return self.terminal_a if self.terminal_a is not None else f"{self.symbol}_A"

    @property
    def resolved_terminal_b(self) -> str:
        return self.terminal_b if self.terminal_b is not None else f"{self.symbol}_B"

    @property
    def total_turns(self) -> int:
        if self.connection == "series":
            return self.layer_count * self.turns_per_layer
        return self.turns_per_layer

    @property
    def series_layers(self) -> int:
        """Layers along the series path (all layers for series; 1 per branch otherwise)."""
        return self.layer_count if self.connection == "series" else 1

    @property
    def parallel_layers(self) -> int:
        """Number of parallel-connected layers (并绕)."""
        return self.layer_count if self.connection == "parallel" else 1


@dataclass(frozen=True)
class SynthesizedLayer:
    """One copper layer placed at a global stack position."""

    order_index: int
    layer_id: str
    symbol: str
    winding_id: str
    local_index: int
    turns: int
    polarity: int
    connection: str


@dataclass(frozen=True)
class LayerSequence:
    """Deterministic layer order for a set of windings."""

    template: str
    sequence: str
    layers: tuple[SynthesizedLayer, ...]

    @property
    def layer_ids(self) -> tuple[str, ...]:
        return tuple(layer.layer_id for layer in self.layers)


@dataclass(frozen=True)
class WindingSummary:
    """Turns, layer count and series/parallel structure of one winding."""

    winding_id: str
    symbol: str
    name: str
    side: str
    connection: str
    layer_count: int
    turns_per_layer: int
    series_layers: int
    parallel_layers: int
    total_turns: int
    expected_polarity: int
    terminal_a: str
    terminal_b: str
    layers_in_stack: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "winding_id": self.winding_id,
            "symbol": self.symbol,
            "name": self.name,
            "side": self.side,
            "connection": self.connection,
            "layer_count": self.layer_count,
            "turns_per_layer": self.turns_per_layer,
            "series_layers": self.series_layers,
            "parallel_layers": self.parallel_layers,
            "total_turns": self.total_turns,
            "expected_polarity": self.expected_polarity,
            "terminal_a": self.terminal_a,
            "terminal_b": self.terminal_b,
            "layers_in_stack": list(self.layers_in_stack),
        }


@dataclass(frozen=True)
class WindingSynthesisResult:
    """Layer sequence, per-winding summaries and the generated connection graph."""

    template: str
    sequence: str
    layers: tuple[SynthesizedLayer, ...]
    windings: tuple[WindingSummary, ...]
    graph: ConnectionGraph

    @property
    def layer_ids(self) -> tuple[str, ...]:
        return tuple(layer.layer_id for layer in self.layers)

    @property
    def total_turns_by_winding(self) -> dict[str, int]:
        return {w.winding_id: w.total_turns for w in self.windings}

    def summary(self, winding_id: str) -> WindingSummary:
        for w in self.windings:
            if w.winding_id == winding_id:
                return w
        raise KeyError(winding_id)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _normalize_configs(configs: Iterable[WindingLayerConfig]) -> tuple[WindingLayerConfig, ...]:
    if isinstance(configs, (str, bytes)):
        raise ValueError("configs must be an iterable of WindingLayerConfig, not a string")
    try:
        items = tuple(configs)
    except TypeError as exc:
        raise ValueError("configs must be an iterable of WindingLayerConfig") from exc
    if not items:
        raise ValueError("at least one WindingLayerConfig is required")
    seen_symbols: dict[str, str] = {}
    seen_ids: set[str] = set()
    terminal_owner: dict[str, str] = {}
    for cfg in items:
        if not isinstance(cfg, WindingLayerConfig):
            raise ValueError(f"configs must contain WindingLayerConfig instances, got {type(cfg).__name__}")
        if cfg.symbol in seen_symbols:
            raise ValueError(
                f"duplicate winding symbol {cfg.symbol!r} (windings {seen_symbols[cfg.symbol]!r} and {cfg.winding_id!r})"
            )
        seen_symbols[cfg.symbol] = cfg.winding_id
        if cfg.winding_id in seen_ids:
            raise ValueError(f"duplicate winding_id {cfg.winding_id!r}")
        seen_ids.add(cfg.winding_id)
        for node in (cfg.resolved_terminal_a, cfg.resolved_terminal_b):
            if node in terminal_owner:
                raise ValueError(
                    f"terminal node id {node!r} of winding {cfg.winding_id!r} collides with "
                    f"winding {terminal_owner[node]!r}"
                )
            terminal_owner[node] = cfg.winding_id
    return items


def _check_sequence_string(configs: tuple[WindingLayerConfig, ...], sequence: Any) -> str:
    if not isinstance(sequence, str) or not sequence:
        raise ValueError("layer sequence must be a non-empty string of winding symbols")
    by_symbol = {c.symbol: c for c in configs}
    unknown = sorted({ch for ch in sequence if ch not in by_symbol})
    if unknown:
        raise ValueError(
            f"layer sequence {sequence!r} contains unknown symbol(s) {unknown}; declared symbols: {sorted(by_symbol)}"
        )
    for cfg in configs:
        found = sequence.count(cfg.symbol)
        if found != cfg.layer_count:
            raise ValueError(
                f"layer sequence {sequence!r} has {found} layer(s) of {cfg.symbol!r}, "
                f"but winding {cfg.winding_id!r} declares layer_count={cfg.layer_count}"
            )
    return sequence


def _layers_from_sequence(
    configs: tuple[WindingLayerConfig, ...], sequence: str
) -> tuple[SynthesizedLayer, ...]:
    by_symbol = {c.symbol: c for c in configs}
    counters = {c.symbol: 0 for c in configs}
    layers: list[SynthesizedLayer] = []
    for idx, symbol in enumerate(sequence):
        cfg = by_symbol[symbol]
        counters[symbol] += 1
        local_index = counters[symbol]
        layers.append(
            SynthesizedLayer(
                order_index=idx,
                layer_id=f"{symbol}{local_index}",
                symbol=symbol,
                winding_id=cfg.winding_id,
                local_index=local_index,
                turns=cfg.turns_per_layer,
                polarity=cfg.polarity,
                connection=cfg.connection,
            )
        )
    return tuple(layers)


def _templates_sequence(configs: tuple[WindingLayerConfig, ...], template: str) -> str:
    if template == "block":
        return "".join(c.symbol * c.layer_count for c in configs)
    remaining = {c.symbol: c.layer_count for c in configs}
    parts: list[str] = []
    while any(remaining.values()):
        for cfg in configs:
            if remaining[cfg.symbol] > 0:
                parts.append(cfg.symbol)
                remaining[cfg.symbol] -= 1
    return "".join(parts)


# ---------------------------------------------------------------------------
# Layer sequence synthesis
# ---------------------------------------------------------------------------


def build_layer_sequence(
    configs: Iterable[WindingLayerConfig],
    template: str = "block",
    sequence: str | None = None,
) -> LayerSequence:
    """Build a deterministic layer sequence from per-winding layer configs.

    ``template`` is ``"block"``, ``"interleaved"`` or ``"custom"`` (``"split"``
    is accepted as an alias for ``"custom"`` and requires ``sequence``).
    """
    items = _normalize_configs(configs)
    if not isinstance(template, str):
        raise ValueError(f"template must be a string, got {template!r}")
    normalized = "custom" if template == "split" else template
    if normalized not in _TEMPLATES:
        raise ValueError(f"unknown layer-sequence template {template!r}; expected one of ('block', 'interleaved', 'custom')")
    if normalized == "custom":
        if sequence is None:
            raise ValueError("template 'custom'/'split' requires an explicit sequence string such as 'PSSP'")
        seq = _check_sequence_string(items, sequence)
    else:
        if sequence is not None:
            raise ValueError(f"sequence must be None for template {template!r}; use template='custom' for explicit sequences")
        seq = _templates_sequence(items, normalized)
    return LayerSequence(template=normalized, sequence=seq, layers=_layers_from_sequence(items, seq))


# ---------------------------------------------------------------------------
# Connection graph synthesis
# ---------------------------------------------------------------------------


def build_connection_graph(
    configs: Iterable[WindingLayerConfig],
    layer_sequence: LayerSequence,
    provenance: Provenance | None = None,
) -> ConnectionGraph:
    """Generate a ConnectionGraph for ``layer_sequence`` (must match configs).

    The graph follows the contract documented in the module docstring and is
    intended to pass ``check_winding_graph`` (no opens, shorts, polarity or
    turns mismatches).
    """
    items = _normalize_configs(configs)
    if not isinstance(layer_sequence, LayerSequence):
        raise ValueError(f"layer_sequence must be a LayerSequence, got {type(layer_sequence).__name__}")
    if layer_sequence.template not in _TEMPLATES:
        raise ValueError(f"unsupported LayerSequence.template {layer_sequence.template!r}")
    seq = _check_sequence_string(items, layer_sequence.sequence)
    expected_layers = _layers_from_sequence(items, seq)
    if tuple(layer_sequence.layers) != expected_layers:
        raise ValueError(
            "layer_sequence does not match the supplied winding configs (layers, turns, polarity or "
            "connection differ); rebuild it with build_layer_sequence(configs, ...)"
        )
    if provenance is not None and not isinstance(provenance, Provenance):
        raise ValueError(f"provenance must be a Provenance or None, got {type(provenance).__name__}")
    prov = provenance if provenance is not None else _default_provenance()

    nodes: list[ConnectionNode] = []
    node_ids: set[str] = set()

    def add_node(node_id: str, kind: str) -> None:
        if node_id in node_ids:
            raise ValueError(f"node id collision in generated graph: {node_id!r}")
        node_ids.add(node_id)
        nodes.append(ConnectionNode(node_id=node_id, kind=kind, label=node_id))

    edges: list[ConnectionEdge] = []
    windings: list[WindingSpec] = []

    for cfg in items:
        term_a = cfg.resolved_terminal_a
        term_b = cfg.resolved_terminal_b
        add_node(term_a, "terminal")
        add_node(term_b, "terminal")
        winding_layers = [layer for layer in expected_layers if layer.winding_id == cfg.winding_id]
        layer_specs: list[LayerSpec] = []

        if cfg.connection == "series":
            count = len(winding_layers)
            for j in range(1, count):
                add_node(f"{cfg.symbol}_J{j}_lo", "via")
                add_node(f"{cfg.symbol}_J{j}_hi", "via")
            for k, layer in enumerate(winding_layers, start=1):
                start = term_a if k == 1 else f"{cfg.symbol}_J{k - 1}_hi"
                end = term_b if k == count else f"{cfg.symbol}_J{k}_lo"
                edges.append(
                    ConnectionEdge(
                        edge_id=f"E_{layer.layer_id}",
                        kind="layer",
                        start_node=start,
                        end_node=end,
                        winding_id=cfg.winding_id,
                        layer_id=layer.layer_id,
                        turns=layer.turns,
                        polarity=layer.polarity,
                    )
                )
                layer_specs.append(
                    LayerSpec(
                        layer_id=layer.layer_id,
                        order_index=layer.order_index,
                        layer_role="copper",
                        winding_id=cfg.winding_id,
                        side=cfg.side,
                        polarity=cfg.polarity,
                        net_start=start,
                        net_end=end,
                    )
                )
            for j in range(1, count):
                edges.append(
                    ConnectionEdge(
                        edge_id=f"V_{cfg.symbol}_{j}",
                        kind="via",
                        start_node=f"{cfg.symbol}_J{j}_lo",
                        end_node=f"{cfg.symbol}_J{j}_hi",
                        winding_id=cfg.winding_id,
                        layer_id=None,
                        turns=0,
                        polarity=1,
                    )
                )
        else:  # parallel (并绕)
            for layer in winding_layers:
                edges.append(
                    ConnectionEdge(
                        edge_id=f"E_{layer.layer_id}",
                        kind="layer",
                        start_node=term_a,
                        end_node=term_b,
                        winding_id=cfg.winding_id,
                        layer_id=layer.layer_id,
                        turns=layer.turns,
                        polarity=layer.polarity,
                    )
                )
                layer_specs.append(
                    LayerSpec(
                        layer_id=layer.layer_id,
                        order_index=layer.order_index,
                        layer_role="copper",
                        winding_id=cfg.winding_id,
                        side=cfg.side,
                        polarity=cfg.polarity,
                        net_start=term_a,
                        net_end=term_b,
                    )
                )

        windings.append(
            WindingSpec(
                winding_id=cfg.winding_id,
                name=cfg.name,
                side=cfg.side,
                topology=cfg.connection,
                expected_turns=cfg.total_turns,
                expected_polarity=cfg.polarity,
                terminal_a=term_a,
                terminal_b=term_b,
                layers=layer_specs,
                notes=(
                    f"Deterministic topological synthesis from layer sequence {seq} "
                    f"({layer_sequence.template}); not a hardware release."
                ),
                provenance=prov,
            )
        )

    return ConnectionGraph(windings=windings, nodes=nodes, edges=edges, provenance=prov)


def _build_summaries(
    configs: tuple[WindingLayerConfig, ...], layers: tuple[SynthesizedLayer, ...]
) -> tuple[WindingSummary, ...]:
    summaries: list[WindingSummary] = []
    for cfg in configs:
        stack = tuple(layer.layer_id for layer in layers if layer.winding_id == cfg.winding_id)
        summaries.append(
            WindingSummary(
                winding_id=cfg.winding_id,
                symbol=cfg.symbol,
                name=cfg.name,
                side=cfg.side,
                connection=cfg.connection,
                layer_count=cfg.layer_count,
                turns_per_layer=cfg.turns_per_layer,
                series_layers=cfg.series_layers,
                parallel_layers=cfg.parallel_layers,
                total_turns=cfg.total_turns,
                expected_polarity=cfg.polarity,
                terminal_a=cfg.resolved_terminal_a,
                terminal_b=cfg.resolved_terminal_b,
                layers_in_stack=stack,
            )
        )
    return tuple(summaries)


def synthesize_winding(
    configs: Iterable[WindingLayerConfig],
    template: str = "block",
    sequence: str | None = None,
    provenance: Provenance | None = None,
) -> WindingSynthesisResult:
    """Build layer sequence, per-winding summaries and a validated connection graph.

    The generated graph is checked with ``check_winding_graph`` as an internal
    consistency guard; a failure would indicate a synthesis bug and raises
    ``RuntimeError`` instead of returning an invalid graph.
    """
    items = _normalize_configs(configs)
    layer_sequence = build_layer_sequence(items, template=template, sequence=sequence)
    graph = build_connection_graph(items, layer_sequence, provenance=provenance)
    check = check_winding_graph(graph)
    if not check.ok:
        detail = "; ".join(
            f"{f.code}: {f.message}" for f in check.findings if f.severity == "ERROR"
        )
        raise RuntimeError(f"internal synthesis error: generated graph failed check_winding_graph: {detail}")
    summaries = _build_summaries(items, layer_sequence.layers)
    return WindingSynthesisResult(
        template=layer_sequence.template,
        sequence=layer_sequence.sequence,
        layers=layer_sequence.layers,
        windings=summaries,
        graph=graph,
    )


# ---------------------------------------------------------------------------
# Dowell FoilLayer adapter (optional screening interface)
# ---------------------------------------------------------------------------


def to_foil_layers(
    graph: ConnectionGraph,
    *,
    thickness_m: float,
    width_m: float,
    winding_currents_a: Mapping[str, float] | None = None,
    reference_winding_id: str | None = None,
    reference_current_rms_a: float | None = None,
    closed_window_tol_a_per_m: float = 1e-6,
) -> list["FoilLayer"]:
    """Convert a synthesized/valid ConnectionGraph into Dowell ``FoilLayer`` items.

    Parameters
    ----------
    graph:
        Connection graph that passes ``check_winding_graph``.  Layers are
        emitted in ascending ``LayerSpec.order_index`` (stack order).
    thickness_m, width_m:
        Uniform copper thickness and foil width (SI metres) used for every layer.
    winding_currents_a:
        Explicit signed RMS terminal current per ``winding_id`` (all windings
        required).  Sign convention: positive current enters ``terminal_a``;
        a two-winding power-transfer set satisfies ``N_p*I_p + N_s*I_s = 0``.
    reference_winding_id, reference_current_rms_a:
        Alternative to ``winding_currents_a`` for exactly two windings: derive
        the other winding current from equal and opposite ampere-turns.

    Assumptions (see module docstring): one turn per layer, series layers carry
    the winding current, parallel layers split it equally, and the 1-D magnetic
    window must close (``sum(I_layer/width) = 0``).  Raises ``ValueError`` when
    these conditions are not met instead of returning a non-physical sequence.
    """
    from planarmag.solvers.dowell.engine import FoilLayer

    if not isinstance(graph, ConnectionGraph):
        raise ValueError(f"graph must be a ConnectionGraph, got {type(graph).__name__}")
    if not _is_finite_number(thickness_m) or float(thickness_m) <= 0.0:
        raise ValueError(f"thickness_m must be a positive finite number, got {thickness_m!r}")
    if not _is_finite_number(width_m) or float(width_m) <= 0.0:
        raise ValueError(f"width_m must be a positive finite number, got {width_m!r}")
    if not _is_finite_number(closed_window_tol_a_per_m) or float(closed_window_tol_a_per_m) <= 0.0:
        raise ValueError(
            f"closed_window_tol_a_per_m must be a positive finite number, got {closed_window_tol_a_per_m!r}"
        )
    thickness = float(thickness_m)
    width = float(width_m)

    check = check_winding_graph(graph)
    if not check.ok:
        errors = [f for f in check.findings if f.severity == "ERROR"]
        detail = "; ".join(f"{f.code}: {f.message}" for f in errors[:3])
        raise ValueError(f"connection graph failed winding checks ({len(errors)} error(s)): {detail}")
    if not graph.windings:
        raise ValueError("connection graph has no windings")

    winding_by_id = {w.winding_id: w for w in graph.windings}
    if len(winding_by_id) != len(graph.windings):
        raise ValueError("connection graph contains duplicate winding ids")

    total_turns: dict[str, int] = {}
    for winding_id, winding in winding_by_id.items():
        summary = check.winding_summary.get(winding_id, {})
        signed = summary.get("terminal_path_signed_turns")
        if signed is None:
            raise ValueError(f"winding {winding_id!r} has no terminal-to-terminal turns path")
        turns = abs(int(signed))
        if turns < 1:
            raise ValueError(f"winding {winding_id!r} has zero terminal-to-terminal turns")
        total_turns[winding_id] = turns

    layer_edge_by_layer: dict[str, ConnectionEdge] = {}
    for edge in graph.edges:
        if edge.kind == "layer" and edge.layer_id:
            layer_edge_by_layer[edge.layer_id] = edge

    records: list[tuple[int, LayerSpec, WindingSpec, int]] = []
    for win in graph.windings:
        declared = win.topology
        if declared not in _CONNECTIONS:
            raise ValueError(
                f"winding {win.winding_id!r} has unsupported topology {declared!r}; expected 'series' or 'parallel'"
            )
        if not win.layers:
            raise ValueError(f"winding {win.winding_id!r} declares no layers")
        n_layers = len(win.layers)
        for lay in win.layers:
            edge = layer_edge_by_layer.get(lay.layer_id)
            if edge is None:
                raise ValueError(f"layer {lay.layer_id!r} has no layer edge in the connection graph")
            if edge.turns != 1:
                raise ValueError(
                    f"layer {lay.layer_id!r} has turns={edge.turns}; to_foil_layers models one foil sheet per "
                    "copper layer and requires exactly one turn per layer (multi-turn spiral layers are not "
                    "approximated in V0.2)"
                )
            if not _is_int(lay.order_index) or lay.order_index < 0:
                raise ValueError(f"layer {lay.layer_id!r} has invalid order_index {lay.order_index!r}")
            records.append((lay.order_index, lay, win, n_layers))
        if declared == "series" and total_turns[win.winding_id] != n_layers:
            raise ValueError(
                f"winding {win.winding_id!r} declares topology 'series' with {n_layers} layer(s) but its "
                f"terminal path has {total_turns[win.winding_id]} turn(s); to_foil_layers assumes one turn per layer"
            )
        if declared == "parallel" and total_turns[win.winding_id] != 1:
            raise ValueError(
                f"winding {win.winding_id!r} declares topology 'parallel' but its terminal path has "
                f"{total_turns[win.winding_id]} turn(s); to_foil_layers assumes one turn per layer per parallel branch"
            )

    records.sort(key=lambda item: item[0])
    order_values = [item[0] for item in records]
    if len(set(order_values)) != len(order_values):
        raise ValueError("layer order_index values must be unique across the stack")

    currents: dict[str, float]
    if winding_currents_a is not None:
        if reference_winding_id is not None or reference_current_rms_a is not None:
            raise ValueError(
                "pass either winding_currents_a or reference_winding_id/reference_current_rms_a, not both"
            )
        if not isinstance(winding_currents_a, Mapping):
            raise ValueError("winding_currents_a must be a mapping {winding_id: signed_rms_a}")
        expected_ids = set(winding_by_id)
        given_ids = set(winding_currents_a.keys())
        if given_ids != expected_ids:
            missing = sorted(expected_ids - given_ids)
            extra = sorted(str(k) for k in given_ids - expected_ids)
            raise ValueError(
                f"winding_currents_a must contain exactly the graph winding ids; missing={missing}, unknown={extra}"
            )
        currents = {}
        for winding_id in winding_by_id:
            value = winding_currents_a[winding_id]
            if not _is_finite_number(value):
                raise ValueError(f"current for winding {winding_id!r} must be a finite number, got {value!r}")
            currents[winding_id] = float(value)
        if all(value == 0.0 for value in currents.values()):
            raise ValueError("at least one winding current must be non-zero")
    else:
        if reference_winding_id is None or reference_current_rms_a is None:
            raise ValueError("provide winding_currents_a, or both reference_winding_id and reference_current_rms_a")
        if not _is_finite_number(reference_current_rms_a):
            raise ValueError(f"reference_current_rms_a must be a finite number, got {reference_current_rms_a!r}")
        i_ref = float(reference_current_rms_a)
        if i_ref == 0.0:
            raise ValueError("reference_current_rms_a must be non-zero (at least one winding must carry current)")
        if reference_winding_id not in winding_by_id:
            raise ValueError(
                f"unknown reference_winding_id {reference_winding_id!r}; graph has {sorted(winding_by_id)}"
            )
        if len(winding_by_id) != 2:
            raise ValueError(
                "reference-current mode derives the other winding from equal ampere-turns and requires exactly "
                f"two windings; graph has {len(winding_by_id)}. Supply winding_currents_a explicitly."
            )
        other_id = next(wid for wid in winding_by_id if wid != reference_winding_id)
        currents = {
            reference_winding_id: i_ref,
            other_id: -total_turns[reference_winding_id] * i_ref / total_turns[other_id],
        }

    layer_currents: list[float] = []
    for _, _, win, n_layers in records:
        i_winding = currents[win.winding_id]
        if win.topology == "series":
            layer_currents.append(i_winding)
        else:
            layer_currents.append(i_winding / n_layers)

    k_values = [current / width for current in layer_currents]
    net_k = sum(k_values)
    scale = sum(abs(k) for k in k_values)
    tolerance = max(float(closed_window_tol_a_per_m), 1e-9 * scale)
    if abs(net_k) > tolerance:
        raise ValueError(
            "layer currents do not close the 1-D magnetic window: "
            f"sum(I_layer/width) = {net_k:.6g} A/m exceeds tolerance {tolerance:.3g} A/m; "
            "series layers carry the winding current, parallel layers share it equally, and a two-winding "
            "set must satisfy N_ref*I_ref + N_other*I_other = 0"
        )
    if sum(current * current for current in layer_currents) <= 0.0:
        raise ValueError("at least one layer must carry non-zero current")

    return [
        FoilLayer(layer_id=lay.layer_id, thickness_m=thickness, width_m=width, current_rms_a=float(i_layer))
        for (_, lay, _, _), i_layer in zip(records, layer_currents)
    ]
