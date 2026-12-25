BASE ?= origin/main

.PHONY: check-comments test
check-comments:
	uv run skills/helix/scripts/check-comments.py --base $(BASE)

test:
	uv run --with-requirements requirements.txt python -m unittest discover -s tests
