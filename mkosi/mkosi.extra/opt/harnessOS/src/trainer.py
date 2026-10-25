"""ToyTrainer — seeded pure-Python linear regression (y = w·x + b).

The protocol is the product: real backends (PyTorch / MLX / remote GPU)
implement this same train() contract without protocol changes. Checkpoints
carry the full resumable state (weights + epoch) as plain JSON.

Features are internally centered and scaled for numeric stability (raw
features far from zero make plain GD ill-conditioned); the published weights
are converted back to the original feature scale.
"""


class ToyTrainer:
    def train(self, rows, epochs, lr, init=None, on_epoch=None,
              on_checkpoint=None, checkpoint_every=None) -> dict:
        state = init or {"w": 0.0, "b": 0.0, "epoch": -1}
        w, b = float(state["w"]), float(state["b"])
        start = int(state.get("epoch", -1)) + 1
        xs = [float(row["x"][0]) for row in rows]
        ys = [float(row["y"]) for row in rows]
        n = len(xs)
        mu = sum(xs) / n
        scale = max([1e-9] + [abs(x - mu) for x in xs])
        xsn = [(x - mu) / scale for x in xs]
        for epoch in range(start, epochs):
            errs = [w * x + b - y for x, y in zip(xsn, ys)]
            loss = sum(e * e for e in errs) / n
            dw = sum(2 * e * x for e, x in zip(errs, xsn)) / n
            db = sum(2 * e for e in errs) / n
            w -= lr * dw
            b -= lr * db
            if on_epoch:
                on_epoch(epoch, loss)
            if on_checkpoint and checkpoint_every \
                    and (epoch + 1) % checkpoint_every == 0:
                on_checkpoint(epoch, {"w": w, "b": b, "epoch": epoch})
        final_loss = sum((w * x + b - y) ** 2 for x, y in zip(xsn, ys)) / n
        # back to the original feature scale: y = (w/s)·(x-mu) + b
        return {"w": w / scale, "b": b - w * mu / scale,
                "epoch": epochs - 1, "final_loss": final_loss}


class NumPyTrainer:
    """M10-3: vectorized linear regression using NumPy. Same contract as
    ToyTrainer — same weights within float tolerance on the same data.
    M22-2: also identical INTERNALS — features are centered and scaled
    before gradient descent (the M8 stabilization), because naive
    full-batch GD on raw features diverges on ill-conditioned inputs.
    Checkpoints and init weights are in the normalized space; the returned
    w, b are converted back to the original feature scale."""

    def __init__(self):
        import numpy as np
        self.np = np

    def train(self, rows, epochs, lr, init=None, on_epoch=None,
              on_checkpoint=None, checkpoint_every=None) -> dict:
        np = self.np
        state = init or {"w": 0.0, "b": 0.0, "epoch": -1}
        w, b = float(state["w"]), float(state["b"])
        start = int(state.get("epoch", -1)) + 1
        xs = np.array([float(r["x"][0]) for r in rows])
        ys = np.array([float(r["y"]) for r in rows])
        mu = float(xs.mean())
        scale = max(1e-9, float(np.abs(xs - mu).max()))
        xsn = (xs - mu) / scale
        for epoch in range(start, epochs):
            errs = w * xsn + b - ys
            loss = float(np.mean(errs ** 2))
            dw = float(np.mean(2 * errs * xsn))
            db = float(np.mean(2 * errs))
            w -= lr * dw
            b -= lr * db
            if on_epoch:
                on_epoch(epoch, loss)
            if on_checkpoint and checkpoint_every \
                    and (epoch + 1) % checkpoint_every == 0:
                on_checkpoint(epoch, {"w": w, "b": b, "epoch": epoch})
        final_loss = float(np.mean((w * xsn + b - ys) ** 2))
        # back to the original feature scale: y = (w/s)·(x-mu) + b
        return {"w": w / scale, "b": b - w * mu / scale,
                "epoch": epochs - 1, "final_loss": final_loss}
