"""Find the mirror plane of a nearly symmetric mesh (a generated head arrives tilted and a little lopsided).

Runs inside Blender (numpy + mathutils only):  n, d, err = symmetry_plane(points)  ->  the plane n.x = d and the mean
distance between the shape and its own mirror image (metres). `upright(points, n, d)` then gives a rotation that puts
the plane at x = 0 with the long axis of the shape up.
"""
import numpy as np
from mathutils import kdtree


def _tree(P):
    t = kdtree.KDTree(len(P))
    for i, p in enumerate(P):
        t.insert(p, i)
    t.balance()
    return t


def symmetry_plane(points, seed=0):
    rng = np.random.default_rng(seed)
    P = np.asarray(points, dtype=float)
    A = P[rng.choice(len(P), min(len(P), 8000), replace=False)]
    Q = A[:1500]
    tree, c = _tree(A), A.mean(0)

    def cost(n, d):
        n = n / np.linalg.norm(n)
        R = Q - 2 * np.outer(Q @ n - d, n)
        return float(np.mean([tree.find(r)[2] for r in R]))

    # coarse: directions over a hemisphere, plane through the centroid
    k = np.arange(400) + 0.5
    ph, th = np.arccos(1 - k / 400), np.pi * (1 + 5 ** 0.5) * k
    dirs = np.stack([np.sin(ph) * np.cos(th), np.sin(ph) * np.sin(th), np.cos(ph)], 1)
    best = min(((cost(n, n @ c), n) for n in dirs), key=lambda t: t[0])
    err, n = best; d = float(n @ c)
    # fine: shrinking random steps on the direction and the offset
    step, size = 0.08, float(np.ptp(A, 0).max())
    for it in range(160):
        n2 = n + rng.normal(0, step, 3); n2 /= np.linalg.norm(n2)
        d2 = d + rng.normal(0, step * size * 0.3)
        e2 = cost(n2, d2)
        if e2 < err:
            err, n, d = e2, n2, d2
        elif it % 12 == 11:
            step *= 0.7
    return n, d, err


def upright(points, n, d):
    """Rotation R (rows = new x, y, z axes) and origin o so that  q = (p - o) @ R.T  has the mirror plane at x = 0 and
    the longest in-plane direction along z. Which way is 'up' and 'front' still has to be decided by looking."""
    P = np.asarray(points, dtype=float)
    o = P.mean(0); o = o - n * (o @ n - d)
    X = P - o; X = X - np.outer(X @ n, n)
    w, v = np.linalg.eigh(X.T @ X)
    z = v[:, -1]; z = z - n * (z @ n); z /= np.linalg.norm(z)
    y = np.cross(z, n)
    return np.stack([n, y, z]), o
