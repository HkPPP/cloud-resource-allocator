"""Check report presentation against older saved observation schemas."""
import pytest


@pytest.mark.parametrize("recorded_time", [None, 125.0])
def test_selection_handles_missing_improvement_timing(repo_root, recorded_time):
    """Keep historical quality results visible without inventing improvement times.

    Args:
        repo_root: Repository containing the evaluation notebook.
        recorded_time: Recorded time, or None to model a legacy missing column.

    Returns:
        None: The selection cell runs and preserves genuine or missing timing.
    """
    pandas = pytest.importorskip("pandas")
    nbformat = pytest.importorskip("nbformat")
    notebook = nbformat.read(repo_root / "evaluation/scenario_evaluation.ipynb", 4)
    source = next(cell.source for cell in notebook.cells
                  if cell.cell_type == "code" and 'quality_columns = [' in cell.source)
    row = {
        "stage": "selection", "configuration": "BT", "scheduled_count": 20,
        "total_waiting_minutes": 100, "active_servers": 6, "runtime_ms": 60000,
        "search_nodes": 1000, "timed_out": True, "optimality_proven": False,
    }
    if recorded_time is not None:
        row["time_to_best_ms"] = recorded_time
    messages = []
    context = {"valid": pandas.DataFrame([row]), "report": {"selected": ["BT"]},
               "display": messages.append, "Markdown": str}
    exec(compile(source, "selection-cell", "exec"), context)
    value = context["selected"].iloc[0]["time_to_best_ms"]
    if recorded_time is None:
        assert pandas.isna(value)
        assert any("Time-to-best unavailable" in message for message in messages if isinstance(message, str))
    else:
        assert value == recorded_time
    assert context["selected"].iloc[0]["scheduled_count"] == 20
