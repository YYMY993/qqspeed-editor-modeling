"""Template IDs with mesh implementations in the portable offline previewer."""
BOX, BALL, CYLINDER, PRISM = "UGC_Base_001", "UGC_Base_003", "UGC_Base_008", "UGC_Base_011"
PREVIEW_MESHES = frozenset((BOX, BALL, CYLINDER, PRISM))

# Opt-in silhouette models from the local editor size panel and three placement views.
# Values are base width/depth, height, top-to-base ratio and round/square profile.
# 017's X fits BOTH rounded readouts (1.01 at scale 1 and 2.01 at scale 2).
APPROXIMATE_TAPERS = {
    "UGC_Base_013": (1.0, 1.0, 0.50, 0.5, "round"),
    "UGC_Base_014": (1.0, 1.0, 0.34, 2/3, "square"),
    "UGC_Base_016": (1.0, 1.0, 1.00, 0.0, "square"),
    "UGC_Base_017": (1.006, 1.0, 1.00, 0.0, "round"),
}

HEMISPHERE, DROP = "UGC_Base_004", "UGC_Base_027"
QUARTER_SHELL = "UGC_Base_022b"
# A circular tube in local XY. The open arcs start on +X and sweep toward +Y.
ROUND_RINGS = {"UGC_Base_031": 360, "UGC_Base_032": 180, "UGC_Base_033": 90}
APPROXIMATE_MESHES = frozenset(APPROXIMATE_TAPERS) | {HEMISPHERE, DROP, QUARTER_SHELL} | set(ROUND_RINGS)
