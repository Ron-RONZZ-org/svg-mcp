# chart-ir — pinned contract

`chart-ir/1` is the wire format between the **figures service** (`digitize_chart`, producer)
and **svg-mcp** (`add_chart_from_ir`, consumer).

- **Owner:** `ronzz-pdf-figures-mcp/contract/chart-ir.schema.json`.
- **This copy:** `src/svg_mcp/contract/chart-ir.schema.json`, pinned verbatim so the installed
  wheel carries it.
- **Refresh:** `tools/sync-chart-ir.sh` (copies the schema and the example from a figures
  worktree).
- **Drift alarm:** `tests/test_chart_ir_pin.py` validates the pinned example and renders it.
  A producer field the consumer does not know fails that test, not a chat.

The contract is deliberately render-intent first: the producer decides `chart.kind`
(`scatter`/`line`, `bar`, `histogram`), the marker, the scale and the tick list; the consumer
never infers them from the data.
