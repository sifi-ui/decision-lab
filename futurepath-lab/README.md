# FuturePath Lab

Tests, hill-climbs and delivers the FuturePath development-analysis framework.

- `data/pillars.json`: the 11 FuturePath components, with revisions
- `data/seed.json`: the 2024 framework (one generic question per component), used as the starting point
- `data/pool.json`: candidate diagnostic probes from Chinese, African and political-economy scholarship, plus decoys
- `data/cases.json`: benchmark cases (train/test), each listing the mechanisms a review must surface and the trap it must avoid
- `lab.py`: evaluator, steepest-ascent hill-climber, train/test validation
- `render_html.py`: builds `runs/report.html`

    python3 -m unittest discover -s tests
    python3 lab.py run
    python3 render_html.py

Pure Python standard library. To extend: add cases to `data/cases.json` (put the hard ones in `test`), add probes to `data/pool.json`, rerun.

Published report: https://claude.ai/artifact/B4FFxgWJUyFFwmUr4Zy1yb

This folder is standalone: it does not import or modify the `dlab` package.
