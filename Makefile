BASE ?= origin/main

.PHONY: check-comments check-reports test
check-comments:
	uv run skills/helix/scripts/check-comments.py --base $(BASE)

test:
	uv run --with-requirements requirements.txt python -m unittest discover -s tests

check-reports:
	uv run python -I benchmarks/check_reports.py
