"""ArchitectureSpec validation and estimation — the dry-run compiler (M3-1).

Pure functions: compute never happens on a design static analysis can reject.
"""


class SpecOverBudget(ValueError):
    pass


def validate_spec(spec) -> None:
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    input_dim = spec.get("input_dim")
    if not isinstance(input_dim, int) or isinstance(input_dim, bool) \
            or input_dim <= 0:
        raise ValueError("input_dim must be a positive integer")
    layers = spec.get("layers")
    if not isinstance(layers, list) or not layers:
        raise ValueError("layers must be a non-empty list")
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("kind") != "linear":
            raise ValueError(f"unknown layer kind: {layer!r}")
        units = layer.get("units")
        if not isinstance(units, int) or isinstance(units, bool) or units <= 0:
            raise ValueError("layer units must be a positive integer")
    if not isinstance(spec.get("seed"), int) or isinstance(spec["seed"], bool):
        raise ValueError("seed must be an integer")


def estimate(spec) -> dict:
    """params / flops per sample / memory — honest arithmetic, not guesses."""
    dims = [spec["input_dim"]] + [layer["units"] for layer in spec["layers"]]
    params = sum(dims[i] * dims[i + 1] + dims[i + 1]
                 for i in range(len(dims) - 1))
    return {"params": params, "flops_per_sample": 2 * params,
            "memory_bytes": 4 * params}


def check_budget(spec, max_params: int) -> dict:
    est = estimate(spec)
    if est["params"] > max_params:
        raise SpecOverBudget(
            f"spec needs {est['params']} params > budget {max_params}")
    return est


def validate_dataset(content, input_dim=None) -> None:
    if not isinstance(content, dict):
        raise ValueError("dataset content must be an object")
    rows = content.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("dataset requires a non-empty rows list")
    for row in rows:
        if not isinstance(row, dict) or "y" not in row:
            raise ValueError("each row requires x and y")
        x = row.get("x")
        if not isinstance(x, list) or not x or \
                not all(isinstance(v, (int, float)) for v in x):
            raise ValueError("row x must be a non-empty list of numbers")
        if input_dim is not None and len(x) != input_dim:
            raise ValueError(f"row x length {len(x)} != input_dim {input_dim}")
        if not isinstance(row["y"], (int, float)):
            raise ValueError("row y must be a number")
